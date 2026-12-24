"""Writing systems: which script a letter belongs to, and how that script is set on a line.

Script names are the ISO 15924 codes that the NLLB language codes also end in
(rus_Cyrl, pes_Arab, kat_Geor ...).
"""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_right
from collections import Counter
from functools import lru_cache

_RANGES = [  # (first, last, script), in code point order
    (0x0041, 0x024F, "Latn"), (0x0259, 0x0259, "Latn"), (0x0370, 0x03FF, "Grek"), (0x0400, 0x052F, "Cyrl"), (0x0530, 0x058F, "Armn"),
    (0x0590, 0x05FF, "Hebr"), (0x0600, 0x06FF, "Arab"), (0x0700, 0x074F, "Syrc"), (0x0750, 0x077F, "Arab"),
    (0x0780, 0x07BF, "Thaa"), (0x0860, 0x086F, "Syrc"), (0x0870, 0x08FF, "Arab"), (0x0900, 0x097F, "Deva"),
    (0x0980, 0x09FF, "Beng"), (0x0A00, 0x0A7F, "Guru"), (0x0A80, 0x0AFF, "Gujr"), (0x0B00, 0x0B7F, "Orya"),
    (0x0B80, 0x0BFF, "Taml"), (0x0C00, 0x0C7F, "Telu"), (0x0C80, 0x0CFF, "Knda"), (0x0D00, 0x0D7F, "Mlym"),
    (0x0D80, 0x0DFF, "Sinh"), (0x0E00, 0x0E7F, "Thai"), (0x0E80, 0x0EFF, "Laoo"), (0x0F00, 0x0FFF, "Tibt"),
    (0x1000, 0x109F, "Mymr"), (0x10A0, 0x10FF, "Geor"), (0x1100, 0x11FF, "Hang"), (0x1200, 0x139F, "Ethi"),
    (0x13A0, 0x13FF, "Cher"), (0x1400, 0x167F, "Cans"), (0x1780, 0x17FF, "Khmr"), (0x1C80, 0x1C8F, "Cyrl"),
    (0x1C90, 0x1CBF, "Geor"), (0x1E00, 0x1EFF, "Latn"), (0x1F00, 0x1FFF, "Grek"), (0x2C60, 0x2C7F, "Latn"),
    (0x2D00, 0x2D2F, "Geor"), (0x2DE0, 0x2DFF, "Cyrl"), (0x3005, 0x3007, "Hani"), (0x3040, 0x30FF, "Jpan"),
    (0x3130, 0x318F, "Hang"), (0x3400, 0x9FFF, "Hani"), (0xA640, 0xA69F, "Cyrl"), (0xA720, 0xA7FF, "Latn"),
    (0xAB70, 0xABBF, "Cher"), (0xAC00, 0xD7AF, "Hang"), (0xF900, 0xFAFF, "Hani"), (0xFB00, 0xFB06, "Latn"),
    (0xFB1D, 0xFB4F, "Hebr"), (0xFB50, 0xFDFF, "Arab"), (0xFE70, 0xFEFC, "Arab"),
]
_STARTS = [r[0] for r in _RANGES]

# Scripts written without spaces between words. In the first group every character can
# stand on its own; in the second a space separates phrases.
_IDEOGRAPHIC = {"Hani", "Jpan"}
_PHRASE_SPACED = {"Thai", "Laoo", "Khmr", "Mymr", "Tibt"}
NO_WORD_SPACES = _IDEOGRAPHIC | _PHRASE_SPACED


@lru_cache(maxsize=8192)
def script_of(c: str) -> str:
    """Script of a letter or of a sign attached to letters; "" for digits, punctuation, symbols."""
    if not (c.isalpha() or unicodedata.category(c)[0] == "M"):
        return ""
    i = bisect_right(_STARTS, ord(c)) - 1
    if i >= 0 and ord(c) <= _RANGES[i][1]:
        return _RANGES[i][2]
    return ""


def is_letter(c: str) -> bool:
    """A letter, or a vowel sign or tone mark that belongs to one (Hindi, Thai ...)."""
    return c.isalpha() or unicodedata.category(c)[0] == "M"


def script_counts(text: str) -> Counter:
    """Number of letters per script ("" collects letters of a script not listed here)."""
    return Counter(script_of(c) for c in text if is_letter(c))


def main_script(text: str) -> str:
    """The script most letters of the text are in, "" if it has none."""
    counts = script_counts(text)
    counts.pop("", None)
    return counts.most_common(1)[0][0] if counts else ""


# ---------------------------------------------------------------------------
# spaces between words
# ---------------------------------------------------------------------------

@lru_cache(maxsize=8192)
def is_ideographic(c: str) -> bool:
    """Chinese and Japanese characters and their full-width punctuation."""
    return script_of(c) in _IDEOGRAPHIC or "\u3000" <= c <= "\u303f" or "\uff00" <= c <= "\uff65"


def needs_space(left: str, right: str, wide_gap: bool = False) -> bool:
    """Does a space belong between two pieces of text that follow each other?

    wide_gap: there is a clear white gap between them on the page. That is what tells a
    phrase break from two neighbouring letters in Thai, Lao, Khmer, Burmese and Tibetan.
    """
    if not left or not right:
        return False
    a, b = left[-1], right[0]
    if is_ideographic(a) or is_ideographic(b):
        return False
    if script_of(a) in _PHRASE_SPACED and script_of(b) in _PHRASE_SPACED:
        return wide_gap
    return True


# ---------------------------------------------------------------------------
# right-to-left text
# ---------------------------------------------------------------------------

@lru_cache(maxsize=8192)
def is_rtl(c: str) -> bool:
    return unicodedata.bidirectional(c) in ("R", "AL")


def has_rtl(text: str) -> bool:
    return any(is_rtl(c) for c in text)


# Numbers and Latin words keep their left-to-right order inside a right-to-left word.
_LTR_RUN = re.compile(r"[^\W_](?:[^\W_]|[.,:/\-](?=[^\W_]))*")
_MIRROR = str.maketrans("()[]{}<>«»‹›", ")(][}{><»«›‹")


def swap_direction(word: str) -> str:
    """Turn a right-to-left word from reading order into left-to-right page order, and back.

    PDF files store such words in page order, with brackets as they look on paper.
    Applying this twice gives the word back.
    """
    if not has_rtl(word):
        return word
    out: list[str] = []
    i = 0
    while i < len(word):
        m = None if is_rtl(word[i]) else _LTR_RUN.match(word, i)
        run = m.group(0) if m else ""
        cut = next((k for k, c in enumerate(run) if is_rtl(c)), len(run))
        run = run[:cut].rstrip(".,:/-")
        if run:
            out.append(run)
            i += len(run)
        else:
            out.append(word[i].translate(_MIRROR))
            i += 1
    return "".join(reversed(out))
