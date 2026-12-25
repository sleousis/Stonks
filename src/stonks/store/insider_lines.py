"""Which stored insider trade lines stand (DuckDB 042).

An ownership report lists one line per lot, and every line is stored. An
amendment is a report of its own that names no lines: SEC Form 4, general
instruction 9, asks for the lines it adds or corrects, in full, and for no
other. So it never takes the place of the whole earlier report. Each of its
lines takes the place of the earlier line of the same person it gives again:

- the same trade day and code, and the same price or the same holding
  after the trade (the size or the price was corrected), or
- the same size and price, and the same day or code (the other one was
  corrected).

A line that matches none of these is a trade the first report left out, and
stands beside it. So is a line of another size that starts at the holding the
earlier one ended with, or ends where that one started: it is the lot next to
it. An amendment that only leaves a line out does not say so,
and that line stays.

Two more copies count once: a report that repeats an earlier line in full
(the same report filed again, or held from two sources), and the lines of
one report stored both without and with their number.

:func:`replaced_by` works this out in the order the reports became known, so
the lines that stand at any decision are those known by then whose
replacement was not (P12). :func:`standing` reads that off.

Pure pandas, shared by the lake and the point-in-time view."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from typing import Any, NamedTuple

import numpy as np
import pandas as pd

from stonks.frames import column

__all__ = ["AMENDED_FORM", "REPLACED_BY", "replaced_by", "standing"]

#: Column of a versions frame: the position of the line that took this
#: line's place, -1 while none did.
REPLACED_BY = "replaced_by"
#: The form type of an amended ownership report.
AMENDED_FORM = "4/A"


class _Line(NamedTuple):
    day: int
    code: str | None
    shares: float | None
    price: float | None
    #: shares held after the trade, and before it
    after: float | None
    before: float | None


def _same(a: Any, b: Any) -> bool:
    """Both known and equal: a missing figure is no evidence."""
    return a is not None and a == b


def _changed(a: Any, b: Any) -> bool:
    return a is not None and b is not None and a != b


def _repeats(new: _Line, old: _Line) -> bool:
    """A later report that is no amendment gives the whole line again."""
    return (
        new.day == old.day
        and new.code == old.code
        and _same(new.shares, old.shares)
        and _same(new.price, old.price)
        and not _changed(new.after, old.after)
    )


def _kept(new: _Line, old: _Line) -> int:
    """How many figures an amended line shares with the earlier line it
    corrects, 0 when they are two trades (module doc)."""
    day, code = new.day == old.day, new.code == old.code
    shares, price = _same(new.shares, old.shares), _same(new.price, old.price)
    after = _same(new.after, old.after)
    if day and code:
        # one size at another price and another holding is the next lot, and
        # so is another size that goes on from the holding of the earlier one
        next_lot = _changed(new.price, old.price) and _changed(new.after, old.after)
        beside = _same(new.before, old.after) or _same(new.after, old.before)
        same = after or (shares and not next_lot) or (price and not beside)
    else:
        same = shares and price and (day or (code and not _changed(new.after, old.after)))
    return day + code + shares + price + after if same else 0


def standing(versions: pd.DataFrame, known: np.ndarray | None = None) -> np.ndarray:
    """Which rows of ``versions`` (with :data:`REPLACED_BY`) stand among
    those ``known`` (``None``: all of them)."""
    by = versions[REPLACED_BY].to_numpy(dtype=np.int64)
    seen = np.ones(len(by), dtype=bool) if known is None else np.asarray(known, dtype=bool)
    gone = by >= 0
    gone[gone] = seen[by[gone]]
    return seen & ~gone


def replaced_by(rows: pd.DataFrame) -> np.ndarray:
    """For each row of one ticker's lines, the position of the line that
    took its place, or -1 (module doc). ``rows`` holds the columns of
    ``insider_transactions``, in any order."""
    out = np.full(len(rows), -1, dtype=np.int64)
    if len(rows) < 2:
        return out
    accession, link = _texts(rows, "accession_number"), _texts(rows, "sec_link")
    report = [a or b or "" for a, b in zip(accession, link, strict=True)]
    numbered = rows["line"].notna().tolist()
    first: dict[str, int] = {}
    for i, name in enumerate(report):
        if name and numbered[i]:
            first.setdefault(name, i)
    for i, name in enumerate(report):
        if not numbered[i] and name in first:
            out[i] = first[name]

    owners: dict[str, dict[tuple[int, str], list[int]]] = defaultdict(lambda: defaultdict(list))
    moments = _moments(rows)
    for i, owner in enumerate(_owners(rows)):
        if out[i] < 0:
            owners[owner][moments[i], report[i]].append(i)
    lines = _lines(rows)
    amended = [form == AMENDED_FORM for form in _texts(rows, "form")]
    for reports in owners.values():
        if len(reports) > 1:
            _replace(out, lines, amended, [reports[k] for k in sorted(reports)])
    return out


def _replace(
    out: np.ndarray, lines: list[_Line], amended: list[bool], reports: Iterable[list[int]]
) -> None:
    """One person's reports, oldest first: note which line each new line
    takes the place of. Every line replaces and is replaced once."""
    by_day: dict[Any, list[int]] = defaultdict(list)
    by_size: dict[Any, list[int]] = defaultdict(list)
    for report in reports:
        pairs: list[tuple[int, int, int, int]] = []
        for rank, new in enumerate(report):
            line = lines[new]
            near = by_day[line.day]
            if amended[new]:
                near = [*near, *(o for o in by_size[line[1:4]] if lines[o].day != line.day)]
            for old in near:
                if out[old] >= 0:
                    continue
                kept = _kept(line, lines[old]) if amended[new] else 5 * _repeats(line, lines[old])
                if kept:
                    pairs.append((-kept, rank, new, old))
        taken: set[int] = set()
        # the closest line first, so a full copy never takes another's place
        for _, _, new, old in sorted(pairs):
            if new not in taken and out[old] < 0:
                taken.add(new)
                out[old] = new
        for new in report:
            by_day[lines[new].day].append(new)
            by_size[lines[new][1:4]].append(new)


def _texts(rows: pd.DataFrame, name: str) -> list[str | None]:
    return [v if isinstance(v, str) and v else None for v in rows[name]]


def _owners(rows: pd.DataFrame) -> list[str]:
    """The person behind each line: the SEC number, else the name."""
    names = zip(_texts(rows, "owner_cik"), _texts(rows, "owner_name"), strict=True)
    return [cik.lstrip("0") if cik else f"name:{name}" for cik, name in names]


def _lines(rows: pd.DataFrame) -> list[_Line]:
    def figures(name: str) -> list[float | None]:
        values = pd.Series(pd.to_numeric(column(rows, name), errors="coerce"))
        return [None if v != v else v for v in values.tolist()]

    shares, after = figures("shares"), figures("post_transaction_amount")
    sides = _texts(rows, "acquired_disposed")
    return [
        _Line(*line)
        for line in zip(
            _stamps(pd.to_datetime(rows["transaction_date"])),
            _texts(rows, "transaction_code"),
            shares,
            figures("price"),
            after,
            [_held_before(*line) for line in zip(sides, shares, after, strict=True)],
            strict=True,
        )
    ]


def _held_before(side: str | None, shares: float | None, after: float | None) -> float | None:
    """The holding a trade started from, ``None`` when the line does not say."""
    if shares is None or after is None or side not in ("A", "D"):
        return None
    return round(after - shares if side == "A" else after + shares, 4)


def _stamps(times: pd.Series) -> list[int]:
    """Times as numbers. A missing one sorts before all others."""
    return times.to_numpy(dtype="datetime64[ns]").astype(np.int64).tolist()


def _moments(rows: pd.DataFrame) -> list[int]:
    """When each line's report became known, to sort by: its acceptance
    time, else the day after its filing date, else before all others."""
    accepted = pd.to_datetime(rows["known_at"])
    by_filing = pd.to_datetime(rows["filing_date"]) + pd.Timedelta(days=1)
    return _stamps(accepted.where(accepted.notna(), by_filing))
