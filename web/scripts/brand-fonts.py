# /// script
# requires-python = ">=3.12"
# dependencies = ["fonttools>=4.55", "brotli", "uharfbuzz>=0.40"]
# ///
"""Build the console's self-hosted fonts and the wordmark outline.

Run from the repo root with the two official OFL variable fonts from
github.com/google/fonts (ofl/archivo and ofl/martianmono) in SRC:

    uv run web/scripts/brand-fonts.py SRC

It writes web/public/fonts/*.woff2 (Latin and Latin Extended subsets of four
cuts), prints the fallback metrics that styles.scss uses so the swap does
not move text, and prints the wordmark's outline for brand-mark.ts.

Cuts (DESIGN.md, Typography):
  archivo-text      width 100, weight 400 to 700   UI text
  archivo-expanded  width 112 to 118, weight 800   headlines, wordmark
  archivo-condensed width 62, weight 700           headline figures
  martian-mono      width 87.5, weight 400 to 700  figures, tickers, stamps
"""

# ruff: noqa: T201 (a build script: it reports what it wrote)

from __future__ import annotations

import io
import sys
from pathlib import Path

import uharfbuzz as hb
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.subset import Options, Subsetter
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

OUT = Path(__file__).resolve().parents[1] / "public" / "fonts"

LATIN = (
    "U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+0304, U+0308,"
    " U+0329, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215, U+FEFF, U+FFFD"
)
LATIN_EXT = (
    "U+0100-02BA, U+02BD-02C5, U+02C7-02CC, U+02CE-02D7, U+02DD-02FF, U+0304, U+0308, U+0329,"
    " U+1D00-1DBF, U+1E00-1E9F, U+1EF2-1EFF, U+2020, U+20A0-20AB, U+20AD-20C0, U+2113,"
    " U+2C60-2C7F, U+A720-A7FF"
)
FEATURES = [
    "kern", "liga", "calt", "ccmp", "locl", "mark", "mkmk", "tnum", "lnum", "pnum",
    "zero", "case", "frac", "numr", "dnom", "sups", "subs", "cv01", "cv02",
]  # fmt: skip

CUTS = {
    "archivo-text": ("archivo", {"wdth": 100, "wght": (400, 700)}),
    "archivo-expanded": ("archivo", {"wdth": (112, 118), "wght": 800}),
    "archivo-condensed": ("archivo", {"wdth": 62, "wght": 700}),
    "martian-mono": ("martian", {"wdth": 87.5, "wght": (400, 700)}),
}

# Letters and digits in rough English frequency, for the fallback width match.
SAMPLE = "the tick placed four orders and one ticket waits for approval 0123456789"


def codepoints(ranges: str) -> list[int]:
    out: list[int] = []
    for part in ranges.split(","):
        part = part.strip().removeprefix("U+")
        lo, _, hi = part.partition("-")
        out.extend(range(int(lo, 16), int(hi or lo, 16) + 1))
    return out


def source(src: Path, family: str) -> Path:
    name = "Archivo[wdth,wght].ttf" if family == "archivo" else "MartianMono[wdth,wght].ttf"
    hits = [p for p in src.iterdir() if p.name.endswith(name)]
    if not hits:
        raise SystemExit(f"missing {name} in {src}")
    return hits[0]


def avg_width(font: TTFont, text: str) -> float:
    cmap = font.getBestCmap()
    hmtx = font["hmtx"]
    upm = font["head"].unitsPerEm
    widths = [hmtx[cmap[ord(c)]][0] for c in text if ord(c) in cmap]
    return sum(widths) / len(widths) / upm


