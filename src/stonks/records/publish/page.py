"""The public page of a record, in English and Greek.

One HTML file with its style, fonts and chart inside. No script, no
tracker and no request to any other place: the policy in the head refuses
them all. The words stay neutral: they say what happened and what is not
proven, and never promise or urge.
"""

from __future__ import annotations

import base64
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from html import escape
from importlib.resources import files
from typing import Literal

from stonks.records.publish.files import PublicRecord

Lang = Literal["en", "el"]

_POLICY = "default-src 'none'; style-src 'unsafe-inline'; font-src data:; form-action 'none'"
_FONTS = (
    ("Archivo Expanded", "archivo-expanded-latin.woff2", "100 900", "100% 125%"),
    ("Archivo", "archivo-text-latin.woff2", "100 900", "100%"),
    ("Martian Mono", "martian-mono-latin.woff2", "100 800", "100%"),
)
#: The plot's own units. The browser stretches them to the space it has.
_W, _H = 1000.0, 400.0


@dataclass(frozen=True)
class Words:
    months: tuple[str, ...]
    decimal: str
    title: str
    other: str
    other_href: str
    real_stamp: str
    paper_stamp: str
    lead: str
    nothing_yet: str
    result: str
    drop: str
    sessions: str
    index: str
    no_index: str
    proof: str
    proven: str
    not_proven: str
    never: str
    past: str
    chart: str
    chart_alt: str
    highest: str
    own_real: str
    own_paper: str
    every: str
    day: str
    session_return: str
    stage: str
    stages: dict[str, str]
    corrected: str
    checks: str
    declared: str
    sealed: str
    corrections: str
    stamped: str
    unstamped: str
    paper_before: str
    unproven: str
    entries_file: str
    stamps_file: str
    figures_file: str
    withdrawn: str
    withdrawn_text: str


