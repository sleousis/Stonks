# /// script
# requires-python = ">=3.12"
# dependencies = ["fonttools>=4.55", "brotli", "uharfbuzz>=0.40"]
# ///
"""Draw the README's banner and flow diagram as SVG, light and dark.

Run from the repo root:

    uv run web/scripts/readme-art.py

It writes docs/assets/readme/{banner,flow}-{light,dark}.svg. Every word is
set from the console's own fonts (web/public/fonts) and drawn as outlines,
because an SVG shown through <img> on GitHub cannot load a web font.
Colours are the tokens in web/src/styles/_tokens.scss (DESIGN.md). Brass
appears once, on the LIVE stamp of the real-money row, and nowhere else.
"""

# ruff: noqa: T201 (a build script: it reports what it wrote)

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

import uharfbuzz as hb
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

ROOT = Path(__file__).resolve().parents[2]
FONTS = ROOT / "web" / "public" / "fonts"
OUT = ROOT / "docs" / "assets" / "readme"

# The brand drawings, from web/src/app/shared/ui/brand-mark.ts.
TICKET_PATH = (
    "M5 7H27A3 3 0 0 1 30 10V13A3 3 0 0 0 30 19V22A3 3 0 0 1 27 25H5A3 3 0 0 1 2 22V19"
    "A3 3 0 0 0 2 13V10A3 3 0 0 1 5 7Z"
)
RISING_LINE = "M7.5 20 12.5 15 16.5 18.5 24.5 11"
WORDMARK_NOTCHES = ((767, -466), (1150, -466))


def wordmark_path() -> str:
    """WORDMARK_PATH, read from brand-mark.ts so the two never drift."""
    src = (ROOT / "web/src/app/shared/ui/brand-mark.ts").read_text(encoding="utf-8")
    block = src.split("export const WORDMARK_PATH =", 1)[1].split(";", 1)[0]
    return "".join(part.split("'")[1] for part in block.split("+"))


THEMES = {
    "light": {
        "bg": "#f6f7f9",
        "edge": "#dfe2e8",
        "rule": "#dfe2e8",
        "rule_strong": "#0e1116",
        "control": "#838b97",
        "ink": "#0e1116",
        "ink2": "#3a414c",
        "muted": "#59616e",
        "accent": "#2a3ee0",
        "mark": "#2a3ee0",
        "chrome": "#0e1116",
        "chrome_rule": "#262c36",
        "chrome_ink": "#e8ebf0",
        "chrome_muted": "#9aa3b1",
        "chrome_accent": "#8d9bff",
    },
    "dark": {
        "bg": "#0f1218",
        "edge": "#272d39",
        "rule": "#272d39",
        "rule_strong": "#6b7482",
        "control": "#646d7c",
        "ink": "#e8ebf0",
        "ink2": "#c3c9d3",
        "muted": "#9aa3b1",
        "accent": "#8d9bff",
        "mark": "#4f61ff",
        "chrome": "#07080b",
        "chrome_rule": "#1d222b",
        "chrome_ink": "#e8ebf0",
        "chrome_muted": "#9aa3b1",
        "chrome_accent": "#8d9bff",
    },
}
# The LIVE stamp is the same in both themes: brass fill, dark brass ink.
BRASS_FILL = "#c9952f"
ON_BRASS = "#1a1405"


#: Glyph outlines used by the file being drawn, by id. Cleared per file.
DEFS: dict[str, str] = {}


