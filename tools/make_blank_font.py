"""Make paraq/resources/fonts/ParaqBlank.ttf: an empty shape for every character.

The invisible text layer needs a font that knows each character it holds. No single free
font covers all scripts Tesseract reads, and since nothing of the layer is ever seen, a font
without any drawings does: one empty glyph per character of the Basic Multilingual Plane.

Usage: python tools/make_blank_font.py     (needs fonttools)
"""

from pathlib import Path

from fontTools.fontBuilder import FontBuilder
from fontTools.ttLib.tables._g_l_y_f import Glyph

TARGET = Path(__file__).resolve().parents[1] / "paraq" / "resources" / "fonts" / "ParaqBlank.ttf"
EM, WIDTH = 1000, 500


def main() -> None:
    # Everything except surrogates, private use and the last two non-characters.
    points = [c for c in range(0x20, 0xFFFE) if not 0xD800 <= c <= 0xF8FF]
    names = {c: f"u{c:04X}" for c in points}
    order = [".notdef", *names.values()]
    fb = FontBuilder(EM, isTTF=True)
    fb.setupGlyphOrder(order)
    fb.setupCharacterMap(names)
    empty = Glyph()
    fb.setupGlyf({n: empty for n in order})
    fb.setupHorizontalMetrics({n: (WIDTH, 0) for n in order})
    fb.setupHorizontalHeader(ascent=900, descent=-250)
    fb.setupNameTable({"familyName": "Paraq Blank", "styleName": "Regular", "psName": "ParaqBlank"})
    fb.setupOS2(sTypoAscender=900, sTypoDescender=-250, usWinAscent=900, usWinDescent=250)
    fb.setupPost(keepGlyphNames=False)
    fb.save(TARGET)
    print(f"{TARGET}: {len(points)} characters, {TARGET.stat().st_size / 1000:.0f} kB")


if __name__ == "__main__":
    main()
