"""Rules that spot spam in free text. Pure functions of the text, applied the same to every kind.

A starting set, to be tuned. Nothing here judges by language: letters of any script count, and
no rule looks at which words a language uses (apart from the short list of spam phrases below).
Every reason is written for the visitor, who can fix the text and send it again.
"""

from __future__ import annotations

import re

MAX_LINKS = 2
MAX_CHARACTER_RUN = 10
MAX_WORD_RUN = 8

_LINK = re.compile(r"https?://|\bwww\.", re.IGNORECASE)
# A letter (or ! ? $) repeated; digits and rules like "-----" are ordinary text.
_CHARACTER_RUN = re.compile(rf"([^\W\d_]|[!?$])\1{{{MAX_CHARACTER_RUN - 1},}}")
_WORD_RUN = re.compile(rf"\b(\w+)(?:\s+\1\b){{{MAX_WORD_RUN - 1},}}", re.IGNORECASE)
MIN_DOUBLED_BLOCK = 20
_PHRASES = re.compile(
    r"\b("
    r"online\s+casinos?|casino\s+bonus(?:es)?|online\s+betting|crypto\s+signals?"
    r"|bitcoin\s+doubler|forex\s+signals?"
    r"|buy\s+(?:followers|likes|backlinks)|seo\s+(?:services|packages|ranking)"
    r"|guaranteed\s+(?:ranking|traffic)|viagra|cialis|payday\s+loans?"
    r"|work\s+from\s+home\s+and\s+earn"
    r")\b",
    re.IGNORECASE,
)


def _written_twice(text: str) -> bool:
    """The whole text is one block, of at least MIN_DOUBLED_BLOCK characters, written out twice.

    Compared on whitespace-collapsed text, in one pass over the two halves.
    """
    words = " ".join(text.split())
    length = len(words)
    half = length // 2
    if half < MIN_DOUBLED_BLOCK:
        return False
    if length % 2:
        return words[half] == " " and words[:half] == words[half + 1 :]
    return words[:half] == words[half:]


def spam_reason(text: str) -> str | None:
    """Why the text looks like spam, in plain words, or None when it does not."""
    if len(_LINK.findall(text)) > MAX_LINKS:
        return "Please remove the links and try again."
    if not any(character.isalpha() for character in text):
        return "Please write your message in words."
    if _CHARACTER_RUN.search(text) or _WORD_RUN.search(text):
        return "Please remove the repeated characters or words and try again."
    if _written_twice(text):
        return "This looks like the same message twice. Please send it once."
    if _PHRASES.search(text):
        return "This looks like an advertisement, which we cannot accept here."
    return None
