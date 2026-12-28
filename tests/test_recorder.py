import unittest
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch
from stream_pick.config import GlobalSettings
from pathlib import Path

from stream_pick.models import SegmentResult
from stream_pick.recorder import (
    RecorderSession,
    _same_segment,
    build_concat_command,
    build_ffmpeg_command,
    group_reconnect_segments,
)


def make_segment(
    part: int,
    reason: str,
    path: str = "",
    title: str = "测试",
    quality: str = "蓝光",
) -> SegmentResult:
    return SegmentResult(
        path=path or f"part-{part}.flv",
        room_id="1",
        part=part,
        title=title,
        started_at=0.0,
        ended_at=1.0,
        size=100,
        quality=quality,
        cdn="TX",
        scheme="https",
        reason=reason,
    )


class RecorderCommandTests(unittest.TestCase):
    def test_flv_command(self) -> None:
        cmd = build_ffmpeg_command("ffmpeg", "https://example.com/stream.flv?x=1", Path("out.flv"), "flv", 30)
        self.assertEqual(cmd[0], "ffmpeg")
        self.assertIn("-c", cmd)
        self.assertEqual(cmd[cmd.index("-c") + 1], "copy")
        self.assertEqual(cmd[cmd.index("-f") + 1], "flv")
        self.assertEqual(cmd[cmd.index("-rw_timeout") + 1], "30000000")
        self.assertEqual(cmd[cmd.index("-map") + 1], "0:v?")
        self.assertIn("0:a?", cmd)
        self.assertEqual(cmd[-1], "out.flv")
        self.assertIn("https://example.com/stream.flv?x=1", cmd)

    def test_formats(self) -> None:
        self.assertEqual(
            build_ffmpeg_command("ffmpeg", "u", Path("o.ts"), "ts")[
                build_ffmpeg_command("ffmpeg", "u", Path("o.ts"), "ts").index("-f") + 1
            ],
            "mpegts",
        )
        cmd = build_ffmpeg_command("ffmpeg", "u", Path("o.mkv"), "mkv")
        self.assertEqual(cmd[cmd.index("-f") + 1], "matroska")

    def test_proxy_is_passed_to_ffmpeg(self) -> None:
        cmd = build_ffmpeg_command(
            "ffmpeg", "u", Path("o.flv"), "flv", 30, "http://127.0.0.1:7890"
        )
        self.assertEqual(cmd[cmd.index("-http_proxy") + 1], "http://127.0.0.1:7890")
        self.assertLess(cmd.index("-http_proxy"), cmd.index("-i"))

    def test_no_proxy_option_by_default(self) -> None:
        cmd = build_ffmpeg_command("ffmpeg", "u", Path("o.flv"))
        self.assertNotIn("-http_proxy", cmd)

    def test_concat_command_uses_copy(self) -> None:
        cmd = build_concat_command("ffmpeg", Path("list.txt"), Path("merged.flv"), "flv")
        self.assertEqual(cmd[0], "ffmpeg")
        self.assertIn("concat", cmd)
        self.assertEqual(cmd[cmd.index("-c") + 1], "copy")
        self.assertEqual(cmd[-2], "flv")
        self.assertEqual(cmd[-1], "merged.flv")


