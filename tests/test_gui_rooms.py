"""直播间卡片的按钮状态回归测试。"""

from __future__ import annotations

import time
import tkinter as tk
import unittest

from stream_pick.config import AppConfig
from stream_pick.gui.rooms_page import RoomCard
from stream_pick.gui.theme import setup_theme


class WindowedHelpTests(unittest.TestCase):
    def test_help_without_stdout_does_not_start_app(self):
        from unittest.mock import patch
        from stream_pick.gui import app

        with patch.object(app.sys, "stdout", None), patch.object(app, "_show_info") as info, \
                patch.object(app, "_acquire_single_instance") as acquire:
            for flag in ("-h", "--help"):
                self.assertEqual(app.main([flag]), 0)
                self.assertIn("--config", info.call_args.args[0])
            acquire.assert_not_called()


class FakeManager:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def start_recording(self, room_id: str) -> None:
        self.calls.append(("start", room_id))

    def stop_recording(self, room_id: str) -> None:
        self.calls.append(("stop", room_id))


class FakeApp:
    def __init__(self) -> None:
        self.manager = FakeManager()
        self.snapshot_requests = 0

    def request_snapshot(self) -> None:
        self.snapshot_requests += 1


def room_data(*, recording: bool) -> dict:
    return {
        "room_id": "huya:1",
        "streamer": "测试主播",
        "title": "测试直播",
        "status": "recording" if recording else "live",
        "live_status": "live",
        "is_live": True,
        "is_recording": recording,
        "can_start": True,
        "recording": (
            {
                "duration": 1.0,
                "segment_duration": 1.0,
                "size": 1024,
                "quality": "auto",
                "cdn": "auto",
            }
            if recording
            else None
        ),
        "error": "",
        "consecutive_errors": 0,
        "last_checked": time.time(),
        "polling": False,
        "auto_record": True,
        "quality": "auto",
        "cdn": "auto",
        "record_replay": False,
        "record_mode": "always",
        "dance_mode": False,
        "dance": {},
        "manual_force": False,
        "manual_paused": False,
        "platform": "huya",
        "native_id": "1",
        "folder": "",
    }


class RoomCardPendingStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        try:
            cls.root = tk.Tk()
        except tk.TclError as exc:  # no display in some CI environments
            raise unittest.SkipTest(f"Tk unavailable: {exc}") from exc
        cls.root.withdraw()
        setup_theme(cls.root)
        cls.settings = AppConfig().to_dict()["settings"]

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.root.destroy()
        except tk.TclError:
            pass

    def make_card(self, *, recording: bool) -> tuple[RoomCard, FakeApp]:
        app = FakeApp()
        card = RoomCard(self.root, app, room_data(recording=recording), self.settings)
        self.addCleanup(card.outer.destroy)
        return card, app

    def pump_until_cleared(self, card: RoomCard, timeout: float = 2.5) -> None:
        deadline = time.monotonic() + timeout
        while card._pending_action is not None and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.02)

    def test_manual_start_timeout_restores_button(self) -> None:
        card, app = self.make_card(recording=False)
        card.primary_btn.invoke()

        self.assertEqual(app.manager.calls, [("start", "huya:1")])
        self.assertEqual(str(card.primary_btn.cget("state")), "disabled")
        self.assertEqual(str(card.primary_btn.cget("text")), "正在开始…")

        self.pump_until_cleared(card)
        self.assertIsNone(card._pending_action)
        self.assertEqual(str(card.primary_btn.cget("state")), "normal")
        self.assertEqual(str(card.primary_btn.cget("text")), "开始录制")

    def test_manual_stop_timeout_restores_button(self) -> None:
        card, app = self.make_card(recording=True)
        card.primary_btn.invoke()

        self.assertEqual(app.manager.calls, [("stop", "huya:1")])
        self.assertEqual(str(card.primary_btn.cget("state")), "disabled")
        self.assertEqual(str(card.primary_btn.cget("text")), "正在停止…")

        self.pump_until_cleared(card)
        self.assertIsNone(card._pending_action)
        self.assertEqual(str(card.primary_btn.cget("state")), "normal")
        self.assertEqual(str(card.primary_btn.cget("text")), "停止录制")

    def test_start_pending_clears_when_snapshot_confirms_recording(self) -> None:
        card, _app = self.make_card(recording=False)
        card.primary_btn.invoke()
        card.update(room_data(recording=True), self.settings)

        self.assertIsNone(card._pending_action)
        self.assertEqual(str(card.primary_btn.cget("state")), "normal")
        self.assertEqual(str(card.primary_btn.cget("text")), "停止录制")

    def test_stop_pending_clears_when_snapshot_confirms_stopped(self) -> None:
        card, _app = self.make_card(recording=True)
        card.primary_btn.invoke()
        card.update(room_data(recording=False), self.settings)

        self.assertIsNone(card._pending_action)
        self.assertEqual(str(card.primary_btn.cget("state")), "normal")
        self.assertEqual(str(card.primary_btn.cget("text")), "开始录制")


if __name__ == "__main__":
    unittest.main()
