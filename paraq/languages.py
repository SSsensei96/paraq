"""The list of official Tesseract languages (resources/ocr_languages.json).

For every language: Tesseract code, name, script, the codes the two translators use,
and the size and checksum of its file in Tesseract's two collections, "best" and "fast".
The checksums belong to the fixed commits named in the file, so a download is either
exactly that file or is refused.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache

from .config import CORE_LANGS, resource_path


@dataclass(frozen=True)
class Language:
    code: str  # what Tesseract is given with -l; also the file name
    name: str
    script: str  # ISO 15924
    path: str  # file in the collection, without .traineddata
    nllb: str = ""  # "" = NLLB does not translate from it
    iso: str = ""
    needs: tuple[str, ...] = ()  # other packs this one loads by itself
    files: dict = field(default_factory=dict, hash=False)  # quality -> (bytes, git blob sha1)

    @property
    def whole_script(self) -> bool:
        return self.path.startswith("script/")

    def size(self, quality: str) -> int:
        return self.files[quality][0]


@lru_cache(maxsize=1)
def _load() -> tuple[dict, dict[str, Language]]:
    data = json.loads(resource_path("ocr_languages.json").read_text("utf-8"))
    langs = {}
    for r in data["languages"]:
        langs[r["code"]] = Language(
            r["code"], r["name"], r["script"], r.get("path", r["code"]), r.get("nllb", ""), r.get("iso", ""),
            tuple(r.get("needs", ())), {q: tuple(r[q]) for q in ("best", "fast")},
        )
    return data["sources"], langs


def catalog() -> dict[str, Language]:
    return _load()[1]


def sources() -> dict:
    """quality -> {"repo": ..., "commit": ...}"""
    return _load()[0]


def language_name(code: str) -> str:
    """"ukr" -> "Ukrainian"; a pack that is not in the list is called by its file name."""
    if code in CORE_LANGS:
        return CORE_LANGS[code]
    lang = catalog().get(code)
    return lang.name if lang else code


def language_script(code: str) -> str:
    lang = catalog().get(code)
    return lang.script if lang else ""


def with_helpers(codes: list[str]) -> list[str]:
    """The languages plus the packs they load by themselves (Uzbek uses Uzbek Cyrillic ...)."""
    out: list[str] = []
    for code in codes:
        for c in (code, *(catalog()[code].needs if code in catalog() else ())):
            if c not in out:
                out.append(c)
    return out


def translation_sources(codes) -> dict[str, str]:
    """NLLB code -> name for the given OCR languages that can be translated from."""
    out: dict[str, str] = {}
    for code in codes:
        lang = catalog().get(code)
        if lang and lang.nllb and lang.nllb != "eng_Latn":
            out.setdefault(lang.nllb, lang.name)
    return out


@lru_cache(maxsize=256)
def by_nllb(code: str) -> Language | None:
    return next((l for l in catalog().values() if l.nllb == code), None)
