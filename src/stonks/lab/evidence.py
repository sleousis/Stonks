"""How point in time a result's data is, per year (REQ-LEAD-HIST-2 to -4).

A result that reads statements, estimates or sector labels can look better
than it was if the values it read were loaded years later and hold
corrections nobody knew then. :func:`evidence_report` counts, per year, the
values the result could read in each evidence grade
(:mod:`stonks.store.evidence`) and says in one sentence which years are not
point in time:

- **statements**: the values a decision can read, by the year they became
  public (the filing date, else the period end). A value the SEC data holds
  counts once, as filed, since a decision reads it in place of the
  vendor's (REQ-LEAD-HIST-12). The vendor's other values take the grade of
  their period's first stored version;
- **sector labels**: per name and year, the label known by that year's end.
  A label first seen after the year (or stored before labels were
  versioned) is an old label read back, so it counts as date assumed;
- **estimates**: per name and year, a stored estimate seen by the year's
  end. Estimates are never read back (REQ-LEAD-HIST-5), so every one is
  seen live and a year without one simply has no value.

It also counts, per year, how many members had a statement value, with
active and since-delisted names apart (:func:`member_coverage`, P14), and
names the date from which statements of non-US names were stored live
(:class:`NonUsNote`): the vendor does not say whether older values were
corrected, so a verdict on earlier years is not clean.

:func:`factor_coverage` does the same member count for any factor's
values, for tear sheets and rank tests. The checks only read.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

import pandas as pd

from stonks.core.interval import Interval
from stonks.logging import get_logger
from stonks.store.evidence import EVIDENCE_GRADES, POINT_IN_TIME_GRADES, evidence_grade
from stonks.store.statement_sources import (
    PERIOD_REACH_DAYS,
    sec_figures_sql,
    sec_line_items,
    us_listed,
)

__all__ = [
    "DELISTED_GAP_POINTS",
    "ESTIMATE_TABLES",
    "POINT_IN_TIME_SHARE",
    "SECTOR_TABLES",
    "STATEMENT_TABLES",
    "EvidenceReport",
    "NonUsNote",
    "YearCoverage",
    "YearGrades",
    "evidence_issues",
    "evidence_report",
    "factor_coverage",
    "issues_of",
    "member_coverage",
    "reads_evidence",
    "strategy_evidence",
    "strategy_report",
    "years_text",
]

STATEMENT_TABLES: tuple[str, ...] = ("income_statement", "balance_sheet", "cash_flow_statement")
ESTIMATE_TABLES: tuple[str, ...] = ("analyst_forecasts",)
#: A strategy that declares one of these reads sector labels.
SECTOR_TABLES: tuple[str, ...] = ("instrument_sector_versions", "instrument_sectors")
#: A year is point in time when at least this share of its values is.
POINT_IN_TIME_SHARE = 0.95
#: Warn when the delisted names with a value trail the active ones by more.
DELISTED_GAP_POINTS = 10.0
#: A statement is a member's value for a year when it became public within
#: this many days before the year's end (an annual report lasts a year).
_VALUE_REACH_DAYS = 400
_EPOCH = datetime(1971, 1, 1)

_log = get_logger("stonks.lab.evidence")


@dataclass(frozen=True)
class YearGrades:
    """The values one result could read in one year, per evidence grade."""

    year: int
    counts: dict[str, int]

    @property
    def total(self) -> int:
        return sum(self.counts.values())

    def share(self, grade: str) -> float:
        return self.counts.get(grade, 0) / self.total if self.total else 0.0

    @property
    def point_in_time(self) -> bool:
        if not self.total:
            return True
        good = sum(self.counts.get(g, 0) for g in POINT_IN_TIME_GRADES)
        return good / self.total >= POINT_IN_TIME_SHARE

    def describe(self) -> str:
        """``2019: loaded later 92%, seen live 8%`` (largest first)."""
        parts = sorted(
            ((g, self.share(g)) for g in EVIDENCE_GRADES if self.counts.get(g)),
            key=lambda p: -p[1],
        )
        shown = ", ".join(f"{g.replace('_', ' ')} {round(s * 100)}%" for g, s in parts)
        return f"{self.year}: {shown}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "year": self.year,
            "counts": dict(self.counts),
            "total": self.total,
            "point_in_time": self.point_in_time,
        }


@dataclass(frozen=True)
class YearCoverage:
    """Members with a value in one year, active and since-delisted apart."""

    year: int
    active: int
    active_with_value: int
    delisted: int
    delisted_with_value: int

    @property
    def active_share(self) -> float | None:
        return self.active_with_value / self.active if self.active else None

    @property
    def delisted_share(self) -> float | None:
        return self.delisted_with_value / self.delisted if self.delisted else None

    @property
    def gap_points(self) -> float | None:
        """How many points fewer delisted names have a value."""
        a, d = self.active_share, self.delisted_share
        return None if a is None or d is None else (a - d) * 100.0

    @property
    def warn(self) -> bool:
        gap = self.gap_points
        return gap is not None and gap > DELISTED_GAP_POINTS

    def describe(self) -> str:
        a, d = self.active_share, self.delisted_share
        active = f"{round(a * 100)}% of {self.active} active" if a is not None else "no active"
        gone = f"{round(d * 100)}% of {self.delisted} delisted" if d is not None else "no delisted"
        return f"{self.year}: {active}, {gone}"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self) | {"gap_points": self.gap_points, "warn": self.warn}


@dataclass(frozen=True)
class NonUsNote:
    """Statements of non-US names are point in time only from ``first_live``
    (``None``: never stored live yet), REQ-LEAD-HIST-4."""

    tickers: tuple[str, ...]
    first_live: date | None

    def sentence(self) -> str:
        n = len(self.tickers)
        names = f"{n} non-US name" + ("s" if n != 1 else "")
        if self.first_live is None:
            return (
                f"Not point in time: statements of {names} were never stored live, so every "
                "year may hold corrected values. A pass here is not clean."
            )
        return (
            f"Not point in time before {self.first_live.isoformat()}: statements of {names} "
            "are stored live only from that date, and the vendor does not say whether older "
            "values were corrected. A pass is not clean on earlier years."
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "tickers": list(self.tickers),
            "first_live": self.first_live.isoformat() if self.first_live else None,
            "sentence": self.sentence(),
        }


@dataclass
class EvidenceReport:
    statements: list[YearGrades] = field(default_factory=list)
    sectors: list[YearGrades] = field(default_factory=list)
    estimates: list[YearGrades] = field(default_factory=list)
    #: Members with a statement value per year (empty without statements).
    coverage: list[YearCoverage] = field(default_factory=list)
    non_us: NonUsNote | None = None
    #: The same count per statement table read, so a gap in one input is
    #: not hidden by another (REQ-LEAD-HIST-3).
    by_table: dict[str, list[YearCoverage]] = field(default_factory=dict)

    def short_tables(self) -> dict[str, list[int]]:
        """Per table, the years its delisted names trail by too much."""
        out: dict[str, list[int]] = {}
        for table, rows in self.by_table.items():
            if years := [c.year for c in rows if c.warn]:
                out[table] = years
        return out

    def bad_years(self, kind: str) -> list[int]:
        grades: list[YearGrades] = getattr(self, kind)
        return [g.year for g in grades if not g.point_in_time]

    @property
    def not_point_in_time(self) -> bool:
        return bool(self.bad_years("statements") or self.bad_years("sectors"))

    def sentence(self) -> str:
        """Which years are not point in time, in one sentence."""
        parts = []
        if years := self.bad_years("statements"):
            parts.append(f"statements in {years_text(years)}")
        if years := self.bad_years("sectors"):
            parts.append(f"sector labels in {years_text(years)}")
        if parts:
            return (
                f"Not point in time: {' and '.join(parts)}. Those values were loaded later "
                "or have an assumed date, so they may hold corrections nobody knew then."
            )
        if self.statements or self.sectors or self.estimates:
            return "Every year is point in time."
        return ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "sentence": self.sentence(),
            "statements": [g.to_dict() for g in self.statements],
            "sectors": [g.to_dict() for g in self.sectors],
            "estimates": [g.to_dict() for g in self.estimates],
            "coverage": [c.to_dict() for c in self.coverage],
            "non_us": self.non_us.to_dict() if self.non_us else None,
            "by_table": {t: [c.to_dict() for c in rows] for t, rows in self.by_table.items()},
        }


#: Statement tables in words, for messages.
_TABLE_WORDS: dict[str, str] = {
    "income_statement": "income statement",
    "balance_sheet": "balance sheet",
    "cash_flow_statement": "cash flow statement",
}


def years_text(years: Sequence[int]) -> str:
    """``[2015, 2016, 2017, 2020]`` reads ``2015 to 2017 and 2020``."""
    spans: list[tuple[int, int]] = []
    for y in sorted(set(years)):
        if spans and y == spans[-1][1] + 1:
            spans[-1] = (spans[-1][0], y)
        else:
            spans.append((y, y))
    words = [str(a) if a == b else f"{a} to {b}" for a, b in spans]
    if len(words) <= 1:
        return "".join(words)
    return f"{', '.join(words[:-1])} and {words[-1]}"


def reads_evidence(tables: Iterable[str]) -> bool:
    """True when a result reading ``tables`` should show its evidence."""
    return bool(set(tables) & {*STATEMENT_TABLES, *ESTIMATE_TABLES})


def _statement_rows(
    lake: Any, tickers: list[str], tables: Iterable[str], lo: date, hi: date
) -> pd.DataFrame:
    """The statement values of ``tickers`` public in ``[lo, hi]``: per table,
    ticker, public day and grade, how many ``values``. The SEC's figures as
    first filed count as filed, and the vendor's values are those the SEC
    data lacks, in each period's first stored version."""
    parts = [_table_values(lake, t, tickers, lo, hi) for t in STATEMENT_TABLES if t in set(tables)]
    found = [p for p in parts if not p.empty]
    if not found:
        return pd.DataFrame(columns=["tbl", "ticker", "public", "grade", "values"])
    df = pd.concat(found, ignore_index=True)
    grades = [
        g if isinstance(g, str) else evidence_grade(_dt(k), _day(f))
        for g, k, f in zip(df["evidence_grade"], df["known_at"], df["filing_date"], strict=True)
    ]
    return pd.DataFrame(
        {
            "tbl": df["tbl"].to_numpy(),
            "ticker": df["ticker"].to_numpy(),
            "public": pd.to_datetime(df["public"]).dt.date.to_numpy(),
            "grade": grades,
            "values": df["n"].astype(int).to_numpy(),
        }
    )


