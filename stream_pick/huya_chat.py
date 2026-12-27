"""Read-only Huya chat subscription. Only expose public text, never sender metadata."""
from __future__ import annotations

import time
from urllib.parse import unquote, urlsplit

from .huya_wup import _TarsReader, _TarsWriter

URL = "wss://cdnws.api.huya.com/"
ORIGIN = "https://www.huya.com"


def command(kind, body=b""):
    packet = _TarsWriter()
    packet.int32(0, kind)
    packet.bytes_(1, body)
    return bytes(packet.buf)


def subscribe(uid: int):
    if uid <= 0:
        raise ValueError("未取得主播标识")
    groups = _TarsWriter()
    groups._head(0, 9)
    groups.int32(0, 1)
    groups.string(0, f"chat:{uid}")
    groups.string(1, "")
    return command(16, bytes(groups.buf))


def _number(reader, tag):
    if not reader.skip_to_tag(tag):
        raise ValueError("missing field")
    return reader._int_value()


def _items(kind, body):
    if kind == 7:
        yield _number(body, 1), body.read_bytes(2)
    elif kind == 22:
        if not body.skip_to_tag(1) or body._read_head() != (1, 9):
            return
        size = body._int_value()
        if not 0 <= size <= 4096:
            raise ValueError("invalid batch")
        for _ in range(size):
            if body._read_head() != (0, 10):
                raise ValueError("invalid item")
            yield _number(body, 0), body.read_bytes(1)
            while True:
                _, tag_type = body._read_head()
                if tag_type == 11:
                    break
                body._skip_field(tag_type)


def decode(packet):
    """Return command ID and decoded public chat messages for v1 and v2 pushes."""
    if not isinstance(packet, bytes) or len(packet) > 4_194_304:
        return 0, []
    messages = []
    try:
        frame = _TarsReader(packet)
        kind = _number(frame, 0)
        body = _TarsReader(frame.read_bytes(1) or b"")
        if kind == 17 and _number(body, 0) != 0:
            raise ConnectionError("弹幕订阅未通过")
        for uri, payload in _items(kind, body):
            if uri == 1400 and payload:
                text = _TarsReader(payload).read_string(3)
                if text:
                    messages.append(text)
        return kind, messages
    except (ValueError, RecursionError):
        return 0, messages


def _proxy_options(proxy):
    if not proxy:
        return {}
    target = urlsplit(proxy)
    if target.scheme != "http" or not target.hostname:
        raise ValueError("弹幕仅支持 HTTP 代理")
    auth = (unquote(target.username), unquote(target.password or "")) if target.username else None
    return dict(http_proxy_host=target.hostname, http_proxy_port=target.port or 80, http_proxy_auth=auth)


def listen(info, proxy, stop, connected, message):
    """One connection. The caller owns reconnect policy and cancellation."""
    import websocket
    uid = next((line.presenter_uid for line in info.lines if line.presenter_uid), 0)
    request = subscribe(int(uid))
    ws = websocket.create_connection(URL, origin=ORIGIN, timeout=6, redirect_limit=0,
                                     **_proxy_options(proxy))
    try:
        if stop.is_set():
            return
        ws.settimeout(1)
        ws.send_binary(request)
        now = time.monotonic()
        next_beat, deadline, joined = now, now + 12, False
        while not stop.is_set():
            now = time.monotonic()
            if now > deadline:
                raise TimeoutError("弹幕连接超时")
            if now >= next_beat:
                ws.send_binary(command(20))
                next_beat = now + 20
            try:
                packet = ws.recv()
            except websocket.WebSocketTimeoutException:
                continue
            if not packet:
                raise ConnectionError("弹幕连接断开")
            kind, texts = decode(packet)
            if kind == 17 or texts:
                if not joined:
                    joined = True
                    connected()
            if joined and kind in (17, 21, 7, 22):
                deadline = time.monotonic() + 55
            for text in texts:
                if stop.is_set():
                    return
                message(text)
    finally:
        ws.close(timeout=.25)