@dataclass
class Face:
    key: str
    font: TTFont
    hb_font: hb.Font
    upem: int

    @classmethod
    def load(cls, key: str, name: str, axes: dict[str, float]) -> Face:
        font = TTFont(FONTS / f"{name}.woff2")
        font = instancer.instantiateVariableFont(font, axes)
        font.flavor = None
        buf = io.BytesIO()
        font.save(buf)
        data = buf.getvalue()
        font = TTFont(io.BytesIO(data))
        return cls(key, font, hb.Font(hb.Face(data)), font["head"].unitsPerEm)

    def shape(self, text: str, tracking: float = 0.0) -> list[tuple[str, float, float]]:
        buf = hb.Buffer()
        buf.add_str(text)
        buf.guess_segment_properties()
        hb.shape(self.hb_font, buf, {"kern": True, "liga": True, "tnum": True})
        order = self.font.getGlyphOrder()
        out, x = [], 0.0
        for info, pos in zip(buf.glyph_infos, buf.glyph_positions, strict=True):
            out.append((order[info.codepoint], x + pos.x_offset, float(pos.y_offset)))
            x += pos.x_advance + tracking * self.upem
        return out

    def width(self, text: str, size: float, tracking: float = 0.0) -> float:
        glyphs = self.shape(text, tracking)
        if not glyphs:
            return 0.0
        last = glyphs[-1]
        adv = self.font["hmtx"][last[0]][0]
        return (last[1] + adv) * size / self.upem

    def uses(
        self,
        text: str,
        size: float,
        x: float,
        y: float,
        tracking: float = 0.0,
        anchor: str = "start",
    ) -> str:
        """The text as <use> elements pointing at glyph outlines in DEFS, so a
        glyph's outline is written once per file however often it appears."""
        w = self.width(text, size, tracking)
        if anchor == "middle":
            x -= w / 2
        elif anchor == "end":
            x -= w
        s = size / self.upem
        glyphset = self.font.getGlyphSet()
        out = []
        for name, gx, gy in self.shape(text, tracking):
            gid = f"{self.key}-{name}"
            if gid not in DEFS:
                pen = SVGPathPen(glyphset, ntos=_num)
                glyphset[name].draw(pen)
                DEFS[gid] = pen.getCommands()
            if not DEFS[gid]:
                continue  # a space
            out.append(
                f'<use href="#{gid}" transform="matrix({_num4(s)} 0 0 {_num4(-s)}'
                f' {_num(x + gx * s)} {_num(y - gy * s)})"/>'
            )
        return "".join(out)

    def wrap(self, text: str, size: float, max_width: float) -> list[str]:
        lines, line = [], ""
        for word in text.split():
            trial = f"{line} {word}".strip()
            if line and self.width(trial, size) > max_width:
                lines.append(line)
                line = word
            else:
                line = trial
        return [*lines, line] if line else lines


def _num4(v: float) -> str:
    return f"{v:.5f}".rstrip("0").rstrip(".")


def _num(v: float) -> str:
    text = f"{v:.1f}"
    return text[:-2] if text.endswith(".0") else text


def load_faces() -> dict[str, Face]:
    return {
        "display": Face.load("d", "archivo-expanded-latin", {"wdth": 112}),
        "text": Face.load("t", "archivo-text-latin", {"wght": 400}),
        "text_strong": Face.load("s", "archivo-text-latin", {"wght": 600}),
        "mono": Face.load("m", "martian-mono-latin", {"wght": 600}),
    }


def text_el(face: Face, text: str, size: float, x: float, y: float, fill: str, **kw) -> str:
    return f'<g fill="{fill}">{face.uses(text, size, x, y, **kw)}</g>'


def stamp(
    faces: dict[str, Face], label: str, x: float, y: float, kind: str, t: dict[str, str]
) -> tuple[str, float]:
    """A mode stamp, left edge at x, vertical centre at y. Returns (svg, width).
    Kinds: paper (dashed, secondary ink), live (brass), neutral (muted, solid
    edge), chrome-paper (the dashed stamp on the ink rail)."""
    size, track, pad_x, h = 15.0, 0.12, 9.0, 26.0
    mono = faces["mono"]
    w = mono.width(label, size, track) - track * size + 2 * pad_x
    top = y - h / 2
    base = y + size * 0.36
    if kind == "live":
        box = f'<rect x="{x}" y="{top}" width="{w:.1f}" height="{h}" rx="3" fill="{BRASS_FILL}"/>'
        ink = ON_BRASS
    else:
        edge = {
            "paper": t["ink2"],
            "neutral": t["muted"],
            "chrome-paper": t["chrome_muted"],
        }[kind]
        ink = {"paper": t["ink2"], "neutral": t["muted"], "chrome-paper": t["chrome_ink"]}[kind]
        dash = ' stroke-dasharray="4 3"' if kind in ("paper", "chrome-paper") else ""
        box = (
            f'<rect x="{x + 0.75}" y="{top + 0.75}" width="{w - 1.5:.1f}" height="{h - 1.5}"'
            f' rx="3" fill="none" stroke="{edge}" stroke-width="1.5"{dash}/>'
        )
    return box + text_el(mono, label, size, x + pad_x, base, ink, tracking=track), w