def _table_values(lake: Any, table: str, tickers: list[str], lo: date, hi: date) -> pd.DataFrame:
    """:func:`_statement_rows` of one table, before the grades are read."""
    columns = [
        str(r[0])
        for r in lake.con.execute(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_schema = 'main' AND table_name = ? AND data_type = 'DOUBLE'"
            " ORDER BY ordinal_position",
            [table],
        ).fetchall()
    ]
    from_sec = set(sec_line_items(columns))

    def stored(column: str) -> str:
        there = f"(v.{column} IS NOT NULL AND NOT isnan(v.{column}))"
        if column in from_sec:
            there = f"({there} AND NOT COALESCE(list_contains(s.items, '{column}'), FALSE))"
        return f"CAST({there} AS INTEGER)"

    values = " + ".join(stored(c) for c in columns) or "0"
    public = "COALESCE(filing_date, period_end)"
    sql = f"""
        WITH versions AS (
            SELECT * FROM {table}_versions WHERE ticker = ANY($tickers)
            UNION ALL BY NAME
            SELECT c.*, CAST(COALESCE(c.filing_date, c.period_end) AS TIMESTAMP) AS known_at,
                   CASE WHEN c.filing_date IS NULL THEN 'date_assumed'
                        ELSE 'loaded_later' END AS evidence_grade
              FROM {table} c
             WHERE c.ticker = ANY($tickers)
               AND NOT EXISTS (SELECT 1 FROM {table}_versions x
                                WHERE x.ticker = c.ticker AND x.period_end = c.period_end
                                  AND x.frequency = c.frequency)
        ),
        vendor AS (
            SELECT * FROM versions
           QUALIFY row_number() OVER (PARTITION BY ticker, period_end, frequency
                                      ORDER BY known_at) = 1
        ),
        sec AS (
            SELECT f.ticker, f.frequency, f.period_end, list(f.line_item) AS items,
                   min(f.filing_date) AS filing_date
              FROM ({sec_figures_sql(table, columns, as_first_filed=True, tickers="$us")}) f
             WHERE f.ticker NOT IN (SELECT ticker FROM vendor
                                     WHERE upper(trim(COALESCE(currency, ''))) NOT IN ('', 'USD'))
             GROUP BY ALL
        ),
        matched AS (
            SELECT s.ticker, s.frequency, v.period_end, s.items
              FROM sec s JOIN vendor v
                ON v.ticker = s.ticker AND v.frequency = s.frequency
               AND abs(date_diff('day', v.period_end, s.period_end)) <= {PERIOD_REACH_DAYS}
           QUALIFY row_number() OVER (
                       PARTITION BY s.ticker, s.frequency, s.period_end
                       ORDER BY abs(date_diff('day', v.period_end, s.period_end))) = 1
        ),
        held AS (
            SELECT ticker, frequency, period_end, flatten(list(items)) AS items
              FROM matched GROUP BY ALL
        ),
        counted AS (
            SELECT v.ticker, v.filing_date, v.period_end, v.known_at, v.evidence_grade,
                   {values} AS n
              FROM vendor v LEFT JOIN held s USING (ticker, frequency, period_end)
            UNION ALL
            SELECT ticker, filing_date, period_end, NULL, 'as_filed', len(items) FROM sec
        )
        SELECT '{table}' AS tbl, ticker, {public} AS public, filing_date, known_at,
               evidence_grade, n
          FROM counted WHERE n > 0 AND {public} BETWEEN $lo AND $hi"""
    us = [t for t in tickers if us_listed(t)]
    return lake.con.execute(sql, {"tickers": tickers, "us": us, "lo": lo, "hi": hi}).fetchdf()


