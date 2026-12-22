"""The sampled second-source check of stored history (REQ-LEAD-HIST-13).

The daily price check (:mod:`stonks.production.price_check`) only looks at
today's close of held and signalled names. This one draws a random sample
of all stored history and compares it with a second source:

- **prices**: random stored daily bars, split days and dividend ex-days.
  For each point the one-day adjusted return into that day is compared
  with the second source's (a :class:`~stonks.production.price_check.SecondSource`,
  Yahoo by default). Returns, not levels, so two sources that adjust from
  different bases still agree, while a split or dividend one of them
  missed, or a wrong close, shows up.
- **statements**: random stored statement values (the vendor's current
  figures) against the SEC's figure for the same company, line item,
  period end (within a week) and period length, from
  ``filed_fact_versions`` (REQ-LEAD-HIST-8, the latest version of each
  figure). A value with no SEC figure is not compared. Sign conventions
  differ between sources for costs and outflows, so a value that only
  differs in sign matches.

Each half has a match rate and a gate: 99% for prices and 97% for
statements by default. A half with nothing to compare neither passes nor
alerts.
"""

from __future__ import annotations

import json
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Literal

import pandas as pd

from stonks.production.price_check import SecondBar, SecondSource
from stonks.store.bars import prices_relation

__all__ = [
    "PricePoint",
    "SampleCheck",
    "SampleHalf",
    "compare_price_points",
    "compare_statement_values",
    "latest_sample_check",
    "record_sample_check",
    "run_sample_check",
    "sample_check_due",
    "sample_price_points",
    "sample_statement_values",
]

PointKind = Literal["close", "split", "dividend"]
#: The statement tables a sample draws from.
STATEMENTS = ("income_statement", "balance_sheet", "cash_flow_statement")
#: Days in an average quarter, to turn a period's length into quarters.
_QUARTER_DAYS = 365.25 / 4
#: How far a vendor's period end may sit from the SEC's (fiscal weeks).
_PERIOD_SLACK = timedelta(days=7)
#: Calendar days of history fetched before a sampled day, for the day before.
_LOOKBACK = timedelta(days=10)


@dataclass(frozen=True, order=True)
class PricePoint:
    ticker: str
    day: date
    kind: PointKind


@dataclass(frozen=True)
class SampleHalf:
    kind: Literal["prices", "statements"]
    #: Points or values drawn.
    sampled: int
    #: Those the second source could check.
    compared: int
    matched: int
    min_match_rate: float
    #: One dict per miss, with the stored and the reference figure.
    misses: list[dict[str, Any]] = field(default_factory=list)

    @property
    def unknown(self) -> int:
        return self.sampled - self.compared

    @property
    def match_rate(self) -> float | None:
        return self.matched / self.compared if self.compared else None

    @property
    def passed(self) -> bool:
        rate = self.match_rate
        return rate is not None and rate >= self.min_match_rate

    @property
    def alert(self) -> bool:
        rate = self.match_rate
        return rate is not None and rate < self.min_match_rate

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "sampled": self.sampled,
            "compared": self.compared,
            "matched": self.matched,
            "unknown": self.unknown,
            "match_rate": self.match_rate,
            "min_match_rate": self.min_match_rate,
            "passed": self.passed,
            "alert": self.alert,
            "misses": [{k: _plain(v) for k, v in m.items()} for m in self.misses],
        }


@dataclass(frozen=True)
class SampleCheck:
    source: str
    prices: SampleHalf
    statements: SampleHalf

    @property
    def alert(self) -> bool:
        return self.prices.alert or self.statements.alert

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "alert": self.alert,
            "prices": self.prices.to_dict(),
            "statements": self.statements.to_dict(),
        }


def _plain(value: Any) -> Any:
    if isinstance(value, date):
        return value.isoformat()
    if value is None or (isinstance(value, float) and value != value):
        return None
    return value


def _seed(rng: random.Random) -> int:
    """A seed for the lake's own sampling, drawn from ``rng``."""
    return rng.randrange(2**31)


def _day(value: Any) -> date:
    return date.fromisoformat(pd.Timestamp(value).strftime("%Y-%m-%d"))


