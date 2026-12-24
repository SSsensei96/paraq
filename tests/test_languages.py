"""OCR languages: the pack list, downloads, and text in other scripts.

Run with:  python tests/test_languages.py   (or pytest tests/)
No internet needed: downloads come from a small server inside the test. The last test needs
Tesseract; everything happens in a temporary data folder.
"""

from __future__ import annotations

import hashlib
import http.server
import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pymupdf

from paraq import languages, ocr, tessdata
from paraq.config import FONT_PATH
from paraq.layout import Word, analyze
from paraq.languages import Language
from paraq.ocr import Cancelled, OcrError, TessWord
from paraq.pdfutil import page_layout, page_words
from paraq.scripts import needs_space, script_of, swap_direction
from paraq.textquality import assess
from paraq.translate import detect_language, paragraph_language, split_sentences

FOLDER = Path(tempfile.mkdtemp(prefix="paraq_lang_")) / "tessdata"


def use_test_folder() -> None:
    """Point the language code at an empty temporary folder instead of the user's own."""
    FOLDER.mkdir(parents=True, exist_ok=True)
    for f in FOLDER.iterdir():
        shutil.rmtree(f) if f.is_dir() else f.unlink()
    ocr.user_tessdata_dir = tessdata.user_tessdata_dir = lambda: FOLDER
    ocr.available_languages(refresh=True)


FAS = "در آغاز قرن بیستم (سال 1917) چند روزنامه در شهر منتشر می‌شد."
HEB = "בתחילת המאה (1917) יצאו לאור בעיר כמה עיתונים."
KAT = "საუკუნის დასაწყისში ქალაქში რამდენიმე გაზეთი გამოდიოდა."
HIN = "सदी की शुरुआत में शहर में कई दैनिक समाचार पत्र निकलते थे।"
CHI = "二十世纪初，城里出版了几种日报。"
UKR = "На початку століття в місті виходило кілька щоденних газет, але ціни зростали."


# ------------------------------------------------------------------ the list

def test_list_is_consistent():
    langs = languages.catalog()
    assert len(langs) > 150 and {"rus", "kaz", "eng", "tur", "ukr", "fas", "Cyrillic"} <= set(langs)
    for l in langs.values():
        assert l.name and l.script and all(n in langs for n in l.needs), l
        for quality in tessdata.QUALITIES:
            size, sha = l.files[quality]
            assert size > 100_000 and len(sha) == 40, l
    assert languages.with_helpers(["uzb", "rus"]) == ["uzb", "uzb_cyrl", "rus"]
    assert languages.translation_sources(["pol", "eng", "lat"]) == {"pol_Latn": "Polish"}


# ---------------------------------------------------------------- downloading