def _dt(value: Any) -> datetime | None:
    stamp = pd.Timestamp(value)
    if pd.isna(stamp):
        return None
    return datetime.fromisoformat(stamp.isoformat())


def _day(value: Any) -> date | None:
    stamp = pd.Timestamp(value)
    if pd.isna(stamp):
        return None
    return date.fromisoformat(str(stamp)[:10])


def _year_grades(
    years: Iterable[int], grades: Iterable[str], values: Iterable[int] | None = None
) -> list[YearGrades]:
    """The count of each grade per year: one a row, or ``values`` a row."""
    counts: dict[int, dict[str, int]] = {}
    years, grades = list(years), list(grades)
    for year, grade, n in zip(years, grades, values or [1] * len(years), strict=True):
        per = counts.setdefault(int(year), {})
        per[grade] = per.get(grade, 0) + int(n)
    return [YearGrades(y, counts[y]) for y in sorted(counts)]


def _sector_grades(lake: Any, tickers: list[str], years: range) -> list[YearGrades]:
    # a label on the profile with no version is an old label too
    df = lake.con.execute(
        """SELECT v.ticker, v.known_at FROM instrument_sector_versions v
            WHERE v.ticker = ANY(?)
           UNION ALL
           SELECT i.id, NULL FROM instruments i
            WHERE i.id = ANY(?) AND (i.sector IS NOT NULL OR i.gic_sector IS NOT NULL)""",
        [tickers, tickers],
    ).fetchdf()
    if df.empty:
        return []
    stamps = pd.to_datetime(df["known_at"])
    seen: dict[str, list[pd.Timestamp]] = {}
    for ticker, stamp in zip(df["ticker"], stamps, strict=True):
        bucket = seen.setdefault(str(ticker), [])
        if not pd.isna(stamp):
            bucket.append(stamp)
    out_years, out_grades = [], []
    for year in years:
        end = pd.Timestamp(datetime(year, 12, 31, 23, 59, 59))
        for stamps_of in seen.values():
            live = any(pd.Timestamp(_EPOCH) <= s <= end for s in stamps_of)
            out_years.append(year)
            out_grades.append("seen_live" if live else "date_assumed")
    return _year_grades(out_years, out_grades)