def build(src: Path) -> dict[str, TTFont]:
    OUT.mkdir(parents=True, exist_ok=True)
    made: dict[str, TTFont] = {}
    for name, (family, axes) in CUTS.items():
        base = TTFont(source(src, family))
        inst = instancer.instantiateVariableFont(base, axes)
        made[name] = inst
        blob = io.BytesIO()
        inst.save(blob)
        for suffix, ranges in (("latin", LATIN), ("latin-ext", LATIN_EXT)):
            font = TTFont(io.BytesIO(blob.getvalue()))
            opts = Options()
            opts.flavor = "woff2"
            opts.layout_features = FEATURES
            opts.name_IDs = ["*"]
            opts.notdef_outline = True
            sub = Subsetter(opts)
            sub.populate(unicodes=codepoints(ranges))
            sub.subset(font)
            path = OUT / f"{name}-{suffix}.woff2"
            font.flavor = "woff2"
            font.save(path)
            print(f"{path.name:36} {path.stat().st_size / 1024:6.1f} kB")
    return made


def fallback(name: str, font: TTFont, local: Path, sample: str = SAMPLE) -> None:
    ref = TTFont(local)
    size_adjust = avg_width(font, sample) / avg_width(ref, sample)
    upm = font["head"].unitsPerEm
    hhea = font["hhea"]
    print(
        f"{name} vs {local.name}: size-adjust {size_adjust * 100:.1f}%;"
        f" ascent-override {hhea.ascent / upm / size_adjust * 100:.1f}%;"
        f" descent-override {-hhea.descent / upm / size_adjust * 100:.1f}%;"
        f" line-gap-override 0%"
    )


def wordmark(src: Path) -> None:
    """The wordmark "Stonks" in Archivo Expanded 800 (width 112) as one path.

    Prints the path (font units, y down, baseline at 0), its ink bounds and
    the two notch centres at the ends of the t crossbar (the Ticket's side
    notches, radius 38 units).
    """
    axes = {"wdth": 112, "wght": 800}
    face = hb.Face(source(src, "archivo").read_bytes())
    font = hb.Font(face)
    font.set_variations(axes)
    buf = hb.Buffer()
    buf.add_str("Stonks")
    buf.guess_segment_properties()
    hb.shape(font, buf, {"kern": True, "liga": False})
    tt = instancer.instantiateVariableFont(TTFont(source(src, "archivo")), axes)
    gs = tt.getGlyphSet()
    order = tt.getGlyphOrder()
    tracking = -35  # -0.035em, as the owner's sheet sets it

    def num(v: float) -> str:
        return f"{v:.1f}".rstrip("0").rstrip(".")

    pen = SVGPathPen(gs, ntos=num)
    bounds = BoundsPen(gs)
    x = 0
    for info, pos in zip(buf.glyph_infos, buf.glyph_positions, strict=True):
        name = order[info.codepoint]
        if name == "t":
            # Crossbar of t at this instance: x 23..406, y 405..527 (font units).
            print("notches", num(x + 23), num(x + 406), "y", -466)
        gs[name].draw(TransformPen(pen, (1, 0, 0, -1, x + pos.x_offset, 0)))
        gs[name].draw(TransformPen(bounds, (1, 0, 0, -1, x + pos.x_offset, 0)))
        x += pos.x_advance + tracking
    print("bounds", bounds.bounds)
    print("d", pen.getCommands())


def main() -> None:
    src = Path(sys.argv[1])
    made = build(src)
    win = Path("C:/Windows/Fonts")
    if win.exists():
        # Text at weight 400, the body weight (the cut's default is 600).
        text400 = instancer.instantiateVariableFont(
            TTFont(source(src, "archivo")), {"wdth": 100, "wght": 400}
        )
        fallback("archivo-text", text400, win / "arial.ttf")
        # Semibold and up have a bold local file of their own: Archivo has no
        # Greek, so the fallback draws every Greek word for good.
        text600 = instancer.instantiateVariableFont(
            TTFont(source(src, "archivo")), {"wdth": 100, "wght": 600}
        )
        fallback("archivo-text 600", text600, win / "arialbd.ttf")
        fallback("archivo-expanded", made["archivo-expanded"], win / "arialbd.ttf")
        fallback(
            "archivo-condensed", made["archivo-condensed"], win / "arialbd.ttf", "0123456789,."
        )
        fallback("martian-mono", made["martian-mono"], win / "consola.ttf")
    wordmark(src)


if __name__ == "__main__":
    main()