# ---- prices ------------------------------------------------------------------------------


def _vendor_return(frame: pd.DataFrame, day: date) -> tuple[date, float] | None:
    """The vendor's previous bar day and its adjusted return into ``day``."""
    days = [_day(d) for d in frame["date"]]
    if day not in days:
        return None
    i = days.index(day)
    if i == 0:
        return None
    now, before = frame["adj_close"].iloc[i], frame["adj_close"].iloc[i - 1]
    if not before or not now or pd.isna(before) or pd.isna(now):
        return None
    return days[i - 1], float(now) / float(before) - 1.0


def compare_price_points(
    points: Sequence[PricePoint],
    vendor: Mapping[str, pd.DataFrame],
    second: Mapping[str, list[SecondBar] | Exception],
    *,
    tolerance: float = 0.005,
    min_match_rate: float = 0.99,
) -> SampleHalf:
    """Each point's one-day adjusted return in ``vendor`` (frames with
    ``date`` and ``adj_close``) against the same days in ``second``. A
    point matches when the two returns differ by at most ``tolerance``."""
    compared = matched = 0
    misses: list[dict[str, Any]] = []
    for point in points:
        frame = vendor.get(point.ticker)
        bars = second.get(point.ticker)
        if frame is None or frame.empty or not isinstance(bars, list):
            continue
        ours = _vendor_return(frame, point.day)
        if ours is None:
            continue
        before_day, ours_return = ours
        by_day = {b.day: b for b in bars}
        now, before = by_day.get(point.day), by_day.get(before_day)
        if now is None or before is None or not now.adj_close or not before.adj_close:
            continue
        theirs = now.adj_close / before.adj_close - 1.0
        compared += 1
        if abs(ours_return - theirs) <= tolerance:
            matched += 1
            continue
        misses.append(
            {
                "kind": point.kind,
                "ticker": point.ticker,
                "day": point.day,
                "value": ours_return,
                "reference": theirs,
                "reason": "adjusted return differs",
            }
        )
    return SampleHalf("prices", len(points), compared, matched, min_match_rate, misses)


def sample_price_points(lake: Any, n: int, rng: random.Random) -> list[PricePoint]:
    """Up to ``n`` random points of stored history: up to a third split
    days and dividend ex-days, the rest daily bars of random instruments
    (never the first stored bar, which has no day before it)."""
    # drawn in the lake, so a full dividends table is never read whole
    actions = lake.sql(
        "SELECT * FROM (SELECT ticker, date AS day, 'split' AS kind FROM stock_splits"
        " UNION ALL SELECT ticker, ex_date AS day, 'dividend' AS kind FROM dividends)"
        f" USING SAMPLE reservoir({int(n // 3)} ROWS) REPEATABLE ({_seed(rng)})"
    )
    points = sorted(
        PricePoint(str(r["ticker"]), _day(r["day"]), r["kind"]) for r in actions.to_dict("records")
    )
    tickers = sorted(str(t) for t in lake.sql("SELECT id FROM instruments")["id"])
    rng.shuffle(tickers)
    days_of: dict[str, list[Any]] = {}
    seen = set(points)
    for _ in range(3 * n):
        if len(points) >= n or not tickers:
            break
        ticker = rng.choice(tickers)
        if ticker not in days_of:
            days_of[ticker] = sorted(
                lake.sql(
                    f"SELECT date FROM {prices_relation(lake, [ticker])} WHERE ticker = ?",
                    [ticker],
                )["date"]
            )
        days = days_of[ticker]
        if len(days) < 2:
            tickers.remove(ticker)
            continue
        point = PricePoint(ticker, _day(days[rng.randrange(1, len(days))]), "close")
        if point not in seen:
            seen.add(point)
            points.append(point)
    return points