def lockup(t: dict[str, str], word_fill: str, scale: float, x: float, y: float, sid: str) -> str:
    """The brand lockup (BrandLockup in brand-mark.ts): viewBox 2 8 144 24,
    drawn with its top-left at (x, y) and `scale` units per lockup unit."""
    word = wordmark_path()
    notches = "".join(
        f'<circle cx="{cx}" cy="{cy}" r="38" fill="#000"/>' for cx, cy in WORDMARK_NOTCHES
    )
    return (
        f'<g transform="translate({x - 2 * scale:.2f} {y - 8 * scale:.2f}) scale({scale})">'
        f'<mask id="{sid}-m" maskUnits="userSpaceOnUse" x="0" y="0" width="40" height="40">'
        '<rect width="40" height="40" fill="#fff"/>'
        f'<path d="{RISING_LINE}" transform="scale(1.25)" fill="none" stroke="#000"'
        ' stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></mask>'
        f'<path d="{TICKET_PATH}" transform="scale(1.25)" fill="{t["mark"]}" mask="url(#{sid}-m)"/>'
        f'<mask id="{sid}-w" maskUnits="userSpaceOnUse" x="40" y="0" width="120" height="40">'
        '<rect x="40" y="0" width="120" height="40" fill="#fff"/>'
        f'<g transform="translate(48 29.5) scale(0.0268) translate(-47 0)">{notches}</g></mask>'
        f'<g mask="url(#{sid}-w)"><path d="{word}" fill="{word_fill}"'
        ' transform="translate(48 29.5) scale(0.0268) translate(-47 0)"/></g>'
        "</g>"
    )


BANNER_TITLE = "Stonks. Research, test and trade strategies on your own server."


