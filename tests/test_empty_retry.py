"""No real service. Every line and output belongs to a temporary directory."""
import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from stream_pick.config import GlobalSettings, RoomConfig
from stream_pick.models import RoomInfo, StreamLine
from stream_pick.recorder import RecorderSession, SegmentOutcome


def fake_room():
    return RoomInfo("1", status="live", streamer="QA", title="QA", lines=[
        StreamLine(key, i, i+1, key, "", "", "", url=f"synthetic-{key}")
        for i, key in enumerate(("A", "B"))
    ])


class RetryTests(unittest.TestCase):
    def attempts(self, reason, runtime, size, limit=4):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            info = fake_room()
            manager = Mock()
            manager.get_settings.return_value = GlobalSettings(reconnect_delay=3)
            manager.get_room.return_value = RoomConfig(room_id="1")
            manager.record_root.return_value = root
            manager.client.return_value.fetch_room.return_value = info
            session = RecorderSession(manager, "1", info)
            session._index = Mock()
            routes, delays = [], []

            def record(candidate, path, *_):
                routes.append(candidate.line.cdn)
                if size:
                    path.write_bytes(b"x" * size)
                else:
                    path.unlink()
                return SegmentOutcome(outcome=reason, runtime=runtime, size=size)

            def wait(delay):
                delays.append(delay)
                return len(routes) >= limit

            session._record_media = record
            session._wait_or_stop = wait
            with self.assertLogs("stream_pick", logging.DEBUG) as logs:
                session._capture()
            return routes, delays, logs.output

    def test_stalled_without_bytes_rotates_at_default_timeout(self):
        routes, delays, _ = self.attempts("stalled", 30, 0)
        self.assertEqual(routes, ["A", "B", "A", "B"])
        self.assertEqual(delays, [6, 12, 24, 24])

    def test_slow_empty_exit_does_not_claim_saved(self):
        routes, delays, messages = self.attempts("end", 45, 0)
        self.assertFalse(any("已保存" in line for line in messages))
        self.assertEqual(routes[1], "B")
        self.assertEqual(delays[0], 6)

    def test_data_then_normal_drop_keeps_route(self):
        routes, delays, _ = self.attempts("end", 35, 256)
        self.assertEqual(routes, ["A"] * 4)
        self.assertEqual(delays, [3] * 4)

    def test_repeated_empty_stalls_warn_first_and_tenth(self):
        _, _, messages = self.attempts("stalled", 30, 0, limit=12)
        warnings = [m for m in messages if m.startswith("WARNING:") and "没有新数据" in m]
        self.assertEqual(len(warnings), 2)