class ReconnectMergeTests(unittest.TestCase):
    def test_same_size_replacement_before_merge_survives(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            first, second = (Path(tmp) / n for n in ("one.flv", "two.flv"))
            session = RecorderSession(Mock(get_settings=GlobalSettings), "1", SimpleNamespace(title="test", streamer="demo"))
            group = []
            for i, path in enumerate((first, second)):
                path.write_bytes(b"AAA")
                part = make_segment(i, "end", str(path))
                part.size = 3
                part.file_stamp = path.stat()
                group.append(part)
            replacement = Path(tmp) / "new.flv"
            replacement.write_bytes(b"NEW")
            replacement.replace(second)

            def fake_run(cmd, **kwargs):
                Path(cmd[-1]).write_bytes(b"AAANEW")
                return SimpleNamespace(returncode=0, stderr=b"")

            media = [{"duration": n, "streams": ["video"]} for n in (1, 1, 2)]
            with patch("stream_pick.recorder.probe", side_effect=media), patch(
                "stream_pick.recorder.subprocess.run", side_effect=fake_run
            ) as run:
                session._merge_segment_group(group, Path("ffmpeg"))
            self.assertTrue(second.exists())
            self.assertEqual(second.read_bytes(), b"NEW")
            self.assertEqual(first.read_bytes(), b"AAA")
            run.assert_not_called()

    def test_reader_start_failure_reaps_owned_ffmpeg(self):
        import tempfile
        from datetime import datetime

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "partial.flv"
            path.write_bytes(b"preserve partial recording")
            info = SimpleNamespace(title="test")
            candidate = SimpleNamespace(url="synthetic", line=SimpleNamespace(headers={}, cdn="test"),
                                        scheme="file")
            for failure in ("construct", "start"):
                with self.subTest(failure=failure):
                    manager = Mock(ffmpeg_path=lambda: Path("ffmpeg"))
                    session = RecorderSession(manager, "1", info)
                    proc = Mock()
                    proc.poll.return_value = None
                    with patch("stream_pick.recorder.subprocess.Popen", return_value=proc), patch(
                        "stream_pick.recorder.threading.Thread"
                    ) as reader:
                        target = reader if failure == "construct" else reader.return_value.start
                        target.side_effect = RuntimeError("reader unavailable")
                        with self.assertRaisesRegex(RuntimeError, "reader unavailable"):
                            session._record_media(candidate, path, info, None, datetime.now(), 1,
                                                  "test", GlobalSettings(min_free_mb=0))
                    proc.stdin.write.assert_called_once_with(b"q\n")
                    proc.wait.assert_called_once()
                    proc.stdin.close.assert_called_once()
                    proc.stderr.close.assert_called_once()
                    manager.emit.assert_not_called()
                    self.assertEqual(path.read_bytes(), b"preserve partial recording")

    def test_recording_diagnostics_hide_signed_urls(self):
        import io
        import tempfile
        from datetime import datetime

        with tempfile.TemporaryDirectory() as tmp:
            info = SimpleNamespace(title="test")
            session = RecorderSession(Mock(ffmpeg_path=lambda: Path("ffmpeg")), "1", info)
            url = "https://example.invalid/live?token=PRIVATE"
            candidate = SimpleNamespace(url=url, line=SimpleNamespace(headers={}, cdn="demo"), scheme="https")
            process = Mock(stderr=io.BytesIO(f"Error opening input {url}\nCookie: sid=PRIVATE\n".encode()))
            process.poll.return_value = 1
            with patch("stream_pick.recorder.subprocess.Popen", return_value=process):
                result = session._record_media(candidate, Path(tmp)/"a.flv", info, None,
                                               datetime.now(), 1, "test", GlobalSettings(min_free_mb=0))
            self.assertTrue(result.stderr_tail)
            self.assertNotIn("PRIVATE", str(result.stderr_tail))

    def test_groups_drop_parts_until_intentional_split(self) -> None:
        segments = [
            make_segment(1, "end"),
            make_segment(2, "end"),
            make_segment(3, "duration_limit"),
            make_segment(4, "stalled"),
            make_segment(5, "stop"),
        ]
        groups = group_reconnect_segments(segments)
        self.assertEqual([[s.part for s in group] for group in groups], [[1, 2, 3], [4, 5]])

    def test_title_change_starts_new_file(self) -> None:
        groups = group_reconnect_segments([
            make_segment(1, "end"),
            make_segment(2, "title_changed"),
            make_segment(3, "stop"),
        ])
        self.assertEqual([[s.part for s in group] for group in groups], [[1, 2], [3]])

    def test_title_or_quality_change_between_parts_is_not_merged(self) -> None:
        groups = group_reconnect_segments([
            make_segment(1, "end", title="标题旧"),
            make_segment(2, "stop", title="标题新"),
        ])
        self.assertEqual([[s.part for s in group] for group in groups], [[1], [2]])
        groups = group_reconnect_segments([
            make_segment(1, "end", quality="蓝光"),
            make_segment(2, "stop", quality="超清"),
        ])
        self.assertEqual([[s.part for s in group] for group in groups], [[1], [2]])

    def test_reading_segment_only_updates_access_time(self):
        fields = dict(st_dev=1, st_ino=10, st_size=1024, st_mtime_ns=30, st_ctime_ns=10,
                      st_nlink=1, st_mode=33188, st_uid=1, st_gid=1, st_atime_ns=60)
        before = SimpleNamespace(**fields)
        after = SimpleNamespace(**{**fields, "st_atime_ns": 2_000_000_000})
        self.assertTrue(_same_segment(before, after))
        for field in ("st_ino", "st_dev", "st_size", "st_mtime_ns", "st_ctime_ns", "st_nlink"):
            with self.subTest(field=field):
                changed = SimpleNamespace(**{**fields, field: fields[field]+1})
                self.assertFalse(_same_segment(before, changed))

    def test_merge_group_replaces_first_file_and_updates_stats(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / "part-001.flv"
            second = root / "part-002.flv"
            first.write_bytes(b"AAA")
            second.write_bytes(b"BBBB")
            session = RecorderSession.__new__(RecorderSession)
            session.room_id = "1"
            session._lock = threading.RLock()
            session._info = SimpleNamespace(streamer="主播", title="测试")
            session._session_segments = 2
            session._session_bytes = 7
            calls = []
            session.manager = SimpleNamespace(
                room_name=lambda room_id: "主播",
                get_settings=GlobalSettings,
                library=Mock(),
                record_merge=lambda **kwargs: calls.append(kwargs),
            )
            group = [
                make_segment(1, "end", str(first)),
                make_segment(2, "stop", str(second)),
            ]
            group[0].size = 3
            group[1].size = 4
            group[0].file_stamp, group[1].file_stamp = first.stat(), second.stat()

            def fake_run(cmd, **kwargs):
                Path(cmd[-1]).write_bytes(b"AAABBBB")
                return SimpleNamespace(returncode=0, stderr=b"")

            media = [{"duration": n, "streams": ["video"]} for n in (1, 1, 2)]
            with patch("stream_pick.recorder.probe", side_effect=media), patch(
                "stream_pick.recorder.subprocess.run", side_effect=fake_run
            ):
                session._merge_segment_group(group, Path("ffmpeg"))

            self.assertEqual(first.read_bytes(), b"AAABBBB")
            self.assertFalse(second.exists())
            self.assertEqual(session._session_segments, 1)
            self.assertEqual(session._session_bytes, 7)
            self.assertEqual(calls[0]["removed_files"], 1)
            self.assertEqual(calls[0]["size_delta"], 0)

    def test_failed_merge_keeps_original_parts(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / "part-001.flv"
            second = root / "part-002.flv"
            first.write_bytes(b"AAA")
            second.write_bytes(b"BBBB")
            session = RecorderSession.__new__(RecorderSession)
            session.room_id = "1"
            session._lock = threading.RLock()
            session._info = SimpleNamespace(streamer="主播", title="测试")
            session._session_segments = 2
            session._session_bytes = 7
            calls = []
            session.manager = SimpleNamespace(
                room_name=lambda room_id: "主播",
                get_settings=GlobalSettings,
                library=Mock(),
                record_merge=lambda **kwargs: calls.append(kwargs),
            )
            group = [
                make_segment(1, "end", str(first)),
                make_segment(2, "stop", str(second)),
            ]
            group[0].size, group[1].size = 3, 4
            group[0].file_stamp, group[1].file_stamp = first.stat(), second.stat()
            with patch("stream_pick.recorder.probe", return_value={"duration": 1, "streams": []}), patch(
                "stream_pick.recorder.subprocess.run",
                return_value=SimpleNamespace(returncode=1, stderr=b"bad"),
            ):
                session._merge_segment_group(group, Path("ffmpeg"))
            self.assertEqual(first.read_bytes(), b"AAA")
            self.assertEqual(second.read_bytes(), b"BBBB")
            self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