def _estimate_grades(lake: Any, tickers: list[str], years: range) -> list[YearGrades]:
    df = lake.con.execute(
        "SELECT ticker, MIN(known_at) AS first FROM analyst_forecasts_versions"
        " WHERE ticker = ANY(?) GROUP BY ticker",
        [tickers],
    ).fetchdf()
    out_years = []
    for first in pd.to_datetime(df["first"]):
        out_years += [y for y in years if first <= pd.Timestamp(datetime(y, 12, 31, 23, 59, 59))]
    return _year_grades(out_years, ["seen_live"] * len(out_years))


def _member_years(lake: Any, tickers: list[str], start: date, end: date) -> dict[str, range]:
    cov = lake.bar_coverage(tickers, Interval.DAY_1, start, end)
    out: dict[str, range] = {}
    for row in cov.itertuples(index=False):
        first, last = _day(row.first_bar), _day(row.last_bar)
        if first is not None and last is not None:
            out[str(row.ticker)] = range(first.year, last.year + 1)
    return out


def member_coverage(
    member_years: Mapping[str, Iterable[int]],
    has_value: Mapping[str, set[int]],
    delisted: set[str],
) -> list[YearCoverage]:
    """Per year, members (``member_years``: the years each name was a member)
    and those with a value (``has_value``: the years each name had one),
    active and delisted apart (REQ-LEAD-HIST-3)."""
    tally: dict[int, list[int]] = {}
    for ticker, years in member_years.items():
        gone = ticker in delisted
        valued = has_value.get(ticker, set())
        for year in years:
            row = tally.setdefault(int(year), [0, 0, 0, 0])
            row[2 if gone else 0] += 1
            row[3 if gone else 1] += int(year in valued)
    return [YearCoverage(y, *tally[y]) for y in sorted(tally)]


