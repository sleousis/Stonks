"""HTML for the sample tour. Pure functions from the sample to strings:
no file access, no clock, no network. Every value is escaped."""

from __future__ import annotations

from collections.abc import Sequence
from html import escape

from stonks.tour.sample import TapeRow, TourSample
from stonks.tour.words import Lang, word

#: No script, no connection, no form, no frame. Inline style only, and
#: fonts from the tour's own folder.
CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; font-src 'self'; img-src 'none'; "
    "base-uri 'none'; form-action 'none'"
)

#: Page file, its title key, in menu order.
PAGES: tuple[tuple[str, str], ...] = (
    ("index.html", "page_index"),
    ("portfolio.html", "page_portfolio"),
    ("strategies.html", "page_strategies"),
    ("lab.html", "page_lab"),
)

MINUS = "\u2212"

_STYLE = """
:root{color-scheme:light;--bg:#f6f7f9;--sunk:#eceef2;--raise:#fff;--rule:#dfe2e8;--rule-strong:#0e1116;
--ink:#0e1116;--ink-2:#3a414c;--muted:#59616e;--accent:#2a3ee0;--chart-fill:rgb(42 62 224 / 10%);
--up:#0a7a52;--down:#c22d2d;--chrome:#0e1116;--chrome-ink:#e8ebf0;--chrome-muted:#9aa3b1;
--chrome-rule:#262c36;--chrome-accent:#8d9bff;
--font-sans:'Archivo',system-ui,-apple-system,'Segoe UI',sans-serif;
--font-display:'Archivo Expanded','Archivo',system-ui,sans-serif;
--font-figure:'Archivo Condensed','Archivo',system-ui,sans-serif;
--font-mono:'Martian Mono',ui-monospace,'Cascadia Mono',Consolas,monospace}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;--bg:#0f1218;--sunk:#141821;--raise:#191e28;
--rule:#272d39;--rule-strong:#6b7482;--ink:#e8ebf0;--ink-2:#c3c9d3;--muted:#9aa3b1;--accent:#8d9bff;
--chart-fill:rgb(141 155 255 / 16%);--up:#3fd29a;--down:#ff7272;--chrome:#07080b;--chrome-rule:#1d222b}}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:400 15px/1.5 var(--font-sans);
font-variant-numeric:tabular-nums}
::selection{background:var(--accent);color:var(--bg)}
a{color:inherit;text-underline-offset:3px}
a:focus-visible{outline:2px solid var(--accent);outline-offset:2px;border-radius:2px}
.skip{position:absolute;left:8px;top:-48px;padding:8px 12px;background:var(--raise);color:var(--ink);
border:1px solid var(--rule-strong);border-radius:6px}
.skip:focus{top:8px}
.chrome{background:var(--chrome);color:var(--chrome-ink);display:flex;flex-wrap:wrap;align-items:center;
gap:8px 20px;padding:10px 16px;border-bottom:1px solid var(--chrome-rule)}
.mark{font:800 18px/1 var(--font-display);font-stretch:115%;letter-spacing:-.02em}
.chrome nav{display:flex;flex-wrap:wrap;gap:4px;margin-right:auto}
.chrome nav a{color:var(--chrome-muted);text-decoration:none;padding:10px 10px;border-radius:6px;
min-height:44px;display:inline-flex;align-items:center}
.chrome nav a:hover{color:var(--chrome-ink);background:rgb(255 255 255 / 6%)}
.chrome nav a[aria-current=page]{color:var(--chrome-ink);box-shadow:inset 0 -2px 0 var(--chrome-accent);
border-radius:0}
.chrome a:focus-visible{outline-color:var(--chrome-accent)}
.lang{color:var(--chrome-muted);min-height:44px;display:inline-flex;align-items:center}
.stamp{display:inline-block;padding:3px 6px 2px;border:1px dashed var(--ink-2);border-radius:3px;
color:var(--ink-2);font:600 11px/1 var(--font-mono);letter-spacing:.12em;text-transform:uppercase;
white-space:nowrap;vertical-align:middle}
.stamp-sample{border:1px solid var(--chrome-ink);background:var(--chrome-ink);color:var(--chrome)}
.banner{margin:0;padding:10px 16px;background:var(--sunk);border-bottom:1px solid var(--rule);
color:var(--ink-2);font-size:14px}
.banner p{max-width:72ch;margin:0 max(0px,calc((100% - 1088px)/2))}
main{max-width:1120px;margin:0 auto;padding:32px 16px 48px}
.head{display:flex;flex-wrap:wrap;align-items:center;gap:8px 14px}
h1{margin:0;font:800 clamp(1.75rem,1.2rem + 2vw,2.125rem)/1.15 var(--font-display);font-stretch:115%;
letter-spacing:-.02em;text-wrap:balance}
h2{margin:40px 0 12px;font:650 17px/1.15 var(--font-sans);letter-spacing:-.01em}
.lead{margin:10px 0 0;max-width:68ch;color:var(--ink-2)}
.meta{margin:6px 0 0;color:var(--muted);font-size:14px}
.strip{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));margin:28px 0 0;
border-top:2px solid var(--rule-strong);border-bottom:1px solid var(--rule)}
.cell{padding:14px 16px 14px 0}
.cell+.cell{padding-left:16px;border-left:1px solid var(--rule)}
.cell dt{color:var(--muted);font-size:13px}
.cell dd{margin:4px 0 0;font:500 17px/1.2 var(--font-mono)}
.cell.lead-figure dd{font:700 46px/1 var(--font-figure);letter-spacing:-.01em}
.cur{font:500 13px/1 var(--font-sans);color:var(--muted);vertical-align:top;margin-right:4px}
.up{color:var(--up)}.down{color:var(--down)}
.wrap{overflow-x:auto;border-top:1px solid var(--rule-strong)}
table{border-collapse:collapse;width:100%;min-width:560px}
caption{text-align:left}
th,td{text-align:left;padding:10px 12px 10px 0;border-bottom:1px solid var(--rule);vertical-align:top}
th{color:var(--muted);font-weight:500;font-size:13px}
td.num,th.r{text-align:right;padding-right:0;padding-left:12px}
.num,.ticker,.time{font-family:var(--font-mono);font-size:.92em}
.ticker{font-weight:600}
.about{display:block;color:var(--muted);font-size:14px;margin-top:2px}
.tag{display:inline-block;padding:1px 8px;border:1px solid var(--rule);border-radius:4px;font-size:13px;
white-space:nowrap}
.tag.buy{color:var(--up);border-color:currentcolor}
.tag.sell{color:var(--down);border-color:currentcolor}
.tag.passed{color:var(--up);border-color:currentcolor}
.tag.failed{color:var(--down);border-color:currentcolor}
.chart{display:block;width:100%;height:180px;margin:0;border-bottom:1px solid var(--rule)}
.chart .area{fill:var(--chart-fill)}
.chart .line{fill:none;stroke:var(--accent);stroke-width:2;vector-effect:non-scaling-stroke}
.axis{display:flex;justify-content:space-between;color:var(--muted);font:400 12px/1.4 var(--font-mono);
margin-top:6px}
.ladder{list-style:none;display:flex;flex-wrap:wrap;gap:8px;margin:24px 0 0;padding:0}
.ladder li{padding:6px 12px;border:1px solid var(--rule);border-radius:999px;font-size:14px}
.ladder li+li::before{content:"";display:inline-block;width:6px;height:6px;margin-right:10px;
border-top:1.5px solid var(--muted);border-right:1.5px solid var(--muted);transform:rotate(45deg);
vertical-align:2px}
.verdict{margin:0;max-width:68ch;padding:14px 16px;border:1px solid var(--rule-strong);border-radius:10px;
background:var(--raise)}
footer{max-width:1120px;margin:0 auto;padding:16px 16px 40px;border-top:1px solid var(--rule);
color:var(--muted);font-size:13px}
footer p{margin:0 0 4px;max-width:72ch}
@media (max-width:900px){.strip{grid-template-columns:repeat(3,1fr)}
.cell.lead-figure{grid-column:1/-1;border-bottom:1px solid var(--rule)}.cell+.cell{border-left:0;padding-left:0}}
@media (max-width:600px){.strip{grid-template-columns:1fr 1fr}.cell.lead-figure dd{font-size:40px}
main{padding-top:24px}.chrome nav{order:3;width:100%;margin-right:0}.lang{margin-left:auto}
.chrome nav a{padding:10px 8px}
.wrap{overflow:visible}table{min-width:0}thead{position:absolute;width:1px;height:1px;overflow:hidden;
clip-path:inset(50%)}tr{display:block;padding:10px 0;border-bottom:1px solid var(--rule)}
td{display:flex;justify-content:space-between;gap:16px;padding:4px 0;border:0;text-align:right}
td.num{padding-left:0}td::before{content:attr(data-label);color:var(--muted);font:400 13px/1.5 var(--font-sans);
text-align:left;flex:none}td:first-child{display:block;text-align:left;padding-bottom:6px}
td:first-child::before{content:none}}
@media (forced-colors:active){.stamp,.stamp-sample{border:1px solid CanvasText;color:CanvasText;
background:Canvas}}
"""

