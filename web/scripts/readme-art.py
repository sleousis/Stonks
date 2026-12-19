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
    faces: dict[str, Face],
    label: str,
    x: float,
    y: float,
    kind: str,
    t: dict[str, str],
    size: float = 15.0,
) -> tuple[str, float]:
    """A mode stamp, left edge at x, vertical centre at y. Returns (svg, width).
    Kinds: paper (dashed, secondary ink), live (brass), neutral (muted, solid
    edge)."""
    track = 0.12
    pad_x, h = size * 0.6, size * 1.75
    mono = faces["mono"]
    w = mono.width(label, size, track) - track * size + 2 * pad_x
    top = y - h / 2
    base = y + size * 0.36
    if kind == "live":
        box = f'<rect x="{x}" y="{top:.1f}" width="{w:.1f}" height="{h:.1f}" rx="3" fill="{BRASS_FILL}"/>'
        ink = ON_BRASS
    else:
        edge = {"paper": t["ink2"], "neutral": t["muted"]}[kind]
        ink = edge
        dash = ' stroke-dasharray="5 4"' if kind == "paper" else ""
        box = (
            f'<rect x="{x + 0.75}" y="{top + 0.75:.1f}" width="{w - 1.5:.1f}" height="{h - 1.5:.1f}"'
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
        # The mask goes on a plain group: on the scaled path itself, its
        # userSpaceOnUse coordinates would be scaled a second time.
        f'<g mask="url(#{sid}-m)"><path d="{TICKET_PATH}" transform="scale(1.25)"'
        f' fill="{t["mark"]}"/></g>'
        f'<mask id="{sid}-w" maskUnits="userSpaceOnUse" x="40" y="0" width="120" height="40">'
        '<rect x="40" y="0" width="120" height="40" fill="#fff"/>'
        f'<g transform="translate(48 29.5) scale(0.0268) translate(-47 0)">{notches}</g></mask>'
        f'<g mask="url(#{sid}-w)"><path d="{word}" fill="{word_fill}"'
        ' transform="translate(48 29.5) scale(0.0268) translate(-47 0)"/></g>'
        "</g>"
    )


BANNER_TITLE = "Stonks. Research, test and trade strategies on your own server."


def banner(faces: dict[str, Face], theme: str) -> str:
    """The lockup and the promise above the session rail: the trading day
    spine from pre-open to the next run, with "now" early in the afternoon.
    Sized for the README column: the promise stays about 13 px on a phone
    and the rail labels at least 13 px at 830 px wide."""
    t = THEMES[theme]
    w, h, rail = 1040, 340, 84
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
    scale = 3.0
    lw = 144 * scale
    parts.append(lockup(t, t["ink"], scale, (w - lw) / 2, 44, f"b{theme}"))
    parts.append(
        text_el(
            faces["text"],
            "Research, test and trade strategies on your own server.",
            38,
            w / 2,
            190,
            t["ink2"],
            anchor="middle",
        )
    )
    # Pre-open 04:00, open 09:30, close 16:00, next run 22:00 on an 18-hour day.
    x0, x1 = 56, w - 56
    span = x1 - x0
    stops = [("Pre-open", 0.0), ("Open", 5.5 / 18), ("Close", 12 / 18), ("Next run", 1.0)]
    now = 9.0 / 18
    track_y = rail_top + 56
    label_y = track_y - 20
    mono, size = faces["mono"], 18
    parts.append(
        f'<line x1="{x0}" y1="{track_y}" x2="{x1}" y2="{track_y}" stroke="{t["chrome_rule"]}"'
        ' stroke-width="4" stroke-linecap="round"/>'
        f'<line x1="{x0}" y1="{track_y}" x2="{x0 + span * now:.1f}" y2="{track_y}"'
        f' stroke="{t["chrome_accent"]}" stroke-width="4" stroke-linecap="round"/>'
    )
    for name, at in stops:
        x = x0 + span * at
        done = at <= now
        parts.append(
            f'<line x1="{x:.1f}" y1="{track_y - 7}" x2="{x:.1f}" y2="{track_y + 7}"'
            f' stroke="{t["chrome_accent"] if done else t["chrome_muted"]}" stroke-width="2"/>'
        )
        anchor = "start" if at == 0 else "end" if at == 1 else "middle"
        parts.append(text_el(mono, name, size, x, label_y, t["chrome_muted"], anchor=anchor))
    nx = x0 + span * now
    parts.append(
        f'<circle cx="{nx:.1f}" cy="{track_y}" r="9" fill="{t["chrome"]}"'
        f' stroke="{t["chrome_accent"]}" stroke-width="3"/>'
        f'<circle cx="{nx:.1f}" cy="{track_y}" r="3.5" fill="{t["chrome_accent"]}"/>'
    )
    parts.append(text_el(mono, "Now", size, nx, label_y, t["chrome_ink"], anchor="middle"))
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
    " The daily trading run turns signals into orders. Before any order reaches a portfolio,"
    " halts, a kill switch, risk rules and broker reconcile checks look at it. Each portfolio"
    " follows strategies as alerts only, paper, approve each trade or automatic. Signals go"
    " to Telegram, Web Push or email, paper trades to the simulated broker, and real money"
    " to a broker only after the live stage gates."
)