class _Server:
    """Serves two made-up packs; `mode` makes it misbehave."""

    def __init__(self):
        self.data = {c: (c.encode() * 200_000)[:300_000] for c in ("aaa", "bbb")}
        self.mode, self.hits = "", 0
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                outer.hits += 1
                body = outer.data[Path(self.path).stem]
                if outer.mode == "error" or (outer.mode == "error once" and outer.hits == 1):
                    self.send_error(503)
                    return
                if outer.mode == "damaged":
                    body = body[:-1] + b"?"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body[: len(body) // 2] if outer.mode == "cut off" else body)

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()


def test_download():
    use_test_folder()
    server = _Server()
    files = {
        c: {q: (len(b), hashlib.sha1(b"blob %d\0" % len(b) + b).hexdigest()) for q in tessdata.QUALITIES}
        for c, b in server.data.items()
    }
    fake = {
        "aaa": Language("aaa", "Aaa", "Latn", "aaa", needs=("bbb",), files=files["aaa"]),
        "bbb": Language("bbb", "Bbb", "Latn", "bbb", files=files["bbb"]),
    }
    real = tessdata.catalog, languages.catalog, tessdata._urls
    tessdata.catalog = languages.catalog = lambda: fake
    tessdata._urls = lambda code, q: [f"http://127.0.0.1:{server.httpd.server_address[1]}/{code}.traineddata"]
    os.environ["no_proxy"] = "127.0.0.1"
    try:
        for mode in ("damaged", "cut off", "error"):
            server.mode = mode
            try:
                tessdata.install(["bbb"])
                raise AssertionError(f"accepted a bad download ({mode})")
            except OcrError as e:
                assert "Could not download Bbb" in str(e)
            assert list(FOLDER.iterdir()) == [], mode
        server.mode, server.hits = "error once", 0
        seen = []
        assert tessdata.install(["aaa"], progress=lambda *a: seen.append(a)) == ["aaa", "bbb"]  # with its helper
        assert seen[-1][1:] == (600_000, 600_000) and [a[1] for a in seen][-1] == max(a[1] for a in seen)
        assert (FOLDER / "aaa.traineddata").read_bytes() == server.data["aaa"]
        assert "aaa" in ocr.available_languages() and tessdata.installed_quality("aaa") == "best"
        assert tessdata.install(["aaa"], "best") == []  # nothing left to do
        tessdata.remove("aaa")
        assert "aaa" not in ocr.available_languages() and "bbb" in ocr.available_languages()
        cancel = threading.Event()
        cancel.set()
        try:
            tessdata.install(["aaa"], cancel=cancel)
            raise AssertionError("a cancelled download went on")
        except Cancelled:
            pass
        assert sorted(f.name for f in FOLDER.iterdir()) == ["bbb.traineddata"]
    finally:
        tessdata.catalog, languages.catalog, tessdata._urls = real


# --------------------------------------------------------------- other scripts

def test_direction_and_spaces():
    for word in ("کتاب", "(1917)", "کتاب،", "(ملی)", "سال1917", "«עיתון»", "ab(c)", "می‌شد"):
        assert swap_direction(swap_direction(word)) == word, word
    assert swap_direction("(ملی)") == "(یلم)"  # brackets as they look on paper
    assert swap_direction("سال1914-1918") == "1914-1918لاس"
    assert needs_space("слово", "слово") and not needs_space("二", "十") and not needs_space("年", "1917")
    assert not needs_space("ก", "ข") and needs_space("ก", "ข", wide_gap=True)
    assert [script_of(c) for c in "яzгάპक字1."] == ["Cyrl", "Latn", "Cyrl", "Grek", "Geor", "Deva", "Hani", "", ""]


def test_quality_of_other_scripts():
    for text, script in ((FAS, "Arab"), (HEB, "Hebr"), (KAT, "Geor"), (HIN, "Deva"), (CHI * 2, "Hani")):
        assert assess(text).status == "damaged", text  # nobody asked for that script
        assert assess(text, scripts={script, "Latn"}).status == "good", text
    vie = "Vào đầu thế kỷ, trong thành phố có nhiều tờ báo hằng ngày và những người biên tập viên."
    assert assess(vie).status == "good"
    jumble = "".join(a + b + c + d for a, b, c, d in zip(FAS, KAT, HIN, CHI * 4))
    assert assess(jumble, scripts={"Arab", "Geor", "Deva", "Hani"}).status == "damaged"


def _lay_out(text: str, x0: float, x1: float, y: float, size: float = 40.0, rtl: bool = False) -> list[TessWord]:
    """Words of a text set into a column, as Tesseract would report them (pixels)."""
    words, line = [], 1
    x = x1 if rtl else x0
    for t in list(text) if text == CHI else text.split():
        w = 0.5 * size * len(t)
        if (x - w < x0) if rtl else (x + w > x1):
            x, y, line = (x1 if rtl else x0), y + 1.4 * size, line + 1
        a = x - w if rtl else x
        words.append(TessWord(t, a, y, a + w, y + size, 95.0, (int(x0) + 1, 1, line)))
        x = x - w - 0.3 * size if rtl else x + w + (0 if text == CHI else 0.3 * size)
    return words


def _written(words: list[TessWord]) -> pymupdf.Page:
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=800)
    ocr.write_text_layer(page, words, 3.0, pymupdf.Font(fontfile=str(FONT_PATH)))
    page = pymupdf.open("pdf", doc.tobytes())[0]
    page._keep = page.parent  # the page does not hold on to its document
    return page


def test_text_layer_returns_what_was_written():
    for text in (UKR, FAS, HEB, KAT, HIN, CHI):
        rtl = text in (FAS, HEB)
        page = _written(_lay_out(text, 150, 1650, 200, rtl=rtl))
        assert page_layout(page).text() == text, (text, page_layout(page).text())


def test_overlapping_word_boxes():
    # Boxes of neighbouring Persian words often overlap a little: their letters must not mix.
    a = TessWord("در", 400, 100, 460, 140, 95, (1, 1, 1))
    b = TessWord("آغاز", 300, 100, 408, 140, 95, (1, 1, 1))
    assert sorted(w.text for w in page_words(_written([a, b]))) == sorted(["در", "آغاز"])