def _vendor_frames(lake: Any, points: Sequence[PricePoint]) -> dict[str, pd.DataFrame]:
    out: dict[str, pd.DataFrame] = {}
    for ticker in sorted({p.ticker for p in points}):
        days = [p.day for p in points if p.ticker == ticker]
        out[ticker] = lake.sql(
            f"SELECT date, adj_close FROM {prices_relation(lake, [ticker])}"
            " WHERE ticker = ? AND date >= ? AND date <= ? ORDER BY date",
            [ticker, min(days) - _LOOKBACK, max(days)],
        )
    return out


def _second_series(
    second: SecondSource, points: Sequence[PricePoint]
) -> dict[str, list[SecondBar] | Exception]:
    out: dict[str, list[SecondBar] | Exception] = {}
    for ticker in sorted({p.ticker for p in points}):
        days = [p.day for p in points if p.ticker == ticker]
        out.update(second.series([ticker], min(days) - _LOOKBACK, max(days)))
    return out


# ---- statements --------------------------------------------------------------------------


def _quarters(start: Any, end: Any) -> int:
    if start is None or pd.isna(start):
        return 0
    return round((pd.Timestamp(end) - pd.Timestamp(start)).days / _QUARTER_DAYS)


def compare_statement_values(
    values: pd.DataFrame,
    facts: pd.DataFrame,
    *,
    tolerance: float = 0.005,
    min_match_rate: float = 0.97,
) -> SampleHalf:
    """``values`` (``ticker``, ``frequency`` Q or A, ``period_end``,
    ``line_item``, ``value``) against ``facts`` (the latest version of each
    filed figure). A value matches a figure of the same ticker and line
    item whose period ends within a week of it and that covers one quarter
    (``Q``), four (``A``) or an instant, within ``tolerance`` of it."""
    index: dict[tuple[str, str], list[tuple[date, int, float]]] = {}
    for f in facts.to_dict("records"):
        key = (str(f["ticker"]), str(f["line_item"]))
        index.setdefault(key, []).append(
            (
                _day(f["period_end"]),
                _quarters(f["period_start"], f["period_end"]),
                float(f["value"]),
            )
        )
    compared = matched = 0
    misses: list[dict[str, Any]] = []
    for row in values.to_dict("records"):
        length = 4 if row["frequency"] == "A" else 1
        end = _day(row["period_end"])
        found = [
            v
            for d, q, v in index.get((str(row["ticker"]), str(row["line_item"])), [])
            if abs(d - end) <= _PERIOD_SLACK and q in (0, length)
        ]
        if not found:
            continue
        compared += 1
        value = float(row["value"])
        close = [ref for ref in found if abs(abs(value) - abs(ref)) <= tolerance * abs(ref)]
        if close:
            matched += 1
            continue
        nearest = min(found, key=lambda ref: abs(abs(value) - abs(ref)))
        misses.append(
            {
                "ticker": row["ticker"],
                "statement": row.get("statement"),
                "frequency": row["frequency"],
                "period_end": end,
                "line_item": row["line_item"],
                "value": value,
                "reference": nearest,
                "reason": "differs",
            }
        )
    return SampleHalf("statements", len(values), compared, matched, min_match_rate, misses)


def sample_statement_values(lake: Any, n: int, rng: random.Random) -> pd.DataFrame:
    """Up to ``n`` random stored statement values of companies the SEC data
    covers, one line item each, from the line items both sources name."""
    from stonks.ingest.sources.sec_facts import LINE_ITEMS

    covered = sorted(
        str(t) for t in lake.sql("SELECT DISTINCT ticker FROM filed_fact_versions")["ticker"]
    )
    if not covered:
        return pd.DataFrame(
            columns=["ticker", "statement", "frequency", "period_end", "line_item", "value"]
        )
    frames: list[pd.DataFrame] = []
    for table in STATEMENTS:
        columns = set(lake.sql(f"SELECT * FROM {table} LIMIT 0").columns)
        items = sorted(set(LINE_ITEMS) & columns)
        if not items:
            continue
        # ``n`` rows per table drawn in the lake, so a full lake is never
        # read whole; each row gives several values
        rows = lake.sql(
            f"SELECT * FROM (SELECT ticker, frequency, period_end, {', '.join(items)}"
            f" FROM {table} WHERE ticker = ANY(?))"
            f" USING SAMPLE reservoir({int(n)} ROWS) REPEATABLE ({_seed(rng)})",
            [covered],
        )
        long = rows.melt(
            id_vars=["ticker", "frequency", "period_end"],
            value_vars=items,
            var_name="line_item",
            value_name="value",
        ).dropna(subset=["value"])
        long.insert(1, "statement", table)
        frames.append(long)
    if not frames:
        return pd.DataFrame(
            columns=["ticker", "statement", "frequency", "period_end", "line_item", "value"]
        )
    every = pd.concat(frames, ignore_index=True)
    if len(every) <= n:
        return every
    return every.sample(n=n, random_state=rng.randrange(2**32)).reset_index(drop=True)


