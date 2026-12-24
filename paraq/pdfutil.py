"""Thin helpers around PyMuPDF. MuPDF is not thread-safe, so every call goes through FITZ_LOCK."""

from __future__ import annotations

import io
import threading
from pathlib import Path

import pymupdf

from .layout import PageLayout, Word, analyze
from .scripts import is_ideographic, is_rtl, swap_direction

FITZ_LOCK = threading.RLock()

PDF_EXT = {".pdf"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".jp2", ".jpx", ".webp", ".pnm", ".pgm", ".ppm"}
SUPPORTED_EXT = PDF_EXT | IMAGE_EXT

_TEXT_FLAGS = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP


def natural_key(name: str):
    import re

    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]


def _image_to_pdf_bytes(path: Path) -> bytes:
    """Convert a raster image (possibly multi-page TIFF) into PDF bytes."""
    try:
        with pymupdf.open(str(path)) as img:
            return img.convert_to_pdf()
    except Exception:
        # Formats MuPDF cannot read directly (e.g. WebP on some builds) go through Pillow.
        from PIL import Image

        im = Image.open(path)
        frames = []
        try:
            while True:
                frames.append(im.convert("RGB").copy())
                im.seek(im.tell() + 1)
        except EOFError:
            pass
        out = pymupdf.open()
        for fr in frames:
            buf = io.BytesIO()
            fr.save(buf, "PNG")
            with pymupdf.open(stream=buf.getvalue(), filetype="png") as one:
                with pymupdf.open("pdf", one.convert_to_pdf()) as pdf:
                    out.insert_pdf(pdf)
        data = out.tobytes()
        out.close()
        return data


def open_as_pdf(paths: list[Path] | Path) -> pymupdf.Document:
    """Open a PDF, or build an in-memory PDF from one or several images."""
    if isinstance(paths, (str, Path)):
        paths = [Path(paths)]
    paths = [Path(p) for p in paths]
    with FITZ_LOCK:
        if len(paths) == 1 and paths[0].suffix.lower() in PDF_EXT:
            doc = pymupdf.open(str(paths[0]))
            if doc.needs_pass:
                doc.close()
                raise ValueError("This PDF is password-protected.")
            return doc
        out = pymupdf.open()
        for p in paths:
            if p.suffix.lower() in PDF_EXT:
                with pymupdf.open(str(p)) as src:
                    out.insert_pdf(src)
            else:
                with pymupdf.open("pdf", _image_to_pdf_bytes(p)) as src:
                    out.insert_pdf(src)
        return out


def _rtl_page_words(data: dict, clip: pymupdf.Rect) -> list[Word]:
    """Words of a page with Arabic, Persian or Hebrew text on it.

    How such text is ordered inside a PDF varies from one program to the next, so what
    counts here is where each character stands: characters touching each other form a
    word, are put in order from left to right and then turned into reading order.
    """
    runs: list[list[tuple]] = []  # neighbouring characters: (x0, x1, y0, y1, character)
    base: list[float] = []  # baseline of each run
    spaces: list[tuple[float, float]] = []  # (baseline, left edge) of every space
    for block in data.get("blocks", []):
        for line in block.get("lines", []):
            if abs(line.get("dir", (1.0, 0.0))[1]) > 0.3:  # vertical text
                continue
            fresh = True
            for ch in (c for span in line.get("spans", []) for c in span.get("chars", [])):
                if ch.get("synthetic"):
                    continue  # a space MuPDF put in, in its own idea of the order
                x0, y0, x1, y1 = ch["bbox"]
                y = ch["origin"][1]
                if ch["c"].isspace():
                    spaces.append((y, x0))
                    fresh = True
                    continue
                if x1 < clip.x0 or x0 > clip.x1 or y1 < clip.y0 or y0 > clip.y1:
                    continue
                near = 0.1 * (y1 - y0)
                if not fresh:
                    px0, px1 = runs[-1][-1][:2]
                    fresh = abs(y - base[-1]) > near or min(abs(x0 - px1), abs(x1 - px0)) > near
                if fresh:
                    runs.append([])
                    base.append(y)
                    fresh = False
                runs[-1].append((x0, x1, y0, y1, ch["c"]))

    # A number or a bracket inside a word interrupts the run: join runs that touch without a space.
    order = sorted(range(len(runs)), key=lambda i: (round(base[i], 1), min(c[0] for c in runs[i])))
    joined: list[list[tuple]] = []
    last = None
    for i in order:
        run = runs[i]
        if last is not None:
            edge = max(c[1] for c in joined[-1])
            near = 0.1 * (run[0][3] - run[0][2])
            touching = abs(base[i] - last) < near and abs(min(c[0] for c in run) - edge) < near
            if touching and not any(abs(y - last) < near and abs(x - edge) < near for y, x in spaces):
                joined[-1].extend(run)
                continue
        joined.append(list(run))
        last = base[i]

    words = []
    for run in joined:
        run.sort(key=lambda c: c[0] + c[1])
        page_order = "".join(c[4] for c in run)
        text = swap_direction(page_order)
        # Boundaries in reading order; they run from right to left where the letters do.
        edges = [c[0] for c in run] + [run[-1][1]]
        if text != page_order:
            edges.reverse()
        if len(edges) != len(text) + 1:
            edges = None  # a ligature counted as several letters: spread them evenly
        words.append(Word(text, run[0][0], min(c[2] for c in run), run[-1][1], max(c[3] for c in run), edges))
    return words


def page_words(page: pymupdf.Page) -> list[Word]:
    """Words of a page with per-character boundaries, taken from the PDF text layer."""
    words: list[Word] = []
    clip = page.rect
    data = page.get_text("rawdict", flags=_TEXT_FLAGS)
    if any(
        is_rtl(ch["c"])
        for block in data.get("blocks", []) for line in block.get("lines", [])
        for span in line.get("spans", []) for ch in span.get("chars", [])
    ):
        return _rtl_page_words(data, clip)
    for block in data.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            dx, dy = line.get("dir", (1.0, 0.0))
            if abs(dy) > 0.3 or dx < 0:  # skip vertical / upside-down text
                continue
            cur_text: list[str] = []
            cur_edges: list[float] = []
            box = [0.0, 0.0, 0.0, 0.0]

            def flush():
                if cur_text:
                    words.append(Word("".join(cur_text), box[0], box[1], box[2], box[3], list(cur_edges)))
                cur_text.clear()
                cur_edges.clear()

            for span in line.get("spans", []):
                for ch in span.get("chars", []):
                    c = ch["c"]
                    x0, y0, x1, y1 = ch["bbox"]
                    if c.isspace() or c == " ":
                        flush()
                        continue
                    if x1 < clip.x0 or x0 > clip.x1 or y1 < clip.y0 or y0 > clip.y1:
                        continue
                    if cur_text and x0 < cur_edges[-1] - 0.6 * max(y1 - y0, 1.0):
                        flush()  # text jumped backwards: a new run
                    elif cur_text and (is_ideographic(c) or is_ideographic(cur_text[-1])):
                        flush()  # Chinese and Japanese: every character is a word to the layout
                    if not cur_text:
                        box[:] = [x0, y0, x1, y1]
                        cur_edges.append(x0)
                    else:
                        box[1] = min(box[1], y0)
                        box[2] = max(box[2], x1)
                        box[3] = max(box[3], y1)
                    cur_text.append(c)
                    cur_edges.append(max(x1, cur_edges[-1]))
            flush()
    return words


def page_layout(page: pymupdf.Page) -> PageLayout:
    r = page.rect
    return analyze(page_words(page), r.width, r.height)
