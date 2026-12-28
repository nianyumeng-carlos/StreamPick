"""Keep MediaPipe 0.10 Pose assets local, including frozen Unicode installs."""
from __future__ import annotations

import hashlib
import itertools
import os
import stat
import weakref
import shutil
import sys
import tempfile
import threading
from pathlib import Path

_LOCK = threading.RLock()
_ASSETS = (
    "modules/pose_landmark/pose_landmark_cpu.binarypb",
    "modules/pose_landmark/pose_landmark_lite.tflite",
    "modules/pose_detection/pose_detection.tflite",
)
_cache = None


class PoseResourceError(RuntimeError):
    """Only a fixed, user-facing message, without any local paths."""


def _short_path(path: Path) -> Path | None:
    # Windows may disable 8.3 aliases, or the alias can itself contain Unicode.
    import ctypes
    buf = ctypes.create_unicode_buffer(32768)
    n = ctypes.windll.kernel32.GetShortPathNameW(str(path), buf, len(buf))
    if 0 < n < len(buf) and buf.value.isascii():
        try:
            if os.path.samefile(path, buf.value):
                return Path(buf.value)
        except OSError:
            pass
    return None


def _locations(root: Path):
    try:
        temp = Path(tempfile.gettempdir())
        yield temp if str(temp).isascii() else (_short_path(temp) or temp)
    except OSError:
        pass
    # Use existing install ancestors only. Do not create a shared import path.
    for parent in root.parents:
        if len(parent.parts) >= 3 and str(parent).isascii():
            yield parent
            break


class _PoseDirectory(tempfile.TemporaryDirectory):
    """On Windows an open graph can be read by MediaPipe but not unlinked by a peer."""
    _guard = None

    def protect(self, graph):
        self._guard = graph.open("rb")
        # Registered after TemporaryDirectory's finalizer, so the guard closes first.
        weakref.finalize(self, self._guard.close)

    def cleanup(self):
        if self._guard:
            self._guard.close()
        super().cleanup()


def _prefix(package):
    tag = hashlib.sha256(os.fsencode(str(package))).hexdigest()[:16]
    return f"streampick-pose-v2-{tag}-"


def _matches(folder, package, paths, dirs):
    # Check each level before entering it. Skip mixed or redirected trees.
    expected = set(paths) | set(dirs)
    for rel in dirs:
        d = folder / rel
        info = d.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return False
        names = {p.name for p in expected if p != rel and p.parent == rel}
        if {p.name for p in d.iterdir()} != names:
            return False
    for rel, name in zip(paths, _ASSETS):
        f, original = folder / rel, package / name
        info = f.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or info.st_size != original.stat().st_size or f.read_bytes() != original.read_bytes()):
            return False
    return True


def _reclaim(parent, package):
    """Recover only this installation's complete, unchanged Windows scratch copies."""
    if os.name != "nt":
        return
    paths = [Path("mediapipe") / name for name in _ASSETS]
    dirs = sorted({p for path in paths for p in path.parents}, key=lambda p: len(p.parts))
    try:
        for folder in itertools.islice(parent.glob(_prefix(package) + "????????"), 8):
            try:
                if not _matches(folder, package, paths, dirs):
                    continue
                # Graph first. A live owner or another cleaner stops this attempt.
                for rel in paths:
                    (folder / rel).unlink()
                for rel in reversed(dirs):
                    (folder / rel).rmdir()
            except OSError:
                continue
    except OSError:
        pass  # Cleanup is optional, including on restricted or read-only drives.


def _resource_root(package: Path) -> Path:
    global _cache
    # Check before Pose can enter its optional model download path.
    try:
        if any((package / name).stat().st_size <= 0 for name in _ASSETS):
            raise FileNotFoundError
    except OSError:
        raise PoseResourceError("姿态模型文件缺失或不可读，请恢复完整程序目录。") from None

    root = package.parent
    if sys.platform != "win32" or str(root).isascii():
        return root
    if _cache is not None and _cache[0] == package:
        return Path(_cache[1].name)
    short = _short_path(root)
    if short:
        return short

    # One process-owned, automatically cleaned data copy. No code, shared
    # junction, sys.path mutation, user media, or recording identifiers.
    for parent in _locations(root):
        if not str(parent).isascii():
            continue
        tmp = None
        try:
            _reclaim(parent, package)
            tmp = _PoseDirectory(prefix=_prefix(package), dir=parent)
            target = Path(tmp.name)
            for name in _ASSETS:
                dest = target / "mediapipe" / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(package / name, dest)
                if name == _ASSETS[0]:
                    tmp.protect(dest)
        except OSError:
            if tmp is not None:
                tmp.cleanup()
            continue
        _cache = (package, tmp)
        return target
    raise PoseResourceError("无法准备姿态模型，请将程序放到可写的纯英文路径后重试。")


def create_pose(**options):
    """MediaPipe resets its global graph root from solution_base.__file__ per constructor."""
    with _LOCK:
        from mediapipe.python import solution_base
        from mediapipe.python.solutions import pose

        original = solution_base.__file__
        package = Path(original).absolute().parents[1]
        root = _resource_root(package)
        if root == package.parent:
            return pose.Pose(**options)
        try:
            # Only direct the native graph loader to the ASCII data location.
            solution_base.__file__ = str(root / "mediapipe/python/solution_base.py")
            return pose.Pose(**options)
        finally:
            solution_base.__file__ = original
