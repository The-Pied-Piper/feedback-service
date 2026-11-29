"""The four kinds check themselves: limits, required fields, characters, normalising."""

import pytest

from app.domain.feedback import (
    BENEFIT_MAX,
    EMAIL_MAX,
    MESSAGE_MAX,
    ORGANISATION_MAX,
    PAGE_ADDRESS_MAX,
    WHERE_IT_APPEARS_MAX,
    BugReport,
    ContentRequest,
    DataRemovalRequest,
    Feedback,
    GeneralMessage,
    ImprovementRequest,
)
from app.domain.problem import Problem


def fields(feedback: Feedback) -> list[str]:
    return [problem.field for problem in feedback.problems()]


def test_a_plain_message_of_each_kind_has_no_problems() -> None:
    assert BugReport(message="The rate looks wrong").problems() == []
    assert ImprovementRequest(message="Add Yukon").problems() == []
    assert ContentRequest(message="May we quote you?", email="a@b.ca").problems() == []
    assert GeneralMessage(message="Hello there").problems() == []


def test_the_optional_fields_of_each_kind_are_accepted() -> None:
    assert BugReport(message="Wrong", page_address="/ontario/", email="a@b.ca").problems() == []
    assert ImprovementRequest(message="More", benefit="Faster", email="a@b.ca").problems() == []
    content = ContentRequest(
        message="May we?", email="a@b.ca", organisation="A Club", where_it_appears="Newsletter"
    )
    assert content.problems() == []


@pytest.mark.parametrize("message", ["", "   ", "\n\t "])
def test_a_blank_message_is_refused_for_every_kind(message: str) -> None:
    for feedback in (
        BugReport(message=message),
        ImprovementRequest(message=message),
        ContentRequest(message=message, email="a@b.ca"),
        GeneralMessage(message=message),
    ):
        assert fields(feedback) == ["message"]


def words(length: int) -> str:
    """Varied text of exactly `length` characters that no spam rule objects to."""
    text = " ".join(f"word{number}" for number in range(length))
    return text[:length].rstrip() + "x" * (length - len(text[:length].rstrip()))


def test_a_message_at_the_limit_passes_and_one_over_is_refused() -> None:
    assert GeneralMessage(message=words(MESSAGE_MAX)).problems() == []
    over = GeneralMessage(message=words(MESSAGE_MAX + 1))
    assert [p.field for p in over.problems()] == ["message"]
    assert "4000" in over.problems()[0].reason


def test_a_content_request_needs_an_email() -> None:
    assert fields(ContentRequest(message="May we?", email=None)) == ["email"]
    assert fields(ContentRequest(message="May we?", email="   ")) == ["email"]


def test_the_other_kinds_do_not_need_an_email() -> None:
    assert BugReport(message="Wrong").email is None
    assert GeneralMessage(message="Hello", email="  ").email is None


def test_an_email_is_trimmed_and_lowercased() -> None:
    assert GeneralMessage(message="Hi", email="  Ann.Lee@Example.CA ").email == "ann.lee@example.ca"


@pytest.mark.parametrize(
    "email",
    [
        "nope",
        "a@",
        "@b.ca",
        "a@b",
        "a b@c.ca",
        "a@@b.ca",
        "a@b@c.ca",
        "a@.",
        "a@b.",
        "a\tb@c.ca",
        "a\r\nBcc:x@evil.io",
    ],
)
def test_an_email_that_is_not_an_address_is_refused(email: str) -> None:
    assert fields(GeneralMessage(message="Hi", email=email)) == ["email"]


def test_an_email_over_the_limit_is_refused() -> None:
    too_long = "a" * EMAIL_MAX + "@b.ca"
    assert fields(GeneralMessage(message="Hi", email=too_long)) == ["email"]