#: The brand faces the tour can use, by file. Archivo has no Greek, so
#: Greek letters fall back to the system face, as in the console.
FONT_FACES: tuple[tuple[str, str, str], ...] = (
    ("Archivo", "archivo-text-latin.woff2", "font-weight:400 700"),
    ("Archivo Expanded", "archivo-expanded-latin.woff2", "font-weight:800;font-stretch:112% 118%"),
    ("Archivo Condensed", "archivo-condensed-latin.woff2", "font-weight:700"),
    ("Martian Mono", "martian-mono-latin.woff2", "font-weight:400 700"),
)


def font_css(files: Sequence[str], prefix: str) -> str:
    """``@font-face`` rules for the font files that were copied."""
    rules = []
    for family, file, extra in FONT_FACES:
        if file in files:
            rules.append(
                f"@font-face{{font-family:'{family}';font-style:normal;font-display:swap;{extra};"
                f"src:url('{prefix}fonts/{file}') format('woff2')}}"
            )
    return "\n".join(rules)


def _num(value: float, lang: Lang, digits: int = 2) -> str:
    text = f"{abs(value):,.{digits}f}"
    if lang == "el":
        text = text.replace(",", "\0").replace(".", ",").replace("\0", ".")
    return (MINUS if value < 0 else "") + text


