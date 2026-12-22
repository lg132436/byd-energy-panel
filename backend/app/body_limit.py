"""HTTP 请求体上限（先于认证/JSON 解析，防止匿名大请求占满内存）。

除了检查 Content-Length，还会包装 ASGI receive 统计实际到达的字节数，
所以缺少长度或使用 chunked 的请求也不能绕过。
"""

from __future__ import annotations

import json


class BodyTooLarge(Exception):
    pass


DEFAULT_MAX_BYTES = 1024 * 1024  # 普通 JSON：1 MiB


def limit_for_path(path: str) -> int:
    if path == "/api/admin/login":
        return 64 * 1024
    if path == "/api/ocr/images/upload":
        return 16 * 1024 * 1024
    if path in {"/api/ai/preview-image", "/api/ocr/test-recognize"}:
        return 32 * 1024 * 1024
    if path == "/api/data/restore":
        return 512 * 1024 * 1024
    return DEFAULT_MAX_BYTES


class BodyLimitMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        path = str(scope.get("path") or "")
        limit = limit_for_path(path)

        declared = 0
        for key, value in scope.get("headers") or []:
            if key.lower() == b"content-length":
                try:
                    declared = max(declared, int(value.decode("ascii").strip()))
                except (UnicodeDecodeError, ValueError):
                    declared = 0
        if declared > limit:
            await self._send_413(send)
            return

        received = 0
        started = False

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message.get("type") == "http.request" and message.get("body"):
                received += len(message["body"])
                if received > limit:
                    raise BodyTooLarge()
            return message

        async def tracked_send(message):
            nonlocal started
            if message.get("type") == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracked_send)
        except BodyTooLarge:
            if started:
                raise
            await self._send_413(send)

    @staticmethod
    async def _send_413(send) -> None:
        body = json.dumps({"detail": "请求体过大"}, ensure_ascii=False).encode("utf-8")
        await send({
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json; charset=utf-8"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        })
        await send({"type": "http.response.body", "body": body})