def test_the_short_fields_have_their_limits() -> None:
    assert fields(BugReport(message="Hi", page_address="x" * (PAGE_ADDRESS_MAX + 1))) == [
        "page_address"
    ]
    assert fields(ImprovementRequest(message="Hi", benefit=words(BENEFIT_MAX + 1))) == ["benefit"]
    content = ContentRequest(
        message="Hi",
        email="a@b.ca",
        organisation=words(ORGANISATION_MAX + 1),
        where_it_appears=words(WHERE_IT_APPEARS_MAX + 1),
    )
    assert fields(content) == ["organisation", "where_it_appears"]


def test_text_is_trimmed_and_an_empty_optional_field_is_dropped() -> None:
    bug = BugReport(message="  Wrong rate \n", page_address="   ")
    assert bug.message == "Wrong rate"
    assert bug.page_address is None


def test_line_breaks_and_tabs_inside_a_message_are_kept() -> None:
    feedback = GeneralMessage(message="Line one\r\nLine two\n\tindented")
    assert feedback.problems() == []
    assert feedback.message == "Line one\r\nLine two\n\tindented"


@pytest.mark.parametrize("character", ["\x00", "\x07", "\x1b", "\x7f", "\x9b", "\ud800"])
def test_control_characters_are_refused_in_every_text_field(character: str) -> None:
    dirty = f"abc{character}def"
    assert fields(GeneralMessage(message=dirty)) == ["message"]
    assert fields(BugReport(message="Hi", page_address=dirty)) == ["page_address"]
    assert fields(ImprovementRequest(message="Hi", benefit=dirty)) == ["benefit"]
    assert fields(ContentRequest(message="Hi", email="a@b.ca", organisation=dirty)) == [
        "organisation"
    ]
    assert fields(ContentRequest(message="Hi", email="a@b.ca", where_it_appears=dirty)) == [
        "where_it_appears"
    ]
    assert fields(GeneralMessage(message="Hi", email=f"a{character}@b.ca")) == ["email"]


def test_the_spam_rules_apply_to_every_kind_and_free_text_field() -> None:
    spam = "free crypto signals daily"
    assert fields(BugReport(message=spam)) == ["message"]
    assert fields(ImprovementRequest(message="Hi", benefit=spam)) == ["benefit"]
    assert fields(ContentRequest(message=spam, email="a@b.ca")) == ["message"]
    assert fields(ContentRequest(message="Hi", email="a@b.ca", organisation=spam)) == [
        "organisation"
    ]
    assert fields(ContentRequest(message="Hi", email="a@b.ca", where_it_appears=spam)) == [
        "where_it_appears"
    ]
    assert fields(GeneralMessage(message=spam)) == ["message"]


def test_a_page_address_is_not_judged_as_spam_text() -> None:
    page = "https://aftertaxlens.com/ontario/tax-rates/ https://a.example https://b.example"
    assert BugReport(message="Wrong", page_address=page).problems() == []


def test_a_problem_names_its_field_and_says_why_in_words() -> None:
    assert GeneralMessage(message="").problems() == [
        Problem("message", "Please fill in your message.")
    ]


def test_french_and_other_languages_pass() -> None:
    assert (
        GeneralMessage(message="Bonjour, le taux d'imposition du Québec est erroné.").problems()
        == []
    )


def test_a_removal_request_lowercases_and_trims_the_address_like_a_message_does() -> None:
    request = DataRemovalRequest(email="  Sam.Smith@Example.CA ")

    assert request.email == "sam.smith@example.ca"
    assert request.email == GeneralMessage(message="Hi", email="  Sam.Smith@Example.CA ").email
    assert request.problems() == []


@pytest.mark.parametrize(
    "email", ["", "   ", "nope", "a@b", "a b@c.ca", "a@b.ca\nx", "x" * 250 + "@b.ca"]
)
def test_a_removal_request_needs_an_email_address(email: str) -> None:
    assert [p.field for p in DataRemovalRequest(email=email).problems()] == ["email"]
