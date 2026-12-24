"""Decide whether the text layer of a PDF page is usable or damaged.

A "damaged" layer is one a reader cannot rely on: mojibake from a wrong encoding,
private-use or replacement characters from broken font maps, Latin/Cyrillic
look-alike soup from a wrong-language OCR pass, letters spaced out one by one,
or consonant noise.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection
from dataclasses import dataclass

from .scripts import NO_WORD_SPACES, is_letter, script_counts, script_of

VOWELS = set("аеёиоуыэюяәөұүіѣєїaeiouyıöüâîûäéèêàáíóúæøœə")
_token_re = re.compile(r"\S+")
_strip_chars = ".,;:!?()[]{}«»\"'“”„‘’—–-…/\\*№%§<>|=+°·•"


@dataclass
class Quality:
    status: str  # "none" | "good" | "damaged"
    reason: str = ""
    chars: int = 0


def _is_cyr(c: str) -> bool:
    return script_of(c) == "Cyrl"


def _is_lat(c: str) -> bool:
    return script_of(c) == "Latn"


def _has_vowel(word: str) -> bool:
    return any(c in VOWELS or (_is_lat(c) and unicodedata.normalize("NFD", c)[0] in VOWELS) for c in word)


def assess(text: str, min_chars: int = 25, scripts: Collection[str] = ()) -> Quality:
    """Judge the text of a page.

    Cyrillic and Latin letters are always expected. `scripts` names others that count as real
    text too (those an OCR language is installed for); letters from anywhere else are taken as
    a sign of a broken font.
    """
    compact = "".join(text.split())
    n = len(compact)
    if n < min_chars:
        return Quality("none", "no text layer", n)

    bad = sum(
        1
        for c in compact
        if c == "�" or "" <= c <= "" or c < " " or "\x7f" <= c <= "\x9f"
    )
    if bad / n > 0.02:
        return Quality("damaged", "unreadable characters (broken font encoding)", n)

    letters = [c for c in compact if is_letter(c)]
    if len(letters) < 0.45 * n:
        return Quality("damaged", "mostly symbols instead of letters", n)

    counts = script_counts(compact)
    known = counts["Cyrl"] + counts["Latn"]
    # One other script may join them; a mix of several is what a broken font produces.
    other = max((s for s in counts if s in scripts and s not in ("Cyrl", "Latn")), key=counts.get, default="")
    if other in ("Jpan", "Hani"):  # Japanese mixes its own letters with Chinese characters
        counts[other] = counts["Jpan"] + counts["Hani"]
    if (known + counts[other]) / len(letters) < 0.85:
        return Quality("damaged", "characters from unexpected scripts", n)

    hi_latin1 = sum(1 for c in letters if "À" <= c <= "ÿ")
    if hi_latin1 / len(letters) > 0.30:
        return Quality("damaged", "mojibake (wrong text encoding)", n)

    tokens = [t.strip(_strip_chars) for t in _token_re.findall(text)]
    tokens = [t for t in tokens if t]
    alpha_tokens = [t for t in tokens if any(c.isalpha() for c in t)]
    if not alpha_tokens:
        return Quality("damaged", "no words", n)

    mixed = sum(1 for t in alpha_tokens if any(_is_cyr(c) for c in t) and any(_is_lat(c) for c in t))
    if mixed / len(alpha_tokens) > 0.12:
        return Quality("damaged", "Latin and Cyrillic letters mixed inside words", n)

    if other in NO_WORD_SPACES and counts[other] > known:
        return Quality("good", "", n)  # the checks below are about words between spaces

    single = sum(1 for t in alpha_tokens if len(t) == 1)
    if len(alpha_tokens) >= 20 and single / len(alpha_tokens) > 0.45:
        return Quality("damaged", "letters split apart instead of words", n)

    long_words = [t.lower() for t in alpha_tokens if len(t) >= 4 and t.isalpha() and (_is_cyr(t[0]) or _is_lat(t[0]))]
    if len(long_words) >= 10:
        no_vowel = sum(1 for t in long_words if not _has_vowel(t))
        if no_vowel / len(long_words) > 0.25:
            return Quality("damaged", "words without vowels (garbled recognition)", n)
        # Real prose rarely repeats one letter three times in a row.
        stutter = sum(1 for t in long_words if re.search(r"(.)\1\1", t))
        if stutter / len(long_words) > 0.2:
            return Quality("damaged", "repeated-letter noise", n)

    avg_len = sum(len(t) for t in alpha_tokens) / len(alpha_tokens)
    if avg_len > 18:
        return Quality("damaged", "words run together", n)

    return Quality("good", "", n)
