"""The public page of a record, in English and Greek.

One HTML file with its style, fonts and chart inside. No tracker and no
request to any other place: the policy in the head refuses them all. The
one script is four lines of the page's own, named in the policy by its
hash: it shows the line that says the page is out of date once that day
has come (REQ-LEAD-PUB-7). Without scripts the page still names the day.

Each figure stands in an element with ``data-figure``, so the check script
(``assets/check_record.py``) can hold it against the sealed entries. A new
figure needs a line there too. The words stay neutral: they say what happened and what is not
proven, and never promise or urge.
"""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from html import escape
from importlib.resources import files
from typing import TYPE_CHECKING, Literal

from stonks.records.publish.files import PERSON_FOLDER, PublicRecord, check_script

if TYPE_CHECKING:
    from stonks.records.publish.person import PersonRecords

Lang = Literal["en", "el"]

_SCRIPT = (
    'var s=document.getElementById("stale");\n'
    'if(s&&Date.now()>=Date.parse(s.getAttribute("data-from")+"T00:00:00Z"))s.hidden=false;\n'
)
_SCRIPT_HASH = base64.b64encode(hashlib.sha256(_SCRIPT.encode()).digest()).decode("ascii")
_POLICY = (
    f"default-src 'none'; script-src 'sha256-{_SCRIPT_HASH}'; style-src 'unsafe-inline';"
    " font-src data:; form-action 'none'; base-uri 'none'"
)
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
    updated: str
    stale: str
    nothing_yet: str
    result: str
    drop: str
    start: str
    yearly: str
    sessions: str
    index: str
    no_index: str
    proof: str
    proof_yes: str
    proof_no: str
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
    rebuilt: str
    missing: str
    checks: str
    declared: str
    sealed: str
    corrections: str
    stamped: str
    unstamped: str
    paper_before: str
    gaps: str
    rebuilds: str
    unproven: str
    script_title: str
    script_lead: str
    script_steps: str
    script_trust: str
    script_index: str
    script_file: str
    entries_file: str
    stamps_file: str
    figures_file: str
    withdrawn: str
    withdrawn_text: str
    every_record: str
    person_title: str
    person_lead: str
    person_link: str
    counts: dict[str, str]
    person_public: str
    person_stopped: str
    person_losing: str
    person_word: str


