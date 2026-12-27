"""Read text from the site's own live chat panel, in an isolated desktop browser."""
from __future__ import annotations

import logging
import os
import queue
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlsplit

log = logging.getLogger("stream_pick")
HOSTS = {"bilibili": "live.bilibili.com", "douyin": "live.douyin.com"}


def room_url(platform, room_id):
    native = str(room_id).removeprefix(platform + ":")
    if not re.fullmatch(r"[1-9][0-9]{0,21}", native):
        raise ValueError("直播间号无效")
    return f"https://{HOSTS[platform]}/{native}"


def same_room(url, expected):
    parsed = urlsplit(url)
    return (parsed.scheme == "https" and not parsed.username and
            f"https://{parsed.netloc}{parsed.path.rstrip('/')}" == expected)


def proxy_options(value):
    if not value:
        return {}
    parsed = urlsplit(value)
    if not parsed.hostname or parsed.scheme != "http":
        raise ValueError("弹幕仅支持 HTTP 代理")
    host = parsed.hostname
    if ":" in host:
        host = f"[{host}]"
    server = {"server": f"http://{host}:{parsed.port or 80}"}
    if parsed.username:
        server.update(username=unquote(parsed.username), password=unquote(parsed.password or ""))
    return {"proxy": server}


def skip_media(kind, url):
    target = urlsplit(url)
    return (kind in {"media", "font", "image"} or
            (target.hostname or "").startswith(("pull-", "live-play")) or
            bool(re.search(r"\.(?:m3u8|flv|mp4|m4s|aac|mp3|ts|webm)$", target.path, re.I)))


# Only inspect ordinary message bodies. Never serialize a user name or a whole row.
# Prime the observer with the visible history. Track nodes, not text, so two people
# saying the same thing count as two messages. Scope the buffer to a single segment.
READ_PANEL = r"""([site, session, originPath]) => {
    if (location.origin + location.pathname.replace(/\/$/, '') !== originPath) return ['other', []];
    const dy = site === 'douyin';
    const find = s => document.querySelector(s);
    const box = find(dy ? '.webcast-chatroom___list' : '#chat-items');
    const key = '__streamPickRoomPanel';
    let state = window[key];
    if (!session || !box || state?.box !== box || state.session !== session) {
        state?.observer?.disconnect();
        delete window[key];
        if (!session || !box) return ['loading', []];
        const item = dy ? '.webcast-chatroom___item' : '.chat-item.danmaku-item, .danmaku-item';
        const seen = new WeakSet();
        const pending = [];
        const receive = row => {
            if (seen.has(row)) return;
            let text = '';
            if (dy) {
                if (row.querySelector('.webcast-chatroom__room-message')) return;
                const name = row.querySelector('.webcast-chatroom___nickname');
                if (!name) return;
                const nodes = row.querySelectorAll('.webcast-chatroom___content-with-emoji-text, [data-e2e="comment-content"]');
                for (const n of nodes) {
                    if (n.querySelector('.webcast-chatroom___content-with-emoji-text')) continue;
                    if (!n.contains(name) && !name.contains(n) && (name.compareDocumentPosition(n) & 4))
                        text += n.textContent;
                }
                if (!text) {
                    // Some desktop builds render a plain span after a separate colon.
                    const range = document.createRange();
                    range.selectNodeContents(row);
                    range.setStartAfter(name);
                    const rest = range.toString().trim();
                    if (/^[：:]/.test(rest) && !row.querySelector('.webcast-chatroom___display-text'))
                        text = rest.slice(1);
                }
            } else {
                text = row.querySelector('.danmaku-item-right')?.textContent || '';
            }
            text = text.trim().replace(/^[：:]\s*/, '').trim();
            if (!text) return;
            seen.add(row);
            if (pending.length < 500) pending.push(text.slice(0, 512));
        };
        box.querySelectorAll(item).forEach(row => seen.add(row));
        const observer = new MutationObserver(records => {
            for (const record of records) {
                const parent = record.target.nodeType === 1 ? record.target : record.target.parentElement;
                const row = parent?.closest(item);
                if (row) receive(row);
                for (const node of record.addedNodes) {
                    if (node.nodeType !== 1) continue;
                    if (node.matches(item)) receive(node);
                    else node.querySelectorAll(item).forEach(receive);
                }
            }
        });
        observer.observe(box, {childList:true, subtree:true, characterData:true});
        state = window[key] = {box, session, pending, observer};
    }
    return ['ready', state.pending.splice(0)];
}"""


