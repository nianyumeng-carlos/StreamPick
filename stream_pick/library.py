"""Local index. Each operation owns a short-lived SQLite connection."""
from __future__ import annotations

import json
import os
import sqlite3
import stat as file_stat
import threading
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from typing import NamedTuple
from urllib.parse import quote

from .media import require_idle, writer_active
from .start_reason import safe_code

VIDEO_TYPES = {".flv", ".ts", ".mkv", ".mp4", ".mov", ".webm", ".m4v"}
EXPORT_FOLDER = "拾流切片"


class ScanStatus:
    """One refresh only, shared by the walker and the indexed-file filter."""
    def __init__(self):
        self.warning = ""
        self._parents = {}

    def incomplete(self, error=None):
        self.warning = "扫描未完成，请检查目录或权限后重试。历史已保留。"

    def missing(self, path):
        # A missing leaf in an accessible folder is a normal catalog miss.
        # A disappeared parent cannot tell us which files were deleted.
        parent = path.parent
        if parent not in self._parents:
            try:
                self._parents[parent] = parent.is_dir()
            except OSError:
                self._parents[parent] = False
        if not self._parents[parent]:
            self.incomplete()

    def visible(self, path):
        try:
            return file_stat.S_ISREG(path.stat().st_mode)
        except FileNotFoundError:
            self.missing(path)
        except OSError:
            self.incomplete()
        return False


class PendingItem(NamedTuple):
    path: Path
    revision: str
    reason: str


def _within_root(root, path):
    return (root.is_absolute() and not root.drive.startswith("\\\\")
            and path.is_relative_to(root) and path != root and ".." not in path.parts
            and not any(":" in part or "\0" in part for part in path.relative_to(root).parts)
            and path.suffix.lower() in VIDEO_TYPES)


def _linked(stat):
    return (file_stat.S_ISLNK(stat.st_mode)
            or bool(getattr(stat, "st_file_attributes", 0) & file_stat.FILE_ATTRIBUTE_REPARSE_POINT))


def pending_directory(root, path):
    """Only existing ordinary directories below the local recording root."""
    if not _within_root(root, path):
        raise PermissionError
    current = root
    for part in ("", *path.parent.relative_to(root).parts):
        current = current / part
        info = current.lstat()
        if _linked(info) or not file_stat.S_ISDIR(info.st_mode):
            raise PermissionError
    return current


