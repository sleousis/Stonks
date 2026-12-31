"""The last look at public files before anyone may see them
(REQ-LEAD-PUB-2).

The files are built from the public layer alone, so nothing private should
ever reach them. This module does not trust that. It reads every file
again and names what it finds:

- a JSON file may hold only the keys of :data:`KEYS`, each with a value of
  its own shape (a percentage, a date, a count, a stage, a hash);
- no file may hold an email, an amount of money, or any word this install
  knows to be private: names, emails, account numbers, ids of portfolios
  and orders, tickers and strategies.

A finding says what kind of thing was found and in which file, and never
repeats it, so it can go to a log.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from stonks.production.live.stages import STAGES
from stonks.records.publish.files import PublicFiles
from stonks.records.publish.wording import promising_words
from stonks.records.seal import Record, RecordError
from stonks.store.state import SqliteState

LABEL_MAX = 60

_EMAIL = re.compile(r"[^\s@<>\"']+@[^\s@<>\"']+\.[A-Za-z]{2,}")
_CURRENCY = (
    r"(?:USD|EUR|GBP|CHF|JPY|CAD|AUD|SEK|NOK|DKK|PLN|HKD|euros?|dollars?|pounds?|ευρώ|δολάρια)"
)
_MONEY = re.compile(
    rf"[€$£¥]\s?\d|\d\s?[€$£¥]|\d[\d.,]*\s?{_CURRENCY}\b|\b{_CURRENCY}\s?\d", re.IGNORECASE
)
#: A number this long is an amount or an account, unless it is a year.
_LONG_NUMBER = re.compile(r"\d[\d.,\s]{2,}\d")
_YEAR = re.compile(r"(?:19|20)\d\d")
_DATA_URI = re.compile(r"url\(data:[^)]*\)")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_INSTANT = re.compile(r"\d{4}-\d{2}-\d{2}T[\d:.]+(?:Z|\+00:00)")
_HASH = re.compile(r"[0-9a-f]{64}")
_RECORD = re.compile(r"rec_[0-9a-f]{16}")
_RECEIPT = re.compile(r"[A-Za-z0-9+/=\s]+")
_SERVICE = re.compile(r"[a-z][a-z0-9_-]*")


def _text(pattern: re.Pattern[str]) -> Callable[[Any], bool]:
    return lambda v: isinstance(v, str) and pattern.fullmatch(v) is not None


def _one_of(*allowed: str) -> Callable[[Any], bool]:
    return lambda v: v in allowed


def _count(v: Any) -> bool:
    return v is None or (isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 1_000_000)


def _pct(v: Any) -> bool:
    return v is None or (
        isinstance(v, int | float) and not isinstance(v, bool) and -100.0 <= v < 1_000_000
    )


def _date_or_none(v: Any) -> bool:
    return v is None or _text(_DATE)(v)


def _dates(v: Any) -> bool:
    return isinstance(v, list) and all(_text(_DATE)(d) for d in v)


def _count_or_flag(v: Any) -> bool:
    return isinstance(v, bool) or _count(v)


def _count_or_list(v: Any) -> bool:
    return isinstance(v, list) or _count(v)


def _nested(v: Any) -> bool:
    return v is None or isinstance(v, dict | list)


#: Every key a public JSON file may hold and the shape of its value. A new
#: figure is added here on purpose or it is refused.
KEYS: Mapping[str, Callable[[Any], bool]] = {
    # the sealed entries
    "v": _one_of(2),  # type: ignore[arg-type]
    "record": _text(_RECORD),
    "seq": _count,
    "kind": _one_of("declare", "session", "correction"),
    "rebuilt_on": _text(_DATE),
    "missing_before": _dates,
    "private_hash": _text(_HASH),
    "prev_hash": _text(_HASH),
    "public_hash": _text(_HASH),
    "declared_on": _text(_DATE),
    "start_date": _text(_DATE),
    "session": _text(_DATE),
    "return_pct": _pct,
    "return_pct_old": _pct,
    "return_pct_new": _pct,
    "stage": _one_of(*STAGES),
    "fills": _count,
    "cash_flows": _count,
    "corrects": _count,
    # the figures
    "label": lambda v: isinstance(v, str),
    "name": lambda v: isinstance(v, str),
    "state": _one_of("published"),
    "money": _one_of("real_money", "paper"),
    "through": _date_or_none,
    "updated_on": _text(_DATE),
    "sessions": _count,
    "paper_sessions_before": _count,
    "missing_sessions": _dates,
    "rebuilt_sessions": _count,
    "result_pct": _pct,
    "yearly_pct": _pct,
    "worst_drop_pct": _pct,
    "pct": _pct,
    "proof": _nested,
    "needed": _count,
    "proven": lambda v: isinstance(v, bool),
    "corrections": _count,
    "newest_seq": _count,
    "stamped_seq": _count,
    "growth_pct": _nested,
    "index": _nested,
    # the count of the person's records
    "counts": _nested,
    "declared": _count,
    "running": _count,
    "stopped": _count_or_flag,
    "losing": _count_or_flag,
    "published": _count_or_list,
    "not_published": _count,
    "withdrawn": _count,
    # the outside timestamps
    "service": _text(_SERVICE),
    "receipt": _text(_RECEIPT),
    "stamped_at": _text(_INSTANT),
}


@dataclass(frozen=True)
class PrivateWords:
    """What this install knows to be private, by kind."""

    words: Mapping[str, frozenset[str]]


def check_label(label: str) -> str:
    """The label the owner chose, tidied. Refused when it holds anything a
    public file may not."""
    text = " ".join(label.split())
    if not text:
        raise RecordError("give the public record a label")
    if len(text) > LABEL_MAX:
        raise RecordError(f"the label is longer than {LABEL_MAX} characters")
    if not text.isprintable():
        raise RecordError("the label holds a character that cannot be shown")
    if _EMAIL.search(text) or "@" in text:
        raise RecordError("the label holds an email address")
    if _MONEY.search(text) or any(
        not _YEAR.fullmatch(n.strip(" .,")) for n in _LONG_NUMBER.findall(text)
    ):
        raise RecordError("the label holds an amount of money or a long number")
    if "://" in text or "www." in text.lower():
        raise RecordError("the label holds a web address")
    if found := promising_words(text):
        raise RecordError(f"the label promises or urges: {', '.join(found)}")
    return text


def _column(state: SqliteState, sql: str, args: Iterable[Any] = ()) -> set[str]:
    return {str(r[0]).strip() for r in state.sql(sql, list(args)) if r[0]}


def private_words(state: SqliteState, record: Record) -> PrivateWords:
    """Every private word that could say who the owner is or what the
    portfolio holds."""
    pf = record.portfolio_id
    emails = _column(state, "SELECT email FROM users WHERE email IS NOT NULL")
    names = _column(state, "SELECT display_name FROM users WHERE kind = 'human'")
    owner = _column(
        state,
        "SELECT u.display_name FROM users u JOIN portfolios p ON p.owner_id = u.id WHERE p.id = ?",
        [pf],
    )
    #: each part of the owner's own name, and the name in the email address
    parts = {w for n in owner for w in re.split(r"[\s._-]+", n) if len(w) >= 3}
    parts |= {e.split("@")[0] for e in emails if len(e.split("@")[0]) >= 4}
    accounts = _column(
        state, "SELECT external_account_id FROM portfolios WHERE external_account_id IS NOT NULL"
    ) | _column(state, "SELECT external_account_id FROM broker_accounts")
    tickers = _column(state, "SELECT DISTINCT ticker FROM orders WHERE portfolio_id = ?", [pf])
    tickers |= _column(state, "SELECT DISTINCT ticker FROM fills WHERE portfolio_id = ?", [pf])
    for row in state.sql(
        "SELECT positions_json FROM portfolio_snapshots WHERE portfolio_id = ?"
        " AND positions_json <> '{}'",
        [pf],
    ):
        tickers |= set(json.loads(row[0]))
    tickers.add(record.benchmark)
    orders = _column(state, "SELECT client_id FROM orders WHERE portfolio_id = ?", [pf])
    return PrivateWords(
        {
            "an email": frozenset(emails),
            "a name": frozenset(names | parts),
            "an account number": frozenset(accounts),
            "a portfolio": frozenset({pf}),
            "an order": frozenset(orders),
            "a ticker": frozenset(tickers | {t.split(".")[0] for t in tickers}),
            "a strategy": frozenset(record.versions),
        }
    )


def _holds(text: str, word: str, *, exact_case: bool) -> bool:
    flags = 0 if exact_case else re.IGNORECASE
    return re.search(rf"(?<![\w]){re.escape(word)}(?![\w])", text, flags) is not None


def _json_problems(name: str, value: Any, out: set[str]) -> None:
    if isinstance(value, dict):
        for key, inner in value.items():
            check = KEYS.get(key)
            if check is None or not check(inner):
                out.add(f"{name}: {key!r} is not a figure that may be public")
            _json_problems(name, inner, out)
    elif isinstance(value, list):
        for inner in value:
            _json_problems(name, inner, out)


def _parsed(name: str, text: str) -> list[Any] | None:
    if name.endswith(".jsonl"):
        return [json.loads(line) for line in text.splitlines()]
    return [json.loads(text)] if name.endswith(".json") else None


#: Values that are random by nature. In a receipt a one-letter ticker always
#: shows, and a hash that ends in ``5cad`` reads as Canadian dollars. One is
#: passed over only when it has exactly its own shape, checked by ``KEYS``.
_RANDOM = frozenset({"receipt", "record", "private_hash", "prev_hash", "public_hash"})


def _without_random(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            k: _without_random(v)
            for k, v in value.items()
            if not (k in _RANDOM and isinstance(v, str) and KEYS[k](v))
        }
    return [_without_random(v) for v in value] if isinstance(value, list) else value


def privacy_problems(
    files: PublicFiles, private: PrivateWords, *, own_words: Mapping[str, str] | None = None
) -> list[str]:
    """What in ``files`` may not be public, one plain phrase each.
    ``own_words`` is the text each page always holds, by file name: a
    private word that is also one of those (a person called Day) does not
    count there."""
    out: set[str] = set()
    own = own_words or {}
    for f in files.files:
        text = _DATA_URI.sub("", f.content.decode("utf-8"))
        parsed = _parsed(f.name, text)
        if parsed is not None:
            _json_problems(f.name, parsed, out)
            text = json.dumps(_without_random(parsed), ensure_ascii=False)
        if _EMAIL.search(text):
            out.add(f"{f.name}: an email")
        if _MONEY.search(text):
            out.add(f"{f.name}: an amount of money")
        for kind, words in private.words.items():
            exact = kind == "a ticker"  # "A" is a ticker, "a" is a word
            if any(
                _holds(text, w, exact_case=exact)
                and not _holds(own.get(f.name, ""), w, exact_case=exact)
                for w in words
                if w
            ):
                out.add(f"{f.name}: {kind}")
    return sorted(out)
