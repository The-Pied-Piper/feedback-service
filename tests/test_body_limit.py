"""The body-size limiter, as a plain ASGI middleware."""

import json
from typing import Any

from starlette.types import Message

from app.adapters.inbound.body_limit import BodyLimitMiddleware

LIMIT = 100


async def run(
    headers: list[tuple[bytes, bytes]], chunks: list[bytes], *, scope_type: str = "http"
) -> tuple[list[Message], int]:
    """Run the middleware over a tiny app that reads the whole body and answers 200."""
    bytes_read = 0

    async def app(scope: Any, receive: Any, send: Any) -> None:
        nonlocal bytes_read
        while True:
            message = await receive()
            bytes_read += len(message.get("body", b""))
            if not message.get("more_body"):
                break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    pending = [
        {"type": "http.request", "body": chunk, "more_body": index < len(chunks) - 1}
        for index, chunk in enumerate(chunks)
    ]
    sent: list[Message] = []

    async def receive() -> Message:
        return pending.pop(0)

    async def send(message: Message) -> None:
        sent.append(message)

    await BodyLimitMiddleware(app, max_bytes=LIMIT)(
        {"type": scope_type, "headers": headers}, receive, send
    )
    return sent, bytes_read


def status(sent: list[Message]) -> int:
    return int(sent[0]["status"])


async def test_a_body_within_the_limit_passes_through() -> None:
    sent, read = await run([(b"content-length", b"100")], [b"x" * 100])

    assert status(sent) == 200
    assert read == 100


async def test_a_declared_length_over_the_limit_is_refused_unread() -> None:
    sent, read = await run([(b"content-length", b"101")], [b"x" * 101])

    assert status(sent) == 413
    assert read == 0
    assert json.loads(sent[1]["body"])["error"]["code"] == 413


async def test_a_length_padded_with_zeros_is_refused_not_passed_on() -> None:
    sent, read = await run([(b"content-length", b"0" * 5000 + b"44")], [b"x" * 44])

    assert status(sent) == 413
    assert read == 0


async def test_a_padded_length_with_trailing_whitespace_is_refused() -> None:
    for tail in (b" ", b"\t", b" \t"):
        sent, read = await run([(b"content-length", b"0" * 5000 + b"44" + tail)], [b"x" * 44])

        assert status(sent) == 413
        assert read == 0

    sent, _ = await run([(b"content-length", b"44\t")], [b"x" * 44])
    assert status(sent) == 200


async def test_a_huge_declared_length_is_refused() -> None:
    sent, _ = await run([(b"content-length", b"9" * 5000)], [b""])

    assert status(sent) == 413


async def test_bytes_over_the_limit_in_several_chunks_get_one_413() -> None:
    sent, _ = await run([], [b"x" * 60, b"x" * 60])

    assert [message["type"] for message in sent] == ["http.response.start", "http.response.body"]
    assert status(sent) == 413


async def test_other_scopes_pass_through() -> None:
    sent, _ = await run([], [b"x" * 500], scope_type="lifespan")

    assert status(sent) == 200