class Library:
    def __init__(self, config_path: Path, *, verify_pending=None):
        self._verify_pending = verify_pending
        self._ready = False
        self._has_reason = False
        self._schema_lock = threading.Lock()
        self.db = config_path.with_suffix(".history.sqlite3")

    @contextmanager
    def connect(self, *, timeout=5):
        # A live library losing its backing file must not silently create a blank one.
        if self._ready:
            path = self.db.absolute().as_posix()
            uri = "file:" + ("//" if path.startswith("//") else "") + quote(path, safe="/:") + "?mode=rw"
            connection = sqlite3.connect(uri, timeout=timeout, uri=True)
        else:
            connection = sqlite3.connect(self.db, timeout=timeout)
        with closing(connection) as db, db:
            db.row_factory = sqlite3.Row
            if not self._ready:
                with self._schema_lock:
                    if not self._ready:
                        self._initialize(db)
                        try:
                            if "start_reason" not in {r[1] for r in db.execute("PRAGMA table_info(recordings)")}:
                                db.execute("ALTER TABLE recordings ADD COLUMN start_reason TEXT")
                            # Older writers update stamp/size but know nothing about start_reason.
                            # Invalidate only on a source upsert, never on edits or favorites.
                            db.execute("""CREATE TRIGGER IF NOT EXISTS reset_source_reason
                                AFTER UPDATE OF stamp, size ON recordings
                                WHEN NEW.start_reason IS NOT NULL
                                BEGIN
                                    UPDATE recordings SET start_reason=NULL WHERE path=NEW.path;
                                END""")
                            self._has_reason = True
                        except sqlite3.Error:
                            # Optional metadata must not prevent using the legacy library.
                            self._has_reason = False
                        db.commit()
                        self._ready = True
            yield db

    @staticmethod
    def _initialize(db):
        # Serialize additive migrations across GUI and CLI processes.
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS recordings (
                path TEXT PRIMARY KEY, stamp INTEGER, size INTEGER, room TEXT,
                name TEXT, duration REAL, samples TEXT, edits TEXT, favorite INTEGER DEFAULT 0,
                feedback TEXT DEFAULT '', sensitivity TEXT DEFAULT 'normal')""")
        # Separate from recordings: never destroy edits just to withhold an unverified file.
        db.execute("""CREATE TABLE IF NOT EXISTS pending_media (
                path TEXT PRIMARY KEY, revision TEXT NOT NULL)""")
        if "reason" not in {r[1] for r in db.execute("PRAGMA table_info(pending_media)")}:
            db.execute("ALTER TABLE pending_media ADD COLUMN reason TEXT NOT NULL DEFAULT 'legacy'")
        columns = {r[1] for r in db.execute("PRAGMA table_info(recordings)")}
        if "pins" not in columns:
            db.execute("ALTER TABLE recordings ADD COLUMN pins TEXT")
        if "started" not in columns:
            db.execute("ALTER TABLE recordings ADD COLUMN started REAL")
        db.execute("CREATE INDEX IF NOT EXISTS by_room ON recordings(room,stamp DESC)")
        db.execute("CREATE INDEX IF NOT EXISTS by_time ON recordings(stamp DESC)")

    def _insert(self, db, path, room="", name="", duration=0, samples=None, sensitivity="normal",
                pins=None, started=None, stat=None):
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        # Scan and retry already pass a resolved path with their final stat.
        # Do not resolve it again inside the SQLite write transaction.
        key = path if stat is not None else path.resolve()
        stat = stat or path.stat()
        reset_reason = ",start_reason=NULL" if self._has_reason else ""
        return db.execute(f"""INSERT INTO recordings (path,stamp,size,room,name,duration,samples,sensitivity,pins,started)
            VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(path) DO UPDATE SET
            stamp=excluded.stamp,size=excluded.size,room=excluded.room,name=excluded.name,
            duration=excluded.duration,samples=excluded.samples,edits=NULL,sensitivity=excluded.sensitivity,
            pins=excluded.pins,started=excluded.started,feedback='',favorite=0{reset_reason}
            WHERE excluded.stamp<>stamp OR excluded.size<>size OR excluded.duration>0""",
            (str(key), stat.st_mtime_ns, stat.st_size, room, name, duration,
             json.dumps(samples, separators=(",", ":")) if samples else None, sensitivity,
             json.dumps(pins) if pins else None, started))

    def record(self, path: Path, room: str, name: str, duration: float, samples: list,
               sensitivity: str, removed=(), *, pins=None, started=None, start_reason=None):
        with self.connect() as db:
            changed = self._insert(db, path, room, name, duration, samples, sensitivity, pins, started)
            code = safe_code(start_reason)
            if self._has_reason and code and changed.rowcount:
                try:
                    db.execute("UPDATE recordings SET start_reason=? WHERE path=?", (code, str(path.resolve())))
                except sqlite3.Error:
                    pass  # Keep the recording indexed without a reason.
            db.execute("DELETE FROM pending_media WHERE path=?", (str(path.resolve()),))
            db.executemany("DELETE FROM recordings WHERE path=?", [(str(p.resolve()),) for p in removed])

    def mark_pending(self, path: Path, reason="unknown"):
        """Keep only a fixed reason code, never a decoder message."""
        reason = reason if reason in ("frames", "unknown") else "unknown"
        with self.connect() as db:
            db.execute("""INSERT INTO pending_media(path,revision,reason) VALUES (?,?,?)
                ON CONFLICT(path) DO UPDATE SET revision=excluded.revision, reason=excluded.reason""",
                       (str(path.resolve()), uuid.uuid4().hex, reason))

    def pending_items(self, root: Path):
        """Index only. Never stat, open or decode files while displaying the list."""
        with self.connect() as db:
            rows = db.execute("SELECT path,revision,reason FROM pending_media ORDER BY rowid DESC")
            return [PendingItem(Path(r[0]), r[1], r[2]) for r in rows
                    if isinstance(r[0], str) and _within_root(root, Path(r[0]))]

    @staticmethod
    def _release(db, path, before, stat, revision):
        if (not before or not os.path.samestat(before, stat)
                or before.st_size != stat.st_size or before.st_mtime_ns != stat.st_mtime_ns
                or before.st_ctime_ns != stat.st_ctime_ns or path.is_symlink()):
            return False
        # A new recording or a second verifier may have changed the marker.
        return bool(db.execute("DELETE FROM pending_media WHERE path=? AND revision=?",
                               (str(path), revision)).rowcount)

    def retry_one(self, root: Path, item: PendingItem, active_paths, cancel):
        """Verify exactly one selected index revision. One transaction per recovery."""
        path = item.path
        if cancel.is_set():
            return "cancelled"
        try:
            pending_directory(root, path)
            if path in active_paths():
                return "active"
            with self.connect() as db:
                if not db.execute("SELECT 1 FROM pending_media WHERE path=? AND revision=?",
                                  (str(path), item.revision)).fetchone():
                    return "changed"
            before = path.lstat()
            if not file_stat.S_ISREG(before.st_mode) or _linked(before) or not before.st_size:
                return "unavailable"
            if writer_active(path):
                return "active"
            if not self._verify_pending:
                return "unknown"
            verified = self._verify_pending(path, cancel)
            if cancel.is_set():
                return "cancelled"
            if path in active_paths() or writer_active(path):
                return "active"
            if verified is not True:
                return "unknown" if verified is None else "frames"
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                if cancel.is_set():
                    return "cancelled"
                pending_directory(root, path)
                if writer_active(path):
                    return "active"
                if not self._release(db, path, before, path.lstat(), item.revision):
                    return "changed"
                self._insert(db, path, stat=before)
            return "restored"
        except FileNotFoundError:
            return "missing"
        except OSError:
            return "unavailable"
        except sqlite3.Error:
            return "index"

    def scan(self, root: Path, active=(), cancel=None, *, status=None):
        status = status or ScanStatus()
        skip = {Path(p).resolve() for p in active if p}
        files = []
        def descend(directory):
            if directory.name.casefold() == EXPORT_FOLDER.casefold() or directory.name.startswith(".streampick-"):
                return False
            try:
                if os.name == "nt":
                    return not directory.lstat().st_file_attributes & file_stat.FILE_ATTRIBUTE_REPARSE_POINT
                return not directory.is_symlink()
            except OSError:
                status.incomplete()
                return False

        if not descend(root):
            return
        for parent, dirs, names in os.walk(root, onerror=status.incomplete):
            base = Path(parent)
            dirs[:] = [d for d in dirs if descend(base / d)]
            for name in names:
                if cancel and cancel.is_set():
                    raise InterruptedError("已取消扫描")
                path = base / name
                if path.suffix.lower() in VIDEO_TYPES and not name.startswith("."):
                    try:
                        if path.is_symlink():
                            continue
                        resolved = path.resolve()
                    except OSError:
                        status.incomplete()
                        continue
                    if resolved not in skip:
                        files.append(resolved)
        # Never hold a SQLite write transaction while probing media. Check even a
        # same-name, same-size repair with preserved timestamps on the next scan.
        with self.connect() as db:
            pending = {Path(r[0]): r[1] for r in db.execute("SELECT path,revision FROM pending_media")}
        checked = {}
        deferred = 0
        for path in files:
            if path not in pending:
                continue
            if cancel and cancel.is_set():
                raise InterruptedError("已取消扫描")
            deferred += 1
            try:
                before = path.stat()
                if before.st_size and self._verify_pending and not writer_active(path):
                    verified = (self._verify_pending(path) if cancel is None
                                else self._verify_pending(path, cancel))
                    if verified:
                        checked[path] = before
            except InterruptedError:
                raise
            except FileNotFoundError:
                status.missing(path)
                continue
            except OSError:
                status.incomplete()
                continue
        with self.connect() as db:
            # Serialize the final stat with the upsert. Otherwise an older scan
            # can overwrite room information and edits committed after stat.
            if files:
                db.execute("BEGIN IMMEDIATE")
            for path in files:
                if cancel and cancel.is_set():
                    raise InterruptedError("已取消扫描")
                try:
                    stat = path.lstat()
                    if _linked(stat) or not file_stat.S_ISREG(stat.st_mode) or not stat.st_size or writer_active(path):
                        continue
                except FileNotFoundError:
                    status.missing(path)
                    continue
                except OSError:
                    status.incomplete()
                    continue
                if path in pending:
                    before = checked.get(path)
                    if not self._release(db, path, before, stat, pending[path]):
                        continue
                    deferred -= 1
                self._insert(db, path, stat=stat)
        return deferred

    def latest(self, room: str, active=()):
        """Most recent usable source in this room, without loading analysis data."""
        with self.connect() as db:
            rows = db.execute("""SELECT path, stamp, duration, size, edits IS NOT NULL AS edited
                FROM recordings WHERE room=? AND NOT EXISTS
                (SELECT 1 FROM pending_media p WHERE p.path=recordings.path) ORDER BY stamp DESC""", (room,))
            for row in rows:
                path = Path(row["path"])
                if path not in active and path.is_file():
                    return dict(row)
        return None

    def rows(self):
        def fetch(db, reason):
            return [dict(r) for r in db.execute(f"""SELECT path,stamp,size,room,name,duration,
                {reason} AS start_reason,
                favorite,feedback,started,pins IS NOT NULL AS pinned,(samples IS NOT NULL OR edits IS NOT NULL) AS marked
                FROM recordings WHERE NOT EXISTS
                (SELECT 1 FROM pending_media p WHERE p.path=recordings.path) ORDER BY stamp DESC""")]

        with self.connect() as db:
            if self._has_reason:
                try:
                    return fetch(db, "start_reason")
                except sqlite3.DatabaseError:
                    # Retry without optional metadata if permission or decoding failed.
                    pass
            return fetch(db, "NULL")

    def timeline(self, path: Path, stamp: int, size: int):
        """Read existing edits without indexing an import or changing stale entries."""
        with self.connect() as db:
            row = db.execute("""SELECT edits,samples,sensitivity FROM recordings
                WHERE path=? AND stamp=? AND size=?""", (str(path.resolve()), stamp, size)).fetchone()
        if not row:
            return None, None, "normal"
        return (json.loads(row["edits"]) if row["edits"] else None,
                json.loads(row["samples"]) if row["samples"] else None, row["sensitivity"])

    def item(self, path: Path):
        require_idle(path)
        with self.connect() as db:
            self._insert(db, path)
            row = dict(db.execute("SELECT * FROM recordings WHERE path=?", (str(path.resolve()),)).fetchone())
        for key in ("samples", "edits"):
            row[key] = json.loads(row[key]) if row[key] else None
        row["pins"] = json.loads(row["pins"] or "[]")
        return row

    def change(self, item, **changes):
        valid = {"duration", "pins", "samples", "edits", "favorite", "feedback", "sensitivity"}
        if not changes or not changes.keys() <= valid:
            raise ValueError("未知历史记录字段")
        require_idle(Path(item["path"]))
        stat = Path(item["path"]).stat()
        if (stat.st_mtime_ns, stat.st_size) != (item["stamp"], item["size"]):
            raise ValueError("视频发生变化，请刷新后重试")
        values = [None if k == "pins" and not v else
                  json.dumps(v, separators=(",", ":")) if k in ("samples", "edits", "pins")
                  and v is not None else v for k, v in changes.items()]
        with self.connect(timeout=.25) as db:
            # Match only the edited fields. Another window may have changed a
            # clip without touching the media file or its size/timestamp.
            fields = sorted({"edits", "pins", "favorite", "feedback"} & changes.keys() & item.keys())
            if fields:
                db.execute("BEGIN IMMEDIATE")
                current = db.execute("SELECT " + ",".join(fields) + " FROM recordings WHERE path=?",
                                     (item["path"],)).fetchone()
                if current is None:
                    raise ValueError("记录已变化，请重新打开后再编辑。")
                for key in fields:
                    saved, expected = current[key], item[key]
                    if key in ("edits", "pins"):
                        saved = json.loads(saved) if saved is not None else ([] if key == "pins" else None)
                        # In-memory edits may use tuples whereas JSON arrays are lists.
                        if expected is not None:
                            expected = [list(v) if isinstance(v, tuple) else v for v in expected]
                    if saved != expected:
                        raise ValueError("记录已被其他操作修改，请重新打开后再编辑。")
            setters = ",".join(f"{key}=?" for key in changes)
            updated = db.execute(f"UPDATE recordings SET {setters} WHERE path=? AND stamp=? AND size=?",
                                 (*values, item["path"], item["stamp"], item["size"]))
            if not updated.rowcount:
                raise ValueError("记录已更新，请刷新后重试")
        item.update(changes)