EN = Words(
    months=("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
    decimal=".",
    title="Sealed trading record",
    other="Ελληνικά",
    other_href="index.el.html",
    real_stamp="REAL MONEY",
    paper_stamp="PAPER",
    lead="From {start} to {end}, after costs. Every figure below is a percentage.",
    updated="Updated on {updated}. A public record is updated after each month end, whatever its "
    "result. From {stale} on, this page is out of date.",
    stale="Out of date since {stale}. Nobody has updated this record after that.",
    nothing_yet="Declared on {declared}. The first session is on or after {start}.",
    result="Result after costs",
    drop="Worst drop",
    start="Start",
    yearly="Yearly rate",
    sessions="Sessions",
    index="Comparison index",
    no_index="None may be shown",
    proof="Is it proof yet?",
    proof_yes="Yes",
    proof_no="Not proof yet",
    proven="{verdict}: {sessions} sessions, {needed} needed",
    not_proven="{verdict}: {sessions} of about {needed} sessions",
    never="{verdict}: {sessions} sessions, and a result like this never becomes proof",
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
    rebuilt="rebuilt on {day}",
    missing="No entry",
    checks="What can be checked, and what cannot",
    declared="Declared on {declared}, before its first session.",
    sealed="Each session was sealed after it closed. The entries form one chain, {count} so far, so a "
    "changed, missing or added session shows.",
    corrections="Later corrections: {count}. The figures from before each one stay in the entries.",
    stamped="A service outside Stonks timestamped the chain up to entry {stamped} of {newest}.",
    unstamped="No service outside Stonks has timestamped the chain yet.",
    paper_before="Paper sessions before real money: {count}. No figure here includes them.",
    gaps="Market sessions with no entry: {count}. The list of sessions shows each one.",
    rebuilds="Sessions sealed again after a restore from a backup: {count}. Each shows the day it "
    "was rebuilt.",
    unproven="The money amounts, the trades and the returns worked out from them are the "
    "owner's own word. Nobody outside can check them here.",
    script_title="Check it yourself",
    script_lead="You need Python and no account anywhere. The check takes less than 5 minutes.",
    script_steps="Download the script, then run this with the address of this page:",
    script_trust="It shows whether the chain is unbroken, whether every figure on this page follows "
    "from the sealed entries, and whether the outside timestamps are real. For the timestamps "
    "it asks two public services: the timestamp service and a Bitcoin block explorer. The rest "
    "needs no service.",
    script_index="The comparison index comes from a data vendor, so the script does not check it.",
    script_file="The check script",
    entries_file="The sealed entries",
    stamps_file="The outside timestamps",
    figures_file="The figures as data",
    withdrawn="Withdrawn",
    withdrawn_text="Its owner withdrew this record on {on}. It covered {start} to {end}.",
    every_record="Every record of the same person",
    person_title="All records of one person",
    person_lead="This person has declared {declared} records in this Stonks install, counted on "
    "{updated}. Each was declared before its first session.",
    person_link="This person has declared {declared} records and {published} of them are public.",
    counts={
        "declared": "Declared",
        "running": "Running",
        "stopped": "Stopped",
        "losing": "Below zero after costs",
        "published": "Public",
        "not_published": "Never made public",
        "withdrawn": "Withdrawn",
    },
    person_public="The public ones",
    person_stopped="stopped",
    person_losing="below zero after costs",
    person_word="The counts are this install's own word. A record this person keeps anywhere else "
    "is not counted here, and nobody outside can check that.",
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
    updated="Ενημερώθηκε στις {updated}. Ένα δημόσιο ιστορικό ενημερώνεται μετά το τέλος κάθε μήνα, "
    "όποιο κι αν είναι το αποτέλεσμα. Από τις {stale} και μετά, η σελίδα δεν είναι ενημερωμένη.",
    stale="Μη ενημερωμένο από τις {stale}. Κανείς δεν έχει ενημερώσει αυτό το ιστορικό έκτοτε.",
    nothing_yet="Δηλώθηκε στις {declared}. Η πρώτη συνεδρίαση είναι από {start} και μετά.",
    result="Αποτέλεσμα μετά τα κόστη",
    drop="Χειρότερη πτώση",
    start="Έναρξη",
    yearly="Ετήσιος ρυθμός",
    sessions="Συνεδριάσεις",
    index="Δείκτης σύγκρισης",
    no_index="Δεν επιτρέπεται να φανεί κανένας",
    proof="Είναι απόδειξη;",
    proof_yes="Ναι",
    proof_no="Όχι ακόμη απόδειξη",
    proven="{verdict}: {sessions} συνεδριάσεις, χρειάζονταν {needed}",
    not_proven="{verdict}: {sessions} από περίπου {needed} συνεδριάσεις",
    never="{verdict}: {sessions} συνεδριάσεις, και ένα τέτοιο αποτέλεσμα δεν γίνεται ποτέ απόδειξη",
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
    rebuilt="ξαναφτιάχτηκε στις {day}",
    missing="Χωρίς εγγραφή",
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
    gaps="Συνεδριάσεις της αγοράς χωρίς εγγραφή: {count}. Η λίστα των συνεδριάσεων δείχνει την "
    "καθεμία.",
    rebuilds="Συνεδριάσεις που σφραγίστηκαν ξανά μετά από επαναφορά αντιγράφου ασφαλείας: {count}. "
    "Καθεμία δείχνει την ημέρα που ξαναφτιάχτηκε.",
    unproven="Τα χρηματικά ποσά, οι συναλλαγές και οι αποδόσεις που προκύπτουν από αυτά είναι "
    "δήλωση του ιδιοκτήτη. Κανείς τρίτος δεν μπορεί να τα ελέγξει εδώ.",
    script_title="Ελέγξτε το μόνοι σας",
    script_lead="Χρειάζεστε την Python και κανέναν λογαριασμό. Ο έλεγχος διαρκεί λιγότερο από 5 "
    "λεπτά.",
    script_steps="Κατεβάστε το σενάριο και εκτελέστε το με τη διεύθυνση αυτής της σελίδας:",
    script_trust="Δείχνει αν η αλυσίδα είναι αδιάσπαστη, αν κάθε στοιχείο αυτής της σελίδας "
    "προκύπτει από τις σφραγισμένες εγγραφές και αν οι εξωτερικές χρονοσφραγίδες είναι "
    "αληθινές. Για τις χρονοσφραγίδες ρωτά δύο δημόσιες υπηρεσίες: την υπηρεσία χρονοσφράγισης "
    "και έναν εξερευνητή μπλοκ του Bitcoin. Τα υπόλοιπα δεν χρειάζονται καμία υπηρεσία.",
    script_index="Ο δείκτης σύγκρισης προέρχεται από πάροχο δεδομένων, οπότε το σενάριο δεν τον "
    "ελέγχει.",
    script_file="Το σενάριο ελέγχου",
    entries_file="Οι σφραγισμένες εγγραφές",
    stamps_file="Οι εξωτερικές χρονοσφραγίδες",
    figures_file="Τα στοιχεία ως δεδομένα",
    withdrawn="Αποσύρθηκε",
    withdrawn_text="Ο ιδιοκτήτης του απέσυρε αυτό το ιστορικό στις {on}. Κάλυπτε από {start} "
    "έως {end}.",
    every_record="Όλα τα ιστορικά του ίδιου ατόμου",
    person_title="Όλα τα ιστορικά ενός ατόμου",
    person_lead="Αυτό το άτομο έχει δηλώσει {declared} ιστορικά σε αυτή την εγκατάσταση του Stonks, "
    "με καταμέτρηση στις {updated}. Καθένα δηλώθηκε πριν από την πρώτη του συνεδρίαση.",
    person_link="Αυτό το άτομο έχει δηλώσει {declared} ιστορικά και τα {published} είναι δημόσια.",
    counts={
        "declared": "Δηλωμένα",
        "running": "Σε εξέλιξη",
        "stopped": "Σταματημένα",
        "losing": "Κάτω από το μηδέν μετά τα κόστη",
        "published": "Δημόσια",
        "not_published": "Δεν δημοσιεύτηκαν ποτέ",
        "withdrawn": "Αποσύρθηκαν",
    },
    person_public="Τα δημόσια",
    person_stopped="σταματημένο",
    person_losing="κάτω από το μηδέν μετά τα κόστη",
    person_word="Οι αριθμοί είναι δήλωση αυτής της εγκατάστασης. Ένα ιστορικό που κρατά αλλού αυτό "
    "το άτομο δεν μετριέται εδώ, και κανείς τρίτος δεν μπορεί να το ελέγξει.",
)

WORDS: dict[Lang, Words] = {"en": EN, "el": EL}


@cache
def page_words() -> dict[str, str]:
    """All the text a page holds whatever the record, by file name."""
    css = (files("stonks.records.publish") / "page.css").read_text(encoding="utf-8")
    fixed = " ".join((_shell("en", "", "", script=True), css))
    en, el = f"{fixed} {EN!r}", f"{fixed} {EL!r}"
    return {
        "index.html": en,
        "index.el.html": el,
        "check_record.py": check_script().decode("utf-8"),
        f"{PERSON_FOLDER}index.html": en,
        f"{PERSON_FOLDER}index.el.html": el,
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


def _fig(key: str, text: str, extra: str = "", *, words: bool = False) -> str:
    """A figure the check script can find. ``words``: a date or a stamp,
    in the face of the text around it."""
    face = "" if words else f' class="num{extra}"'
    return f'<span{face} data-figure="{key}">{escape(text)}</span>'


def _day(key: str, day: str, w: Words) -> str:
    return _fig(key, day_text(day, w), words=True)


def _num(text: str, extra: str = "") -> str:
    return f'<span class="num{extra}">{escape(text)}</span>'


def _shell(lang: Lang, title: str, body: str, *, bar: str = "", script: bool = False) -> str:
    w = WORDS[lang]
    other: Lang = "el" if lang == "en" else "en"
    own = f"<script>{_SCRIPT}</script>\n" if script else ""
    return (
        "<!DOCTYPE html>\n"
        f'<html lang="{lang}">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f'<meta http-equiv="Content-Security-Policy" content="{_POLICY}">\n'
        '<meta name="referrer" content="no-referrer">\n'
        f"<title>{escape(title)}</title>\n<style>\n{_style()}</style>\n</head>\n<body>\n"
        f'<header class="bar"><div><span>{escape(bar or w.title)}</span>'
        f'<a href="{w.other_href}" hreflang="{other}" lang="{other}">{w.other}</a>'
        f"</div></header>\n<main>\n{body}</main>\n{own}</body>\n</html>\n"
    )


def render_page(r: PublicRecord, lang: Lang, person: PersonRecords) -> str:
    w = WORDS[lang]
    real = r.money == "real_money"
    stamp = w.real_stamp if real else w.paper_stamp
    stale = r.stale_from.isoformat()
    out = [
        f"<h1>{escape(r.label)}</h1>\n",
        f'<p class="stamp{" real" if real else ""}">{_fig("money", stamp, words=True)}</p>\n',
        f'<p class="stale" id="stale" data-from="{stale}" hidden>'
        f"{w.stale.format(stale=_day('stale_from', stale, w))}</p>\n",
    ]
    if r.sessions:
        first = _day("from", r.sessions[0].session, w)
        last = _day("through", r.sessions[-1].session, w)
        out.append(f'<p class="lead">{w.lead.format(start=first, end=last)}</p>\n')
    else:
        text = w.nothing_yet.format(
            declared=_day("declared_on", r.declared_on, w),
            start=_day("start_date", r.start_date, w),
        )
        out.append(f'<p class="lead">{text}</p>\n')
    out.append(_figures(r, w))
    out.append(f'<p class="warn">{w.past}</p>\n')
    updated = w.updated.format(
        updated=_day("updated_on", r.updated_on.isoformat(), w), stale=_day("stale_from", stale, w)
    )
    out.append(f'<p class="note">{updated}</p>\n')
    if len(r.growth_pct) > 1:
        out.append(_chart(r, w))
    if r.sessions:
        out.append(_table(r, w))
    out.append(_person_link(person, w))
    out.append(_checks(r, w))
    out.append(_script(r, w))
    return _shell(lang, f"{r.label} - {w.title}", "".join(out), script=True)


def _person_link(person: PersonRecords, w: Words) -> str:
    counts = person.counts
    text = w.person_link.format(
        declared=_num(str(counts["declared"])), published=_num(str(counts["published"]))
    )
    href = f"../{person.slug}/{'index.html' if w is EN else 'index.el.html'}"
    return (
        f'<h2>{w.every_record}</h2>\n<p class="lead">{text}</p>\n'
        f'<p class="links"><a href="{href}">{w.person_title}</a></p>\n'
    )


def render_person(person: PersonRecords, lang: Lang) -> str:
    """The count of every record one person declared (REQ-LEAD-PUB-6)."""
    w = WORDS[lang]
    page = "index.html" if lang == "en" else "index.el.html"
    lead = w.person_lead.format(
        declared=_num(str(person.counts["declared"])),
        updated=day_text(person.updated_on.isoformat(), w),
    )
    rows = "".join(
        f"<div><dt>{w.counts[k]}</dt><dd>{_num(str(n))}</dd></div>\n"
        for k, n in person.counts.items()
    )
    items = []
    for r in person.published:
        real = r.money == "real_money"
        notes = [w.person_stopped] if r.stopped else []
        notes += [w.person_losing] if r.losing else []
        items.append(
            f'<li><a href="../{r.record}/{page}">{escape(r.label or "")}</a>'
            f'<span class="stamp{" real" if real else ""}">'
            f"{w.real_stamp if real else w.paper_stamp}</span>"
            + (f"<span>{', '.join(notes)}</span>" if notes else "")
            + "</li>\n"
        )
    body = (
        f'<h1>{w.person_title}</h1>\n<p class="lead">{lead}</p>\n<dl>\n{rows}</dl>\n'
        f'<p class="note">{w.person_word}</p>\n'
        f'<h2>{w.person_public}</h2>\n<ul class="records">\n{"".join(items)}</ul>\n'
        f'<p class="warn">{w.past}</p>\n'
    )
    return _shell(lang, w.person_title, body)


def _figures(r: PublicRecord, w: Words) -> str:
    extra = " real-figure" if r.money == "real_money" else ""
    if r.index is None or r.index_result_pct is None:
        index = escape(w.no_index)
    else:
        index = f"{escape(r.index.name)} {_fig('index', pct_text(r.index_result_pct, w))}"
    result, drop = "-", "-"
    if r.result_pct is not None:
        result = _fig("result_pct", pct_text(r.result_pct, w), extra)
    if r.worst_drop_pct is not None:
        drop = _fig("worst_drop_pct", pct_text(r.worst_drop_pct, w, signed=False))
    rows = [
        (w.start, _day("start_date", r.start_date, w)),
        (w.sessions, _fig("sessions", str(len(r.sessions)))),
        (w.result, result),
        (w.drop, drop),
        (w.index, index),
        (w.proof, _proof(r, w)),
    ]
    if r.yearly_pct is not None:
        rows.insert(3, (w.yearly, _fig("yearly_pct", pct_text(r.yearly_pct, w))))
    return "<dl>\n" + "".join(f"<div><dt>{k}</dt><dd>{v}</dd></div>\n" for k, v in rows) + "</dl>\n"


def _proof(r: PublicRecord, w: Words) -> str:
    p = r.proof
    sessions = _fig("proof_sessions", str(p.sessions))
    verdict = _fig("proven", w.proof_yes if p.proven else w.proof_no, words=True)
    if p.needed is None:
        return w.never.format(verdict=verdict, sessions=sessions)
    text = w.proven if p.proven else w.not_proven
    return text.format(
        verdict=verdict, sessions=sessions, needed=_fig("proof_needed", str(p.needed))
    )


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
    lines = f'<path class="{style}" data-line="own" d="{_path(r.growth_pct, days, low, high)}"/>'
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
        high=_fig("highest", pct_text(max(own), w)),
        low=_fig("lowest", pct_text(min(own), w)),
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
    rows = {}
    for s in r.sessions:
        value = "-" if s.return_pct is None else pct_text(s.return_pct, w)
        notes = [w.corrected] if s.corrected else []
        if s.rebuilt_on:
            notes.append(w.rebuilt.format(day=day_text(s.rebuilt_on, w)))
        note = f" ({', '.join(notes)})" if notes else ""
        rows[s.session] = (
            f"<tr><td>{_day(f'day:{s.session}', s.session, w)}{note}</td>"
            f"<td>{_fig(f'return:{s.session}', value)}</td>"
            f"<td>{w.stages.get(s.stage, w.stages['sim_paper'])}</td></tr>\n"
        )
    for day in r.missing:
        rows[day] = (
            f'<tr class="gap"><td>{_day(f"day:{day}", day, w)}</td><td>-</td>'
            f"<td>{w.missing}</td></tr>\n"
        )
    lines = "".join(rows[day] for day in sorted(rows, reverse=True))
    head = "".join(f'<th scope="col">{h}</th>' for h in (w.day, w.session_return, w.stage))
    return (
        f"<details><summary>{w.every}</summary>\n<table>\n<thead><tr>{head}</tr></thead>\n"
        f"<tbody>\n{lines}</tbody>\n</table></details>\n"
    )


def _checks(r: PublicRecord, w: Words) -> str:
    newest = _fig("entries", str(r.newest_seq + 1))
    items = [
        w.declared.format(declared=_day("declared_on", r.declared_on, w)),
        w.sealed.format(count=newest),
    ]
    counted = (
        (w.corrections, "corrections", r.corrections),
        (w.gaps, "missing", len(r.missing)),
        (w.rebuilds, "rebuilt", r.rebuilt),
        (w.paper_before, "paper_before", r.paper_before),
    )
    items += [text.format(count=_fig(key, str(n))) for text, key, n in counted if n]
    items.append(
        w.unstamped
        if r.stamped_seq is None
        else w.stamped.format(stamped=_fig("stamped", str(r.stamped_seq + 1)), newest=newest)
    )
    items.append(w.unproven)
    return (
        f'<h2>{w.checks}</h2>\n<ul class="facts">\n'
        + "".join(f"<li>{i}</li>\n" for i in items)
        + "</ul>\n"
    )


def _script(r: PublicRecord, w: Words) -> str:
    links = (
        ("check_record.py", w.script_file),
        ("entries.jsonl", w.entries_file),
        ("timestamps.json", w.stamps_file),
        ("record.json", w.figures_file),
    )
    index = f" {w.script_index}" if r.index is not None else ""
    return (
        f'<h2>{w.script_title}</h2>\n<p class="lead">{w.script_lead}</p>\n'
        f'<p>{w.script_steps}</p>\n<pre tabindex="0">python check_record.py https://...</pre>\n'
        f"<p>{w.script_trust}{index}</p>\n"
        '<p class="links">'
        + "".join(
            f'<a href="{href}"{" download" if href.endswith(".py") else ""}>{text}</a>'
            for href, text in links
        )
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