def banner(faces: dict[str, Face], theme: str) -> str:
    t = THEMES[theme]
    w, h, rail = 1280, 360, 84
    rail_top = h - rail
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}"'
        ' role="img" aria-labelledby="t">',
        f'<title id="t">{BANNER_TITLE}</title>',
        f'<clipPath id="sheet"><rect width="{w}" height="{h}" rx="12"/></clipPath>',
        '<g clip-path="url(#sheet)">',
        f'<rect width="{w}" height="{h}" fill="{t["bg"]}"/>',
        f'<rect y="{rail_top}" width="{w}" height="{rail}" fill="{t["chrome"]}"/>',
    ]
    # The lockup, centred: 144 by 24 lockup units.
    scale = 3.7
    lw = 144 * scale
    parts.append(lockup(t, t["ink"], scale, (w - lw) / 2, 58, f"b{theme}"))
    # The promise.
    parts.append(
        text_el(
            faces["text"],
            "Research, test and trade strategies on your own server.",
            33,
            w / 2,
            216,
            t["ink2"],
            anchor="middle",
        )
    )
    # The session rail: a PAPER stamp, then the trading day spine.
    cy = rail_top + rail / 2 + 6
    st, sw = stamp(faces, "PAPER", 72, cy, "chrome-paper", t)
    parts.append(st)
    x0, x1 = 72 + sw + 48, w - 72
    span = x1 - x0
    # Pre-open 04:00, open 09:30, close 16:00, next run 22:00: positions on an
    # 18-hour day. "Now" sits early in the afternoon.
    stops = [("Pre-open", 0.0), ("Open", 5.5 / 18), ("Close", 12 / 18), ("Next run", 1.0)]
    now = 9.0 / 18
    track_y = cy + 8
    parts.append(
        f'<line x1="{x0}" y1="{track_y}" x2="{x1}" y2="{track_y}" stroke="{t["chrome_rule"]}"'
        ' stroke-width="4" stroke-linecap="round"/>'
    )
    parts.append(
        f'<line x1="{x0}" y1="{track_y}" x2="{x0 + span * now:.1f}" y2="{track_y}"'
        f' stroke="{t["chrome_accent"]}" stroke-width="4" stroke-linecap="round"/>'
    )
    label_face = faces["text"]
    for name, at in stops:
        x = x0 + span * at
        done = at <= now
        parts.append(
            f'<line x1="{x:.1f}" y1="{track_y - 7}" x2="{x:.1f}" y2="{track_y + 7}"'
            f' stroke="{t["chrome_accent"] if done else t["chrome_muted"]}" stroke-width="2"/>'
        )
        anchor = "start" if at == 0 else "end" if at == 1 else "middle"
        parts.append(
            text_el(label_face, name, 17, x, track_y - 17, t["chrome_muted"], anchor=anchor)
        )
    nx = x0 + span * now
    parts.append(
        f'<circle cx="{nx:.1f}" cy="{track_y}" r="9" fill="{t["chrome"]}"'
        f' stroke="{t["chrome_accent"]}" stroke-width="3"/>'
        f'<circle cx="{nx:.1f}" cy="{track_y}" r="3.5" fill="{t["chrome_accent"]}"/>'
    )
    parts.append(
        text_el(faces["text_strong"], "Now", 17, nx, track_y - 17, t["chrome_ink"], anchor="middle")
    )
    parts.append("</g>")
    parts.append(
        f'<rect x="0.5" y="0.5" width="{w - 1}" height="{h - 1}" rx="11.5" fill="none"'
        f' stroke="{t["edge"]}"/>'
    )
    parts.append("</svg>")
    return "".join(parts)


FLOW_TITLE = (
    "How Stonks works. Data goes into a local lake. The Lab tunes a strategy and tests it"
    " against the survival suite. The registry holds strategies on trial, approved or retired."
    " The daily trading run turns signals into orders through risk checks. Each portfolio"
    " follows strategies as alerts only, paper, approve each trade or automatic. Signals go"
    " to Telegram, Web Push or email, paper trades to the simulated broker, and real money"
    " to a broker only after the live stage gates."
)

STATIONS = [
    ("Data", "Prices, fundamentals and macro in a local lake"),
    ("Lab", "Tune, then test against the survival suite"),
    ("Registry", "On trial, approved or retired"),
    ("Trading run", "Signals, risk checks and orders, once a day"),
    ("Portfolios", "Alerts only, paper, approve each trade or automatic"),
]

OUTPUTS = [
    ("neutral", "ALERTS", "Signals on Telegram, Web Push or email"),
    ("paper", "PAPER", "The simulated broker. No account needed."),
    ("live", "LIVE", "Real money at your broker, after the stage gates"),
]

CHECKS = [
    "Halts and a kill switch",
    "Risk rules on every portfolio",
    "Broker reconcile checks",
]


