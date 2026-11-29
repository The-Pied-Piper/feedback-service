"""The spam-text rules: each one alone, and ordinary text in several languages that must pass."""

import pytest

from app.domain.spam import spam_reason


@pytest.mark.parametrize(
    "text",
    [
        "Thank you, the calculator saved me an hour.",
        "Le taux marginal pour 70 000 $ semble faux sur la page du Québec.",
        "Mi sueldo de 70000 no coincide con la calculadora, ¿pueden revisarlo?",
        "你好，安大略省的税率页面有一个错误。",
        "Two links are fine: https://example.com/a and https://example.com/b",
        "Line one\nLine two\r\nLine three",
        "Wow... that is a lot of tax!!!",
        "The rate is 5.05% then 9.15% then 11.16%.",
        "Je travaille chez Casino, le supermarché.",
        "Thank you. Thank you.",
        "Merci\n------------\nbonjour",
        "Il y a 100000000000 euros de différence",
        "Awww.. thanks, see www.example.com and http://a.example",
    ],
)
def test_ordinary_text_passes(text: str) -> None:
    assert spam_reason(text) is None


def test_more_than_two_links_is_refused() -> None:
    reason = spam_reason("see http://a.example http://b.example www.c.example")
    assert reason == "Please remove the links and try again."


def test_two_links_is_the_limit() -> None:
    assert spam_reason("http://a.example and http://b.example") is None


@pytest.mark.parametrize("text", ["12345 67890", "!!! ??? ...", "     ", "💰💰💰"])
def test_text_with_no_letters_is_refused(text: str) -> None:
    assert spam_reason(text) == "Please write your message in words."


def test_one_character_repeated_many_times_is_refused() -> None:
    assert "repeated" in (spam_reason("Hello aaaaaaaaaaaa there") or "")


def test_a_character_run_just_under_the_limit_passes() -> None:
    assert spam_reason("Hello aaaaaaaaa there") is None


def test_one_word_repeated_many_times_is_refused() -> None:
    assert "repeated" in (spam_reason("buy " * 9) or "")


def test_a_word_run_just_under_the_limit_passes() -> None:
    assert spam_reason("very " * 7 + "good") is None


def test_the_same_text_twice_in_a_row_is_refused() -> None:
    block = "The rate on the Ontario page is wrong."
    assert "same message twice" in (spam_reason(f"{block} {block}") or "")
    assert "same message twice" in (spam_reason(f"{block}\n\n{block}") or "")


def test_text_that_only_shares_a_sentence_passes() -> None:
    assert spam_reason("The rate is wrong. Also the rate is wrong for Alberta.") is None


@pytest.mark.parametrize(
    "text",
    [
        "Best Online Casino bonuses here",
        "We offer SEO services for your site",
        "free crypto signals daily",
        "BUY FOLLOWERS cheap",
        "cheap viagra",
    ],
)
def test_obvious_spam_phrases_are_refused(text: str) -> None:
    assert "advertisement" in (spam_reason(text) or "")


def test_a_spam_phrase_inside_a_longer_word_passes() -> None:
    assert spam_reason("The seoul office has a casinoesque lobby") is None


def test_a_long_whitespace_padded_text_is_judged_quickly() -> None:
    padded = "a" + "\u2003" * 3998 + "b"
    assert spam_reason(padded) is None
