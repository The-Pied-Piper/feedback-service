"""Refuses a request body over a size, before anything reads or parses it.

The longest legal body is about 62 KB (every character escaped in JSON), so the cap sits just
above that and far below what a stranger could otherwise make the service read and parse.
Pure ASGI, so it runs ahead of the web framework and counts the bytes actually sent, not only
the declared length.
"""

from __future__ import annotations

import json
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

_BODY = json.dumps(
    {
        "type": "/problems/invalid-argument",
        "title": "Request too large",
        "status": 413,
        "detail": "The message is too large.",
    }
).encode()


class BodyLimitMiddleware:
    def __init__(self, app: ASGIApp, *, max_bytes: int) -> None:
        self._app = app
        self._max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        declared = dict(scope["headers"]).get(b"content-length")
        if declared is not None and self._declared_too_large(declared):
            await self._refuse(send)
            return

        received = 0
        too_large = False

        async def limited_receive() -> Message:
            nonlocal received, too_large
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self._max_bytes:
                    too_large = True
                    # Hand the application an empty, finished body; the answer is sent below.
                    return {"type": "http.request", "body": b"", "more_body": False}
            return message

        started = False

        async def guarded_send(message: Message) -> None:
            nonlocal started
            if too_large:
                if not started:
                    started = True
                    await self._refuse(send)
                return
            await send(message)

        await self._app(scope, limited_receive, guarded_send)
        if too_large and not started:
            await self._refuse(send)

    def _declared_too_large(self, declared: bytes) -> bool:
        # A length is plain digits and never needs more than 12 of them. Anything longer is
        # refused as it stands: a header padded with zeros would otherwise reach the framework,
        # which cannot convert thousands of digits. Some parsers leave the optional spaces or
        # tabs around the value on it, so those are trimmed first.
        declared = declared.strip(b" \t")
        if not declared.isdigit():
            return False
        return len(declared) > 12 or int(declared) > self._max_bytes

    @staticmethod
    async def _refuse(send: Send) -> None:
        head: dict[str, Any] = {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/problem+json"),
                (b"content-length", str(len(_BODY)).encode()),
            ],
        }
        await send(head)
        await send({"type": "http.response.body", "body": _BODY})