def factor_coverage(
    scores: pd.DataFrame, delisted: set[str], present: pd.DataFrame | None = None
) -> list[YearCoverage]:
    """Per year of a factor's ``scores`` (dates by tickers), the names with a
    value on at least one date, active and delisted apart. A name is a
    member in a year when it has a value or is ``present`` (same shape:
    true where it traded) on one of its dates. Without ``present`` every
    column counts in every year."""
    if scores.empty:
        return []
    index = pd.DatetimeIndex(scores.index)
    years = sorted(set(index.year))
    member_years: dict[str, set[int]] = {}
    has_value: dict[str, set[int]] = {}
    aligned = (
        None
        if present is None
        else present.reindex(index=index, columns=scores.columns).fillna(False).astype(bool)
    )
    for ticker in scores.columns:
        valued = scores[ticker].notna().to_numpy()
        has_value[str(ticker)] = set(index[valued].year)
        if aligned is None:
            member_years[str(ticker)] = set(years)
        else:
            traded = aligned[ticker].to_numpy(dtype=bool)
            member_years[str(ticker)] = set(index[traded | valued].year)
    return member_coverage(member_years, has_value, delisted)


def _non_us(lake: Any, tickers: list[str], rows: pd.DataFrame) -> NonUsNote | None:
    foreign = sorted({str(t) for t in rows["ticker"] if not us_listed(str(t))})
    if not foreign:
        return None
    parts = " UNION ALL ".join(
        f"SELECT known_at, filing_date, evidence_grade FROM {t}_versions WHERE ticker = ANY(?)"
        for t in STATEMENT_TABLES
    )
    df = lake.con.execute(
        f"SELECT MIN(known_at) FROM ({parts}) WHERE evidence_grade IN ('seen_live', 'as_filed')",
        [foreign] * len(STATEMENT_TABLES),
    ).fetchone()
    first = _day(df[0]) if df and df[0] is not None else None
    return NonUsNote(tuple(foreign), first)


def evidence_report(
    lake: Any,
    tickers: Sequence[str],
    start: date,
    end: date,
    *,
    tables: Iterable[str] = (*STATEMENT_TABLES, *ESTIMATE_TABLES),
    sectors: bool = False,
) -> EvidenceReport:
    """The evidence of a result over ``tickers`` from ``start`` to ``end``
    (module doc). ``tables`` are the lake tables it reads, ``sectors`` says
    whether it groups or filters by sector label."""
    names = list(dict.fromkeys(tickers))
    report = EvidenceReport()
    if not names:
        return report
    read = set(tables)
    years = range(start.year, end.year + 1)
    if read & set(STATEMENT_TABLES):
        lo = date(start.year, 1, 1) - timedelta(days=_VALUE_REACH_DAYS)
        rows = _statement_rows(lake, names, read, lo, end)
        first_day = date(start.year, 1, 1)
        inside = pd.DataFrame(rows.loc[[d >= first_day for d in rows["public"]]])
        report.statements = _year_grades(
            [d.year for d in inside["public"]], inside["grade"], list(inside["values"])
        )
        has_value: dict[str, set[int]] = {}
        per_table: dict[str, dict[str, set[int]]] = {t: {} for t in STATEMENT_TABLES if t in read}
        for table, ticker, public in zip(rows["tbl"], rows["ticker"], rows["public"], strict=True):
            reach = public + timedelta(days=_VALUE_REACH_DAYS)
            valued = {y for y in years if public <= date(y, 12, 31) and reach >= date(y, 1, 1)}
            has_value.setdefault(str(ticker), set()).update(valued)
            per_table[str(table)].setdefault(str(ticker), set()).update(valued)
        member_years = _member_years(lake, names, start, end)
        delisted = set(lake.delisted_tickers(names))
        report.coverage = member_coverage(member_years, has_value, delisted)
        report.by_table = {
            t: member_coverage(member_years, valued, delisted) for t, valued in per_table.items()
        }
        report.non_us = _non_us(lake, names, rows)
    if read & set(ESTIMATE_TABLES):
        report.estimates = _estimate_grades(lake, names, years)
    if sectors:
        report.sectors = _sector_grades(lake, names, years)
    return report


