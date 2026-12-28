import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from stream_pick import clips


class MergeSpaceTests(unittest.TestCase):
    def exercise(self, headroom, reserve=32):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source = folder / "original.mp4"
            source.write_bytes(b"source")
            out = folder / "out"
            joins = []
            cancel = threading.Event()

            def stage(cmd, stop, target, *args, **kwargs):
                if "concat" in cmd:
                    joins.append(True)
                target.write_bytes(b"x" * 100)

            def inspect(exe, path, **kwargs):
                length = 4 if path == source else 2 if path.name == "all.mp4" else 1
                return dict(video=True, audio=False, duration=length)

            with patch.object(clips, "probe", inspect), patch.object(clips, "run_export", stage), \
                    patch("stream_pick.media.available", return_value=reserve * 1048576 + headroom):
                def export():
                    return clips.export(Path("ffmpeg"), source, [(0, 1), (2, 3)], cancel,
                                        lambda *_: None, combine=True, reserve=reserve, folder=out)
                if headroom < 200:
                    with self.assertRaises(OSError):
                        export()
                    self.assertEqual(joins, [])
                    self.assertEqual(list(out.iterdir()), [])
                else:
                    self.assertEqual(len(export()), 1)
                    self.assertEqual(joins, [True])
            self.assertEqual(source.read_bytes(), b"source")

    def test_one_byte_short(self):
        self.exercise(199)

    def test_exact_estimate(self):
        self.exercise(200)

    def test_check_even_without_reserve(self):
        self.exercise(1, reserve=0)