EN = Words(
    months=("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
    decimal=".",
    title="Sealed trading record",
    other="Ελληνικά",
    other_href="index.el.html",
    real_stamp="REAL MONEY",
    paper_stamp="PAPER",
    lead="From {start} to {end}, after costs. Every figure below is a percentage.",
    nothing_yet="Declared on {declared}. The first session is on or after {start}.",
    result="Result after costs",
    drop="Worst drop",
    sessions="Sessions",
    index="Comparison index",
    no_index="None may be shown",
    proof="Is it proof yet?",
    proven="Yes: {sessions} sessions, {needed} needed",
    not_proven="Not proof yet: {sessions} of about {needed} sessions",
    never="Not proof yet: {sessions} sessions, and a result like this never becomes proof",
    past="Past results do not predict future results.",
    chart="The result, session by session",
    chart_alt="Line of the result since the start, from {start} to {end}. It ends at {result}.",
    highest="Highest {high}, lowest {low}",
    own_real="This record, real money",
    own_paper="This record, paper",
    every="Every session",
    day="Day",
    session_return="Return",
    stage="Stage",
    stages={
        "sim_paper": "Paper",
        "gateway_readonly": "Paper",
        "broker_paper": "Paper at the broker",
        "live_small": "Real money, small",
        "live_scale": "Real money",
    },
    corrected="corrected",
    checks="What can be checked, and what cannot",
    declared="Declared on {declared}, before its first session.",
    sealed="Each session was sealed after it closed. The entries form one chain, {count} so far, so a "
    "changed, missing or added session shows.",
    corrections="Later corrections: {count}. The figures from before each one stay in the entries.",
    stamped="A service outside Stonks timestamped the chain up to entry {stamped} of {newest}.",
    unstamped="No service outside Stonks has timestamped the chain yet.",
    paper_before="Paper sessions before real money: {count}. No figure here includes them.",
    unproven="The money amounts, the trades and the returns worked out from them are the "
    "owner's own word. Nobody outside can check them here.",
    entries_file="The sealed entries",
    stamps_file="The outside timestamps",
    figures_file="The figures as data",
    withdrawn="Withdrawn",
    withdrawn_text="Its owner withdrew this record on {on}. It covered {start} to {end}.",
)

EL = Words(
    months=("Ιαν", "Φεβ", "Μαρ", "Απρ", "Μαΐ", "Ιουν", "Ιουλ", "Αυγ", "Σεπ", "Οκτ", "Νοε", "Δεκ"),
    decimal=",",
    title="Σφραγισμένο ιστορικό συναλλαγών",
    other="English",
    other_href="index.html",
    real_stamp="ΠΡΑΓΜΑΤΙΚΑ ΧΡΗΜΑΤΑ",
    paper_stamp="ΕΙΚΟΝΙΚΑ ΧΡΗΜΑΤΑ",
    lead="Από {start} έως {end}, μετά τα κόστη. Όλα τα στοιχεία παρακάτω είναι ποσοστά.",
    nothing_yet="Δηλώθηκε στις {declared}. Η πρώτη συνεδρίαση είναι από {start} και μετά.",
    result="Αποτέλεσμα μετά τα κόστη",
    drop="Χειρότερη πτώση",
    sessions="Συνεδριάσεις",
    index="Δείκτης σύγκρισης",
    no_index="Δεν επιτρέπεται να φανεί κανένας",
    proof="Είναι απόδειξη;",
    proven="Ναι: {sessions} συνεδριάσεις, χρειάζονταν {needed}",
    not_proven="Όχι ακόμη απόδειξη: {sessions} από περίπου {needed} συνεδριάσεις",
    never="Όχι ακόμη απόδειξη: {sessions} συνεδριάσεις, και ένα τέτοιο αποτέλεσμα δεν γίνεται "
    "ποτέ απόδειξη",
    past="Τα αποτελέσματα του παρελθόντος δεν προβλέπουν τα μελλοντικά.",
    chart="Το αποτέλεσμα, συνεδρίαση προς συνεδρίαση",
    chart_alt="Γραμμή του αποτελέσματος από την αρχή, από {start} έως {end}. Καταλήγει στο "
    "{result}.",
    highest="Υψηλότερο {high}, χαμηλότερο {low}",
    own_real="Αυτό το ιστορικό, πραγματικά χρήματα",
    own_paper="Αυτό το ιστορικό, εικονικά χρήματα",
    every="Κάθε συνεδρίαση",
    day="Ημέρα",
    session_return="Απόδοση",
    stage="Στάδιο",
    stages={
        "sim_paper": "Εικονικά",
        "gateway_readonly": "Εικονικά",
        "broker_paper": "Εικονικά στον χρηματιστή",
        "live_small": "Πραγματικά χρήματα, μικρό ποσό",
        "live_scale": "Πραγματικά χρήματα",
    },
    corrected="διορθώθηκε",
    checks="Τι μπορεί να ελεγχθεί και τι όχι",
    declared="Δηλώθηκε στις {declared}, πριν από την πρώτη συνεδρίαση.",
    sealed="Κάθε συνεδρίαση σφραγίστηκε μετά το κλείσιμό της. Οι εγγραφές σχηματίζουν μία αλυσίδα, "
    "{count} έως τώρα, ώστε μια αλλαγμένη, χαμένη ή πρόσθετη συνεδρίαση να φαίνεται.",
    corrections="Μεταγενέστερες διορθώσεις: {count}. Τα στοιχεία πριν από καθεμία μένουν στις "
    "εγγραφές.",
    stamped="Μια υπηρεσία εκτός Stonks χρονοσφράγισε την αλυσίδα έως την εγγραφή {stamped} από "
    "{newest}.",
    unstamped="Καμία υπηρεσία εκτός Stonks δεν έχει χρονοσφραγίσει ακόμη την αλυσίδα.",
    paper_before="Συνεδριάσεις με εικονικά χρήματα πριν από τα πραγματικά: {count}. Κανένα "
    "στοιχείο εδώ δεν τις περιλαμβάνει.",
    unproven="Τα χρηματικά ποσά, οι συναλλαγές και οι αποδόσεις που προκύπτουν από αυτά είναι "
    "δήλωση του ιδιοκτήτη. Κανείς τρίτος δεν μπορεί να τα ελέγξει εδώ.",
    entries_file="Οι σφραγισμένες εγγραφές",
    stamps_file="Οι εξωτερικές χρονοσφραγίδες",
    figures_file="Τα στοιχεία ως δεδομένα",
    withdrawn="Αποσύρθηκε",
    withdrawn_text="Ο ιδιοκτήτης του απέσυρε αυτό το ιστορικό στις {on}. Κάλυπτε από {start} "
    "έως {end}.",
)

WORDS: dict[Lang, Words] = {"en": EN, "el": EL}


@cache
def page_words() -> dict[str, str]:
    """All the text a page holds whatever the record, by file name."""
    css = (files("stonks.records.publish") / "page.css").read_text(encoding="utf-8")
    fixed = " ".join((_shell("en", "", ""), css))
    return {
        "index.html": f"{fixed} {EN!r}",
        "index.el.html": f"{fixed} {EL!r}",
    }


@cache
def _style() -> str:
    here = files("stonks.records.publish")
    faces = "".join(
        f"@font-face{{font-family:'{family}';font-weight:{weight};font-stretch:{stretch};"
        "font-display:swap;src:url(data:font/woff2;base64,"
        f"{base64.b64encode((here / 'assets' / name).read_bytes()).decode('ascii')}"
        ") format('woff2')}\n"
        for family, name, weight, stretch in _FONTS
    )
    # Archivo and Martian Mono are under the SIL Open Font License 1.1
    return faces + (here / "page.css").read_text(encoding="utf-8")


def day_text(day: str, w: Words) -> str:
    year, month, number = day.split("-")
    return f"{int(number)} {w.months[int(month) - 1]} {year}"


def pct_text(value: float, w: Words, *, signed: bool = True) -> str:
    text = f"{value:+.2f}%" if signed else f"{value:.2f}%"
    return text.replace(".", w.decimal)


def _num(text: str, extra: str = "") -> str:
    return f'<span class="num{extra}">{escape(text)}</span>'


def _shell(lang: Lang, title: str, body: str) -> str:
    w = WORDS[lang]
    other: Lang = "el" if lang == "en" else "en"
    return (
        "<!DOCTYPE html>\n"
        f'<html lang="{lang}">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f'<meta http-equiv="Content-Security-Policy" content="{_POLICY}">\n'
        '<meta name="referrer" content="no-referrer">\n'
        f"<title>{escape(title)}</title>\n<style>\n{_style()}</style>\n</head>\n<body>\n"
        f'<header class="bar"><div><span>{escape(w.title)}</span>'
        f'<a href="{w.other_href}" hreflang="{other}" lang="{other}">{w.other}</a>'
        f"</div></header>\n<main>\n{body}</main>\n</body>\n</html>\n"
    )


def render_page(r: PublicRecord, lang: Lang) -> str:
    w = WORDS[lang]
    real = r.money == "real_money"
    stamp = w.real_stamp if real else w.paper_stamp
    declared, start = day_text(r.declared_on, w), day_text(r.start_date, w)
    out = [
        f"<h1>{escape(r.label)}</h1>\n",
        f'<p class="stamp{" real" if real else ""}">{stamp}</p>\n',
    ]
    if r.sessions:
        first, last = day_text(r.sessions[0].session, w), day_text(r.sessions[-1].session, w)
        out.append(f'<p class="lead">{w.lead.format(start=first, end=last)}</p>\n')
    else:
        text = w.nothing_yet.format(declared=declared, start=start)
        out.append(f'<p class="lead">{text}</p>\n')
    out.append(_figures(r, w))
    out.append(f'<p class="warn">{w.past}</p>\n')
    if len(r.growth_pct) > 1:
        out.append(_chart(r, w))
    if r.sessions:
        out.append(_table(r, w))
    out.append(_checks(r, w, declared))
    return _shell(lang, f"{r.label} - {w.title}", "".join(out))


def _figures(r: PublicRecord, w: Words) -> str:
    extra = " real-figure" if r.money == "real_money" else ""
    if r.index is None or r.index_result_pct is None:
        index = escape(w.no_index)
    else:
        index = f"{escape(r.index.name)} {_num(pct_text(r.index_result_pct, w))}"
    rows = [
        (w.result, "-" if r.result_pct is None else _num(pct_text(r.result_pct, w), extra)),
        (
            w.drop,
            "-" if r.worst_drop_pct is None else _num(pct_text(r.worst_drop_pct, w, signed=False)),
        ),
        (w.sessions, _num(str(len(r.sessions)))),
        (w.index, index),
        (w.proof, _proof(r, w)),
    ]
    return "<dl>\n" + "".join(f"<div><dt>{k}</dt><dd>{v}</dd></div>\n" for k, v in rows) + "</dl>\n"


def _proof(r: PublicRecord, w: Words) -> str:
    p = r.proof
    if p.needed is None:
        return w.never.format(sessions=p.sessions)
    text = w.proven if p.proven else w.not_proven
    return text.format(sessions=p.sessions, needed=p.needed)


def _path(line: Sequence[tuple[str, float]], days: dict[str, int], low: float, high: float) -> str:
    span, last = (high - low) or 1.0, max(len(days) - 1, 1)
    points = (f"{days[d] / last * _W:.1f} {(high - v) / span * _H:.1f}" for d, v in line)
    return "M" + "L".join(points)


def _chart(r: PublicRecord, w: Words) -> str:
    own = [v for _, v in r.growth_pct]
    every = [0.0, *own, *(v for _, v in r.index_growth_pct)]
    low, high = min(every), max(every)
    days = {d: i for i, (d, _) in enumerate(r.growth_pct)}
    zero = (high - 0.0) / ((high - low) or 1.0) * _H
    real = r.money == "real_money"
    first, last = day_text(r.growth_pct[0][0], w), day_text(r.growth_pct[-1][0], w)
    alt = w.chart_alt.format(start=first, end=last, result=pct_text(own[-1], w))
    style = "own real" if real else "own"
    lines = f'<path class="{style}" d="{_path(r.growth_pct, days, low, high)}"/>'
    key = [(style, w.own_real if real else w.own_paper)]
    if r.index is not None:
        lines = f'<path class="index" d="{_path(r.index_growth_pct, days, low, high)}"/>' + lines
        key.append(("index", r.index.name))
    keys = "".join(
        f'<li><svg viewBox="0 0 28 8" aria-hidden="true"><path class="{c}" d="M0 4H28"/></svg>'
        f"{escape(name)}</li>"
        for c, name in key
    )
    extremes = w.highest.format(
        high=_num(pct_text(max(own), w)),
        low=_num(pct_text(min(own), w)),
    )
    return (
        f"<h2>{w.chart}</h2>\n<figure>\n"
        f'<p class="top">{extremes}</p>\n'
        f'<div class="plot"><svg viewBox="0 0 {_W:.0f} {_H:.0f}" preserveAspectRatio="none"'
        f' role="img" aria-label="{escape(alt)}">'
        f'<path class="zero" d="M0 {zero:.1f}H{_W:.0f}"/>{lines}</svg></div>\n'
        f'<div class="axis"><span>{first}</span><span>{last}</span></div>\n'
        f'<ul class="key">{keys}</ul>\n</figure>\n'
    )


def _table(r: PublicRecord, w: Words) -> str:
    rows = []
    for s in reversed(r.sessions):
        value = "-" if s.return_pct is None else _num(pct_text(s.return_pct, w))
        note = f" ({w.corrected})" if s.corrected else ""
        rows.append(
            f"<tr><td>{day_text(s.session, w)}{note}</td><td>{value}</td>"
            f"<td>{w.stages.get(s.stage, w.stages['sim_paper'])}</td></tr>\n"
        )
    head = "".join(f'<th scope="col">{h}</th>' for h in (w.day, w.session_return, w.stage))
    return (
        f"<details><summary>{w.every}</summary>\n<table>\n<thead><tr>{head}</tr></thead>\n"
        f"<tbody>\n{''.join(rows)}</tbody>\n</table></details>\n"
    )


def _checks(r: PublicRecord, w: Words, declared: str) -> str:
    items = [
        w.declared.format(declared=declared),
        w.sealed.format(count=r.newest_seq + 1),
    ]
    if r.corrections:
        items.append(w.corrections.format(count=r.corrections))
    items.append(
        w.unstamped
        if r.stamped_seq is None
        else w.stamped.format(stamped=r.stamped_seq + 1, newest=r.newest_seq + 1)
    )
    if r.paper_before:
        items.append(w.paper_before.format(count=r.paper_before))
    items.append(w.unproven)
    links = (
        ("entries.jsonl", w.entries_file),
        ("timestamps.json", w.stamps_file),
        ("record.json", w.figures_file),
    )
    return (
        f'<h2>{w.checks}</h2>\n<ul class="facts">\n'
        + "".join(f"<li>{i}</li>\n" for i in items)
        + '</ul>\n<p class="links">'
        + "".join(f'<a href="{href}">{text}</a>' for href, text in links)
        + "</p>\n"
    )


def render_withdrawn(
    label: str, *, start_date: str, through: str | None, withdrawn_on: str, lang: Lang
) -> str:
    w = WORDS[lang]
    text = w.withdrawn_text.format(
        on=day_text(withdrawn_on, w),
        start=day_text(start_date, w),
        end=day_text(through or start_date, w),
    )
    body = (
        f"<h1>{escape(label)}</h1>\n"
        f'<p class="stamp">{w.withdrawn}</p>\n<p class="lead">{text}</p>\n'
    )
    return _shell(lang, f"{label} - {w.withdrawn}", body)