def evidence_issues(
    lake: Any,
    tickers: Sequence[str],
    start: date,
    end: date,
    tables: Iterable[str],
    *,
    sectors: bool = False,
) -> list[tuple[str, str, dict[str, Any]]]:
    """The warnings of :func:`evidence_report` as ``(code, message,
    details)``: ``not_point_in_time`` (HIST-2), ``delisted_coverage``
    (HIST-3) and ``non_us_not_point_in_time`` (HIST-4). Empty when the
    tables hold neither statements nor estimates and ``sectors`` is off."""
    read = tuple(tables)
    if not (reads_evidence(read) or sectors):
        return []
    return issues_of(evidence_report(lake, tickers, start, end, tables=read, sectors=sectors))


def issues_of(report: EvidenceReport) -> list[tuple[str, str, dict[str, Any]]]:
    """The warnings of one :class:`EvidenceReport` (:func:`evidence_issues`)."""
    out: list[tuple[str, str, dict[str, Any]]] = []
    if report.not_point_in_time:
        details: dict[str, Any] = {}
        if report.statements:
            details["statements"] = [g.describe() for g in report.statements]
        if report.sectors:
            details["sector_labels"] = [g.describe() for g in report.sectors]
        out.append(("not_point_in_time", report.sentence(), details))
    short = [c for c in report.coverage if c.warn]
    tables_short = report.short_tables()
    if short or tables_short:
        where = (
            ", ".join(
                f"{_TABLE_WORDS.get(t, t)} in {years_text(ys)}" for t, ys in tables_short.items()
            )
            or f"statements in {years_text([c.year for c in short])}"
        )
        out.append(
            (
                "delisted_coverage",
                f"Fewer delisted names have values than active ones, by more than "
                f"{DELISTED_GAP_POINTS:.0f} points: {where}. Names that later failed are then "
                "missing from the ranking, so the result looks better than it should.",
                {
                    "years": [c.describe() for c in short],
                    "tables": tables_short,
                },
            )
        )
    if report.non_us is not None:
        out.append(
            (
                "non_us_not_point_in_time",
                report.non_us.sentence(),
                {
                    "tickers": list(report.non_us.tickers),
                    "not_clean_before": (
                        report.non_us.first_live.isoformat() if report.non_us.first_live else None
                    ),
                },
            )
        )
    return out


def strategy_evidence(
    lake: Any,
    strategy: Any,
    params: Mapping[str, Any] | None,
    tickers: Sequence[str],
    start: date,
    end: date,
) -> dict[str, Any] | None:
    """The evidence report (:meth:`EvidenceReport.to_dict`) of any result of
    ``strategy`` over ``tickers``: lab runs, backtests, Studio drafts and
    tear sheets (REQ-LEAD-HIST-2, -3). ``None`` when the strategy reads
    no statements, estimates or sector labels (its ``data_tables``), or when the
    lake cannot say: the evidence never stops a result."""
    report = strategy_report(lake, strategy, params, tickers, start, end)
    return report.to_dict() if report is not None else None


def strategy_report(
    lake: Any,
    strategy: Any,
    params: Mapping[str, Any] | None,
    tickers: Sequence[str],
    start: date,
    end: date,
) -> EvidenceReport | None:
    """:func:`strategy_evidence` as the report itself."""
    from stonks.lab.manifest import strategy_data_tables

    if strategy is None:
        return None
    tables = strategy_data_tables(strategy, params)
    sectors = bool(set(tables) & set(SECTOR_TABLES))
    if not (reads_evidence(tables) or sectors):
        return None
    try:
        return evidence_report(lake, tickers, start, end, tables=tables, sectors=sectors)
    except Exception as exc:  # a lake without these tables: the result goes on
        _log.warning("lab.evidence.failed", error=str(exc))
        return None