def flow(faces: dict[str, Face], theme: str) -> str:
    t = THEMES[theme]
    w, h = 1200, 516
    left, right = 24, 1176
    col = (right - left) / len(STATIONS)
    gap = 30
    title_y, rule_y, desc_y, lead = 64, 84, 124, 30
    title_size, desc_size = 25, 21
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}"'
        ' role="img" aria-labelledby="t">',
        f'<title id="t">{FLOW_TITLE}</title>',
    ]
    disp, text = faces["display"], faces["text"]
    for i, (name, desc) in enumerate(STATIONS):
        x = left + i * col
        cw = col - gap
        size = title_size
        while disp.width(name, size) > cw and size > 18:
            size -= 1
        parts.append(text_el(disp, name, size, x, title_y, t["ink"]))
        now = name == "Trading run"
        parts.append(
            f'<rect x="{x:.1f}" y="{rule_y - 1}" width="{cw:.1f}" height="2"'
            f' fill="{t["accent"] if now else t["rule_strong"]}"/>'
        )
        if now:
            parts.append(f'<circle cx="{x + 5:.1f}" cy="{rule_y}" r="6" fill="{t["accent"]}"/>')
        for j, line in enumerate(text.wrap(desc, desc_size, cw)):
            parts.append(text_el(text, line, desc_size, x, desc_y + j * lead, t["muted"]))
        if i < len(STATIONS) - 1:
            ax = x + cw + gap / 2
            parts.append(
                f'<path d="M{ax - 5:.1f} {rule_y - 7}l7 7-7 7" fill="none" stroke="{t["control"]}"'
                ' stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>'
            )
    # From Portfolios down into "Where it goes".
    out_x = left + 2 * col
    out_w = right - out_x
    sec_title_y, sec_rule_y = 300, 320
    port_x = left + 4 * col + 5
    parts.append(
        f'<path d="M{port_x:.1f} 228V{sec_title_y - 34}" fill="none" stroke="{t["control"]}"'
        ' stroke-width="2"/>'
        f'<path d="M{port_x - 7:.1f} {sec_title_y - 41}l7 7 7-7" fill="none"'
        f' stroke="{t["control"]}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>'
    )
    for x0, width, title in (
        (out_x, out_w, "Where it goes"),
        (left, out_x - left - gap, "Before every order"),
    ):
        parts.append(text_el(disp, title, 22, x0, sec_title_y, t["ink"]))
        parts.append(
            f'<rect x="{x0:.1f}" y="{sec_rule_y - 1}" width="{width:.1f}" height="2"'
            f' fill="{t["rule_strong"]}"/>'
        )
    row_h = 66
    stamp_col = 112
    for i, (kind, label, line) in enumerate(OUTPUTS):
        cy = sec_rule_y + row_h * i + row_h / 2
        st, _ = stamp(faces, label, out_x, cy, kind, t)
        parts.append(st)
        parts.append(text_el(text, line, desc_size, out_x + stamp_col, cy + 7, t["ink2"]))
        if i < len(OUTPUTS) - 1:
            ry = sec_rule_y + row_h * (i + 1)
            parts.append(
                f'<rect x="{out_x:.1f}" y="{ry}" width="{out_w:.1f}" height="1" fill="{t["rule"]}"/>'
            )
    chk_w = out_x - left - gap
    for i, line in enumerate(CHECKS):
        cy = sec_rule_y + row_h * i + row_h / 2
        parts.append(text_el(text, line, desc_size, left, cy + 7, t["ink2"]))
        if i < len(CHECKS) - 1:
            ry = sec_rule_y + row_h * (i + 1)
            parts.append(
                f'<rect x="{left}" y="{ry}" width="{chk_w:.1f}" height="1" fill="{t["rule"]}"/>'
            )
    parts.append("</svg>")
    return "".join(parts)


def main() -> None:
    faces = load_faces()
    OUT.mkdir(parents=True, exist_ok=True)
    for theme in THEMES:
        for name, draw in (("banner", banner), ("flow", flow)):
            DEFS.clear()
            body = draw(faces, theme)
            defs = "".join(f'<path id="{k}" d="{d}"/>' for k, d in DEFS.items())
            head, rest = body.split("</title>", 1)
            path = OUT / f"{name}-{theme}.svg"
            path.write_text(f"{head}</title><defs>{defs}</defs>{rest}\n", encoding="utf-8")
            print(f"{path.relative_to(ROOT)}: {path.stat().st_size / 1024:.1f} KB")


if __name__ == "__main__":
    main()