@dataclass(eq=False)
class Subscription:
    url: str
    proxy: str
    stop: threading.Event
    session: str = field(default_factory=lambda: uuid.uuid4().hex)
    inbox: queue.Queue = field(default_factory=lambda: queue.Queue(maxsize=12))
    state: str = "正在打开弹幕页"

    def publish(self, lines):
        if self.stop.is_set():
            return
        valid = [line[:512] for line in lines[:500] if isinstance(line, str) and line.strip()]
        if valid:
            try:
                self.inbox.put_nowait(valid)
                self.state = "已连接"
            except queue.Full:
                self.state = "消息过密"


class Tab:
    """A room may navigate away after the stream ends. Never follow it to another room."""
    def __init__(self, page, url, platform):
        self.platform = platform
        self.page = page
        self.url = url
        self.started = self.last = time.monotonic()
        self.ready = False
        self.session = None
        self.listeners = set()
        page.set_default_timeout(5000)

    def navigate(self):
        self.page.goto(self.url, wait_until="commit", timeout=10000)

    def detach(self):
        if self.session and same_room(self.page.url, self.url):
            self.page.evaluate(READ_PANEL, [self.platform, None, self.url])
            self.session = None
            self.listeners.clear()

    def poll(self, subscribers):
        if self.page.is_closed():
            raise ConnectionError("弹幕页已关闭")
        now = time.monotonic()
        if not self.listeners.intersection(subscribers):
            self.last = now
            self.session = subscribers[0].session
            self.ready = False

        if not same_room(self.page.url, self.url):
            self.ready = False
            for sub in subscribers:
                sub.state = "请检查弹幕页"
            return
        state, lines = self.page.evaluate(READ_PANEL, [self.platform, self.session, self.url])
        if state != "ready":
            self.ready = False
            for sub in subscribers:
                sub.state = "加载中" if now - self.started < 22 else "请检查弹幕页"
            return
        if not self.ready or lines:
            self.last = now
        for sub in subscribers:
            if sub not in self.listeners or not self.ready:
                sub.state = "等待新消息"
            elif lines:
                sub.publish(lines)
            elif now - self.last > 45:
                sub.state = "暂未收到新消息"
        self.listeners = set(subscribers)
        self.ready = True


def _filter(route):
    if skip_media(route.request.resource_type, route.request.url):
        route.abort()
    else:
        route.continue_()


def _launch(playwright, profile, visible, proxy):
    options = proxy_options(proxy)
    for channel in ("msedge", "chrome"):
        try:
            return playwright.chromium.launch_persistent_context(
                str(profile / channel) if profile else "", headless=not visible, channel=channel,
                args=["--mute-audio"], viewport={"width": 1400, "height": 900},
                accept_downloads=False, service_workers="block", timeout=14000, **options)
        except Exception as exc:
            log.debug("启动独立弹幕页失败 %s (%s)", channel, type(exc).__name__)
    raise RuntimeError("请检查 Edge 或 Chrome")