def _signed(value: float, lang: Lang, digits: int = 2) -> str:
    return ("+" if value > 0 else "") + _num(value, lang, digits)


def _pct(value: float, lang: Lang, digits: int = 2) -> str:
    return _signed(value * 100, lang, digits) + "%"


def _tone(value: float) -> str:
    return "up" if value > 0 else "down" if value < 0 else ""


def _money(value: float, lang: Lang, currency: str) -> str:
    cur = "US$" if currency == "USD" else currency
    return f'<span class="cur">{escape(cur)}</span>{_num(value, lang)}'


def _page(
    *,
    lang: Lang,
    current: str,
    title_key: str,
    body: str,
    fonts: str,
    as_of: str,
) -> str:
    other: Lang = "el" if lang == "en" else "en"
    other_href = ("el/" if lang == "en" else "../") + current
    nav = "".join(
        f'<a href="{file}"{" aria-current=page" if file == current else ""}>'
        f"{escape(word(lang, key))}</a>"
        for file, key in PAGES
    )
    title = f"{word(lang, title_key)} · Stonks · {word(lang, 'sample')}"
    return (
        f'<!doctype html>\n<html lang="{lang}">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f'<meta http-equiv="Content-Security-Policy" content="{CSP}">\n'
        '<meta name="referrer" content="no-referrer">\n'
        f"<title>{escape(title)}</title>\n<style>\n{fonts}\n{_STYLE}</style>\n</head>\n<body>\n"
        f'<a class="skip" href="#main">{escape(word(lang, "skip"))}</a>\n'
        '<header class="chrome">\n<span class="mark">Stonks</span>\n'
        f'<span class="stamp stamp-sample">{escape(word(lang, "sample"))}</span>\n'
        f'<nav aria-label="{escape(word(lang, "nav_label"))}">{nav}</nav>\n'
        f'<a class="lang" href="{other_href}" hreflang="{other}" lang="{other}">'
        f"{escape(word(lang, 'lang_switch'))}</a>\n</header>\n"
        f'<div class="banner"><p><strong>{escape(word(lang, "read_only"))}.</strong> '
        f"{escape(word(lang, 'banner'))}</p></div>\n"
        f'<main id="main">\n{body}\n</main>\n'
        f"<footer><p>{escape(word(lang, 'footer'))}</p>"
        f"<p>{as_of}</p></footer>\n</body>\n</html>\n"
    )


