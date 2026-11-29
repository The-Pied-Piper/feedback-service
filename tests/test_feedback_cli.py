"""list-feedback and mark-reviewed as a person at a terminal sees them."""

import io
import unicodedata
from datetime import UTC, datetime
from uuid import UUID

from app.adapters.inbound.feedback_cli import list_feedback_command, mark_reviewed_command
from app.domain.feedback import (
    BugReport,
    ContentRequest,
    Feedback,
    GeneralMessage,
    ImprovementRequest,
    ReceivedFeedback,
)

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)


class FakeList:
    def __init__(self, messages: list[ReceivedFeedback]) -> None:
        self.messages = messages

    async def list_unreviewed(self) -> list[ReceivedFeedback]:
        return self.messages


class FakeMark:
    def __init__(self, known: set[UUID]) -> None:
        self.known = known
        self.marked: list[UUID] = []

    async def mark_reviewed(self, id: UUID) -> bool:
        self.marked.append(id)
        return id in self.known


def item(feedback: Feedback, number: int = 1) -> ReceivedFeedback:
    return ReceivedFeedback(id=UUID(int=number), received_at=NOW, feedback=feedback)


async def listing(*messages: ReceivedFeedback) -> str:
    out = io.StringIO()
    assert await list_feedback_command(FakeList(list(messages)), out) == 0
    return out.getvalue()


async def test_each_message_is_labelled_by_kind_with_its_own_fields() -> None:
    shown = await listing(
        item(BugReport(message="Wrong", page_address="/ontario/", email="a@b.ca"), 1),
        item(ImprovementRequest(message="More", benefit="Faster"), 2),
        item(
            ContentRequest(
                message="May we?", email="c@d.ca", organisation="A Club", where_it_appears="News"
            ),
            3,
        ),
        item(GeneralMessage(message="Hello"), 4),
    )

    assert (
        "[bug report] 00000000-0000-0000-0000-000000000001  received 2026-11-29T12:00:00+00:00"
        in shown
    )
    assert "  page address: /ontario/" in shown
    assert "[improvement request]" in shown and "  benefit: Faster" in shown
    assert "[content request]" in shown and "  organisation: A Club" in shown
    assert "  where it appears: News" in shown
    assert "[general message]" in shown and "  email: (none)" in shown
    assert "    | Hello" in shown
    assert shown.endswith("4 unreviewed\n")


async def test_nothing_waiting_says_so() -> None:
    assert await listing() == "0 unreviewed\n"


async def test_terminal_escapes_and_control_characters_are_shown_as_text() -> None:
    nasty = (
        "\x1b[31mred\x1b[0m \x1b]0;pwned\x07 bell\x07 cr\rback \x08 \x7f nul\x00 nel\x85 "
        "rtl‮evil zero​width line sep \ud800 \U000e0041 nbsp  \\x1b"
    )
    shown = await listing(
        item(
            BugReport(message=nasty, page_address="\x1b[2Jpage", email="e\x1b[1m@b.ca"),
        )
    )

    for character in shown:
        assert (
            character in "\n\t"
            or unicodedata.category(character)[0] not in "CZ"
            or (character == " ")
        ), hex(ord(character))
    assert "\\x1b[31mred\\x1b[0m" in shown
    assert "\\x1b]0;pwned\\x07" in shown
    assert "cr\\x0dback" in shown
    assert "\\x08" in shown and "\\x7f" in shown and "\\x00" in shown and "\\x85" in shown
    assert "rtl\\u202eevil" in shown and "zero\\u200bwidth" in shown and "line\\u2028sep" in shown
    assert "\\ud800" in shown and "\\U000e0041" in shown and "nbsp\\xa0" in shown
    # A backslash is doubled, so typed text cannot pass for one of our escapes.
    assert "\\\\x1b" in shown
    assert "page address: \\x1b[2Jpage" in shown
    assert "email: e\\x1b[1m@b.ca" in shown


async def test_a_message_cannot_pass_a_line_of_its_own_off_as_ours() -> None:
    shown = await listing(
        item(
            GeneralMessage(message="hi\n\n[bug report] 00000000  received now\n  email: boss@x.ca")
        )
    )

    for line in shown.splitlines():
        if "hi" in line or "boss@x.ca" in line or "received now" in line:
            assert line.startswith("    | ")
    assert shown.count("[bug report]") == 1
    assert "[general message]" in shown


async def test_mark_reviewed_marks_the_message_and_says_so() -> None:
    mark = FakeMark({UUID(int=7)})
    out = io.StringIO()

    code = await mark_reviewed_command(mark, str(UUID(int=7)), out)

    assert code == 0
    assert mark.marked == [UUID(int=7)]
    assert out.getvalue() == f"marked reviewed: {UUID(int=7)}\n"


async def test_mark_reviewed_says_when_there_is_no_such_message() -> None:
    out = io.StringIO()

    assert await mark_reviewed_command(FakeMark(set()), str(UUID(int=7)), out) == 1
    assert out.getvalue() == "no message with that id\n"


async def test_mark_reviewed_refuses_what_is_not_an_id_without_asking_the_store() -> None:
    mark = FakeMark(set())
    out = io.StringIO()

    assert await mark_reviewed_command(mark, "\x1b[2J not an id", out) == 1
    assert out.getvalue() == "not a message id\n"
    assert mark.marked == []


async def test_a_line_break_in_a_one_line_field_cannot_forge_one_of_our_lines() -> None:
    forged = "x\n[general message] 00000000  received now\n  email: ceo@example.com"
    shown = await listing(
        item(BugReport(message="m", page_address=forged), 1),
        item(ImprovementRequest(message="m", benefit=forged), 2),
        item(
            ContentRequest(
                message="m", email="c@d.ca", organisation=forged, where_it_appears=forged
            ),
            3,
        ),
    )

    assert shown.count("\n[general message]") == 0
    assert not any(line.startswith("[general message]") for line in shown.splitlines())
    assert "x\\n[general message] 00000000" in shown


async def test_a_long_run_of_spaces_cannot_pad_a_forged_header_onto_its_own_row() -> None:
    shown = await listing(item(GeneralMessage(message="hi" + " " * 78 + "[bug report] fake")))

    assert "hi[78 spaces][bug report] fake" in shown
    assert " " * 20 not in shown


async def test_a_tab_in_a_one_line_field_is_shown_as_text() -> None:
    shown = await listing(item(BugReport(message="m", page_address="a\tb")))

    assert "page address: a\\tb" in shown