#: Two rows of three. The safety checks sit on the path between the trading
#: run and the portfolios, because they look at every order.
ROWS = [
    [
        ("Data", "Prices, fundamentals and macro in a local lake"),
        ("Lab", "Tune, then test against the survival suite"),
        ("Registry", "On trial, approved or retired"),
    ],
    [
        ("Trading run", "Signals into orders, once a day"),
        ("Safety", "Halts, a kill switch, risk rules and broker reconcile checks on every order"),
        ("Portfolios", "Alerts only, paper, approve each trade or automatic"),
    ],
]

OUTPUTS = [
    ("neutral", "ALERTS", "Signals on Telegram, Web Push or email"),
    ("paper", "PAPER", "The simulated broker. No account needed."),
    ("live", "LIVE", "Real money at your broker, after the stage gates"),
]


def flow(faces: dict[str, Face], theme: str) -> str:
    """800 wide so body text holds about 11 px on a phone (358 px column)
    and 25 px on a desktop README column."""
    t = THEMES[theme]
    w = 800
    left, right = 16, 784
    gap = 34
    col = (right - left + gap) / 3
    cw = col - gap
    title_size, desc_size, lead = 28, 25, 33
    disp, text = faces["display"], faces["text"]
    body: list[str] = []

    def arrow_down(x: float, y0: float, y1: float) -> str:
        return (
            f'<path d="M{x:.1f} {y0:.1f}V{y1:.1f}" fill="none" stroke="{t["control"]}"'
            ' stroke-width="2"/>'
            f'<path d="M{x - 7:.1f} {y1 - 7:.1f}l7 7 7-7" fill="none" stroke="{t["control"]}"'
            ' stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>'
        )

    def row(stations: list[tuple[str, str]], title_y: float) -> float:
        rule_y, desc_y = title_y + 20, title_y + 62
        bottom = rule_y
        for i, (name, desc) in enumerate(stations):
            x = left + i * col
            size = title_size
            while disp.width(name, size) > cw and size > 22:
                size -= 1
            body.append(text_el(disp, name, size, x, title_y, t["ink"]))
            now = name == "Trading run"
            body.append(
                f'<rect x="{x:.1f}" y="{rule_y - 1}" width="{cw:.1f}" height="2"'
                f' fill="{t["accent"] if now else t["rule_strong"]}"/>'
            )
            if now:
                body.append(f'<circle cx="{x + 5:.1f}" cy="{rule_y}" r="6" fill="{t["accent"]}"/>')
            lines = text.wrap(desc, desc_size, cw)
            for j, line in enumerate(lines):
                body.append(text_el(text, line, desc_size, x, desc_y + j * lead, t["muted"]))
            bottom = max(bottom, desc_y + (len(lines) - 1) * lead)
            if i < len(stations) - 1:
                ax = x + cw + gap / 2
                body.append(
                    f'<path d="M{ax - 5:.1f} {rule_y - 7}l7 7-7 7" fill="none"'
                    f' stroke="{t["control"]}" stroke-width="2" stroke-linecap="round"'
                    ' stroke-linejoin="round"/>'
                )
        return bottom

    # Row one, then a return line from under the Registry to the trading run.
    bottom = row(ROWS[0], 44)
    turn_y = bottom + 34
    second_title = turn_y + 70
    reg_x = left + 2 * col + 5
    body.append(
        f'<path d="M{reg_x:.1f} {bottom + 16:.1f}V{turn_y:.1f}H{left + 5:.1f}V{second_title - 40:.1f}"'
        f' fill="none" stroke="{t["control"]}" stroke-width="2" stroke-linejoin="round"/>'
        f'<path d="M{left - 2:.1f} {second_title - 47:.1f}l7 7 7-7" fill="none"'
        f' stroke="{t["control"]}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>'
    )
    bottom = row(ROWS[1], second_title)
    # From Portfolios down into "Where it goes".
    port_x = left + 2 * col + 5
    port_bottom = second_title + 62 + 2 * lead
    sec_title_y = bottom + 84
    body.append(arrow_down(port_x, port_bottom + 16, sec_title_y - 34))
    sec_rule_y = sec_title_y + 20
    body.append(text_el(disp, "Where it goes", title_size, left, sec_title_y, t["ink"]))
    body.append(
        f'<rect x="{left}" y="{sec_rule_y - 1}" width="{right - left}" height="2"'
        f' fill="{t["rule_strong"]}"/>'
    )
    row_h, stamp_col = 72, 148
    for i, (kind, label, line) in enumerate(OUTPUTS):
        cy = sec_rule_y + row_h * i + row_h / 2
        st, _ = stamp(faces, label, left, cy, kind, t, size=21)
        body.append(st)
        body.append(text_el(text, line, desc_size, left + stamp_col, cy + 9, t["ink2"]))
        if i < len(OUTPUTS) - 1:
            ry = sec_rule_y + row_h * (i + 1)
            body.append(
                f'<rect x="{left}" y="{ry}" width="{right - left}" height="1" fill="{t["rule"]}"/>'
            )
    h = round(sec_rule_y + row_h * len(OUTPUTS) + 8)
    head = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}"'
        ' role="img" aria-labelledby="t">',
        f'<title id="t">{FLOW_TITLE}</title>',
    ]
    return "".join([*head, *body, "</svg>"])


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