def _head(lang: Lang, title_key: str, lead_key: str, *, paper: bool = False) -> str:
    stamp = f'<span class="stamp">{escape(word(lang, "paper"))}</span>' if paper else ""
    return (
        f'<div class="head"><h1>{escape(word(lang, title_key))}</h1>{stamp}</div>\n'
        f'<p class="lead">{escape(word(lang, lead_key))}</p>'
    )


def _strip(lang: Lang, sample: TourSample) -> str:
    book = sample.book
    previous = book.total_value - book.day_change
    day_pct = book.day_change / previous if previous else 0.0
    cells = (
        ("lead-figure", "value", _money(book.total_value, lang, book.currency)),
        (
            _tone(book.day_change),
            "day_change",
            f"{_signed(book.day_change, lang)} ({_pct(day_pct, lang)})",
        ),
        (_tone(book.total_return), "total_return", _pct(book.total_return, lang)),
        ("", "cash", _money(book.cash, lang, book.currency)),
    )
    items = "".join(
        f'<div class="cell {cls}"><dt>{escape(word(lang, key))}</dt><dd>{value}</dd></div>'
        for cls, key, value in cells
    )
    return f'<dl class="strip">{items}</dl>'


#: One table cell: its class ("" for none) and its escaped HTML.
Cell = tuple[str, str]
DASH = "\u2013"


def _tape_row(lang: Lang, row: TapeRow) -> list[Cell]:
    side = (
        f'<span class="tag {row.side}">{escape(word(lang, row.side))}</span> ' if row.side else ""
    )
    ticker = f'<span class="ticker">{escape(row.ticker)}</span>' if row.ticker else DASH
    qty = _num(row.quantity, lang, 0) if row.quantity is not None else DASH
    price = _num(row.price, lang) if row.price is not None else DASH
    return [
        ("time", escape(row.time)),
        ("", f"{side}{escape(word(lang, row.event))}"),
        ("", ticker),
        ("num", qty),
        ("num", price),
    ]


def _table(head: Sequence[tuple[str, bool]], rows: Sequence[Sequence[Cell]], lang: Lang) -> str:
    """A table whose cells carry their column name, so a phone can show
    each row as a short list of label and value."""
    labels = [escape(word(lang, key)) for key, _ in head]
    cols = "".join(
        f'<th scope="col"{" class=r" if num else ""}>{label}</th>'
        for label, (_, num) in zip(labels, head, strict=True)
    )
    body = "".join(
        "<tr>"
        + "".join(
            f'<td{f' class="{cls}"' if cls else ""} data-label="{label}">{html}</td>'
            for label, (cls, html) in zip(labels, row, strict=True)
        )
        + "</tr>"
        for row in rows
    )
    return (
        f'<div class="wrap"><table><thead><tr>{cols}</tr></thead>'
        f"<tbody>{body}</tbody></table></div>"
    )


def render_index(lang: Lang, sample: TourSample) -> str:
    rows = [_tape_row(lang, r) for r in sample.tape]
    head = (
        ("col_time", False),
        ("col_event", False),
        ("col_ticker", False),
        ("col_quantity", True),
        ("col_price", True),
    )
    return (
        f"{_head(lang, 'index_title', 'index_lead', paper=True)}\n{_strip(lang, sample)}\n"
        f"<h2>{escape(word(lang, 'tape_title'))}</h2>\n{_table(head, rows, lang)}"
    )


def _chart(lang: Lang, sample: TourSample) -> str:
    curve = sample.book.curve
    values = [p.value for p in curve]
    low, high = min(values), max(values)
    span = (high - low) or 1.0
    width, height, pad = 640.0, 180.0, 8.0
    step = width / (len(values) - 1)
    points = [
        (i * step, pad + (height - 2 * pad) * (1 - (v - low) / span)) for i, v in enumerate(values)
    ]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in points)
    area = (
        f"M0,{height} L"
        + " L".join(f"{x:.1f},{y:.1f}" for x, y in points)
        + f" L{width},{height} Z"
    )
    start, end = curve[0].day.isoformat(), curve[-1].day.isoformat()
    label = word(lang, "curve_label", start=start, end=end)
    return (
        f'<svg class="chart" viewBox="0 0 {width:.0f} {height:.0f}" preserveAspectRatio="none" '
        f'role="img" aria-label="{escape(label)}"><path class="area" d="{area}"/>'
        f'<polyline class="line" points="{line}"/></svg>'
        f'<div class="axis" aria-hidden="true"><span>{start}</span><span>{end}</span></div>'
    )


