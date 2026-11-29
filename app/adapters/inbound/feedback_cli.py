"""The review commands: `list-feedback` shows what we have not read, `mark-reviewed` marks one.

Messages are written by strangers and shown in a terminal, so every character that could act on
the terminal is shown as visible text instead (`\x1b` for the escape character, and the same for
carriage returns, bidirectional overrides and the rest): a message cannot recolour, retitle or
overwrite the screen. Message lines are indented under a bar, so none can pass for one of our own
lines. `list-feedback` is read-only; `mark-reviewed` is the only command that changes anything.
"""

from __future__ import annotations

import re
import unicodedata
from typing import TextIO
from uuid import UUID

from app.application.ports.review_port import ListUnreviewedPort, MarkReviewedPort
from app.domain.feedback import (
    BugReport,
    ContentRequest,
    GeneralMessage,
    ImprovementRequest,
    ReceivedFeedback,
)

# A long run of spaces could pad a message so that, on a terminal of the right width, a forged
# header would start a visual row; a run this long is shown as its length instead.
_SPACE_RUN = re.compile(r" {20,}")


def _visible(text: str, *, multiline: bool = False) -> str:
    """The text with control, format, separator, surrogate and unassigned characters escaped.

    A tab and a line break are kept when `multiline` (the message, whose lines are indented by the
    caller); in a one-line field they are shown as `\\t` and `\\n`. A run of 20 or more spaces
    is shown as `[N spaces]`. Everything else is
    `\\xNN`, `\\uNNNN` or `\\UNNNNNNNN`, and a backslash is doubled so an escape in a message
    cannot pass for ours.
    """
    shown: list[str] = []
    for character in text:
        code = ord(character)
        if character == "\\":
            shown.append("\\\\")
        elif character in "\n\t" and not multiline:
            shown.append("\\n" if character == "\n" else "\\t")
        elif character in "\n\t" or (
            unicodedata.category(character) not in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")
            and not (unicodedata.category(character) == "Zs" and character != " ")
        ):
            shown.append(character)
        elif code <= 0xFF:
            shown.append(f"\\x{code:02x}")
        elif code <= 0xFFFF:
            shown.append(f"\\u{code:04x}")
        else:
            shown.append(f"\\U{code:08x}")
    return _SPACE_RUN.sub(lambda run: f"[{len(run.group())} spaces]", "".join(shown))


def _line(label: str, value: str | None) -> str:
    return f"  {label}: {_visible(value) if value else '(none)'}"


def _kind_and_extras(feedback: object) -> tuple[str, list[str]]:
    match feedback:
        case BugReport(page_address=page_address):
            return "bug report", [_line("page address", page_address)]
        case ImprovementRequest(benefit=benefit):
            return "improvement request", [_line("benefit", benefit)]
        case ContentRequest(organisation=organisation, where_it_appears=where_it_appears):
            return "content request", [
                _line("organisation", organisation),
                _line("where it appears", where_it_appears),
            ]
        case GeneralMessage():
            return "general message", []
        case other:
            return type(other).__name__, []


def _render(received: ReceivedFeedback) -> str:
    kind, extras = _kind_and_extras(received.feedback)
    message = _visible(received.feedback.message, multiline=True)
    lines = [
        f"[{kind}] {received.id}  received {received.received_at.isoformat()}",
        _line("email", received.feedback.email),
        *extras,
        "  message:",
        *(f"    | {part}" for part in message.split("\n")),
    ]
    return "\n".join(lines)


async def list_feedback_command(port: ListUnreviewedPort, out: TextIO) -> int:
    messages = await port.list_unreviewed()
    for received in messages:
        print(_render(received), file=out)
        print(file=out)
    print(f"{len(messages)} unreviewed", file=out)
    return 0


async def mark_reviewed_command(port: MarkReviewedPort, id_text: str, out: TextIO) -> int:
    """Exit code 0 when the message was marked, 1 when no message has that id or it is no id."""
    try:
        id_ = UUID(id_text)
    except ValueError:
        print("not a message id", file=out)
        return 1
    if not await port.mark_reviewed(id_):
        print("no message with that id", file=out)
        return 1
    print(f"marked reviewed: {id_}", file=out)
    return 0