class Site:
    """Share one browser across rooms on a platform. All browser calls stay on its thread."""
    def __init__(self, platform, profile):
        self.platform, self.profile = platform, profile
        self.lock = threading.Lock()
        self.subs = []
        self.request = None
        self.status = ""
        self.done = threading.Event()
        self.wake = threading.Event()
        self.thread = None

    def _start(self):
        if self.done.is_set():
            raise RuntimeError("程序正在退出")
        if self.thread is None:
            self.thread = threading.Thread(target=self._run, name="panel-" + self.platform, daemon=True)
            self.thread.start()
        self.wake.set()

    def show(self, url, proxy):
        with self.lock:
            self.request = (url, proxy)
            self.status = "正在打开独立弹幕页"
            self._start()

    def attach(self, sub):
        with self.lock:
            self.subs.append(sub)
            self._start()

    def _active(self):
        with self.lock:
            self.subs = [s for s in self.subs if not s.stop.is_set()]
            return list(self.subs)

    def _run(self):
        while not self.done.is_set():
            with self.lock:
                self.wake.clear()
                request, self.request = self.request, None
                active = [s for s in self.subs if not s.stop.is_set()]
                if not request and not active:
                    self.subs.clear()
                    self.thread = None
                    return
            try:
                from playwright.sync_api import sync_playwright
                with sync_playwright() as pw:
                    with self._context(pw, request, active) as context:
                        self._serve(context, request)
                self.status = ""
            except Exception as exc:
                log.debug("弹幕页不可用 (%s)", type(exc).__name__)
                self.status = ("请检查 Edge 或 Chrome" if isinstance(exc, (RuntimeError, ImportError))
                               else "弹幕页连接中断")
                for sub in self._active():
                    sub.state = self.status
                if not self.request and not self.done.is_set() and self._active():
                    self.wake.wait(30 if isinstance(exc, (ImportError, RuntimeError)) else 6)

    def _context(self, pw, request, active):
        visible = request is not None
        if visible:
            self.profile.mkdir(parents=True, exist_ok=True)
        proxy = request[1] if visible else active[0].proxy
        return _launch(pw, self.profile if self.profile.is_dir() else None, visible, proxy)

    def _serve(self, context, request):
        tabs = {}
        visible = bool(request)
        if not visible:
            context.route("**/*", _filter)
        blank = context.pages[0] if context.pages else None
        pinned = request[0] if visible else ""
        self.wake.clear()
        if visible:
            self.status = "请在独立窗口检查弹幕"
        retry = {}
        while not self.done.is_set() and not self.request:
            if not context.pages and visible:
                return
            active = self._active()
            urls = list(dict.fromkeys(([pinned] if pinned else []) + [s.url for s in active]))
            if not urls:
                return
            for url in list(tabs):
                if tabs[url].page.is_closed():
                    if visible and url == pinned:
                        return
                    del tabs[url]
                elif url not in urls:
                    tabs.pop(url).page.close()
            for url in urls:
                if self.done.is_set() or self.request:
                    return
                subscribers = [s for s in active if s.url == url]
                if url not in tabs and retry.get(url, 0) > time.monotonic():
                    continue
                try:
                    if url not in tabs:
                        page = blank if blank and not blank.is_closed() else context.new_page()
                        blank = None
                        if visible and url != pinned:
                            page.route("**/*", _filter)
                        tabs[url] = Tab(page, url, self.platform)
                        tabs[url].navigate()
                        if visible and pinned in tabs:
                            tabs[pinned].page.bring_to_front()
                    tab = tabs[url]
                    subscribers = [sub for sub in subscribers if not sub.stop.is_set()]
                    if subscribers:
                        tab.poll(subscribers)
                    else:
                        tab.detach()
                    if not visible and not tab.ready and time.monotonic()-tab.started > 60:
                        raise TimeoutError("弹幕页未就绪")
                except Exception as exc:
                    log.debug("弹幕页面更新失败 (%s)", type(exc).__name__)
                    for sub in subscribers:
                        sub.state = "重连中"
                    if url in tabs and not visible:
                        tabs.pop(url).page.close()
                    retry[url] = time.monotonic() + 5
            if tabs:
                try:
                    next(iter(tabs.values())).page.wait_for_timeout(350)
                except Exception:
                    if not context.pages:
                        return
                    self.wake.wait(.25)
            else:
                self.wake.wait(.35)
            self.wake.clear()

    def shutdown(self):
        self.done.set()
        self.wake.set()


class WebChat:
    def __init__(self, config):
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home())
        key = uuid.uuid5(uuid.NAMESPACE_URL, str(Path(config).resolve()).casefold()).hex
        root = local / "StreamPick" / "chat" / key
        self.sites = {site: Site(site, root / site) for site in HOSTS}

    def show(self, platform, room_id, proxy):
        self.sites[platform].show(room_url(platform, room_id), proxy)

    def shutdown(self):
        for site in self.sites.values():
            site.shutdown()
        for site in self.sites.values():
            thread = site.thread
            if thread is not None:
                thread.join(timeout=2)


def listen(info, proxy, stop, connected, message, *, pool, status):
    site = pool.sites[info.platform]
    key = info.native_id or info.room_id
    if info.platform == "bilibili" and info.live_id:
        key = info.live_id
    sub = Subscription(room_url(info.platform, key), proxy, stop)
    site.attach(sub)
    prev = ""
    while not stop.is_set() and not site.done.is_set():
        if sub.state != prev:
            prev = sub.state
            if prev == "已连接":
                connected()
            else:
                status(prev)
        try:
            lines = sub.inbox.get(timeout=.2)
        except queue.Empty:
            continue
        for line in lines:
            if stop.is_set():
                break
            message(line)
    site.wake.set()