def test_right_to_left_columns_and_selection():
    first, second = " ".join([FAS] * 4), " ".join([HEB] * 4)
    page = _written(_lay_out(first, 950, 1650, 200, rtl=True) + _lay_out(second, 150, 850, 200, rtl=True))
    lay = page_layout(page)
    assert lay.rtl and lay.n_columns == 2
    assert [" ".join(l.text for l in b.lines) for b in lay.blocks] == [first, second]  # right column first
    line = lay.blocks[0].lines[0]
    y = (line.y0 + line.y1) / 2
    # From the start of the line (right) to the middle of its third word
    w = line.words[2]
    a = lay.position_at(line.x1 - 1, y)
    b = lay.position_at((w.x0 + w.x1) / 2, y)
    assert a == (0, 0, 0, 0) and b[:3] == (0, 0, 2) and 0 < b[3] < len(w.text)
    assert lay.selection_text(a, b) == " ".join([line.words[0].text, line.words[1].text, w.text[: b[3]]])
    rects = lay.selection_rects(a, b)
    assert abs(max(r[2] for r in rects) - line.x1) < 1 and w.x0 < min(r[0] for r in rects) < w.x1


def test_foreign_phrase_in_a_line():
    def line(texts):
        x, out = 100.0, []
        for t in texts:
            out.append(Word(t, x, 10, x + 6 * len(t), 20))
            x += 6 * len(t) + 4
        return out

    # On paper, left to right; the Arabic title is read from its right end.
    lay = analyze(line(["The", "book", "الثاني", "الكتاب", "was", "printed", "here"]), 600, 800)
    assert not lay.rtl and lay.text() == "The book الكتاب الثاني was printed here"


# ----------------------------------------------------- dictionary, translation

def test_russian_dictionary_leaves_other_languages_alone():
    assert ocr.dictionary_applies(["rus", "eng"]) and ocr.dictionary_applies(["kaz"]) and ocr.dictionary_applies(["rus", "ukr"])
    assert not ocr.dictionary_applies(["ukr"]) and not ocr.dictionary_applies(["bul", "rus"])
    words = [TessWord(t, 0, 0, 1, 1, 95, (1, 1, 1)) for t in "цените на пазара растяха и нито един".split()]
    before = [w.text for w in words]
    ocr.postprocess_pages({0: words}, ["bul"])
    assert [w.text for w in words] == before
    kyrgyz = [TessWord(t, 0, 0, 1, 1, 95, (1, 1, 1)) for t in "көчмөн элдин өмүрү өзгөрө баштады".split()]
    assert ocr._has_foreign_letters(kyrgyz)


def test_translation_languages():
    assert detect_language(UKR) == "ukr_Cyrl" and detect_language("Київська міська дума") == "ukr_Cyrl"
    assert detect_language("Засѣданіе Кіевской городской думы открылось") == "rus_Cyrl"
    assert paragraph_language(FAS, "pes_Arab") == "pes_Arab" and paragraph_language(CHI, "zho_Hans") == "zho_Hans"
    assert paragraph_language("An English abstract.", "pes_Arab") is None
    assert split_sentences(CHI + CHI) == [CHI, CHI] and len(split_sentences(f"{KAT} {KAT}")) == 2
    assert len(split_sentences(f"{HIN} {HIN}")) == 2 and len(split_sentences(f"{FAS} {FAS}")) == 2


# ------------------------------------------------------- files from elsewhere

def test_add_from_file():
    if not ocr.find_tesseract():
        print("   (Tesseract not installed - skipped)")
        return
    use_test_folder()
    source = ocr.system_tessdata_dir()
    good = next((f for f in sorted(source.glob("*.traineddata")) if f.stem not in ("osd", "equ")), None) if source else None
    if good is None:
        print("   (no language file to try with - skipped)")
        return
    work = Path(tempfile.mkdtemp())
    shutil.copy(good, work / "old print (1910).traineddata")
    assert tessdata.install_file(work / "old print (1910).traineddata") == "old_print_1910"
    assert "old_print_1910" in ocr.available_languages() and tessdata.is_removable("old_print_1910")
    (work / "old_print_1910.traineddata").write_bytes(b"not a language file" * 1000)
    size = (FOLDER / "old_print_1910.traineddata").stat().st_size
    try:
        tessdata.install_file(work / "old_print_1910.traineddata")
        raise AssertionError("accepted a broken file")
    except OcrError as e:
        assert "cannot use" in str(e)
    assert (FOLDER / "old_print_1910.traineddata").stat().st_size == size  # the good one is still there
    assert not (FOLDER / ".trial").exists()
    use_test_folder()


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print("PASS ", name)
        except Exception as e:  # noqa: BLE001
            failed += 1
            import traceback

            traceback.print_exc()
            print("FAIL ", name, "-", e)
    print(f"\n{len(tests) - failed} passed, {failed} failed")
    raise SystemExit(1 if failed else 0)
