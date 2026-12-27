"""Browser chat regressions using local test pages, never live accounts."""
from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from stream_pick import danmaku, web_chat as web
from stream_pick.models import RoomInfo
from stream_pick.platforms import _fetch_bilibili_room


class BrowserChatTests(unittest.TestCase):
    def test_platforms_are_explicit_and_url_is_scoped(self):
        self.assertEqual(set(danmaku.PROVIDERS), {"huya", "bilibili", "douyin"})
        self.assertEqual(web.room_url("douyin", "douyin:12"), "https://live.douyin.com/12")
        for bad in ["0", "huya:12", "../12", "12?redirect=bad", "http://test.invalid/1", "十二"]:
            with self.assertRaises(ValueError):
                web.room_url("douyin", bad)

    def test_wrong_room_and_offsite_navigation_are_never_read(self):
        url = web.room_url("bilibili", "88")
        self.assertTrue(web.same_room(url + "/?from=home", url))
        for target in (url + "9", url + "/99", url.replace("https", "http"),
                       url.replace("com/", "com.example.org/"), "about:blank"):
            page = Mock(url=target)
            page.is_closed.return_value = False
            sub = web.Subscription(url, "", threading.Event())
            web.Tab(page, url, "bilibili").poll([sub])
            page.evaluate.assert_not_called()
            self.assertEqual(sub.state, "请检查弹幕页")

    def test_bilibili_short_id_is_resolved_without_renaming_room(self):
        client = Mock()
        client.http.get.return_value.json.return_value = {
            "data": {"room_id": 87654, "short_id": 66, "live_status": 0}}
        info = _fetch_bilibili_room(client, "66", "bilibili:66")
        self.assertEqual(info.live_id, "87654")
        self.assertEqual(info.room_id, "bilibili:66")
        self.assertEqual(info.native_id, "66")

    def test_platform_specific_room_keys(self):
        for platform, expected in (("douyin", "56"), ("bilibili", "777")):
            info = RoomInfo(platform + ":56", platform=platform, native_id="56", live_id="777")
            pool = web.WebChat("temporary.json")
            stop = threading.Event()
            site = pool.sites[platform]
            site.attach = Mock(side_effect=lambda sub: stop.set())
            web.listen(info, "", stop, Mock(), Mock(), pool=pool, status=Mock())
            self.assertEqual(site.attach.call_args.args[0].url, web.room_url(platform, expected))
            pool.shutdown()

    def test_proxy_and_media_filters(self):
        self.assertEqual(web.proxy_options(""), {})
        self.assertEqual(web.proxy_options("http://[::1]:8118"), {"proxy": {"server": "http://[::1]:8118"}})
        self.assertRaises(ValueError, web.proxy_options, "ftp://example.com")
        for suffix in ("1.flv?a=1", "ABC.M3U8", "2.ts", "file.m4s"):
            self.assertTrue(web.skip_media("fetch", "https://test.invalid/"+suffix))
        self.assertFalse(web.skip_media("script", "https://test.invalid/static.js"))
        self.assertTrue(web.skip_media("media", "https://test.invalid/stream"))

    def test_guest_stays_ephemeral_and_profile_is_isolated(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(web, "_launch") as launch:
            site = web.Site("douyin", Path(tmp)/"isolated")
            site._context(None, None, [web.Subscription("room", "", threading.Event())])
            self.assertIsNone(launch.call_args.args[1])
            self.assertFalse(site.profile.exists())
            site._context(None, ("room", ""), [])
            self.assertEqual(launch.call_args.args[1], site.profile)
            self.assertTrue(launch.call_args.args[2])
        a, b = web.WebChat("config1.json"), web.WebChat("config2.json")
        self.assertNotEqual(a.sites["douyin"].profile, b.sites["douyin"].profile)
        self.assertNotEqual(a.sites["bilibili"].profile, a.sites["douyin"].profile)

    def test_no_browser_when_disabled_and_late_batches_ignored(self):
        for platform in web.HOSTS:
            with tempfile.TemporaryDirectory() as tmp:
                pool = web.WebChat(Path(tmp)/"config.json")
                info = RoomInfo(platform + ":10", platform=platform)
                video = Path(tmp)/"测试.flv"
                track = danmaku.ChatTrack(video, info, "", lambda: 12.7, pool=pool)
                site = pool.sites[platform]
                track.enable(False)
                self.assertIsNone(site.thread)
                attached = threading.Event()
                with patch.object(site, "_start", side_effect=attached.set):
                    track.enable(True)
                    self.assertTrue(attached.wait(2))
                    sub = site.subs[0]
                    sub.publish(["第一条", "第二条"])
                    end = time.monotonic() + 2
                    while track.count != 2 and time.monotonic() < end:
                        time.sleep(.01)
                    track.enable(False)
                    sub.publish(["不应保存"])
                    self.assertTrue(track.close())
                body = video.with_suffix(".ass").read_text(encoding="utf-8-sig")
                self.assertEqual(body.count("Dialogue:"), 2)
                self.assertIn("0:00:12.70", body)
                self.assertNotIn("不应保存", body)
                pool.shutdown()

    def test_empty_and_overloaded_buffers(self):
        sub = web.Subscription("room", "", threading.Event())
        sub.publish(["", None, "  "])
        self.assertTrue(sub.inbox.empty())
        for _ in range(15):
            sub.publish(["弹幕"])
        self.assertEqual(sub.inbox.qsize(), sub.inbox.maxsize)
        self.assertEqual(sub.state, "消息过密")


class LocalPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise unittest.SkipTest("requires Playwright") from exc
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        try:
            cls.context = web._launch(pw, None, False, "")
        except RuntimeError as exc:
            raise unittest.SkipTest("requires Edge or Chrome") from exc
        cls.addClassCleanup(cls.context.close)
        cls.context.route("**/*", lambda r: r.fulfill(status=200, content_type="text/html",
                                                       body="<html><body></body></html>"))

    def setup_panel(self, site, html):
        url = web.room_url(site, 123)
        self.page = self.context.new_page()
        self.addCleanup(self.page.close)
        self.tab = web.Tab(self.page, url, site)
        self.tab.navigate()
        self.page.set_content(html)
        self.sub = web.Subscription(url, "", threading.Event())
        self.tab.poll([self.sub])

    def insert(self, text):
        self.page.evaluate("html => document.querySelector('main').insertAdjacentHTML('beforeend', html)", text)

    def test_douyin_body_only_no_gifts_or_joins(self):
        self.setup_panel("douyin", '<main class="webcast-chatroom___list"></main>')
        self.assertEqual(self.sub.state, "等待新消息")
        self.insert("""<div class="webcast-chatroom___item">
                        <span class="webcast-chatroom___nickname">甲</span>：
                        <span class="webcast-chatroom___content-with-emoji-text">动作</span>
                        <span class="webcast-chatroom___content-with-emoji-text">好看！</span></div>
                        <div class="webcast-chatroom___item"><span class="webcast-chatroom___nickname">乙</span>
                        <span class="webcast-chatroom___display-text">送出礼物</span></div>
                        <div class="webcast-chatroom___item"><span class="webcast-chatroom___nickname">丙</span>来了</div>
                        <div class="webcast-chatroom___item"><span class="webcast-chatroom___nickname">丁</span>：普通消息</div>""")
        self.tab.poll([self.sub])
        self.assertEqual(self.sub.inbox.get_nowait(), ["动作好看！", "普通消息"])
        self.assertEqual(self.sub.state, "已连接")
        self.tab.poll([self.sub])
        self.assertTrue(self.sub.inbox.empty())

    def test_bilibili_no_replay_and_same_text_from_different_people(self):
        row = '<div class="chat-item danmaku-item"><span>昵称</span><span class="danmaku-item-right">：加油</span></div>'
        self.setup_panel("bilibili", '<main id="chat-items">' + row + '</main>')
        self.tab.poll([self.sub])
        self.assertTrue(self.sub.inbox.empty())
        self.insert(row*2 + '<div class="chat-item gift-item">礼物</div>')
        self.tab.poll([self.sub])
        self.assertEqual(self.sub.inbox.get_nowait(), ["加油", "加油"])
        self.tab.detach()
        self.insert(row)
        self.tab.poll([self.sub])
        self.assertTrue(self.sub.inbox.empty())

    def test_alias_subscribers_do_not_steal_or_inherit_messages(self):
        row = '<div class="danmaku-item"><span class="danmaku-item-right">一</span></div>'
        self.setup_panel("bilibili", '<main id="chat-items"></main>')
        other = web.Subscription(self.sub.url, "", threading.Event())
        self.insert(row)
        self.tab.poll([self.sub, other])
        self.assertTrue(other.inbox.empty())
        self.insert(row)
        self.tab.poll([self.sub, other])
        self.assertEqual(self.sub.inbox.qsize(), 2)
        self.assertEqual(other.inbox.qsize(), 1)
        self.sub.stop.set()
        self.insert(row)
        self.tab.poll([other])
        self.assertEqual(self.sub.inbox.qsize(), 2)
        self.assertEqual(other.inbox.qsize(), 2)

    def test_rotating_or_replacing_chat_does_not_import_history(self):
        self.setup_panel("douyin", '<main class="webcast-chatroom___list"></main>')
        row = '<div class="webcast-chatroom___item"><b class="webcast-chatroom___nickname">甲</b>：测试</div>'
        self.insert(row)
        second = web.Subscription(self.sub.url, "", threading.Event())
        self.tab.poll([second])
        self.assertTrue(second.inbox.empty())
        self.page.evaluate("() => document.querySelector('main').replaceWith(document.querySelector('main').cloneNode(true))")
        self.tab.poll([second])
        self.assertTrue(second.inbox.empty())
        self.insert(row)
        self.tab.poll([second])
        self.assertEqual(second.inbox.get_nowait(), ["测试"])

    def test_douyin_page_to_ass_then_switch_off(self):
        # Browser runs the production observer on a local page with timed comments.
        def fixture(route):
            route.fulfill(content_type='text/html; charset=utf-8', body="""
            <main class="webcast-chatroom___list"></main>
            <script>
              setInterval(() => {
                document.querySelector('main').insertAdjacentHTML('beforeend',
                  '<div class="webcast-chatroom___item"><i class="webcast-chatroom___nickname">测试昵称</i>' +
                  '<span class="webcast-chatroom___content-with-emoji-text">新评论</span></div>');
              }, 160);
            </script>""")

        with tempfile.TemporaryDirectory() as tmp, patch.object(web, "_filter", fixture):
            root = Path(tmp)
            info = RoomInfo("douyin:55", platform="douyin", live_id="7654321")
            pool = web.WebChat(root / "config.json")
            track = danmaku.ChatTrack(root / "示例.mp4", info, "", lambda: 12.4, pool=pool)
            try:
                track.enable(True)
                end = time.monotonic() + 18
                while track.count < 2 and time.monotonic() < end:
                    time.sleep(.1)
                self.assertGreaterEqual(track.count, 2, track.state)
                track.enable(False)
                previous = track.count
                time.sleep(.55)
                self.assertEqual(track.count, previous)
            finally:
                track.close()
                pool.shutdown()
            self.assertFalse(pool.sites["douyin"].profile.exists())
            body = track.path.read_text(encoding="utf-8-sig")
            self.assertIn("0:00:12.40", body)
            self.assertIn("新评论", body)
            self.assertNotIn("测试昵称", body)