def _facts_for(lake: Any, tickers: Sequence[str]) -> pd.DataFrame:
    from stonks.store.filed_facts import as_filed_values

    if not tickers:
        return pd.DataFrame(columns=["ticker", "line_item", "period_start", "period_end", "value"])
    return as_filed_values(lake.get_filed_facts(list(tickers)))


# ---- the whole check ---------------------------------------------------------------------


def run_sample_check(
    lake: Any,
    second: SecondSource,
    *,
    n_prices: int = 300,
    n_statements: int = 300,
    seed: int | None = None,
    price_tolerance: float = 0.005,
    statement_tolerance: float = 0.005,
    min_price_rate: float = 0.99,
    min_statement_rate: float = 0.97,
) -> SampleCheck:
    """Draw both samples from ``lake`` and compare them. ``seed`` makes the
    draw repeatable."""
    rng = random.Random(seed)
    points = sample_price_points(lake, n_prices, rng)
    prices = compare_price_points(
        points,
        _vendor_frames(lake, points),
        _second_series(second, points),
        tolerance=price_tolerance,
        min_match_rate=min_price_rate,
    )
    values = sample_statement_values(lake, n_statements, rng)
    statements = compare_statement_values(
        values,
        _facts_for(lake, sorted(set(values["ticker"]))),
        tolerance=statement_tolerance,
        min_match_rate=min_statement_rate,
    )
    return SampleCheck(second.name, prices, statements)


# ---- storing and reading -----------------------------------------------------------------

#: The state table of stored runs (state migration 132).
TABLE = "sample_checks"


def _has_table(state: Any) -> bool:
    rows = state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [TABLE])
    return bool(rows)


def record_sample_check(
    state: Any, check: SampleCheck, *, ran_at: datetime, seed: int | None = None
) -> int:
    """Store one run with the match rate of each half. Returns its id."""
    cur = state.execute(
        f"INSERT INTO {TABLE} (ran_at, source, seed, price_compared, price_match_rate,"
        " price_min_rate, statement_compared, statement_match_rate, statement_min_rate,"
        " alert, check_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            ran_at.isoformat(timespec="seconds"),
            check.source,
            seed,
            check.prices.compared,
            check.prices.match_rate,
            check.prices.min_match_rate,
            check.statements.compared,
            check.statements.match_rate,
            check.statements.min_match_rate,
            int(check.alert),
            json.dumps(check.to_dict(), default=str),
        ],
    )
    return int(cur.lastrowid or 0)


def _decode(row: Any) -> dict[str, Any]:
    out = dict(row)
    out["alert"] = bool(out["alert"])
    out["check"] = json.loads(out.pop("check_json") or "{}")
    return out


def latest_sample_check(state: Any) -> dict[str, Any] | None:
    """The newest stored run, decoded, or ``None`` before the first."""
    if not _has_table(state):
        return None
    rows = state.sql(f"SELECT * FROM {TABLE} ORDER BY id DESC LIMIT 1")
    return _decode(rows[0]) if rows else None


def sample_check_due(state: Any, *, now: datetime, every_days: int) -> bool:
    """True when no run is stored or the newest is ``every_days`` old. The
    job fires weekly and runs only when due, so a missed week never skips a
    month."""
    last = latest_sample_check(state)
    if last is None:
        return True
    ran_at = datetime.fromisoformat(str(last["ran_at"]))
    return now - ran_at >= timedelta(days=every_days)