def render_portfolio(lang: Lang, sample: TourSample) -> str:
    book = sample.book
    rows = [
        [
            (
                "",
                f'<span class="ticker">{escape(p.ticker)}</span>'
                f'<span class="about">{escape(p.name)}</span>',
            ),
            ("", escape(p.sector)),
            ("num", _num(p.quantity, lang, 0)),
            ("num", _num(p.price, lang)),
            ("num", _num(p.value, lang)),
            ("num", _num(p.weight * 100, lang, 1) + "%"),
            (f"num {_tone(p.pnl)}".strip(), _signed(p.pnl, lang)),
        ]
        for p in book.positions
    ]
    head = (
        ("col_name", False),
        ("col_sector", False),
        ("col_quantity", True),
        ("col_price", True),
        ("col_value", True),
        ("col_weight", True),
        ("col_pnl", True),
    )
    return (
        f"{_head(lang, 'portfolio_title', 'portfolio_lead', paper=True)}\n{_strip(lang, sample)}\n"
        f"<h2>{escape(word(lang, 'curve_title'))}</h2>\n{_chart(lang, sample)}\n"
        f"<h2>{escape(word(lang, 'holdings_title'))}</h2>\n{_table(head, rows, lang)}"
    )


def render_strategies(lang: Lang, sample: TourSample) -> str:
    rows = [
        [
            (
                "",
                f'{escape(word(lang, s.name))}<span class="about">'
                f"{escape(word(lang, s.summary))}</span>",
            ),
            ("", f'<span class="tag">{escape(word(lang, "status_" + s.status))}</span>'),
            ("num", _num(s.sharpe, lang)),
            ("num down", _pct(s.max_drop, lang, 1)),
            ("num", str(s.paper_days)),
        ]
        for s in sample.strategies
    ]
    head = (
        ("col_strategy", False),
        ("col_status", False),
        ("col_sharpe", True),
        ("col_drop", True),
        ("col_days", True),
    )
    ladder = "".join(
        f"<li>{escape(word(lang, key))}</li>"
        for key in ("page_lab", "status_shadow", "status_active")
    )
    return (
        f"{_head(lang, 'strategies_title', 'strategies_lead')}\n"
        f'<ol class="ladder">{ladder}</ol>\n'
        f"<h2>{escape(word(lang, 'page_strategies'))}</h2>\n{_table(head, rows, lang)}"
    )


def render_lab(lang: Lang, sample: TourSample) -> str:
    lab = sample.lab
    rows = [
        [
            ("", escape(word(lang, c.name))),
            (
                "",
                f'<span class="tag {"passed" if c.passed else "failed"}">'
                f"{escape(word(lang, 'passed' if c.passed else 'failed'))}</span>",
            ),
            ("num", escape(c.figure.replace(".", ",") if lang == "el" else c.figure)),
        ]
        for c in lab.checks
    ]
    head = (("col_check", False), ("col_result", False), ("col_figure", True))
    period = word(
        lang,
        "lab_period",
        start=lab.start.isoformat(),
        end=lab.end.isoformat(),
        trials=lab.trials,
    )
    return (
        f"{_head(lang, 'lab_title', 'lab_lead')}\n"
        f"<h2>{escape(word(lang, lab.strategy))}</h2>\n"
        f'<p class="meta">{escape(period)}</p>\n{_table(head, rows, lang)}\n'
        f"<h2>{escape(word(lang, 'verdict_title'))}</h2>\n"
        f'<p class="verdict">{escape(word(lang, "verdict"))}</p>'
    )


RENDERERS = {
    "index.html": render_index,
    "portfolio.html": render_portfolio,
    "strategies.html": render_strategies,
    "lab.html": render_lab,
}


def render_page(lang: Lang, file: str, sample: TourSample, fonts: str) -> str:
    """One whole page of the tour."""
    title_key = dict(PAGES)[file]
    body = RENDERERS[file](lang, sample)
    day = f'<span class="num">{sample.book.as_of.isoformat()}</span>'
    as_of = escape(word(lang, "as_of", day="\0")).replace("\0", day)
    return _page(lang=lang, current=file, title_key=title_key, body=body, fonts=fonts, as_of=as_of)
