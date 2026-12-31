"""DuckDB-backed analytical data lake: prices, financial statements,
extended metadata, ingest run ledger.

Schema lives in ``migrations_duckdb/*.sql``; versions are tracked in
``schema_migrations`` and applied in lexical order at ``migrate()`` time.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import duckdb
import pandas as pd

from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.corporate_actions import VolumeBasis
from stonks.core.interval import Interval
from stonks.core.timeutil import as_datetime, day_end, day_start
from stonks.frames import columns
from stonks.frames import rows as masked
from stonks.logging import get_logger
from stonks.processes import this_owner
from stonks.store import bar_series, restore_marks
from stonks.store import bar_writes as _writes
from stonks.store import instrument_ids as _ids
from stonks.store import stream_bars as _stream_bars
from stonks.store.bar_revisions import REVISED_COLUMNS
from stonks.store.bars import (
    BAR_COLUMNS,
    BAR_KEY,
    PART_FILE,
    BarBackend,
    BarStore,
    DuckDBTableBarStore,
    ParquetBarStore,
    checksums,
)
from stonks.store.duck import apply_limits, registered, watch
from stonks.store.evidence import grade_sql
from stonks.store.holdings_reports import standing_lines
from stonks.store.ingest_runs import mark_done, mark_live
from stonks.store.insider_lines import AMENDED_FORM, REPLACED_BY, replaced_by, standing
from stonks.store.macro_lags import check_lag, default_lag_sql
from stonks.store.migration_files import migration_files
from stonks.store.migration_names import check_names
from stonks.store.queries import fetch_scalar
from stonks.store.statement_versions import (
    GRADE,
    MACRO_KEY,
    estimates_known_by,
    known_versions,
)

MIGRATIONS_DIR = Path(__file__).parent / "migrations_duckdb"

# Env var that lets an operator opt into a destructive migration
# (``DROP TABLE`` / ``ALTER TABLE ... DROP COLUMN``) against data that
# currently exists. The default is to refuse — losing committed data must
# be an explicit choice, not something a routine ``stonks db init`` does
# silently.
_DESTRUCTIVE_OPT_IN_ENV = "STONKS_ALLOW_DESTRUCTIVE_MIGRATIONS"
_IDENT = r"[A-Za-z_][A-Za-z0-9_]*"
_DROP_TABLE_RE = re.compile(
    rf"\bDROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?({_IDENT})\b",
    re.IGNORECASE,
)
_DROP_COLUMN_RE = re.compile(
    rf"\bALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?({_IDENT})\s+"
    rf"DROP\s+(?:COLUMN\s+)?(?:IF\s+EXISTS\s+)?({_IDENT})\b",
    re.IGNORECASE,
)
_SQL_LINE_COMMENT_RE = re.compile(r"--[^\n]*")
# (migration file stem, target) pairs whose drop is known to be
# data-preserving because the same migration copies the data elsewhere
# first. ``target`` is a table name for DROP TABLE, ``table.column`` for
# DROP COLUMN. Shipped migrations can't be edited, and the guard only sees
# the pre-migration state, so it can't infer this from the SQL; it trusts
# this list instead. Keyed by the full file stem (not just the version) so
# a different file that happens to reuse a number isn't waved through.
#
# Shipped column drops that are deliberately NOT listed: 005 drops
# tickers.{beta, short_percent, insider_ownership_percent,
# institutional_ownership_percent, employee_count, esg_score} without
# copying the values, so a lake holding them must opt in. A fresh
# ``db init`` is unaffected because those tables are empty at that point.
_DATA_PRESERVING_DROPS: frozenset[tuple[str, str]] = frozenset(
    {
        # 003 INSERTs every prices row into bars (interval='1d') and then
        # recreates prices as a view over bars.
        ("003_intraday_bars", "prices"),
        # Rebuilds insider_transactions with a NULL-safe natural key; rows
        # are staged in a temp table and copied back (only exact natural-key
        # duplicates collapse, last-inserted wins).
        ("010_insider_natural_key", "insider_transactions"),
    }
)

_PRICE_COLS = ("ticker", "date", "open", "high", "low", "close", "adj_close", "volume")
_BAR_COLS = BAR_COLUMNS
_BAR_PK: tuple[str, ...] = BAR_KEY
# The ``bars`` table as migration 003 creates it; used to rebuild it when a
# lake moves its bars back from Parquet. MUST match 003_intraday_bars.sql.
_BARS_TABLE_DDL = """
CREATE TABLE {name} (
    ticker    VARCHAR   NOT NULL,
    timestamp TIMESTAMP NOT NULL,
    interval  VARCHAR   NOT NULL,
    open      DOUBLE,
    high      DOUBLE,
    low       DOUBLE,
    close     DOUBLE,
    adj_close DOUBLE,
    volume    BIGINT,
    PRIMARY KEY (ticker, timestamp, interval)
)
"""
_BAR_BACKEND_KEY = "bars_backend"
_INSTRUMENT_IDS = "instrument_ids"
#: How a later profile changes ``instruments.exchange``: a code that is only
#: the ticker's own suffix fills a gap, any other one replaces what is stored.
_VENUE_RULE = """CASE
    WHEN upper(CAST(EXCLUDED.exchange AS VARCHAR)) = upper(string_split(EXCLUDED.id, '.')[-1])
    THEN COALESCE(instruments.exchange, CAST(EXCLUDED.exchange AS VARCHAR))
    ELSE COALESCE(CAST(EXCLUDED.exchange AS VARCHAR), instruments.exchange) END"""
_MIGRATE_HINT = (
    "run `python -m stonks.store.bars_migrate` (or DuckDBLake.migrate_bars_to_parquet / "
    "migrate_bars_to_duckdb) to move the bars first"
)


@dataclass(frozen=True)
class BarsMigrationReport:
    """What a bar-store migration moved: ``series`` (ticker, interval)
    pairs, ``rows`` bars, ``files`` Parquet partition files involved."""

    backend: BarBackend
    series: int
    rows: int
    files: int
    seconds: float


# Wide column lists for each financial-statement table (migration 008).
# Source of truth is the SQL migration; if the two diverge an upsert will
# raise on the missing/extra column at INSERT time, which is loud enough.
_INCOME_STATEMENT_COLS: tuple[str, ...] = (
    "ticker",
    "period_end",
    "frequency",
    "filing_date",
    "currency",
    "revenue",
    "cost_of_revenue",
    "gross_profit",
    "research_development",
    "selling_general_administrative",
    "selling_marketing_expenses",
    "other_operating_expenses",
    "total_operating_expenses",
    "operating_income",
    "interest_income",
    "interest_expense",
    "net_interest_income",
    "non_operating_income_other",
    "total_other_income_expense_net",
    "income_before_tax",
    "income_tax_expense",
    "tax_provision",
    "minority_interest",
    "net_income_continuing",
    "discontinued_operations",
    "extraordinary_items",
    "non_recurring",
    "other_items",
    "effect_of_accounting_charges",
    "net_income",
    "net_income_to_common",
    "preferred_stock_adjustments",
    "ebit",
    "ebitda",
    "depreciation_amortization",
    "reconciled_depreciation",
)
_BALANCE_SHEET_COLS: tuple[str, ...] = (
    "ticker",
    "period_end",
    "frequency",
    "filing_date",
    "currency",
    "total_assets",
    "current_assets",
    "cash",
    "cash_and_equivalents",
    "cash_and_short_term_investments",
    "short_term_investments",
    "net_receivables",
    "inventory",
    "other_current_assets",
    "non_current_assets",
    "long_term_investments",
    "property_plant_equipment_net",
    "property_plant_equipment_gross",
    "accumulated_depreciation",
    "accumulated_amortization",
    "goodwill",
    "intangible_assets",
    "other_assets",
    "deferred_long_term_asset_charges",
    "non_current_assets_other",
    "earning_assets",
    "total_liabilities",
    "current_liabilities",
    "accounts_payable",
    "current_deferred_revenue",
    "short_term_debt",
    "short_long_term_debt",
    "short_long_term_debt_total",
    "other_current_liabilities",
    "non_current_liabilities",
    "long_term_debt",
    "long_term_debt_total",
    "capital_lease_obligations",
    "deferred_long_term_liabilities",
    "other_liabilities",
    "non_current_liabilities_other",
    "negative_goodwill",
    "warrants",
    "preferred_stock_redeemable",
    "total_stockholder_equity",
    "common_stock",
    "capital_stock",
    "additional_paid_in_capital",
    "retained_earnings",
    "treasury_stock",
    "accumulated_other_comprehensive_income",
    "other_stockholder_equity",
    "common_stock_total_equity",
    "preferred_stock_total_equity",
    "retained_earnings_total_equity",
    "capital_surplus",
    "total_permanent_equity",
    "noncontrolling_interest",
    "temporary_equity_redeemable_noncontrolling",
    "liabilities_and_stockholders_equity",
    "net_debt",
    "net_tangible_assets",
    "net_working_capital",
    "investments",
    "common_stock_shares_outstanding",
)
_CASH_FLOW_STATEMENT_COLS: tuple[str, ...] = (
    "ticker",
    "period_end",
    "frequency",
    "filing_date",
    "currency",
    "operating_cash_flow",
    "investing_cash_flow",
    "financing_cash_flow",
    "net_income",
    "depreciation",
    "stock_based_compensation",
    "change_in_working_capital",
    "change_to_inventory",
    "change_to_account_receivables",
    "change_to_liabilities",
    "change_to_operating_activities",
    "change_to_net_income",
    "change_receivables",
    "cash_flows_other_operating",
    "other_non_cash_items",
    "capital_expenditures",
    "investments",
    "other_cash_flows_investing",
    "dividends_paid",
    "net_borrowings",
    "issuance_of_capital_stock",
    "sale_purchase_of_stock",
    "other_cash_flows_financing",
    "change_in_cash",
    "cash_and_cash_equivalents_changes",
    "begin_period_cash_flow",
    "end_period_cash_flow",
    "exchange_rate_changes",
    "free_cash_flow",
)
_STATEMENT_PK: tuple[str, ...] = ("ticker", "period_end", "frequency")

# The two natural keys of insider_transactions (DuckDB 043). A line whose
# report gives its number is known by the report and that number.
_INSIDER_LINE_KEY_SQL = """md5(concat_ws(chr(31),
    'line', ticker, accession_number, CAST(CAST(line AS INTEGER) AS VARCHAR)
))"""
# Any other line is known by what it says. NULL-safe: each part renders as
# 'v' || value (or 'n' for NULL) so NULL and '' differ, and DATE / DOUBLE
# normalization makes 100 and 100.0 hash alike. Rows stored before DuckDB
# 043 carry the key of migration 010, which has no price and no holding, so
# it never equals this one.
_INSIDER_CONTENT_KEY_SQL = """md5(concat_ws(chr(31),
    COALESCE('v' || ticker, 'n'),
    COALESCE('v' || CAST(CAST(transaction_date AS DATE) AS VARCHAR), 'n'),
    COALESCE('v' || owner_name, 'n'),
    COALESCE('v' || transaction_code, 'n'),
    COALESCE('v' || CAST(CAST(shares AS DOUBLE) AS VARCHAR), 'n'),
    COALESCE('v' || CAST(CAST(price AS DOUBLE) AS VARCHAR), 'n'),
    COALESCE('v' || CAST(CAST(post_transaction_amount AS DOUBLE) AS VARCHAR), 'n'),
    COALESCE('v' || sec_link, 'n')
))"""
# The accession number inside a link to a report of the SEC's archive
# (.../000114036126037584/form4.xml), NULL for any other link.
_LINKED_ACCESSION_SQL = (
    "NULLIF(regexp_replace(regexp_extract(sec_link, '/([0-9]{18})/', 1),"
    " '([0-9]{10})([0-9]{2})([0-9]{6})', '\\1-\\2-\\3'), '')"
)


#: A day's FX rate settles this many days after it: a revision seen later is
#: kept, but a past figure does not move to it (REQ-BOOKS-FX-8).
FX_SETTLE_DAYS = 7


# NULL-safe natural key for filed_fact_versions (period_start is NULL for
# a figure at one instant). MUST stay identical to the comment in
# migrations_duckdb/033_filed_fact_versions.sql.
_FILED_FACT_NATURAL_KEY_SQL = """md5(concat_ws(chr(31),
    COALESCE('v' || issuer_cik, 'n'),
    COALESCE('v' || concept, 'n'),
    COALESCE('v' || unit, 'n'),
    COALESCE('v' || CAST(CAST(period_start AS DATE) AS VARCHAR), 'n'),
    COALESCE('v' || CAST(CAST(period_end AS DATE) AS VARCHAR), 'n'),
    COALESCE('v' || accession_number, 'n')
))"""


def _last_per_key(df: pd.DataFrame, keys: tuple[str, ...]) -> pd.DataFrame:
    """Drop rows whose ``keys`` repeat within the batch, keeping the last.

    ``INSERT ... ON CONFLICT DO UPDATE`` can't apply two input rows to the
    same target row: depending on the DuckDB version it either raises
    ("can not update the same row twice") or silently keeps the first.
    Vendors do send such batches (EODHD's annual and quarterly
    shares-outstanding lists both carry the fiscal-year-end date), so we
    collapse them up front with last-write-wins semantics. pandas treats
    NaN/None as equal here, which matches our "NULLs equal" natural keys.
    """
    return df.drop_duplicates(subset=list(keys), keep="last")


def _changed_snapshots(
    batch: pd.DataFrame,
    latest: pd.DataFrame,
    identity_cols: list[str],
    value_cols: list[str],
    snapshot_col: str,
) -> pd.DataFrame:
    """Rows of ``batch`` that :meth:`DuckDBLake._upsert_on_change` writes.

    A row is kept when its identity has no stored row, when it is not newer
    than the stored latest (a correction or a backfill), or when one of
    ``value_cols`` changed against the last row kept before it (the stored
    latest, then earlier batch rows in date order).

    NULL-drift suppression (I10): a vendor briefly returning NULL for a
    known value is not a change worth recording, it would fill the series
    with vendor flakiness. A column counts as changed only when the new
    value is non-NULL and differs from the prior. NULL to a real value is a
    change (we just learned it), the other way is not.
    """

    def _stamp(value: Any) -> pd.Timestamp:
        # A missing date is NaT, which compares false like an unordered
        # Timestamp, so it is typed as one.
        return cast(pd.Timestamp, pd.Timestamp(value))

    def changed(prev: Any, new: Any) -> bool:
        if pd.isna(new):
            return False
        return bool(pd.isna(prev) or prev != new)

    stored = {tuple(r[c] for c in identity_cols): r for r in latest.to_dict("records")}
    batch = batch.reset_index(drop=True)
    keep: list[Any] = []
    ordered = batch.sort_values(snapshot_col, kind="stable")
    for ident, group in ordered.groupby(identity_cols, sort=False, dropna=False):
        ident = ident if isinstance(ident, tuple) else (ident,)
        prev = stored.get(ident)
        last_date = None if prev is None else _stamp(prev[snapshot_col])
        for idx, row in group.iterrows():
            stamp = _stamp(row[snapshot_col])
            if prev is None or last_date is None or stamp <= last_date:
                keep.append(idx)
                if prev is None:
                    prev, last_date = row, stamp
                continue
            if any(changed(prev[c], row[c]) for c in value_cols):
                keep.append(idx)
                prev, last_date = row, stamp
    return batch.loc[sorted(keep)]


#: The columns of each statement table.
STATEMENT_COLUMNS: dict[str, tuple[str, ...]] = {
    "income_statement": _INCOME_STATEMENT_COLS,
    "balance_sheet": _BALANCE_SHEET_COLS,
    "cash_flow_statement": _CASH_FLOW_STATEMENT_COLS,
}
_STATEMENT_TABLES = frozenset(STATEMENT_COLUMNS)


def _statement_table(statement: str) -> str:
    if statement not in _STATEMENT_TABLES:
        raise ValueError(
            f"unknown statement {statement!r}; expected one of {sorted(_STATEMENT_TABLES)}"
        )
    return statement


#: A fund holding's primary key (DuckDB 023).
_FUND_HOLDING_PK: tuple[str, ...] = ("fund", "holding", "as_of", "source")

#: A macro row's primary key (DuckDB 009).
_MACRO_PK: tuple[str, ...] = ("country_iso", "indicator", "observation_date")


def _macro_available(stamped_at: str, lag_sql: str = "?") -> str:
    """SQL for a macro row's ``available_date``: its period end plus the
    publication lag in days, ``lag_sql``: the one ``?`` the caller binds by
    default, or the series' default lag (``store/macro_lags.py``, see
    :meth:`DuckDBLake.get_macro_series`)."""
    if stamped_at == "period_start":
        period_end = """CASE period
                WHEN 'monthly' THEN observation_date + INTERVAL 1 MONTH
                WHEN 'quarterly' THEN observation_date + INTERVAL 3 MONTH
                ELSE observation_date + INTERVAL 1 YEAR
            END - INTERVAL 1 DAY"""
    elif stamped_at == "period_end":
        period_end = "observation_date"
    else:
        raise ValueError(f"stamped_at must be 'period_start' or 'period_end', got {stamped_at!r}")
    return f"CAST(CAST({period_end} AS DATE) + to_days(CAST({lag_sql} AS INTEGER)) AS DATE)"


def _macro_lag(indicator: str, days: int | None) -> tuple[str, list[int]]:
    """The lag SQL and its parameters: the caller's ``days`` bound to a
    ``?``, or the series' default (REQ-DATA-PIT-6)."""
    if days is None:
        return default_lag_sql(indicator), []
    return "?", [_non_negative_lag(days)]


def _check_macro_lag(
    indicator: str, df: pd.DataFrame, days: int | None, allow_shorter_lag: bool
) -> None:
    if days is None or df.empty:
        return
    periods = [None if pd.isna(p) else str(p) for p in df["period"]]
    check_lag(indicator, periods, int(days), allow_shorter_lag=allow_shorter_lag)


def _non_negative_lag(days: int) -> int:
    days = int(days)
    if days < 0:
        raise ValueError(f"lag must be >= 0 days, got {days}")
    return days


def _utc_date() -> date:
    return datetime.now(UTC).date()


def _as_calendar_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if hasattr(value, "to_pydatetime"):
        return value.to_pydatetime().date()
    raise TypeError(f"expected a date or datetime, got {type(value).__name__}")


def _verify_checksums(
    expected: dict[tuple[str, str], tuple[int, int]],
    got: dict[tuple[str, str], tuple[int, int]],
) -> None:
    """Raise when two bar stores disagree on any (ticker, interval)."""
    if expected == got:
        return
    bad = sorted(k for k in expected.keys() | got.keys() if expected.get(k) != got.get(k))
    shown = ", ".join(f"{t}@{i}" for t, i in bad[:5])
    raise RuntimeError(
        f"bar-store migration checksum mismatch on {len(bad)} series ({shown}"
        f"{', ...' if len(bad) > 5 else ''}); nothing was switched"
    )


def _dates_to_python(df: pd.DataFrame, cols: tuple[str, ...]) -> pd.DataFrame:
    """DuckDB hands DATE columns to pandas as timestamps; callers compare
    them with ``datetime.date``, so convert (NULL stays ``None``)."""
    for c in cols:
        if c in df.columns:
            df[c] = pd.Series(
                [None if pd.isna(v) else pd.Timestamp(v).date() for v in df[c]],
                index=df.index,
                dtype=object,
            )
    return df


class LakeLocked(RuntimeError):
    """Another process (normally ``stonks serve``) holds the lake's write
    lock. DuckDB allows one writing process per file (REQ-API-CLI-10)."""

    def __init__(self, path: Path) -> None:
        super().__init__(
            f"the lake {path.name} is open in another Stonks process (the running app); "
            "send this through the app instead: the console, the API, or the command's "
            "--server option"
        )
        self.path = path


#: The error DuckDB raises when another process holds the lake's write lock
#: (among other IO failures: check with :func:`is_lock_conflict`).
LakeIOError = duckdb.IOException


def is_lock_conflict(exc: BaseException) -> bool:
    """True for DuckDB's error on a held file: "could not set lock" on
    Linux and macOS. On Windows the first sentence comes from the system, in
    its language, and DuckDB then names the holder ("File is already open
    in ...")."""
    text = str(exc).lower()
    if "file is already open in" in text or "being used by another process" in text:
        return True
    return "lock" in text and ("conflicting" in text or "could not set" in text)


#: A flag ``f`` and its review ``r``: the same finding with the same figures.
_REVIEWED = (
    "r.ticker = f.ticker AND r.period_end = f.period_end AND r.frequency = f.frequency"
    " AND r.check_id = f.check_id AND r.detail = coalesce(f.detail, '')"
)


class DuckDBLake:
    def __init__(
        self,
        path: str | Path,
        *,
        read_only: bool = False,
        bar_backend: BarBackend | None = None,
    ):
        """Open (read-write by default) the lake at ``path``.

        ``read_only=True`` opens an existing file without taking DuckDB's
        exclusive write lock, so any number of processes can read it at
        once (lab worker processes on a snapshot); every write raises. A
        missing file then raises instead of being created.

        Bars live in a :class:`~stonks.store.bars.BarStore`: the ``bars``
        table (``"duckdb"``) or Parquet partitions under ``<lake dir>/bars``
        (``"parquet"``). The lake records which one it uses
        (``lake_settings``), so callers normally pass no ``bar_backend``.
        Passing one asserts it: a fresh or bar-less lake adopts it, while a
        lake whose bars sit in the other store raises and points at
        ``python -m stonks.store.bars_migrate``. Either way the ``bars``
        relation (a view over the files for Parquet) and the ``prices``
        view keep working in SQL."""
        self._path = Path(path)
        self.read_only = read_only
        if not read_only:
            self._path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._con: duckdb.DuckDBPyConnection | None = duckdb.connect(
                str(self._path), read_only=read_only
            )
        except duckdb.IOException as exc:
            if is_lock_conflict(exc):
                raise LakeLocked(self._path) from None
            raise
        try:
            # Pin the session to UTC so tz-aware inputs (e.g. UTC intraday
            # timestamps from EODHD) aren't silently shifted into the host's
            # local time when they land in naive-TIMESTAMP columns. The first
            # statement: on a database DuckDB gave up it fails, and a
            # connection left open here would keep that database alive.
            self._con.execute("SET TimeZone = 'UTC'")
            # memory_limit, spill folder and threads (store/duck.py): DuckDB's
            # default would let the lake take 80 percent of RAM inside the app.
            apply_limits(self._con)
        except BaseException:
            self.close()
            raise
        # the job memory guard leaves DuckDB's cache out (store/duck.py)
        self._watch = watch(self._con, key=str(self._path.resolve()))
        self._column_type_cache: dict[str, dict[str, str]] = {}
        self._requested_bar_backend = bar_backend
        try:
            self._bars: BarStore = self._recorded(self._open_bar_store())
            self._reconcile_bar_backend()
        except BaseException:
            self.close()
            raise

    def __enter__(self) -> DuckDBLake:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        watcher = getattr(self, "_watch", None)
        if watcher is not None:
            watcher.close()  # before the connection: DuckDB refuses otherwise
        if self._con is not None:
            self._con.close()
            self._con = None

    def interrupt(self) -> None:
        """Stop the query running on this lake's connection, from any
        thread: it raises ``duckdb.InterruptException`` in the thread that
        runs it. A job's cancel calls it so a long read cannot hold the
        worker (P49). Harmless when nothing runs or the lake is closed."""
        con = self._con
        if con is None:
            return
        try:
            con.interrupt()
        except duckdb.Error as exc:  # closed in the meantime
            get_logger("stonks.store.lake").debug("lake.interrupt_failed", error=str(exc))

    def use_bar_store(self, store: DuckDBTableBarStore) -> None:
        """Keep this lake's bars in ``store``, a table store over this lake
        (the lab's ``ScratchBarStore``). In-memory lakes only: a lake file
        records its bar store in ``lake_settings``."""
        if str(self._path) != ":memory:":
            raise RuntimeError("use_bar_store is for in-memory lakes only")
        if getattr(store, "_lake", None) is not self:
            raise ValueError("the bar store must belong to this lake")
        self._bars = self._recorded(store)

    def cursor_view(self) -> DuckDBLake:
        """A new lake object over this lake's database, on its own cursor of
        this lake's connection. It sees the same tables and bars, keeps its
        own temporary objects and transaction, and is a new object, so a
        memo keyed on the lake starts empty. Closing it closes only the
        cursor. Only for a lake whose bars sit in its own table: the lab's
        scratch lakes (``stonks.lab.scratch_lake``) hand one to each sample."""
        if not isinstance(self._bars, DuckDBTableBarStore):
            raise RuntimeError("cursor_view needs a lake whose bars sit in its own table")
        view = object.__new__(type(self))
        view._path = self._path
        view.read_only = self.read_only
        view._con = self.con.cursor()
        try:
            view._con.execute("SET TimeZone = 'UTC'")
        except BaseException:
            view._con.close()
            raise
        view._watch = None  # the parent's watch already counts this database
        view._column_type_cache = {}
        view._requested_bar_backend = None
        view._bars = view._recorded(type(self._bars)(view))
        return view

    @property
    def con(self) -> duckdb.DuckDBPyConnection:
        if self._con is None:
            raise RuntimeError("DuckDBLake connection is closed")
        return self._con

    def export_database(self, target: str | Path, *, bar_backend: BarBackend | None = None) -> None:
        """Write every table and view of this lake to a new standalone
        DuckDB file at ``target`` (which must not exist), then release it.

        Used to materialise a lab snapshot (typically from an in-memory,
        universe-scoped copy) that worker processes open read-only.

        The copy's bars go to ``bar_backend`` (default: this lake's). For
        ``"parquet"`` they land under ``<target dir>/bars``: partitions of a
        Parquet lake are hard-linked or copied, table bars are written out."""
        target = Path(target)
        if target.exists():
            raise FileExistsError(target)
        backend = bar_backend or self.bar_backend
        target_root = target.parent / "bars"
        if backend == "parquet" and target_root.exists():
            raise FileExistsError(target_root)
        target.parent.mkdir(parents=True, exist_ok=True)
        source = fetch_scalar(self.con, "SELECT current_database()")
        alias = "_stonks_export"
        path_sql = str(target).replace("'", "''")
        self.con.execute(f"ATTACH '{path_sql}' AS {alias}")
        try:
            self.con.execute(f'COPY FROM DATABASE "{source}" TO {alias}')
            indexed = bar_series.table_exists(self.con)
            if backend == "parquet":
                if indexed and self.bar_backend == "duckdb":
                    # the copy's index, from the table its files come from
                    bar_series.fill_from_relation(self.con, "SELECT * FROM main.bars", schema=alias)
                self.con.execute(f"DROP TABLE IF EXISTS {alias}.bars")
                self.con.execute(
                    f"INSERT OR REPLACE INTO {alias}.lake_settings VALUES (?, 'parquet')",
                    [_BAR_BACKEND_KEY],
                )
            elif self.bar_backend == "parquet":
                self.con.execute(_BARS_TABLE_DDL.format(name=f"{alias}.bars"))
                self.con.execute(f"INSERT INTO {alias}.bars SELECT * FROM bars")
                self.con.execute(
                    f"DELETE FROM {alias}.lake_settings WHERE key = ?", [_BAR_BACKEND_KEY]
                )
                if indexed:
                    bar_series.clear(self.con, schema=alias)
        finally:
            self.con.execute(f"DETACH {alias}")
        if backend == "parquet":
            if isinstance(self._bars, ParquetBarStore):
                self._bars.export_partitions(target_root)
            else:
                copy = ParquetBarStore(target_root, self.con)
                copy.ensure_layout()
                self._copy_table_bars(copy)

    # ---- bar store ------------------------------------------------------------

    @property
    def bar_backend(self) -> BarBackend:
        """Which store holds this lake's bars (``"duckdb"`` or ``"parquet"``)."""
        return self._bars.backend

    @property
    def bar_store(self) -> BarStore:
        return self._bars

    @property
    def bars_root(self) -> Path:
        """Where the Parquet bar store keeps (or would keep) its files."""
        return self._path.parent / "bars"

    def bars_for(self, tickers: Iterable[str], interval: Interval | str | None = None) -> str:
        """A parenthesised SELECT over the bars of ``tickers`` (of
        ``interval`` when given), with the ``bars`` columns, for use after
        ``FROM``. Every read of a known ticker set goes through it: on a
        Parquet lake the ``bars`` view lists every partition file before a
        ticker filter can prune, while this names only those tickers' files
        (see :meth:`~stonks.store.bars.BarStore.relation`)."""
        return self._bars.relation(tickers, interval)

    def prices_for(self, tickers: Iterable[str]) -> str:
        """The ``prices`` view (daily bars, ``date`` for ``timestamp``)
        over only ``tickers``; see :meth:`bars_for`."""
        return (
            "(SELECT ticker, CAST(timestamp AS DATE) AS date, open, high, low, close, "
            f"adj_close, volume FROM {self.bars_for(tickers, '1d')} WHERE interval = '1d')"
        )

    def prices_window(self, tickers: Iterable[str], start: date, end: date) -> str:
        """Like :meth:`prices_for`, for reads of ``tickers`` between
        ``start`` and ``end`` only. On a Parquet lake with a ready
        ``bar_series`` index it names just the partition files of those
        years that hold bars in the window (from ``bar_partitions``), so a
        read of thousands of tickers lists no folder and opens no other
        year. Callers keep their own date filter. A file the index names
        but the disk lost fails the read (``duckdb.IOException``)."""
        store = self._bars
        if not isinstance(store, ParquetBarStore) or not self.bar_series_ready():
            return self.prices_for(tickers)
        wanted = list(dict.fromkeys(str(t) for t in tickers))
        rows = (
            self.con.execute(
                "SELECT ticker, year FROM bar_partitions WHERE interval = '1d'"
                " AND ticker = ANY(?) AND year BETWEEN ? AND ?"
                " AND last_bar >= ? AND first_bar < ? ORDER BY ticker, year",
                [
                    wanted,
                    start.year,
                    end.year,
                    datetime(start.year, start.month, start.day),
                    datetime(end.year, end.month, end.day) + timedelta(days=1),
                ],
            ).fetchall()
            if wanted
            else []
        )
        files = [store.partition_dir("1d", str(t), int(y)) / PART_FILE for t, y in rows]
        return (
            "(SELECT ticker, CAST(timestamp AS DATE) AS date, open, high, low, close, "
            f"adj_close, volume FROM {store.files_relation(files)} WHERE interval = '1d')"
        )

    def bar_series_ready(self) -> bool:
        """Whether whole-store bar summaries can read the ``bar_series``
        index instead of the bars (see ``store/bar_series.py``): only on a
        Parquet lake whose index is complete."""
        return self.bar_backend == "parquet" and bar_series.is_ready(self.con)

    def rebuild_bar_series(
        self, *, batch_size: int = 2000, progress: Any = None
    ) -> bar_series.RebuildReport:
        """Fill the ``bar_series`` index from every Parquet file, for a store
        that held bars before migration 027. Stop ``stonks serve`` first:
        no other writer may touch the store meanwhile."""
        if not isinstance(self._bars, ParquetBarStore):
            raise RuntimeError("the lake keeps its bars in the DuckDB table, which needs no index")
        if self.read_only:
            raise duckdb.InvalidInputException("a read-only lake cannot rebuild its index")
        return bar_series.rebuild_from_parquet(
            self.con, self._bars, batch_size=batch_size, progress=progress
        )

    def migrate_bars_to_parquet(self) -> BarsMigrationReport:
        """Copy every bar from the ``bars`` table into Parquet partitions
        under :attr:`bars_root`, verify row counts and checksums per
        (ticker, interval), then switch this lake to the Parquet store and
        drop the table. On a mismatch nothing is switched and the table is
        kept; files already written stay (a re-run overwrites them)."""
        if self.bar_backend == "parquet":
            raise RuntimeError("the lake's bars are already in Parquet")
        self._require_parquet_capable()
        if "bars" not in self._base_tables():
            raise RuntimeError("the lake is not migrated yet; call migrate() first")
        started = time.perf_counter()
        store = ParquetBarStore(self.bars_root, self.con)
        store.ensure_layout()
        self._copy_table_bars(store)
        expected = checksums(self.con, "SELECT * FROM main.bars")
        _verify_checksums(expected, store.series_checksums())
        self._switch_to_parquet(store)
        return BarsMigrationReport(
            backend="parquet",
            series=len(expected),
            rows=sum(n for n, _ in expected.values()),
            files=len(store.files()),
            seconds=round(time.perf_counter() - started, 3),
        )

    def migrate_bars_to_duckdb(self) -> BarsMigrationReport:
        """The reverse of :meth:`migrate_bars_to_parquet`: rebuild the
        ``bars`` table from the Parquet files, verify, and switch back. The
        Parquet files are left in place (delete :attr:`bars_root` by hand
        once satisfied)."""
        if not isinstance(self._bars, ParquetBarStore):
            raise RuntimeError("the lake's bars are already in the DuckDB table")
        if self.read_only:
            raise duckdb.InvalidInputException("a read-only lake cannot switch bar stores")
        started = time.perf_counter()
        store = self._bars
        expected = store.series_checksums()
        # The session's ``bars`` view would shadow the new table.
        self.con.execute("DROP VIEW IF EXISTS temp.main.bars")
        try:
            with self.transaction():
                self.con.execute(_BARS_TABLE_DDL.format(name="main.bars"))
                self.con.execute(
                    f"INSERT INTO main.bars SELECT {', '.join(BAR_COLUMNS)} "
                    f"FROM ({store.view_sql()})"
                )
                _verify_checksums(expected, checksums(self.con, "SELECT * FROM main.bars"))
                self.con.execute("DELETE FROM lake_settings WHERE key = ?", [_BAR_BACKEND_KEY])
                if bar_series.table_exists(self.con):
                    bar_series.clear(self.con)
        except BaseException:
            self._install_bar_view(store)
            raise
        self._column_type_cache.pop("bars", None)
        self._bars = self._recorded(DuckDBTableBarStore(self))
        return BarsMigrationReport(
            backend="duckdb",
            series=len(expected),
            rows=sum(n for n, _ in expected.values()),
            files=len(store.files()),
            seconds=round(time.perf_counter() - started, 3),
        )

    def _recorded(self, store: BarStore) -> BarStore:
        """``store`` with every upsert recorded in ``bar_series_writes``."""
        store.write_sink = self._record_bar_write
        return store

    def _open_bar_store(self) -> BarStore:
        if self._persisted_bar_backend() == "parquet":
            store = ParquetBarStore(self.bars_root, self.con, read_only=self.read_only)
            self._install_bar_view(store)
            self._watch_bar_series(store)
            return store
        return DuckDBTableBarStore(self)

    def _persisted_bar_backend(self) -> BarBackend:
        if "lake_settings" not in self._base_tables():
            return "duckdb"
        row = self.con.execute(
            "SELECT value FROM lake_settings WHERE key = ?", [_BAR_BACKEND_KEY]
        ).fetchone()
        value = row[0] if row else "duckdb"
        if value not in ("duckdb", "parquet"):
            raise ValueError(f"lake_settings.{_BAR_BACKEND_KEY} holds unknown value {value!r}")
        return value

    def _reconcile_bar_backend(self) -> None:
        """Apply the ``bar_backend`` the caller asked for, if any (see
        ``__init__``). Deferred until ``migrate()`` on an unmigrated lake."""
        wanted = self._requested_bar_backend
        if wanted is None or wanted == self.bar_backend:
            return
        if wanted == "duckdb":
            raise RuntimeError(
                "this lake keeps its bars in Parquet; call migrate_bars_to_duckdb() "
                "or run `python -m stonks.store.bars_migrate --to duckdb` first"
            )
        self._require_parquet_capable()
        tables = self._base_tables()
        if "bars" not in tables or "lake_settings" not in tables:
            return  # not migrated yet: migrate() calls back
        held = int(fetch_scalar(self.con, "SELECT COUNT(*) FROM main.bars"))
        if held:
            raise RuntimeError(
                f"this lake holds {held} bars in its DuckDB table but Parquet was requested; "
                + _MIGRATE_HINT
            )
        store = ParquetBarStore(self.bars_root, self.con)
        store.ensure_layout()
        self._switch_to_parquet(store)

    def _require_parquet_capable(self) -> None:
        if str(self._path) == ":memory:":
            raise ValueError("an in-memory lake cannot keep its bars in Parquet")
        if self.read_only:
            raise duckdb.InvalidInputException("a read-only lake cannot switch bar stores")

    def _switch_to_parquet(self, store: ParquetBarStore) -> None:
        with self.transaction():
            if bar_series.table_exists(self.con):
                # the table holds exactly the bars just copied to ``store``
                bar_series.fill_from_relation(self.con, "SELECT * FROM main.bars")
            self.con.execute("DROP TABLE main.bars")
            self.con.execute(
                "INSERT OR REPLACE INTO lake_settings VALUES (?, 'parquet')", [_BAR_BACKEND_KEY]
            )
        self._column_type_cache.pop("bars", None)
        self._bars = self._recorded(store)
        self._install_bar_view(store)
        self._watch_bar_series(store)

    def _watch_bar_series(self, store: ParquetBarStore) -> None:
        """Keep the ``bar_series`` index current on every write to ``store``."""
        if not self.read_only:
            store.listener = bar_series.Indexer(self.con, store)

    def _prepare_bar_series(self) -> None:
        """After migrating: an empty Parquet store's index is complete as
        is. A store that already holds bars waits for the one-time rebuild
        (``python -m stonks.store.bars_migrate --rebuild-index``); until
        then summaries read the bars."""
        if self.read_only or not isinstance(self._bars, ParquetBarStore):
            return
        self._watch_bar_series(self._bars)  # the tables may be new
        if not bar_series.table_exists(self.con) or bar_series.is_ready(self.con):
            return
        if bar_series.has_series(self._bars):
            get_logger("stonks.store.lake").warning(
                "lake.bar_series.not_ready",
                hint="run `python -m stonks.store.bars_migrate --rebuild-index` "
                "with stonks serve stopped",
            )
            return
        bar_series.set_ready(self.con, True)

    def _install_bar_view(self, store: ParquetBarStore) -> None:
        """Expose the Parquet bars as a session-local ``bars`` view, so SQL
        written against the table (and the ``prices`` view) runs unchanged.
        The view does not list the partition files when it is created (see
        :meth:`ParquetBarStore.install_view`), so opening a lake stays cheap
        however many files the store holds."""
        store.install_view("bars", temp=True)

    def _copy_table_bars(self, store: ParquetBarStore) -> None:
        """Write every row of the ``bars`` table into ``store``, one
        (interval, ticker) series at a time."""
        series = self.con.execute(
            "SELECT DISTINCT interval, ticker FROM main.bars ORDER BY ALL"
        ).fetchall()
        for interval, ticker in series:
            t = ticker.replace("'", "''")
            i = interval.replace("'", "''")
            store.upsert_query(f"SELECT * FROM main.bars WHERE ticker = '{t}' AND interval = '{i}'")

    def _base_tables(self) -> set[str]:
        rows = self.con.execute(
            "SELECT table_name FROM duckdb_tables() "
            "WHERE database_name = current_database() AND schema_name = 'main'"
        ).fetchall()
        return {r[0] for r in rows}

    # ---- schema / migrations ------------------------------------------------

    def migrate(self) -> None:
        self.con.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " version INTEGER PRIMARY KEY, applied_at TIMESTAMP NOT NULL, name VARCHAR)"
        )
        self._ensure_migration_names()
        files = migration_files(MIGRATIONS_DIR)
        applied = self._applied_names()
        # A number applied from another file is refused before anything runs
        # (review finding 5); rows from before names were kept get this
        # release's name.
        for version, stem in check_names("lake", applied, {v: p.stem for v, p in files}):
            self.con.execute(
                "UPDATE schema_migrations SET name = ? WHERE version = ?", [stem, version]
            )
        log = get_logger("stonks.store.lake.migrate")
        for version, path in files:
            if version in applied:
                continue
            sql = path.read_text(encoding="utf-8")
            self._guard_destructive_drops(sql, version=version, name=path.stem, log=log)
            self.con.execute("BEGIN")
            try:
                self.con.execute(sql)
                self.con.execute(
                    "INSERT INTO schema_migrations (version, applied_at, name) VALUES (?, ?, ?)",
                    [version, datetime.now(UTC), path.stem],
                )
                self.con.execute("COMMIT")
            except Exception:
                self.con.execute("ROLLBACK")
                raise
            finally:
                # The migration may have reshaped any table.
                self._column_type_cache.clear()
        self._reconcile_bar_backend()
        self._prepare_bar_series()

    def _guard_destructive_drops(self, sql: str, *, version: int, name: str, log: Any) -> None:
        """Refuse to apply a migration whose ``DROP TABLE`` (incl.
        ``CASCADE``) or ``ALTER TABLE ... DROP COLUMN`` step would delete
        existing data, unless the operator explicitly opts in via
        ``STONKS_ALLOW_DESTRUCTIVE_MIGRATIONS=1``.

        Empty / non-existent tables and all-NULL / non-existent columns
        are dropped silently, as are the drops listed in
        ``_DATA_PRESERVING_DROPS`` — this guard only fires when real data
        would be lost. Each affected target produces one structured
        WARNING log line so operators can see exactly what they'd lose
        before opting in. ``--`` comments are ignored.
        """
        sql = _SQL_LINE_COMMENT_RE.sub("", sql)
        existing = set(self.tables())
        opt_in = os.environ.get(_DESTRUCTIVE_OPT_IN_ENV, "").lower() in {"1", "true", "yes"}

        def check(target: str, what: str, count_sql: str, unit: str) -> None:
            if (name, target) in _DATA_PRESERVING_DROPS:
                return
            count = int(fetch_scalar(self.con, count_sql))
            if count == 0:
                return
            log.warning(
                "lake.migrate.destructive_drop",
                migration_version=version,
                table=target,
                rows=count,
                opt_in_env=_DESTRUCTIVE_OPT_IN_ENV,
            )
            if not opt_in:
                raise RuntimeError(
                    f"migration {version:03d} would {what} {target} which holds "
                    f"{count} {unit}; set {_DESTRUCTIVE_OPT_IN_ENV}=1 to confirm "
                    f"that the data is expendable, then re-run."
                )

        for match in _DROP_TABLE_RE.finditer(sql):
            table = match.group(1)
            if table in existing:
                check(table, "DROP TABLE", f"SELECT COUNT(*) FROM {table}", "row(s)")
        for match in _DROP_COLUMN_RE.finditer(sql):
            table, column = match.group(1), match.group(2)
            if table in existing and column in self._column_types(table):
                check(
                    f"{table}.{column}",
                    "DROP COLUMN",
                    f"SELECT COUNT({column}) FROM {table}",
                    "non-NULL value(s)",
                )

    def _migration_columns(self) -> set[str]:
        rows = self.con.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'schema_migrations' AND table_schema = 'main'"
        ).fetchall()
        return {r[0] for r in rows}

    def _ensure_migration_names(self) -> None:
        if "name" not in self._migration_columns():
            self.con.execute("ALTER TABLE schema_migrations ADD COLUMN name VARCHAR")

    def _applied_names(self) -> dict[int, str | None]:
        if "name" not in self._migration_columns():
            rows = self.con.execute("SELECT version FROM schema_migrations").fetchall()
            return {r[0]: None for r in rows}
        rows = self.con.execute("SELECT version, name FROM schema_migrations").fetchall()
        return {r[0]: r[1] for r in rows}

    def applied_migration_names(self) -> list[str]:
        """Applied migrations as file stems, or the bare number for a row
        from before names were kept."""
        if "schema_migrations" not in self.tables():
            return []
        return [name or str(v) for v, name in sorted(self._applied_names().items())]

    def applied_migrations(self) -> list[int]:
        return [
            row[0]
            for row in self.con.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            ).fetchall()
        ]

    def tables(self) -> list[str]:
        rows = self.con.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema='main'"
        ).fetchall()
        return [r[0] for r in rows]

    def count_rows(self, table: str) -> int:
        # Whitelist the name against the schema to keep this method safe to
        # call with caller-supplied strings (CLI args, config, etc.).
        known = set(self.tables())
        if table not in known:
            raise ValueError(f"unknown table {table!r}")
        return int(fetch_scalar(self.con, f"SELECT COUNT(*) FROM {table}"))

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Group multiple writes into one atomic unit.

        DuckDB's UPSERT and DELETE are statement-level atomic, but a
        sequence of them isn't — so any caller that wants "all or nothing"
        across several methods (e.g. an ingest bundle, or the
        delete-then-insert dance in ``upsert_officers``) must wrap the
        block in this helper. On exception the transaction is ROLLed BACK
        and the exception re-raises; on clean exit it COMMITs.

        Re-entrant: a nested call is a no-op (DuckDB doesn't support nested
        transactions, and the outer ``transaction()`` already owns the
        atomicity). The outermost caller is responsible for the
        BEGIN/COMMIT pair.
        """
        if getattr(self, "_in_transaction", False):
            # Inner caller piggy-backs on the outer transaction. The
            # outermost ``transaction()`` keeps the rollback responsibility.
            yield
            return
        self.con.execute("BEGIN")
        self._in_transaction = True
        try:
            yield
        except BaseException:
            # BaseException on purpose: after Ctrl-C an open DuckDB
            # transaction would make the next ``transaction()`` fail
            self.con.execute("ROLLBACK")
            raise
        else:
            self.con.execute("COMMIT")
        finally:
            self._in_transaction = False

    # ---- bars (interval-aware) ---------------------------------------------

    def upsert_bars(
        self,
        df: pd.DataFrame,
        interval: Interval,
        *,
        run_id: int | None = None,
        source: str | None = None,
        volume_basis: VolumeBasis | None = None,
        log_revisions: bool = True,
    ) -> int:
        """Upsert OHLCV bars at the given Interval.

        Expects columns ``ticker, timestamp, open, high, low, close,
        adj_close, volume``. The ``interval`` dimension is injected from
        the argument (not read from the frame) so callers can't silently
        mix granularities inside one batch. Last write wins per
        ``(ticker, timestamp, interval)``, in whichever bar store the lake
        uses. A stored bar whose OHLCV the batch changes keeps its old
        values in ``bar_revisions`` with ``run_id`` and ``source``
        (REQ-DATA-PIT-7, ``store/bar_revisions.py``), and the series
        records both as its last writer (``store/bar_writes.py``), with the
        ``volume_basis`` the caller vouches for. ``log_revisions=False`` is
        for a repair that keeps the old values itself.
        """
        if df.empty:
            return 0
        required = ("ticker", "timestamp", "open", "high", "low", "close", "adj_close", "volume")
        frame = columns(df, required).copy()
        frame["interval"] = interval.code
        tag_run, tag_source = getattr(self, "_revision_tag", (None, None))
        run_id = run_id if run_id is not None else tag_run
        source = source if source is not None else tag_source
        revised: list[pd.DataFrame] = []
        track = log_revisions and not self.read_only and self._tracks_bar_revisions()
        store = self._bars
        store.revision_sink = revised.append if track else None
        try:
            with _writes.write_tag(store, source, run_id, volume_basis):
                count = store.upsert(columns(frame, _BAR_COLS))
        finally:
            store.revision_sink = None
        if revised:
            self._append_bar_revisions(pd.concat(revised, ignore_index=True), run_id, source)
        return count

    @contextmanager
    def revision_tag(self, run_id: int | None, source: str | None) -> Iterator[None]:
        """Stamp bars and bar revisions written inside the block with
        ``run_id`` and ``source`` (the ingest pipeline wraps each run in it)."""
        before = getattr(self, "_revision_tag", (None, None))
        self._revision_tag = (run_id, source)
        try:
            yield
        finally:
            self._revision_tag = before

    def _tracks_bar_revisions(self) -> bool:
        """True once the lake has ``bar_revisions`` (lake migration 030)."""
        return self._has_table("bar_revisions")

    def _has_table(self, name: str) -> bool:
        """Whether the lake holds table ``name`` (remembered once it does:
        no migration drops one these callers ask for)."""
        seen: set[str] = self.__dict__.setdefault("_seen_tables", set())
        if name not in seen and name in self._base_tables():
            seen.add(name)
        return name in seen

    # ---- who wrote each bar series (migration 031) ---------------------------

    def _record_bar_write(self, frame: pd.DataFrame, tag: _writes.WriteTag) -> None:
        if self.read_only or not self._has_table(_writes.TABLE):
            return
        own = self.bar_backend == "parquet"
        _writes.record(
            self.con,
            frame,
            tag,
            own_transaction=own,
            stored_span=lambda ticker, interval: self.bar_spans([ticker], interval).get(ticker),
        )
        if not frame.empty and self._has_table(_stream_bars.TABLE):
            _stream_bars.record(self.con, frame, tag, own_transaction=own)

    def stream_coverage(
        self, ticker: str, interval: Interval, start: Any, end: Any
    ) -> dict[datetime, str]:
        """The streamed bars of a series inside ``[start, end]`` (naive UTC)
        that the vendor's final bars have not replaced yet, with what their
        volume covers: ``full``, ``venue`` or ``none`` (REQ-LEAD-LIVE-11)."""
        if not self.has_stream_bars():
            return {}
        return _stream_bars.coverage(self.con, ticker, interval.code, start, end)

    def bar_spans(
        self, tickers: list[str], interval: Interval | str
    ) -> dict[str, tuple[datetime, datetime]]:
        """First and last stored bar of each of ``tickers`` that has any."""
        code = interval if isinstance(interval, str) else interval.code
        if self.bar_series_ready():
            sql = (
                "SELECT ticker, first_bar, last_bar FROM bar_series"
                " WHERE interval = ? AND ticker = ANY(?)"
            )
        else:
            sql = (
                "SELECT ticker, MIN(timestamp), MAX(timestamp)"
                f" FROM {self.bars_for(tickers, code)}"
                " WHERE interval = ? AND ticker = ANY(?) GROUP BY ticker"
            )
        rows = self.con.execute(sql, [code, tickers]).fetchall()
        return {str(t): (first, last) for t, first, last in rows if first is not None}

    def unknown_volume(self, tickers: list[str], interval: Interval) -> list[str]:
        """Those of ``tickers`` whose stored series holds bars nobody vouched
        for, so in whose shares their volume is counted is not on record."""
        spans = self.bar_spans(tickers, interval)
        known = (
            _writes.known_from(self.con, tickers, interval.code)
            if self._has_table(_writes.TABLE)
            else {}
        )
        return [t for t in tickers if t in spans and (t not in known or known[t] > spans[t][0])]

    def label_volume_basis(
        self, ticker: str, interval: Interval, basis: VolumeBasis | None
    ) -> None:
        """Say in whose shares the volume of a whole stored series is, once
        its bars were checked (``None``: not known any more)."""
        if self.read_only or not self._has_table(_writes.TABLE):
            return
        span = self.bar_spans([ticker], interval).get(ticker)
        if span is not None:
            _writes.label_series(self.con, ticker, interval.code, *span, basis)

    def has_stream_bars(self) -> bool:
        """Whether the lake records which bars the stream wrote (lake
        migration 046)."""
        return self._has_table(_stream_bars.TABLE)

    def bar_writes(self, tickers: Iterable[str]) -> pd.DataFrame:
        """Every source that wrote a series of ``tickers``, newest write
        first within a series: ``ticker, interval, source, run_id, first_bar,
        last_bar, written_at`` (REQ-DATA-STORE-13)."""
        if not self._has_table(_writes.TABLE):
            return pd.DataFrame(columns=["ticker", "interval", "source", "run_id"])
        return _writes.writes(self.con, list(tickers))

    def bar_last_writes(self, tickers: Iterable[str]) -> pd.DataFrame:
        """The last writer of each series of ``tickers``: ``ticker, interval,
        source, run_id, written_at``. A series stored before migration 031 and
        not written since has no row."""
        if not self._has_table(_writes.TABLE):
            return pd.DataFrame(columns=["ticker", "interval", "source", "run_id"])
        return _writes.last_writes(self.con, list(tickers))

    def newest_bars_by_market(self, sources: Sequence[str]) -> dict[str, date]:
        """Per market (the ticker's exchange code), the day of the newest
        daily bar any of ``sources`` wrote (REQ-DATA-LOSS-2)."""
        if not self._has_table(_writes.TABLE):
            return {}
        return _writes.newest_by_market(self.con, list(sources))

    # ---- restores (migration 031) ---------------------------------------------

    def record_restore(
        self, backup_id: str, *, restored_at: datetime, backup_at: datetime | None = None
    ) -> None:
        """Mark this lake as restored from ``backup_id`` (REQ-DATA-GOV-7)."""
        restore_marks.record(self.con, backup_id, restored_at=restored_at, backup_at=backup_at)

    def last_restore(self) -> restore_marks.RestoreMark | None:
        """The newest restore of this lake, ``None`` when there was none."""
        return restore_marks.last(self.con)

    def _append_bar_revisions(
        self, changed: pd.DataFrame, run_id: int | None, source: str | None
    ) -> None:
        out = changed.copy()
        out["known_at"] = datetime.now(UTC).replace(tzinfo=None)
        out["run_id"] = run_id
        out["source"] = source
        cols = [
            "ticker",
            "timestamp",
            "interval",
            *REVISED_COLUMNS,
            *(f"new_{c}" for c in REVISED_COLUMNS),
            "known_at",
            "run_id",
            "source",
        ]
        frame = out.loc[:, cols]
        with self._registered(frame, "_rev"):
            self.con.execute(
                f"INSERT INTO bar_revisions ({', '.join(cols)}) SELECT {', '.join(cols)} FROM _rev"
            )
        get_logger("stonks.store.lake").info(
            "bars.revised", rows=len(frame), run_id=run_id, source=source
        )

    def bar_revisions(
        self, ticker: str, interval: Interval | None = None, *, known_by: datetime | None = None
    ) -> pd.DataFrame:
        """The revision log of ``ticker`` (REQ-DATA-PIT-7), oldest first:
        the values each revision replaced, the new ones, ``known_at``, the
        run and the source. ``known_by`` keeps revisions seen by then."""
        where = ["ticker = ?"]
        params: list[Any] = [ticker]
        if interval is not None:
            where.append("interval = ?")
            params.append(interval.code)
        if known_by is not None:
            where.append("known_at <= ?")
            params.append(known_by)
        return self.con.execute(
            f"SELECT * FROM bar_revisions WHERE {' AND '.join(where)} ORDER BY timestamp, known_at",
            params,
        ).fetchdf()

    def get_bars(
        self,
        ticker: str,
        interval: Interval,
        start: Any,
        end: Any,
    ) -> pd.DataFrame:
        """Fetch bars at the given interval inside a ``[start, end]`` window."""
        return self._bars.get(ticker, interval, start, end)

    def delete_bars(self, ticker: str, interval: Interval, timestamps: list[Any]) -> int:
        """Remove the bars of one series at ``timestamps`` (naive UTC), for
        example a stored bar the quality checker found to be a spike.
        Returns how many were removed."""
        return self._bars.delete(ticker, interval, timestamps)

    def aggregate_bars(
        self,
        ticker: str,
        source: Interval,
        target: Interval,
    ) -> int:
        """Derive ``target``-interval bars for ``ticker`` by time-bucketing
        the already-stored ``source`` bars (open = first, close = last,
        high = max, low = min, volume = sum, ``adj_close`` = the last
        source bar's ``adj_close``, so the adjustment carries over). Idempotent:
        re-running overwrites the target bars with the current aggregation
        of source bars. Returns the net number of new target rows.

        Target must be a strictly coarser interval than source (the whole
        point of aggregation is upsampling duration).

        A bar that would hold a minute of the live stream waits for the
        vendor's final minutes, so a live price never becomes a daily close
        (REQ-LEAD-LIVE-7).
        """
        if target.seconds <= source.seconds:
            raise ValueError(
                f"target interval {target.code} must be coarser than source {source.code}"
            )
        added = self._bars.aggregate(
            ticker, source, target, skip=self._live_buckets(ticker, source, target)
        )
        span = "SELECT MIN(timestamp), MAX(timestamp) FROM "
        read = self.con.execute(span + self.bars_for([ticker], source)).fetchone()
        built = self.con.execute(span + self.bars_for([ticker], target)).fetchone()
        # with no source bars nothing was built, whoever wrote the target bars
        if read and built and read[0] is not None and built[0] is not None:
            self._record_bar_write(
                pd.DataFrame({"ticker": ticker, "interval": target.code, "timestamp": list(built)}),
                _writes.WriteTag(f"aggregate:{source.code}"),
            )
        return added

    def _live_buckets(self, ticker: str, source: Interval, target: Interval) -> list[datetime]:
        """The ``target`` bars that hold a streamed ``source`` bar."""
        if not source.is_intraday or not self.has_stream_bars():
            return []
        rows = self.con.execute(
            f"SELECT DISTINCT time_bucket({target.duckdb_interval}, timestamp)"
            f" FROM {_stream_bars.TABLE} WHERE ticker = ? AND interval = ? ORDER BY 1",
            [ticker, source.code],
        ).fetchall()
        # a day's bucket comes back as a date
        return [r[0] if isinstance(r[0], datetime) else day_start(r[0]) for r in rows]

    # ---- prices (back-compat shim over daily bars) -------------------------

    def upsert_prices(self, df: pd.DataFrame, *, volume_basis: VolumeBasis | None = None) -> int:
        if df.empty:
            return 0
        frame = columns(df, _PRICE_COLS).copy()
        # Map the daily ``date`` column onto the ``timestamp`` column in bars.
        frame["timestamp"] = pd.to_datetime(frame["date"])
        frame = frame.drop(columns=["date"])
        return self.upsert_bars(frame, interval=Interval.DAY_1, volume_basis=volume_basis)

    def get_prices(self, ticker: str, start: Any, end: Any) -> pd.DataFrame:
        # widen ``date``-typed args to timestamp bounds so daily bars stored
        # at midnight fall inside the window.
        start_ts = day_start(start)
        end_ts = day_end(end)
        bars = self.get_bars(ticker, interval=Interval.DAY_1, start=start_ts, end=end_ts)
        if bars.empty:
            return pd.DataFrame(columns=list(_PRICE_COLS))
        out = bars.rename(columns={"timestamp": "date"})
        out["date"] = pd.to_datetime(out["date"]).dt.date
        return columns(out, _PRICE_COLS)

    # ---- financial statements (migration 008) ------------------------------

    def upsert_income_statement(
        self, df: pd.DataFrame, *, known_at: datetime | None = None, as_filed: bool = False
    ) -> int:
        return self._upsert_statement(
            df, "income_statement", _INCOME_STATEMENT_COLS, known_at, as_filed=as_filed
        )

    def upsert_balance_sheet(
        self, df: pd.DataFrame, *, known_at: datetime | None = None, as_filed: bool = False
    ) -> int:
        return self._upsert_statement(
            df, "balance_sheet", _BALANCE_SHEET_COLS, known_at, as_filed=as_filed
        )

    def upsert_cash_flow_statement(
        self, df: pd.DataFrame, *, known_at: datetime | None = None, as_filed: bool = False
    ) -> int:
        return self._upsert_statement(
            df, "cash_flow_statement", _CASH_FLOW_STATEMENT_COLS, known_at, as_filed=as_filed
        )

    def _upsert_statement(
        self,
        df: pd.DataFrame,
        table: str,
        cols: tuple[str, ...],
        known_at: datetime | None = None,
        *,
        as_filed: bool = False,
    ) -> int:
        """Upsert helper for the three wide financial-statement tables.

        Vendors omit line items that don't apply to a given filer (banks
        have no ``cost_of_revenue``, software firms no ``inventory``), so
        the input DataFrame is intentionally sparse. Two consequences:

        1. We reindex up to the full column set so absent columns land
           as NULL on first INSERT.
        2. On UPDATE conflict we use ``COALESCE(EXCLUDED.col, <table>.col)``
           so a NULL coming in from the input does **not** overwrite a
           prior non-NULL value. Real values overwrite (the typical
           "vendor restated revenue" case); absences are preserved.

        The PK columns must be present and non-NULL; the table's NOT
        NULL constraint catches NULL-valued PKs but the column-presence
        check raises a clearer error before that.

        Every row the upsert changes is also kept as a new version in
        ``<table>_versions`` (migration 018), stamped ``known_at`` (now, in
        naive UTC, unless given): the full merged row, so a point-in-time
        read can pick the version known at a decision (P12). Re-sending the
        same numbers adds no version. Each version carries its evidence grade
        (REQ-LEAD-HIST-1, :mod:`stonks.store.evidence`): ``as_filed`` marks
        rows read from the filing itself.
        """
        if df.empty:
            return 0
        missing_pk = [c for c in _STATEMENT_PK if c not in df.columns]
        if missing_pk:
            raise ValueError(
                f"{table}: missing required PK column(s) {missing_pk}; "
                f"input columns were {list(df.columns)}"
            )
        if df[list(_STATEMENT_PK)].isnull().to_numpy().any():
            raise ValueError(
                f"{table}: PK columns {_STATEMENT_PK} must be non-null; got NULL in input row(s)"
            )
        widened = df.reindex(columns=list(cols))
        stamp = known_at if known_at is not None else datetime.now(UTC).replace(tzinfo=None)
        with self.transaction():
            count = self._upsert_preserve_nulls(widened, table=table, cols=cols, pk=_STATEMENT_PK)
            self._record_statement_versions(widened, table, cols, stamp, as_filed=as_filed)
        return count

    def _record_statement_versions(
        self,
        df: pd.DataFrame,
        table: str,
        cols: tuple[str, ...],
        known_at: datetime,
        *,
        as_filed: bool = False,
    ) -> None:
        """Append the current row of each upserted period to
        ``<table>_versions`` unless it equals that period's latest version.
        A version already stamped ``known_at`` is replaced."""
        versions = f"{table}_versions"
        same_key = " AND ".join(
            f"k.{c} = t.{c}" if c != "period_end" else "CAST(k.period_end AS DATE) = t.period_end"
            for c in _STATEMENT_PK
        )
        unchanged = " AND ".join(f"v.{c} IS NOT DISTINCT FROM t.{c}" for c in cols)
        keys = _last_per_key(pd.DataFrame(df[list(_STATEMENT_PK)]), _STATEMENT_PK)
        with self._registered(keys, "_keys"):
            self.con.execute(
                f"DELETE FROM {versions} t WHERE t.known_at = ?"
                f" AND EXISTS (SELECT 1 FROM _keys k WHERE {same_key})",
                [known_at],
            )
            self.con.execute(
                f"""
                INSERT INTO {versions} ({", ".join(cols)}, known_at, evidence_grade)
                SELECT {", ".join(f"t.{c}" for c in cols)}, CAST(? AS TIMESTAMP),
                       {grade_sql("CAST(? AS TIMESTAMP)", "t.filing_date", "CAST(? AS BOOLEAN)")}
                  FROM {table} t
                 WHERE EXISTS (SELECT 1 FROM _keys k WHERE {same_key})
                   AND NOT EXISTS (
                        SELECT 1
                          FROM (SELECT *, row_number() OVER (
                                    PARTITION BY ticker, period_end, frequency
                                    ORDER BY known_at DESC) AS rn
                                  FROM {versions}
                                 WHERE ticker IN (SELECT DISTINCT ticker FROM _keys)) v
                         WHERE v.rn = 1 AND {unchanged})
                """,
                [known_at, as_filed, known_at],
            )

    def _upsert_preserve_nulls(
        self,
        df: pd.DataFrame,
        *,
        table: str,
        cols: tuple[str, ...],
        pk: tuple[str, ...],
        updates: Mapping[str, str] | None = None,
    ) -> int:
        """Variant of :meth:`_upsert` that uses ``COALESCE(EXCLUDED.col,
        <table>.col)`` in the UPDATE clause so a NULL in the input does
        not overwrite a prior non-NULL value.

        Used by the wide statement upserts where "vendor omitted this
        line item" must not be confused with "vendor restated this line
        to NULL". For tables where the input row is always complete
        (e.g. ``dividends``, ``insider_transactions``), prefer the
        plain :meth:`_upsert` so explicit deletions can land.

        EXCLUDED is cast to each column's declared type so a sparse
        DataFrame (whose absent columns arrive as ``DOUBLE`` NaN after
        ``reindex``) can be coalesced against ``DATE`` / ``VARCHAR``
        columns without DuckDB's strict-type binder rejecting the mix.

        ``updates`` gives a column its own SQL in place of the COALESCE.
        """
        if df.empty:
            return 0
        col_types = self._column_types(table)
        non_pk = [c for c in cols if c not in pk]
        rules = {
            c: f"COALESCE(CAST(EXCLUDED.{c} AS {col_types[c]}), {table}.{c})" for c in non_pk
        } | dict(updates or {})
        update_clause = ", ".join(f"{c} = {rule}" for c, rule in rules.items())
        with self._registered(_last_per_key(columns(df, cols), pk)):
            self.con.execute(
                f"INSERT INTO {table} ({', '.join(cols)}) "
                f"SELECT {', '.join(cols)} FROM _in "
                f"ON CONFLICT ({', '.join(pk)}) DO UPDATE SET {update_clause}"
            )
        return len(df)

    def _column_types(self, table: str) -> dict[str, str]:
        """``{column → declared type}`` for ``table``, cached per table.

        The schema only changes through ``migrate()``, which clears the
        cache after every migration it applies.
        """
        cached = self._column_type_cache.get(table)
        if cached is None:
            rows = self.con.execute(
                "SELECT column_name, data_type FROM information_schema.columns "
                "WHERE table_schema='main' AND table_name = ?",
                [table],
            ).fetchall()
            cached = {row[0]: row[1] for row in rows}
            self._column_type_cache[table] = cached
        return cached

    def get_income_statement(self, ticker: str) -> pd.DataFrame:
        return self._get_statement("income_statement", ticker)

    def get_balance_sheet(self, ticker: str) -> pd.DataFrame:
        return self._get_statement("balance_sheet", ticker)

    def get_cash_flow_statement(self, ticker: str) -> pd.DataFrame:
        return self._get_statement("cash_flow_statement", ticker)

    def _get_statement(self, table: str, ticker: str) -> pd.DataFrame:
        return self.con.execute(
            f"SELECT * FROM {table} WHERE ticker = ? ORDER BY period_end DESC, frequency",
            [ticker],
        ).fetchdf()

    # ---- point-in-time reads (statements, macro) ----------------------------

    def get_statement_history(
        self,
        statement: str,
        ticker: str,
        *,
        missing_filing_lag_days: int = 90,
    ) -> pd.DataFrame:
        """Every row of one statement table for ``ticker``, oldest period
        first, plus an ``available_date`` column: the first date the row may
        be used without look-ahead.

        ``available_date`` is the day after the ``filing_date``: a filing
        may land after the close, so the first session that may act on it
        is the next one (P12, BE-22). When the vendor didn't supply a
        filing date it is ``period_end + missing_filing_lag_days`` (a
        conservative stand-in for the filing delay). It is never earlier
        than ``period_end``: a filing date before the period closed is bad
        data and is clamped.

        These are the current rows (the latest version of each period). A
        restatement that keeps the original ``filing_date`` would look
        available from that date here, so point-in-time reads pick the
        version known at the decision instead
        (:meth:`get_statement_versions`, :meth:`get_statements_as_of`,
        ``PointInTimeLake``).
        """
        table = _statement_table(statement)
        lag = _non_negative_lag(missing_filing_lag_days)
        df = self.con.execute(
            f"""
            SELECT *,
                   CAST(GREATEST(COALESCE(filing_date + INTERVAL 1 DAY,
                                          period_end + to_days(CAST(? AS INTEGER))),
                                 period_end) AS DATE) AS available_date
              FROM {table}
             WHERE ticker = ?
             ORDER BY period_end, frequency
            """,
            [lag, ticker],
        ).fetchdf()
        return _dates_to_python(df, ("period_end", "filing_date", "available_date"))

    def get_statement_versions(
        self,
        statement: str,
        ticker: str,
        *,
        missing_filing_lag_days: int = 90,
        python_dates: bool = True,
        columns: Sequence[str] | None = None,
    ) -> pd.DataFrame:
        """Every version of one statement table's rows for ``ticker``
        (migration 018), oldest period first and, per period, oldest
        version first: the table's columns, ``known_at`` (when Stonks first
        saw the version), ``evidence_grade`` (REQ-LEAD-HIST-1) and
        ``available_date`` as in
        :meth:`get_statement_history`. A row written straight to the table
        without a version reads as its first version, stamped with its
        filing date and graded loaded later (date assumed without a filing
        date). ``python_dates=False`` keeps DuckDB's timestamps. ``columns``
        reads only those items, with the key, the dates and the grade: a
        statement has up to 60, and a few take a fifth of the time."""
        table = _statement_table(statement)
        lag = _non_negative_lag(missing_filing_lag_days)
        versions = f"{table}_versions"
        items = "*"
        if columns is not None:
            wanted = dict.fromkeys([*_STATEMENT_PK, "filing_date", *columns])
            if not all(c.isidentifier() for c in wanted):
                raise ValueError(f"{table}: not column names: {list(columns)}")
            items = ", ".join(wanted)
        df = self.con.execute(
            f"""
            WITH v AS (
                SELECT {items}{", known_at, evidence_grade" if columns is not None else ""}
                  FROM {versions} WHERE ticker = ?
                UNION ALL BY NAME
                SELECT {items}, CAST(COALESCE(filing_date, period_end) AS TIMESTAMP) AS known_at,
                       CASE WHEN filing_date IS NULL THEN 'date_assumed'
                            ELSE 'loaded_later' END AS evidence_grade
                  FROM {table} c
                 WHERE c.ticker = ?
                   AND NOT EXISTS (SELECT 1 FROM {versions} x
                                    WHERE x.ticker = c.ticker AND x.period_end = c.period_end
                                      AND x.frequency = c.frequency)
            )
            SELECT *,
                   CAST(GREATEST(COALESCE(filing_date + INTERVAL 1 DAY,
                                          period_end + to_days(CAST(? AS INTEGER))),
                                 period_end) AS DATE) AS available_date
              FROM v
             ORDER BY period_end, frequency, known_at
            """,
            [ticker, ticker, lag],
        ).fetchdf()
        if not python_dates:
            return df
        return _dates_to_python(df, ("period_end", "filing_date", "available_date"))

    def get_statements_as_of(
        self,
        statement: str,
        ticker: str,
        as_of: Any,
        *,
        frequency: str | None = None,
        missing_filing_lag_days: int = 90,
        exclude_flagged: bool = False,
        known_by: datetime | None = None,
    ) -> pd.DataFrame:
        """Rows of :meth:`get_statement_history` whose ``available_date`` is
        on or before ``as_of`` (a date, or a datetime's calendar day),
        newest period first. ``frequency`` (``'Q'`` / ``'A'``) narrows the
        result to one reporting cadence. ``exclude_flagged`` drops periods
        the statement audit (BL-36) flagged with severity ``error``.

        Each period reads the version known then (P12,
        :func:`~stonks.store.statement_versions.known_versions`): seen by
        ``known_by``, the end of ``as_of``'s day by default."""
        cutoff = _as_calendar_date(as_of)
        versions = self.get_statement_versions(
            statement, ticker, missing_filing_lag_days=missing_filing_lag_days
        )
        filed = pd.Series(versions["available_date"].map(lambda d: d <= cutoff), dtype=bool)
        df = known_versions(versions, known_by or day_start(cutoff + timedelta(days=1)), filed)
        df = df.drop(columns=[GRADE], errors="ignore")
        mask = pd.Series(True, index=df.index)
        if frequency is not None:
            mask &= df["frequency"] == frequency
        if exclude_flagged and not df.empty:
            flags = self.get_statement_flags(ticker, severity="error")
            bad = set(zip(flags["period_end"], flags["frequency"], strict=True))
            keys = zip(df["period_end"], df["frequency"], strict=True)
            mask &= pd.Series([k not in bad for k in keys], index=df.index)
        out = df[mask].iloc[::-1]
        return out.reset_index(drop=True)

    def get_macro_series(
        self,
        country_iso: str,
        indicator: str,
        *,
        as_of: Any = None,
        publication_lag_days: int | None = None,
        stamped_at: str = "period_start",
        known_by: datetime | None = None,
        allow_shorter_lag: bool = False,
    ) -> pd.DataFrame:
        """One macro indicator series (``observation_date, period, value,
        available_date``), oldest first.

        An observation can't be known before the period it describes is
        over, and is published some time after that:
        ``available_date = period end + publication_lag_days``. With no lag
        each row takes its series' default (``store/macro_lags.py``,
        REQ-DATA-PIT-6); a lag shorter than the default raises
        :class:`~stonks.store.macro_lags.ShorterLagError` unless
        ``allow_shorter_lag`` says so.

        ``stamped_at`` says which end of its period ``observation_date``
        marks. The default, ``"period_start"``, matches vendors (EODHD) that
        stamp full-year 2023 as 2023-01-01; the period end is then derived
        from ``period`` (``annual`` / ``quarterly`` / ``monthly``, and a
        year when unknown, the conservative choice). ``"period_end"`` uses
        ``observation_date`` itself. With ``as_of`` set, only observations
        available on or before it are returned, each in the version known
        then (P12, DuckDB 025): seen by ``known_by``, the end of ``as_of``'s
        day by default. Without ``as_of`` the latest values are returned.
        """
        if as_of is not None:
            cutoff = _as_calendar_date(as_of)
            versions = self.get_macro_series_versions(
                country_iso,
                indicator,
                publication_lag_days=publication_lag_days,
                stamped_at=stamped_at,
                allow_shorter_lag=allow_shorter_lag,
            )
            filed = pd.Series(versions["available_date"].map(lambda d: d <= cutoff), dtype=bool)
            df = known_versions(
                versions,
                known_by or day_start(cutoff + timedelta(days=1)),
                filed,
                key=MACRO_KEY,
            )
            return df.reset_index(drop=True)
        lag_sql, lag_params = _macro_lag(indicator, publication_lag_days)
        df = self.con.execute(
            f"""
            SELECT observation_date, period, value,
                   {_macro_available(stamped_at, lag_sql)} AS available_date
              FROM macro_indicators
             WHERE country_iso = ? AND indicator = ?
             ORDER BY observation_date
            """,
            [*lag_params, country_iso, indicator],
        ).fetchdf()
        _check_macro_lag(indicator, df, publication_lag_days, allow_shorter_lag)
        return _dates_to_python(df, ("observation_date", "available_date"))

    def get_macro_series_versions(
        self,
        country_iso: str,
        indicator: str,
        *,
        publication_lag_days: int | None = None,
        stamped_at: str = "period_start",
        allow_shorter_lag: bool = False,
    ) -> pd.DataFrame:
        """Every version of one macro series (DuckDB 025), oldest
        observation first and, per observation, oldest version first:
        ``observation_date, period, value, available_date`` as in
        :meth:`get_macro_series`, plus ``known_at`` (when Stonks first saw
        the version). A row written straight to the table without a version
        reads as its first version."""
        lag_sql, lag_params = _macro_lag(indicator, publication_lag_days)
        df = self.con.execute(
            f"""
            WITH v AS (
                SELECT observation_date, period, value, known_at
                  FROM macro_indicators_versions
                 WHERE country_iso = ? AND indicator = ?
                UNION ALL
                SELECT c.observation_date, c.period, c.value,
                       CAST(c.observation_date AS TIMESTAMP) AS known_at
                  FROM macro_indicators c
                 WHERE c.country_iso = ? AND c.indicator = ?
                   AND NOT EXISTS (SELECT 1 FROM macro_indicators_versions x
                                    WHERE x.country_iso = c.country_iso
                                      AND x.indicator = c.indicator
                                      AND x.observation_date = c.observation_date)
            )
            SELECT observation_date, period, value,
                   {_macro_available(stamped_at, lag_sql)} AS available_date, known_at
              FROM v
             ORDER BY observation_date, known_at
            """,
            [country_iso, indicator, country_iso, indicator, *lag_params],
        ).fetchdf()
        _check_macro_lag(indicator, df, publication_lag_days, allow_shorter_lag)
        return _dates_to_python(df, ("observation_date", "available_date"))

    def get_shares_outstanding(self, ticker: str) -> pd.DataFrame:
        """Share-count history (``date, shares``) for ``ticker``, oldest
        first. ``date`` is the date the count describes, not when it was
        published; point-in-time callers must add their own lag."""
        df = self.con.execute(
            "SELECT date, shares FROM shares_outstanding WHERE ticker = ? ORDER BY date",
            [ticker],
        ).fetchdf()
        return _dates_to_python(df, ("date",))

    # ---- statement audit (BL-36, migration 014) -----------------------------

    def replace_statement_flags(
        self, flags: pd.DataFrame, *, tickers: list[str] | None = None
    ) -> int:
        """Replace the ``statement_flags`` of ``tickers`` (every ticker when
        ``None``) with ``flags`` in one transaction. Written by
        :func:`stonks.store.audit.audit_statements`."""
        cols = (
            "ticker",
            "period_end",
            "frequency",
            "check_id",
            "severity",
            "detail",
            "flagged_at",
        )
        with self.transaction():
            if tickers is None:
                self.con.execute("DELETE FROM statement_flags")
            elif tickers:
                self.con.execute("DELETE FROM statement_flags WHERE ticker = ANY(?)", [tickers])
            if not flags.empty:
                self._upsert(
                    flags,
                    table="statement_flags",
                    cols=cols,
                    pk=("ticker", "period_end", "frequency", "check_id"),
                )
        return len(flags)

    # ---- data coverage (BL-37 lab preflight) ---------------------------------

    def bar_coverage(
        self, tickers: list[str], interval: Interval, start: Any, end: Any
    ) -> pd.DataFrame:
        """Per ticker with bars of ``interval`` up to ``end``: ``first_bar``
        and ``last_bar`` inside ``[start, end]`` (NULL when none),
        ``n_window`` bars inside it and ``n_before`` bars before ``start``.
        Tickers with no bar up to ``end`` are absent."""
        if not tickers:
            return pd.DataFrame(columns=["ticker", "first_bar", "last_bar", "n_window", "n_before"])
        lo = day_start(_as_calendar_date(start))
        hi = day_end(_as_calendar_date(end))
        return self.con.execute(
            f"""
            SELECT ticker,
                   MIN(timestamp) FILTER (WHERE timestamp >= ?) AS first_bar,
                   MAX(timestamp) FILTER (WHERE timestamp >= ?) AS last_bar,
                   COUNT(*) FILTER (WHERE timestamp >= ?) AS n_window,
                   COUNT(*) FILTER (WHERE timestamp < ?) AS n_before
              FROM {self.bars_for(tickers, interval)}
             WHERE ticker = ANY(?) AND interval = ? AND timestamp <= ?
             GROUP BY ticker ORDER BY ticker
            """,
            [lo, lo, lo, lo, list(tickers), str(interval), hi],
        ).fetchdf()

    def bar_holes(
        self, tickers: list[str], interval: Interval, start: Any, end: Any, days: int
    ) -> dict[str, list[tuple[date, date]]]:
        """``{ticker: holes}`` of the bars of ``interval`` in ``[start, end]``:
        each stretch of more than ``days`` calendar days without a bar
        between two days that have one, oldest first (tickers with none are
        absent)."""
        if not tickers:
            return {}
        rows = self.con.execute(
            f"""
            WITH held AS (
                SELECT DISTINCT ticker, CAST(timestamp AS DATE) AS day
                  FROM {self.bars_for(tickers, interval)}
                 WHERE ticker = ANY(?) AND interval = ? AND timestamp BETWEEN ? AND ?
            ), steps AS (
                SELECT ticker, day,
                       LAG(day) OVER (PARTITION BY ticker ORDER BY day) AS before
                  FROM held
            )
            SELECT ticker, before + 1, day - 1 FROM steps
             WHERE day - before - 1 > ? ORDER BY ticker, day
            """,
            [
                list(tickers),
                str(interval),
                day_start(_as_calendar_date(start)),
                day_end(_as_calendar_date(end)),
                days,
            ],
        ).fetchall()
        out: dict[str, list[tuple[date, date]]] = {}
        for ticker, first, last in rows:
            out.setdefault(ticker, []).append((first, last))
        return out

    def quarantine_counts(
        self, tickers: list[str], interval: Interval, start: Any, end: Any
    ) -> dict[str, int]:
        """``{ticker: quarantined bar count}`` inside ``[start, end]`` for
        ``interval`` (tickers with none are absent)."""
        if not tickers:
            return {}
        rows = self.con.execute(
            """
            SELECT ticker, COUNT(*) FROM quarantined_bars
             WHERE ticker = ANY(?) AND interval = ? AND timestamp BETWEEN ? AND ?
               AND released_at IS NULL
             GROUP BY ticker
            """,
            [
                list(tickers),
                str(interval),
                day_start(_as_calendar_date(start)),
                day_end(_as_calendar_date(end)),
            ],
        ).fetchall()
        return {r[0]: int(r[1]) for r in rows}

    def quarantined_bars(
        self,
        *,
        ticker: str | None = None,
        include_released: bool = False,
        start: date | None = None,
        end: date | None = None,
        reason: str | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> pd.DataFrame:
        """Quarantined bars, newest first (REQ-DATA-QUAL-11): ``id, run_id,
        ticker, timestamp, interval``, the OHLCV, ``reasons, source,
        quarantined_at`` and the release columns. ``start`` and ``end``
        bound the bar's own day, ``reason`` keeps bars with that code."""
        where, params = _quarantine_filter(ticker, include_released, start, end, reason)
        return self.con.execute(
            f"""
            SELECT id, run_id, ticker, timestamp, interval, open, high, low, close,
                   adj_close, volume, reasons, source, quarantined_at,
                   released_at, released_by, release_reason
              FROM quarantined_bars
             WHERE {" AND ".join(where)}
             ORDER BY quarantined_at DESC, id DESC
             LIMIT ? OFFSET ?
            """,
            [*params, int(limit), int(offset)],
        ).fetchdf()

    def count_quarantined_bars(
        self,
        *,
        ticker: str | None = None,
        include_released: bool = False,
        start: date | None = None,
        end: date | None = None,
        reason: str | None = None,
    ) -> int:
        """How many rows :meth:`quarantined_bars` would list with no limit."""
        where, params = _quarantine_filter(ticker, include_released, start, end, reason)
        row = self.con.execute(
            f"SELECT count(*) FROM quarantined_bars WHERE {' AND '.join(where)}", params
        ).fetchone()
        return int(row[0]) if row else 0

    def release_quarantined_bar(
        self, bar_id: int, *, by: str, reason: str, at: datetime | None = None
    ) -> dict[str, Any]:
        """Write quarantined bar ``bar_id`` into the bar store and mark it
        released by ``by`` with ``reason`` (REQ-DATA-QUAL-12). The caller
        checks the person is an admin and writes the audit row. Raises
        ``KeyError`` for an unknown id and ``ValueError`` when it was
        already released. Returns the released row."""
        rows = self.con.execute(
            "SELECT * FROM quarantined_bars WHERE id = ?", [int(bar_id)]
        ).fetchdf()
        if rows.empty:
            raise KeyError(bar_id)
        row = rows.iloc[0].to_dict()
        if row.get("released_at") is not None and not pd.isna(row["released_at"]):
            raise ValueError(f"quarantined bar {bar_id} was already released")
        stamp = at if at is not None else datetime.now(UTC).replace(tzinfo=None)
        bar = pd.DataFrame(
            [
                {
                    "ticker": row["ticker"],
                    "timestamp": row["timestamp"],
                    "open": row["open"],
                    "high": row["high"],
                    "low": row["low"],
                    "close": row["close"],
                    "adj_close": row["adj_close"],
                    "volume": row["volume"],
                }
            ]
        )
        self.upsert_bars(bar, Interval.parse(str(row["interval"])), source="quarantine_release")
        self.con.execute(
            "UPDATE quarantined_bars SET released_at = ?, released_by = ?, release_reason = ?"
            " WHERE id = ?",
            [stamp, by, reason, int(bar_id)],
        )
        row.update(released_at=stamp, released_by=by, release_reason=reason)
        return row

    def delisted_tickers(self, tickers: list[str]) -> list[str]:
        """The ``tickers`` whose instrument profile marks them delisted."""
        if not tickers:
            return []
        rows = self.con.execute(
            """
            SELECT id FROM instruments
             WHERE id = ANY(?) AND (COALESCE(is_delisted, FALSE) OR delisted_date IS NOT NULL)
             ORDER BY id
            """,
            [list(tickers)],
        ).fetchall()
        return [r[0] for r in rows]

    # ---- universe membership (BL-37, migration 015) --------------------------

    _UNIVERSE_MEMBERSHIP_COLS = ("universe_id", "ticker", "start_date", "end_date")

    def upsert_universe_membership(self, df: pd.DataFrame) -> int:
        """Upsert membership spans keyed on ``(universe_id, ticker,
        start_date)``. ``end_date`` (optional column, NULL for an open span)
        is the first day the ticker is no longer a member."""
        if df.empty:
            return 0
        df = df.reindex(columns=list(self._UNIVERSE_MEMBERSHIP_COLS))
        start = pd.to_datetime(df["start_date"])
        end = pd.to_datetime(df["end_date"])
        bad = end.notna() & (end <= start)
        if bad.any():
            rows = columns(masked(df, bad), ["ticker", "start_date", "end_date"]).to_dict("records")
            raise ValueError(f"universe_membership: end_date must be after start_date: {rows}")
        df = df.assign(
            start_date=[d.date() for d in start],
            end_date=[None if pd.isna(d) else d.date() for d in end],
        )
        count = self._upsert(
            df,
            table="universe_membership",
            cols=self._UNIVERSE_MEMBERSHIP_COLS,
            pk=("universe_id", "ticker", "start_date"),
        )
        self._assign_instrument_ids([str(t) for t in df["ticker"].unique()], profiles=False)
        return count

    # ---- symbol changes (migration 028) ---------------------------------------

    _SYMBOL_CHANGE_COLS = ("old_symbol", "new_symbol", "valid_from", "valid_to", "source", "note")

    def upsert_symbol_changes(self, df: pd.DataFrame, *, known_at: datetime | None = None) -> int:
        """Upsert ticker changes keyed on ``(old_symbol, valid_to, source)``
        (see migration 028). ``valid_from`` and ``note`` are optional
        columns. ``known_at`` (default now) stamps new rows only: an update
        keeps the time the row was first seen."""
        if df.empty:
            return 0
        df = df.reindex(columns=list(self._SYMBOL_CHANGE_COLS))
        df = df.assign(
            valid_from=[None if pd.isna(d) else pd.Timestamp(d).date() for d in df["valid_from"]],
            valid_to=[pd.Timestamp(d).date() for d in df["valid_to"]],
            note=[None if pd.isna(n) else str(n) for n in df["note"]],
            known_at=known_at or datetime.now(UTC).replace(tzinfo=None),
        )
        pk = ("old_symbol", "valid_to", "source")
        cols = (*self._SYMBOL_CHANGE_COLS, "known_at")
        with self._registered(_last_per_key(columns(df, cols), pk)):
            self.con.execute(
                f"INSERT INTO symbol_changes ({', '.join(cols)}) SELECT {', '.join(cols)} FROM _in "
                "ON CONFLICT (old_symbol, valid_to, source) DO UPDATE SET "
                "new_symbol = EXCLUDED.new_symbol, valid_from = EXCLUDED.valid_from, "
                "note = EXCLUDED.note"
            )
        changes: list[_ids.KeyChange] = []
        row: Any
        for row in self.get_symbol_changes().itertuples(index=False):
            start = None if pd.isna(row.valid_from) else _as_calendar_date(row.valid_from)
            end = _as_calendar_date(row.valid_to)
            changes.append(_ids.KeyChange(str(row.old_symbol), str(row.new_symbol), end, start))
        self.apply_instrument_changes(changes)
        return len(df)

    def apply_instrument_changes(
        self, changes: Iterable[_ids.KeyChange], *, today: date | None = None
    ) -> int:
        """Move permanent ids along every due ticker change
        (``store/instrument_ids.py``). Safe to repeat. Returns how many moved."""
        if not self._has_table(_INSTRUMENT_IDS):
            return 0
        with self.transaction():
            return len(_ids.apply_changes(self.con, changes, today=today or _utc_date()))

    def instrument_ids(self, tickers: Iterable[str]) -> dict[str, str]:
        """``{ticker: permanent instrument id}`` for the stored keys that have
        one (REQ-DATA-UNI-7). For a ticker of a past day use
        ``universes.instruments.InstrumentIndex``."""
        if not self._has_table(_INSTRUMENT_IDS):
            return {}
        return _ids.ids_of(self.con, tickers)

    def tickers_by_instrument_id(self, ids: Iterable[str]) -> dict[str, str]:
        """``{instrument id: its ticker today}`` for the ids still in use."""
        if not self._has_table(_INSTRUMENT_IDS):
            return {}
        return _ids.tickers_of(self.con, ids)

    def _assign_instrument_ids(self, tickers: Iterable[str], *, profiles: bool) -> None:
        """Give new keys their id. ``profiles``: an instrument profile was
        written, so a reused ticker may show (see ``instrument_ids.split_reused``)."""
        if not self._has_table(_INSTRUMENT_IDS):
            return
        wanted = list(tickers)
        with self.transaction():
            _ids.assign(self.con, wanted)
            if profiles:
                _ids.split_reused(self.con, wanted, today=_utc_date())

    def delete_symbol_change(self, old_symbol: str, valid_to: Any, source: str) -> bool:
        """Delete one ticker change by its key; ``False`` when no row has it."""
        found = self.con.execute(
            "DELETE FROM symbol_changes WHERE old_symbol = ? AND valid_to = ? AND source = ?"
            " RETURNING old_symbol",
            [old_symbol, pd.Timestamp(valid_to).date(), source],
        ).fetchall()
        return bool(found)

    def get_symbol_changes(self) -> pd.DataFrame:
        """Every stored ticker change, oldest ``valid_to`` first."""
        df = self.con.execute(
            "SELECT * FROM symbol_changes ORDER BY valid_to, old_symbol, source"
        ).fetchdf()
        return _dates_to_python(df, ("valid_from", "valid_to"))

    def members_as_of(self, universe_id: str, as_of: Any) -> list[str]:
        """Tickers in ``universe_id`` on ``as_of``, sorted."""
        return self.members_between(universe_id, as_of, as_of)

    def members_between(self, universe_id: str, start: Any, end: Any) -> list[str]:
        """Tickers in ``universe_id`` on at least one day of ``[start,
        end]``, sorted. Names that left or were delisted inside the window
        are included."""
        rows = self.con.execute(
            """
            SELECT DISTINCT ticker FROM universe_membership
             WHERE universe_id = ? AND start_date <= ?
               AND (end_date IS NULL OR end_date > ?)
             ORDER BY ticker
            """,
            [universe_id, _as_calendar_date(end), _as_calendar_date(start)],
        ).fetchall()
        return [r[0] for r in rows]

    def universe_ids(self) -> list[str]:
        """Every universe with at least one membership row, sorted."""
        rows = self.con.execute(
            "SELECT DISTINCT universe_id FROM universe_membership ORDER BY universe_id"
        ).fetchall()
        return [r[0] for r in rows]

    def get_universe_membership(
        self, universe_id: str | None = None, tickers: list[str] | None = None
    ) -> pd.DataFrame:
        """Membership spans, optionally narrowed to one universe or some
        tickers."""
        where, params = [], []
        if universe_id is not None:
            where.append("universe_id = ?")
            params.append(universe_id)
        if tickers is not None:
            where.append("ticker = ANY(?)")
            params.append(list(tickers))
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        df = self.con.execute(
            f"SELECT * FROM universe_membership {clause} ORDER BY universe_id, ticker, start_date",
            params,
        ).fetchdf()
        return _dates_to_python(df, ("start_date", "end_date"))

    def get_statement_flags(
        self, ticker: str | None = None, *, severity: str | None = None
    ) -> pd.DataFrame:
        """Audit flags, one row per failing period and check, ordered by
        ticker, period and check. ``ticker`` and ``severity`` narrow it."""
        where, params = [], []
        if ticker is not None:
            where.append("ticker = ?")
            params.append(ticker)
        if severity is not None:
            where.append("severity = ?")
            params.append(severity)
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        df = self.con.execute(
            f"SELECT * FROM statement_flags {clause} ORDER BY ticker, period_end, frequency, check_id",
            params,
        ).fetchdf()
        return _dates_to_python(df, ("period_end",))

    def statement_flags_page(
        self,
        *,
        ticker: str | None = None,
        severity: str | None = None,
        include_reviewed: bool = False,
        limit: int,
        offset: int = 0,
    ) -> tuple[pd.DataFrame, int]:
        """One page of audit flags with their review (``review_reason,
        reviewed_by, reviewed_at``), ordered as :meth:`get_statement_flags`,
        and how many there are. Reviewed ones only with
        ``include_reviewed`` (REQ-DATA-QUAL-17)."""
        where, params = ["TRUE"], []
        if ticker is not None:
            where.append("f.ticker = ?")
            params.append(ticker)
        if severity is not None:
            where.append("f.severity = ?")
            params.append(severity)
        if not include_reviewed:
            where.append("r.ticker IS NULL")
        source = (
            f"FROM statement_flags f LEFT JOIN statement_flag_reviews r ON {_REVIEWED}"
            f" WHERE {' AND '.join(where)}"
        )
        row = self.con.execute(f"SELECT count(*) {source}", params).fetchone()
        df = self.con.execute(
            "SELECT f.*, r.reason AS review_reason, r.reviewed_by, r.reviewed_at"
            f" {source} ORDER BY f.ticker, f.period_end, f.frequency, f.check_id LIMIT ? OFFSET ?",
            [*params, int(limit), int(offset)],
        ).fetchdf()
        return _dates_to_python(df, ("period_end",)), int(row[0]) if row else 0

    def review_statement_flag(
        self,
        ticker: str,
        period_end: date,
        frequency: str,
        check_id: str,
        *,
        by: str,
        reason: str,
        at: datetime | None = None,
    ) -> dict[str, Any]:
        """Mark one flag as reviewed, with who and why, and return it with
        its review. Reviewing it again replaces the reason. The caller checks
        the person is an admin and writes the audit row. Raises ``KeyError``
        when the audit holds no such flag."""
        key = [ticker, period_end, frequency, check_id]
        stamp = at if at is not None else SYSTEM_CLOCK.now().replace(tzinfo=None)
        done = self.con.execute(
            "INSERT OR REPLACE INTO statement_flag_reviews"
            " SELECT ticker, period_end, frequency, check_id, coalesce(detail, ''), ?, ?, ?"
            " FROM statement_flags"
            " WHERE ticker = ? AND period_end = ? AND frequency = ? AND check_id = ?",
            [reason, by, stamp, *key],
        ).fetchone()
        if not done or not done[0]:
            raise KeyError(key)
        df = self.con.execute(
            "SELECT f.*, r.reason AS review_reason, r.reviewed_by, r.reviewed_at"
            f" FROM statement_flags f JOIN statement_flag_reviews r ON {_REVIEWED}"
            " WHERE f.ticker = ? AND f.period_end = ? AND f.frequency = ? AND f.check_id = ?",
            key,
        ).fetchdf()
        return _dates_to_python(df, ("period_end",)).to_dict("records")[0]

    def quality_days(self, since: date) -> pd.DataFrame:
        """What the price checks found from ``since`` on (REQ-DATA-QUAL-15),
        long form ``(day, kind, code, n)``. ``set_aside`` counts the bars a
        check kept out by reason, plus one ``code = NULL`` row with the bars
        themselves (a bar can have several reasons). ``warning`` counts the
        series warnings of that day's ingest runs by code."""
        start = datetime.combine(since, datetime.min.time())
        return _dates_to_python(
            self.con.execute(
                """
                WITH aside AS (
                    SELECT CAST(quarantined_at AS DATE) AS day, reasons
                      FROM quarantined_bars WHERE quarantined_at >= ?
                ), runs AS (
                    SELECT CAST(started_at AS DATE) AS day,
                           json_extract(quality_json, '$.warnings') AS warnings
                      FROM ingest_runs WHERE started_at >= ? AND quality_json IS NOT NULL
                ), warned AS (
                    SELECT day, warnings, unnest(json_keys(warnings)) AS code
                      FROM runs WHERE json_type(warnings) = 'OBJECT'
                )
                SELECT day, 'set_aside' AS kind, NULL AS code, count(*) AS n
                  FROM aside GROUP BY day
                UNION ALL
                SELECT day, 'set_aside', code, count(*)
                  FROM (SELECT day, unnest(string_split(reasons, ',')) AS code FROM aside)
                 WHERE code <> '' GROUP BY day, code
                UNION ALL
                SELECT day, 'warning', code,
                       sum(CAST(json_extract(warnings, '$."' || code || '"') AS BIGINT))
                  FROM warned GROUP BY day, code
                ORDER BY day DESC, kind, code NULLS FIRST
                """,
                [start, start],
            ).fetchdf(),
            ("day",),
        )

    def get_bond_yields(self, ticker: str, *, as_of: Any = None) -> pd.DataFrame:
        """Yield history (``date, yield_to_maturity, clean_price``) for a
        bond ``ticker``, oldest first. With ``as_of`` set, only rows dated
        on or before its calendar day."""
        sql = "SELECT date, yield_to_maturity, clean_price FROM bond_yield_history WHERE ticker = ?"
        args: list[Any] = [ticker]
        if as_of is not None:
            sql += " AND date <= ?"
            args.append(_as_calendar_date(as_of))
        df = self.con.execute(sql + " ORDER BY date", args).fetchdf()
        return _dates_to_python(df, ("date",))

    # ---- ingest_runs --------------------------------------------------------

    @property
    def path(self) -> Path:
        """The lake file."""
        return self._path

    def open_ingest_run(self, source: str, kind: str) -> int:
        """Open a ``running`` row owned by this process (store/ingest_runs.py)."""
        now = datetime.now(UTC)
        run_id = int(
            fetch_scalar(
                self.con,
                "INSERT INTO ingest_runs (source, kind, started_at, status, owner, heartbeat_at) "
                "VALUES (?, ?, ?, 'running', ?, ?) RETURNING id",
                [source, kind, now, this_owner(), now],
            )
        )
        mark_live(self._path, run_id)
        return run_id

    def touch_ingest_run(self, run_id: int) -> None:
        """Record that a running update made progress just now."""
        self.con.execute(
            "UPDATE ingest_runs SET heartbeat_at = ? WHERE id = ? AND status = 'running'",
            [datetime.now(UTC), run_id],
        )

    def close_ingest_run(
        self,
        run_id: int,
        tickers_ok: int,
        tickers_failed: int,
        status: str,
        error: str | None = None,
        error_detail: str | None = None,
        *,
        rows_written: int | None = None,
    ) -> None:
        """Close the run. ``rows_written`` is what it stored, when the kind
        counts rows (option quotes, REQ-ADV-OPTDATA-17)."""
        try:
            self.con.execute(
                """
                UPDATE ingest_runs
                   SET finished_at = ?, tickers_ok = ?, tickers_failed = ?, status = ?,
                       error = ?, error_detail = ?, rows_written = ?
                 WHERE id = ?
                """,
                [
                    datetime.now(UTC),
                    tickers_ok,
                    tickers_failed,
                    status,
                    error,
                    error_detail,
                    rows_written,
                    run_id,
                ],
            )
        finally:
            mark_done(self._path, run_id)

    # ---- extended fundamentals (migrations 002 / 004 / 005) ----------------

    _DIVIDEND_COLS = (
        "ticker",
        "ex_date",
        "amount",
        "currency",
        "pay_date",
        "record_date",
        "declaration_date",
    )
    _INSIDER_COLS = (
        "ticker",
        "transaction_date",
        "filing_date",
        "owner_name",
        "owner_cik",
        "owner_relation",
        "owner_title",
        "transaction_code",
        "acquired_disposed",
        "shares",
        "price",
        "value",
        "post_transaction_amount",
        "sec_link",
        "known_at",
        "accession_number",
        "line",
        "form",
    )
    _INSIDER_LINE_KEY = ("ticker", "accession_number", "line")
    _INSIDER_CONTENT_KEY = (
        "ticker",
        "transaction_date",
        "owner_name",
        "transaction_code",
        "shares",
        "price",
        "post_transaction_amount",
        "sec_link",
    )
    _NEWS_COLS = (
        "ticker",
        "published_at",
        "title",
        "url",
        "source_name",
        "content",
        "symbols",
        "tags",
        "sentiment",
        "sentiment_pos",
        "sentiment_neg",
        "sentiment_neu",
    )
    _NEWS_SENTIMENT_COLS = ("ticker", "date", "sentiment", "article_count")
    _ANALYST_RATINGS_COLS = (
        "ticker",
        "snapshot_date",
        "target_price",
        "strong_buy",
        "buy",
        "hold",
        "sell",
        "strong_sell",
    )
    _ANALYST_RATINGS_VALUE_COLS = (
        "target_price",
        "strong_buy",
        "buy",
        "hold",
        "sell",
        "strong_sell",
    )
    _SHARES_OUT_COLS = ("ticker", "date", "shares")
    _EMPLOYEES_COLS = ("ticker", "date", "count")
    _SEGMENTATION_COLS = ("ticker", "period_end", "dimension", "segment", "value")
    _STOCK_SPLITS_COLS = ("ticker", "date", "ratio")
    _MARKET_CAP_COLS = ("ticker", "date", "market_cap")
    _INSTRUMENT_PROFILE_COLS = (
        "id",
        "asset_class",
        "exchange",
        "currency",
        "name",
        "country_iso",
        "sector",
        "industry",
        "gic_sector",
        "gic_group",
        "gic_industry",
        "gic_sub_industry",
        "ipo_date",
        "is_delisted",
        "delisted_date",
        "delisting_reason",
        "delisting_price",
        "is_bank",
        "fiscal_year_end",
        "security_type",
        "cusip",
        "cik",
        "isin",
        "open_figi",
        "lei",
        "employer_id_number",
        "primary_ticker",
        "address_street",
        "address_city",
        "address_state",
        "address_country",
        "address_zip",
        "phone",
        "web_url",
        "description",
        "updated_at",
    )
    _INSTITUTIONAL_HOLDERS_COLS = (
        "ticker",
        "holder_kind",
        "name",
        "snapshot_date",
        "total_shares_pct",
        "total_assets_pct",
        "current_shares",
        "change_shares",
        "change_pct",
    )
    _INSTITUTIONAL_HOLDERS_VALUE_COLS = (
        "total_shares_pct",
        "total_assets_pct",
        "current_shares",
        "change_shares",
        "change_pct",
    )
    _EARNINGS_ANNOUNCEMENTS_COLS = (
        "ticker",
        "period_end",
        "report_date",
        "before_after_market",
        "currency",
        "eps_actual",
        "eps_estimate",
        "eps_difference",
        "surprise_percent",
    )
    _ANALYST_FORECASTS_COLS = (
        "ticker",
        "period_end",
        "period_relative",
        "growth",
        "eps_estimate_avg",
        "eps_estimate_low",
        "eps_estimate_high",
        "eps_estimate_year_ago",
        "eps_estimate_n_analysts",
        "eps_estimate_growth",
        "revenue_estimate_avg",
        "revenue_estimate_low",
        "revenue_estimate_high",
        "revenue_estimate_year_ago",
        "revenue_estimate_n_analysts",
        "revenue_estimate_growth",
        "eps_trend_current",
        "eps_trend_7d_ago",
        "eps_trend_30d_ago",
        "eps_trend_60d_ago",
        "eps_trend_90d_ago",
        "eps_revisions_up_7d",
        "eps_revisions_up_30d",
        "eps_revisions_down_7d",
        "eps_revisions_down_30d",
    )
    _ESG_SNAPSHOTS_COLS = (
        "ticker",
        "rating_date",
        "total_esg",
        "total_esg_percentile",
        "environment_score",
        "environment_percentile",
        "social_score",
        "social_percentile",
        "governance_score",
        "governance_percentile",
        "controversy_level",
    )
    _ESG_SNAPSHOTS_VALUE_COLS = tuple(
        c for c in _ESG_SNAPSHOTS_COLS if c not in ("ticker", "rating_date")
    )
    _ESG_ACTIVITIES_COLS = ("ticker", "rating_date", "activity", "involvement")
    _CROSS_LISTINGS_COLS = ("ticker", "exchange", "exchange_code", "name")
    _OFFICERS_COLS = ("ticker", "name", "title", "year_born")
    _TICKER_SNAPSHOTS_COLS = (
        "ticker",
        "snapshot_date",
        "beta",
        "short_percent",
        "percent_insiders",
        "percent_institutions",
    )
    _TICKER_SNAPSHOTS_VALUE_COLS = (
        "beta",
        "short_percent",
        "percent_insiders",
        "percent_institutions",
    )
    _CRYPTO_PROFILE_COLS = (
        "ticker",
        "base_symbol",
        "quote_symbol",
        "blockchain",
        "consensus_type",
        "circulating_supply",
        "total_supply",
        "max_supply",
        "supply_snapshot_date",
    )
    _BOND_PROFILE_COLS = (
        "ticker",
        "issuer_name",
        "issuer_kind",
        "bond_kind",
        "coupon_rate",
        "coupon_frequency",
        "face_value",
        "currency",
        "issue_date",
        "maturity_date",
        "credit_rating",
    )
    _BOND_YIELD_COLS = ("ticker", "date", "yield_to_maturity", "clean_price")
    _COMMODITY_CONTRACT_COLS = (
        "ticker",
        "underlying_symbol",
        "contract_kind",
        "contract_month",
        "expiry_date",
        "contract_size",
        "contract_unit",
    )
    _DEFI_TVL_COLS = ("chain", "observation_date", "tvl_usd", "source")
    _FX_RATE_COLS = ("base_currency", "quote_currency", "observation_date", "rate", "source")
    _FX_RATE_PK = ("base_currency", "quote_currency", "observation_date")
    _BORROW_RATE_COLS = (
        "ticker",
        "as_of",
        "source",
        "currency",
        "isin",
        "available_shares",
        "fee_rate_annual",
        "rebate_rate_annual",
    )
    _MACRO_INDICATOR_COLS = (
        "country_iso",
        "indicator",
        "observation_date",
        "period",
        "country_name",
        "value",
    )

    def upsert_dividends(self, df: pd.DataFrame) -> int:
        return self._upsert(
            df,
            table="dividends",
            cols=self._DIVIDEND_COLS,
            pk=("ticker", "ex_date"),
        )

    def get_dividends(self, ticker: str) -> pd.DataFrame:
        return self.con.execute(
            "SELECT * FROM dividends WHERE ticker = ? ORDER BY ex_date",
            [ticker],
        ).fetchdf()

    def get_corporate_actions(self, tickers: list[str]) -> pd.DataFrame:
        """Splits and cash dividends for ``tickers`` in one query.

        Columns ``ticker, ex_date, kind, value, declaration_date``: ``kind``
        is ``split`` (``value`` = new shares per old share) or ``dividend``
        (``value`` = cash per share on the ex-date). ``declaration_date`` is
        the dividend's announcement day, NULL when unknown and for splits.
        Ordered by ticker, ex-date, then splits before dividends on the same
        ex-date."""
        if not tickers:
            return pd.DataFrame(columns=["ticker", "ex_date", "kind", "value", "declaration_date"])
        df = self.con.execute(
            """
            SELECT ticker, ex_date, kind, value, declaration_date FROM (
                SELECT ticker, date AS ex_date, 'split' AS kind, ratio AS value,
                       CAST(NULL AS DATE) AS declaration_date, 0 AS ord
                  FROM stock_splits WHERE ticker = ANY(?)
                UNION ALL
                SELECT ticker, ex_date, 'dividend' AS kind, amount AS value,
                       declaration_date, 1 AS ord
                  FROM dividends WHERE ticker = ANY(?)
            )
            ORDER BY ticker, ex_date, ord
            """,
            [list(tickers), list(tickers)],
        ).fetchdf()
        return _dates_to_python(df, ("ex_date", "declaration_date"))

    def upsert_insider_transactions(self, df: pd.DataFrame) -> int:
        """Store insider trade lines, one row each. A line with its report's
        ``accession_number`` and its number in it is that line for good
        (reading the report again updates it). A line without them is known
        by all it says. ``known_at``, ``accession_number``, ``line`` and
        ``form`` are optional columns.

        A row stored before lines had numbers gives way to the line that
        says the same, and is kept in ``insider_transactions_replaced``."""
        if df.empty:
            return 0
        if "known_at" not in df.columns:
            df = df.assign(known_at=pd.NaT)
        df = df.assign(
            **{c: None for c in ("accession_number", "line", "form") if c not in df.columns}
        )
        numbered = pd.Series(df["accession_number"]).notna() & pd.Series(df["line"]).notna()
        stored = 0
        with self.transaction():
            for part, pk, key_sql in (
                (masked(df, numbered), self._INSIDER_LINE_KEY, _INSIDER_LINE_KEY_SQL),
                (masked(df, ~numbered), self._INSIDER_CONTENT_KEY, _INSIDER_CONTENT_KEY_SQL),
            ):
                self._replace_unnumbered_lines(part, key_sql)
                stored += self._upsert(
                    part,
                    table="insider_transactions",
                    cols=self._INSIDER_COLS,
                    pk=pk,
                    natural_key_sql=key_sql,
                )
        return stored

    def _replace_unnumbered_lines(self, df: pd.DataFrame, key_sql: str) -> None:
        """Move the stored rows without a line number that say the same as a
        line of ``df`` out of its way: ``df`` stores that line under
        ``key_sql``. A row already stored under the key it would get stays,
        the upsert updates it."""
        if df.empty:
            return
        with self._registered(columns(df, self._INSIDER_COLS), "_lines"):
            old = self.con.execute(
                f"""
                SELECT id FROM insider_transactions
                 WHERE line IS NULL AND ticker = ANY(?)
                   AND {_INSIDER_CONTENT_KEY_SQL} IN (SELECT {_INSIDER_CONTENT_KEY_SQL} FROM _lines)
                   AND natural_key NOT IN (SELECT {key_sql} FROM _lines)
                """,
                [df["ticker"].unique().tolist()],
            ).fetchall()
        if not old:
            return
        ids = [row[0] for row in old]
        kept = [c for c in self._INSIDER_COLS if c not in ("accession_number", "line", "form")]
        cols = ", ".join(("id", *kept, "natural_key"))
        self.con.execute(
            f"INSERT INTO insider_transactions_replaced ({cols}, replaced_at)"
            f" SELECT {cols}, ? FROM insider_transactions WHERE id = ANY(?)",
            [SYSTEM_CLOCK.now().replace(tzinfo=None), ids],
        )
        self.con.execute("DELETE FROM insider_transactions WHERE id = ANY(?)", [ids])

    def get_insider_transactions(self, ticker: str) -> pd.DataFrame:
        """One ticker's insider trades as known today, oldest trade first,
        each once: a line an amendment gives again is the amended one
        (:mod:`stonks.store.insider_lines`)."""
        versions = self.get_insider_transaction_versions(ticker)
        kept = masked(versions, standing(versions))
        return kept.drop(columns=[REPLACED_BY]).reset_index(drop=True)

    def get_insider_transaction_versions(self, ticker: str) -> pd.DataFrame:
        """Every stored line of one ticker's ownership reports, amendments
        beside what they amend, oldest trade first. ``replaced_by`` is the
        position of the line that took a line's place (-1: none did).

        A row stored without its report's number and form gets them from
        its link and the stored filing."""
        own = [c for c in self._INSIDER_COLS if c not in ("accession_number", "form")]
        df = self.con.execute(
            f"""
            WITH lines AS (
                SELECT id, {", ".join(own)}, form,
                       COALESCE(accession_number, {_LINKED_ACCESSION_SQL}) AS accession_number
                  FROM insider_transactions WHERE ticker = ?
            ), reports AS (
                SELECT accession_number, form FROM corporate_filings
                 WHERE ticker = ? AND form IN ('4', '{AMENDED_FORM}')
            )
            SELECT {", ".join(f"l.{c}" for c in own)}, l.accession_number,
                   COALESCE(l.form, r.form) AS form
              FROM lines l LEFT JOIN reports r USING (accession_number)
             ORDER BY l.transaction_date, l.known_at NULLS LAST, l.accession_number, l.line, l.id
            """,
            [ticker, ticker],
        ).fetchdf()
        df = _dates_to_python(df, ("transaction_date", "filing_date"))
        return df.assign(**{REPLACED_BY: replaced_by(df)})

    def insider_reports_without_lines(self, tickers: list[str] | None = None) -> pd.DataFrame:
        """SEC ownership reports held only as rows without a line number
        (stored before DuckDB 043, or from a source without them), per
        ticker (``tickers``: only these): ``reports``, their ``rows``, and
        ``to_read``, the reports the ticker's stored filings list when that
        is more."""
        named = "" if tickers is None else " AND ticker = ANY(?)"
        return self.con.execute(
            f"""
            WITH old AS (
                SELECT ticker, {_LINKED_ACCESSION_SQL} AS report
                  FROM insider_transactions WHERE line IS NULL{named}
            ), waiting AS (
                SELECT ticker, COUNT(DISTINCT report) AS reports, COUNT(*) AS rows
                  FROM old
                 WHERE report IS NOT NULL AND NOT EXISTS (
                       SELECT 1 FROM insider_transactions n
                        WHERE n.ticker = old.ticker AND n.accession_number = old.report
                          AND n.line IS NOT NULL)
                 GROUP BY ticker
            ), filed AS (
                SELECT ticker, COUNT(*) AS n FROM corporate_filings
                 WHERE form IN ('4', '{AMENDED_FORM}') GROUP BY ticker
            )
            SELECT w.ticker, w.reports, w.rows, GREATEST(w.reports, COALESCE(f.n, 0)) AS to_read
              FROM waiting w LEFT JOIN filed f USING (ticker) ORDER BY w.ticker
            """,
            [] if tickers is None else [list(tickers)],
        ).fetchdf()

    # ---- regulatory filings (roadmap 23.13, migration 024) -------------------

    _FILING_COLS = (
        "accession_number",
        "ticker",
        "issuer_cik",
        "form",
        "filing_date",
        "known_at",
        "period_of_report",
        "items",
        "url",
        "source",
        "updated_at",
    )
    _HOLDING_COLS = (
        "accession_number",
        "line",
        "filer_cik",
        "filer_name",
        "report_period",
        "filing_date",
        "known_at",
        "cusip",
        "issuer_name",
        "security_class",
        "ticker",
        "amount",
        "amount_type",
        "value_usd",
        "put_call",
        "investment_discretion",
        "source",
        "report_role",
        "amendment_number",
    )

    def upsert_corporate_filings(self, df: pd.DataFrame) -> int:
        """Upsert filings keyed by accession number. ``items`` may be a
        sequence of item codes; it is stored comma separated."""
        if df.empty:
            return 0
        frame = df.copy()
        if "items" in frame.columns:
            frame["items"] = [
                ",".join(v) if isinstance(v, list | tuple) else v for v in frame["items"]
            ]
            frame["items"] = frame["items"].replace("", None)
        for col in self._FILING_COLS:
            if col not in frame.columns:
                frame[col] = None
        if bool(pd.Series(frame["updated_at"]).isna().all()):
            frame["updated_at"] = datetime.now(UTC).replace(tzinfo=None)
        return self._upsert(
            frame, table="corporate_filings", cols=self._FILING_COLS, pk=("accession_number",)
        )

    _EARNINGS_READ_COLS = (
        "ticker",
        "period_end",
        "report_date",
        "before_after_market",
        "currency",
        "eps_estimate",
        "eps_actual",
        "eps_difference",
        "surprise_percent",
    )

    def get_earnings_calendar(self, tickers: Sequence[str] | None = None) -> pd.DataFrame:
        """Stored earnings reports (migration 020), oldest report first.
        ``None`` reads every ticker, an empty list none. Read it through a
        :class:`~stonks.store.pit.PointInTimeLake` to see only the reports
        out by a decision (:mod:`stonks.calendars.known`)."""
        cols = ", ".join(self._EARNINGS_READ_COLS)
        if tickers is not None and not list(tickers):
            df = self.con.execute(f"SELECT {cols} FROM earnings_calendar LIMIT 0").fetchdf()
        elif tickers is None:
            df = self.con.execute(
                f"SELECT {cols} FROM earnings_calendar ORDER BY report_date, ticker"
            ).fetchdf()
        else:
            df = self.con.execute(
                f"SELECT {cols} FROM earnings_calendar WHERE ticker = ANY(?)"
                " ORDER BY report_date, ticker",
                [list(tickers)],
            ).fetchdf()
        return _dates_to_python(df, ("period_end", "report_date"))

    def get_earnings_calendar_as_of(
        self, known_by: datetime, tickers: Sequence[str] | None = None
    ) -> pd.DataFrame:
        """The earnings calendar as Stonks knew it at ``known_by`` (naive
        UTC): per ``(ticker, period_end)`` the newest version seen by then
        (``earnings_calendar_versions``, migration 038), so the report date
        and the estimate are those of that moment (P12, REQ-UNIV-CAL-4).
        ``None`` reads every ticker, an empty list none. Oldest report
        first, with ``date_status`` and ``known_at``."""
        cols = ", ".join((*self._EARNINGS_READ_COLS, "date_status", "known_at"))
        if tickers is not None and not list(tickers):
            df = self.con.execute(
                f"SELECT {cols} FROM earnings_calendar_versions LIMIT 0"
            ).fetchdf()
            return _dates_to_python(df, ("period_end", "report_date"))
        clause, params = ("", []) if tickers is None else (" AND ticker = ANY(?)", [list(tickers)])
        df = self.con.execute(
            f"""
            SELECT {cols} FROM (
                SELECT *, row_number() OVER (
                           PARTITION BY ticker, period_end ORDER BY known_at DESC) AS rn
                  FROM earnings_calendar_versions
                 WHERE known_at <= CAST(? AS TIMESTAMP){clause}
            ) WHERE rn = 1
             ORDER BY report_date, ticker
            """,
            [_naive_utc_stamp(known_by), *params],
        ).fetchdf()
        return _dates_to_python(df, ("period_end", "report_date"))

    def get_corporate_filings(
        self,
        tickers: Sequence[str] | None = None,
        *,
        start: Any = None,
        end: Any = None,
        forms: Sequence[str] | None = None,
        items: Sequence[str] | None = None,
    ) -> pd.DataFrame:
        """Stored filings, oldest acceptance first. ``start`` and ``end``
        bound the acceptance day; ``forms`` and ``items`` narrow the rows
        (a filing matches when it carries any of ``items``). ``items`` comes
        back as a list of codes."""
        clauses: list[str] = []
        params: list[Any] = []
        if tickers is not None:
            clauses.append("ticker = ANY(?)")
            params.append(list(tickers))
        if start is not None:
            clauses.append("CAST(known_at AS DATE) >= ?")
            params.append(_as_calendar_date(start))
        if end is not None:
            clauses.append("CAST(known_at AS DATE) <= ?")
            params.append(_as_calendar_date(end))
        if forms is not None:
            clauses.append("form = ANY(?)")
            params.append(list(forms))
        if items is not None:
            clauses.append("list_has_any(string_split(COALESCE(items, ''), ','), ?)")
            params.append(list(items))
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        df = self.con.execute(
            f"SELECT {', '.join(self._FILING_COLS)} FROM corporate_filings{where}"
            " ORDER BY known_at, accession_number",
            params,
        ).fetchdf()
        df["items"] = [
            [c for c in str(v).split(",") if c] if isinstance(v, str) else [] for v in df["items"]
        ]
        return _dates_to_python(df, ("filing_date", "period_of_report"))

    def upsert_institutional_holdings(self, df: pd.DataFrame) -> int:
        """Upsert holdings report lines keyed by ``(accession_number, line)``."""
        if df.empty:
            return 0
        frame = df.copy()
        for col in self._HOLDING_COLS:
            if col not in frame.columns:
                frame[col] = None
        return self._upsert(
            frame,
            table="institutional_holdings",
            cols=self._HOLDING_COLS,
            pk=("accession_number", "line"),
        )

    def get_institutional_holdings(
        self, *, ticker: str | None = None, cusip: str | None = None, filer_cik: str | None = None
    ) -> pd.DataFrame:
        """Holdings lines for one security (by ticker or CUSIP) or one filer
        as known today, oldest report first: a restatement took the place of
        the quarter's earlier reports, and new holdings are added to them.
        ``resolution`` says how each quarter was put together
        (:mod:`stonks.store.holdings_reports`)."""
        lines = self.get_institutional_holding_versions(
            ticker=ticker, cusip=cusip, filer_cik=filer_cik
        )
        reports = self.get_institutional_reports(lines["filer_cik"].unique().tolist())
        return standing_lines(lines, reports).reset_index(drop=True)

    def get_institutional_reports(self, filers: Sequence[str]) -> pd.DataFrame:
        """One row per stored holdings report of these managers (CIKs)."""
        cols = "accession_number, filer_cik, report_period, filing_date, known_at"
        df = self.con.execute(
            f"SELECT DISTINCT {cols}, report_role, amendment_number"
            " FROM institutional_holdings WHERE filer_cik = ANY(?)"
            " ORDER BY known_at, accession_number",
            [list(filers)],
        ).fetchdf()
        return _dates_to_python(df, ("report_period", "filing_date"))

    def get_institutional_holding_versions(
        self, *, ticker: str | None = None, cusip: str | None = None, filer_cik: str | None = None
    ) -> pd.DataFrame:
        """Every stored holdings line for one security or one filer, amended
        reports beside what they amend, oldest report first."""
        clauses: list[str] = []
        params: list[Any] = []
        for column, value in (("ticker", ticker), ("cusip", cusip), ("filer_cik", filer_cik)):
            if value is not None:
                clauses.append(f"{column} = ?")
                params.append(value)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        df = self.con.execute(
            f"SELECT {', '.join(self._HOLDING_COLS)} FROM institutional_holdings{where}"
            " ORDER BY report_period, known_at, accession_number, line",
            params,
        ).fetchdf()
        return _dates_to_python(df, ("report_period", "filing_date"))

    _FILED_FACT_COLS = (
        "ticker",
        "issuer_cik",
        "line_item",
        "concept",
        "unit",
        "period_start",
        "period_end",
        "fiscal_year",
        "fiscal_period",
        "form",
        "accession_number",
        "filing_date",
        "known_at",
        "known_at_basis",
        "value",
        "source",
    )
    _FILED_FACT_KEY = (
        "issuer_cik",
        "concept",
        "unit",
        "period_start",
        "period_end",
        "accession_number",
    )

    def upsert_filed_facts(self, df: pd.DataFrame) -> int:
        """Store versions of filed statement figures (migration 033), keyed
        by the figure and the filing that reported it. A re-run of the same
        filings stores nothing twice. Versions are never deleted."""
        if df.empty:
            return 0
        frame = df.copy()
        for col in self._FILED_FACT_COLS:
            if col not in frame.columns:
                frame[col] = None
        return self._upsert(
            frame,
            table="filed_fact_versions",
            cols=self._FILED_FACT_COLS,
            pk=self._FILED_FACT_KEY,
            natural_key_sql=_FILED_FACT_NATURAL_KEY_SQL,
        )

    def get_filed_facts(
        self, tickers: Sequence[str] | None = None, *, line_items: Sequence[str] | None = None
    ) -> pd.DataFrame:
        """Stored versions of filed statement figures, oldest known first.
        ``version`` counts the versions of one figure from 1, the value as
        first filed. Read it through a
        :class:`~stonks.store.pit.PointInTimeLake` to see only the versions
        known at a decision, and :func:`stonks.store.filed_facts.as_filed_values`
        for the latest known value of each figure."""
        clauses: list[str] = []
        params: list[Any] = []
        if tickers is not None:
            clauses.append("ticker = ANY(?)")
            params.append(list(tickers))
        if line_items is not None:
            clauses.append("line_item = ANY(?)")
            params.append(list(line_items))
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        figure = "issuer_cik, concept, unit, period_start, period_end"
        df = self.con.execute(
            f"SELECT {', '.join(self._FILED_FACT_COLS)}, CAST(row_number() OVER ("
            f"PARTITION BY {figure} ORDER BY known_at, accession_number) AS INTEGER) AS version"
            f" FROM filed_fact_versions{where}"
            " ORDER BY known_at, accession_number, concept, period_end",
            params,
        ).fetchdf()
        return _dates_to_python(df, ("period_start", "period_end", "filing_date"))

    def get_european_facts(self, tickers: Sequence[str] | None = None) -> pd.DataFrame:
        """Stored versions of EU and UK companies' yearly figures
        (:mod:`stonks.store.european_facts`), oldest known first."""
        from stonks.store.european_facts import read_european_facts

        return read_european_facts(self, tickers)

    def tickers_by_cusip(self, cusips: Sequence[str]) -> dict[str, str]:
        """``cusip -> instrument id`` for the CUSIPs the lake knows. Where a
        CUSIP maps to several listings, the primary ticker wins, then the
        first id."""
        if not cusips:
            return {}
        rows = self.con.execute(
            "SELECT cusip, id FROM instruments WHERE cusip = ANY(?)"
            " ORDER BY cusip, (primary_ticker = id) DESC NULLS LAST, id",
            [sorted({str(c).upper() for c in cusips})],
        ).fetchall()
        out: dict[str, str] = {}
        for cusip, ident in rows:
            out.setdefault(str(cusip).upper(), str(ident))
        return out

    def upsert_news(self, df: pd.DataFrame) -> int:
        return self._upsert(
            df,
            table="news",
            cols=self._NEWS_COLS,
            pk=("ticker", "published_at", "title"),
        )

    def upsert_news_sentiment(self, df: pd.DataFrame) -> int:
        return self._upsert(
            df,
            table="news_sentiment",
            cols=self._NEWS_SENTIMENT_COLS,
            pk=("ticker", "date"),
        )

    def upsert_analyst_ratings(self, df: pd.DataFrame) -> int:
        # Time-series + change-detection: only insert a new row when the
        # consensus actually moves from the most recent prior snapshot.
        return self._upsert_on_change(
            df,
            table="analyst_ratings",
            cols=list(self._ANALYST_RATINGS_COLS),
            identity_cols=["ticker"],
            value_cols=list(self._ANALYST_RATINGS_VALUE_COLS),
            snapshot_col="snapshot_date",
        )

    def upsert_shares_outstanding(self, df: pd.DataFrame) -> int:
        return self._upsert(
            df,
            table="shares_outstanding",
            cols=self._SHARES_OUT_COLS,
            pk=("ticker", "date"),
        )

    def upsert_employee_count(self, df: pd.DataFrame) -> int:
        return self._upsert(
            df,
            table="employee_count",
            cols=self._EMPLOYEES_COLS,
            pk=("ticker", "date"),
        )

    def upsert_segmentation(self, df: pd.DataFrame) -> int:
        return self._upsert(
            df,
            table="segmentation",
            cols=self._SEGMENTATION_COLS,
            pk=("ticker", "period_end", "dimension", "segment"),
        )

    def upsert_stock_splits(self, df: pd.DataFrame) -> int:
        return self._upsert(
            df,
            table="stock_splits",
            cols=self._STOCK_SPLITS_COLS,
            pk=("ticker", "date"),
        )

    def upsert_market_cap_history(self, df: pd.DataFrame) -> int:
        return self._upsert(
            df,
            table="market_cap_history",
            cols=self._MARKET_CAP_COLS,
            pk=("ticker", "date"),
        )

    def upsert_instrument_profile(
        self, df: pd.DataFrame, *, known_at: datetime | None = None
    ) -> int:
        """Profiles arrive from several sources of differing richness (EODHD
        carries ISIN/CIK/IPO date, Yahoo doesn't), so a NULL or absent field
        from a later source keeps the earlier source's value instead of
        clearing it. Real values still overwrite. An ``exchange`` that only
        repeats the ticker's suffix (``US``) says no more than the ticker,
        so it fills a gap and never replaces a listing venue (``NASDAQ``).

        A sector that changes is also kept in ``instrument_sector_versions``
        (migration 022), stamped ``known_at`` (now, in naive UTC, by
        default)."""
        if df.empty:
            return 0
        count = self._upsert_preserve_nulls(
            df.reindex(columns=list(self._INSTRUMENT_PROFILE_COLS)),
            table="instruments",
            cols=self._INSTRUMENT_PROFILE_COLS,
            pk=("id",),
            updates={"exchange": _VENUE_RULE},
        )
        stamp = known_at if known_at is not None else datetime.now(UTC).replace(tzinfo=None)
        tickers = [str(t) for t in df["id"].dropna().unique()]
        self._record_sector_versions(tickers, stamp)
        self._assign_instrument_ids(tickers, profiles=True)
        return count

    def insert_missing_instruments(self, df: pd.DataFrame) -> int:
        """Insert the profiles in ``df`` whose id has no ``instruments`` row
        yet and leave every existing row alone. A price ingest records a
        minimal profile this way (``stonks.ingest.minimal_profile``).
        Returns the number of rows inserted."""
        if df.empty:
            return 0
        cols = list(self._INSTRUMENT_PROFILE_COLS)
        frame = df.reindex(columns=cols).dropna(subset=["id"]).drop_duplicates(subset=["id"])
        if frame.empty:
            return 0
        # A daily ingest finds its instruments already known: a plain read
        # is far cheaper than an INSERT that conflicts (REQ-DATA-STORE-16).
        ids = [str(i) for i in frame["id"]]
        known = [
            str(row[0])
            for row in self.con.execute(
                "SELECT id FROM instruments WHERE id = ANY(?)", [ids]
            ).fetchall()
        ]
        frame = pd.DataFrame(frame.loc[~frame["id"].astype(str).isin(known)])
        if frame.empty:
            return 0
        before = self.con.execute("SELECT COUNT(*) FROM instruments").fetchone()
        with self._registered(frame):
            self.con.execute(
                f"INSERT INTO instruments ({', '.join(cols)}) "
                f"SELECT {', '.join(cols)} FROM _in ON CONFLICT (id) DO NOTHING"
            )
        after = self.con.execute("SELECT COUNT(*) FROM instruments").fetchone()
        self._assign_instrument_ids([str(i) for i in frame["id"]], profiles=True)
        return int(after[0] if after else 0) - int(before[0] if before else 0)

    def named_instruments(self, tickers: Sequence[str]) -> set[str]:
        """The ones of ``tickers`` whose company details are stored (a
        minimal profile has no name)."""
        rows = self.con.execute(
            "SELECT id FROM instruments WHERE id = ANY(?) AND name IS NOT NULL", [list(tickers)]
        ).fetchall()
        return {str(r[0]) for r in rows}

    def _record_sector_versions(self, tickers: list[str], known_at: datetime) -> None:
        """Append the current sector of each of ``tickers`` whose label
        differs from its latest version (or has none yet)."""
        if not tickers:
            return
        self.con.execute(
            """
            INSERT OR REPLACE INTO instrument_sector_versions (ticker, sector, gic_sector, known_at)
            SELECT i.id, i.sector, i.gic_sector, ?
              FROM instruments i
              LEFT JOIN (
                    SELECT ticker, sector, gic_sector,
                           ROW_NUMBER() OVER (PARTITION BY ticker ORDER BY known_at DESC) AS rn
                      FROM instrument_sector_versions
                     WHERE ticker = ANY(?)
                   ) v ON v.ticker = i.id AND v.rn = 1
             WHERE i.id = ANY(?)
               AND (i.sector IS NOT NULL OR i.gic_sector IS NOT NULL)
               AND (v.ticker IS NULL
                    OR v.sector IS DISTINCT FROM i.sector
                    OR v.gic_sector IS DISTINCT FROM i.gic_sector)
            """,
            [known_at, tickers, tickers],
        )

    def upsert_crypto_profile(self, df: pd.DataFrame) -> int:
        return self._upsert(
            df,
            table="crypto_profiles",
            cols=self._CRYPTO_PROFILE_COLS,
            pk=("ticker",),
        )

    def upsert_bond_profile(self, df: pd.DataFrame) -> int:
        return self._upsert(
            df,
            table="bond_profiles",
            cols=self._BOND_PROFILE_COLS,
            pk=("ticker",),
        )

    def upsert_bond_yields(self, df: pd.DataFrame) -> int:
        return self._upsert(
            df,
            table="bond_yield_history",
            cols=self._BOND_YIELD_COLS,
            pk=("ticker", "date"),
        )

    def upsert_commodity_contract(self, df: pd.DataFrame) -> int:
        return self._upsert(
            df,
            table="commodity_contracts",
            cols=self._COMMODITY_CONTRACT_COLS,
            pk=("ticker",),
        )

    def upsert_macro_indicators(self, df: pd.DataFrame, *, known_at: datetime | None = None) -> int:
        """Upsert macroeconomic-indicator observations.

        Identity is ``(country_iso, indicator, observation_date)``: each
        country x indicator x date pair maps to one observation. Re-running
        the same fetch is a no-op. A vendor revision overwrites the current
        row (NULL too: the macro endpoint always returns the full series,
        so a NULL ``Value`` is the vendor's "not published"), and every
        change is also kept in ``macro_indicators_versions`` (DuckDB 025),
        stamped ``known_at`` (now, in naive UTC, by default), so a decision
        before Stonks saw the revision still reads the old value (P12).
        """
        if df.empty:
            return 0
        stamp = known_at if known_at is not None else datetime.now(UTC).replace(tzinfo=None)
        with self.transaction():
            count = self._upsert(
                df,
                table="macro_indicators",
                cols=self._MACRO_INDICATOR_COLS,
                pk=_MACRO_PK,
            )
            self._record_macro_versions(df, stamp)
        return count

    def _record_macro_versions(self, df: pd.DataFrame, known_at: datetime) -> None:
        """The macro rows just upserted, in ``macro_indicators_versions``."""
        self._record_observation_versions(
            df,
            table="macro_indicators",
            cols=self._MACRO_INDICATOR_COLS,
            pk=_MACRO_PK,
            known_at=known_at,
            narrow="indicator",
        )

    def _record_observation_versions(
        self,
        df: pd.DataFrame,
        *,
        table: str,
        cols: tuple[str, ...],
        pk: tuple[str, ...],
        known_at: datetime,
        narrow: str,
    ) -> None:
        """Append the current row of each upserted observation to
        ``<table>_versions`` unless it equals the version known at
        ``known_at``. A version already stamped ``known_at`` is replaced.
        ``pk`` holds an ``observation_date``. ``narrow`` is the key column
        that limits the versions read to the series in ``df``.

        A stamp older than an observation's newest version (a replay or a
        backfill) lands in its place in time, and the current row goes back
        to the newest version, so the current table stays the latest view."""
        versions = f"{table}_versions"
        key = ", ".join(pk)
        same_key = " AND ".join(
            f"k.{c} = t.{c}"
            if c != "observation_date"
            else "CAST(k.observation_date AS DATE) = t.observation_date"
            for c in pk
        )
        unchanged = " AND ".join(f"v.{c} IS NOT DISTINCT FROM t.{c}" for c in cols)
        keys = _last_per_key(pd.DataFrame(df[list(pk)]), pk)
        with self._registered(keys, "_keys"):
            self.con.execute(
                f"DELETE FROM {versions} t WHERE t.known_at = ?"
                f" AND EXISTS (SELECT 1 FROM _keys k WHERE {same_key})",
                [known_at],
            )
            self.con.execute(
                f"""
                INSERT INTO {versions} ({", ".join(cols)}, known_at)
                SELECT {", ".join(f"t.{c}" for c in cols)}, CAST(? AS TIMESTAMP)
                  FROM {table} t
                 WHERE EXISTS (SELECT 1 FROM _keys k WHERE {same_key})
                   AND NOT EXISTS (
                        SELECT 1
                          FROM (SELECT *, row_number() OVER (
                                    PARTITION BY {key}
                                    ORDER BY known_at DESC) AS rn
                                  FROM {versions}
                                 WHERE {narrow} IN (SELECT DISTINCT {narrow} FROM _keys)
                                   AND known_at <= CAST(? AS TIMESTAMP)) v
                         WHERE v.rn = 1 AND {unchanged})
                """,
                [known_at, known_at],
            )
            values = [c for c in cols if c not in pk]
            self.con.execute(
                f"""
                UPDATE {table} t
                   SET {", ".join(f"{c} = n.{c}" for c in values)}
                  FROM (SELECT * FROM (
                            SELECT *, row_number() OVER (
                                       PARTITION BY {key}
                                       ORDER BY known_at DESC) AS rn
                              FROM {versions}
                             WHERE {narrow} IN (SELECT DISTINCT {narrow} FROM _keys))
                         WHERE rn = 1 AND known_at > CAST(? AS TIMESTAMP)) n
                 WHERE {same_key.replace("k.", "n.")}
                   AND EXISTS (SELECT 1 FROM _keys k WHERE {same_key})
                """,
                [known_at],
            )

    def upsert_defi_tvl(self, df: pd.DataFrame) -> int:
        """Upsert daily DeFi TVL observations keyed by
        ``(chain, observation_date)``. Last write wins (``source`` and
        ``tvl_usd`` both), so re-running a fetch is a no-op and vendor
        revisions land in place."""
        return self._upsert(
            df,
            table="defi_tvl",
            cols=self._DEFI_TVL_COLS,
            pk=("chain", "observation_date"),
        )

    def get_defi_tvl(
        self,
        chain: str,
        *,
        start: Any = None,
        end: Any = None,
    ) -> pd.DataFrame:
        """One chain's TVL series (``observation_date, tvl_usd, source``),
        oldest first, optionally limited to ``start <= observation_date <=
        end`` (dates or datetimes' calendar days). ``observation_date`` is
        the vendor stamp, not a publication date: callers add their own
        availability lag."""
        clauses = ["chain = ?"]
        params: list[Any] = [chain]
        if start is not None:
            clauses.append("observation_date >= ?")
            params.append(_as_calendar_date(start))
        if end is not None:
            clauses.append("observation_date <= ?")
            params.append(_as_calendar_date(end))
        df = self.con.execute(
            "SELECT observation_date, tvl_usd, source FROM defi_tvl"
            f" WHERE {' AND '.join(clauses)} ORDER BY observation_date",
            params,
        ).fetchdf()
        return _dates_to_python(df, ("observation_date",))

    def upsert_fx_rates(self, df: pd.DataFrame, *, known_at: datetime | None = None) -> int:
        """Upsert daily FX rates keyed by ``(base_currency, quote_currency,
        observation_date)``. A re-run is a no-op. A revision overwrites the
        current row, and every change is also kept in ``fx_rates_versions``
        (DuckDB 036), stamped ``known_at`` (now, in naive UTC, by default),
        so a past figure keeps the rate it was made with (REQ-BOOKS-FX-8)."""
        if df.empty:
            return 0
        stamp = known_at if known_at is not None else SYSTEM_CLOCK.now().replace(tzinfo=None)
        with self.transaction():
            count = self._upsert(df, table="fx_rates", cols=self._FX_RATE_COLS, pk=self._FX_RATE_PK)
            self._record_observation_versions(
                df,
                table="fx_rates",
                cols=self._FX_RATE_COLS,
                pk=self._FX_RATE_PK,
                known_at=stamp,
                narrow="base_currency",
            )
        return count

    def get_fx_rates(
        self,
        currencies: Any = None,
        *,
        end: Any = None,
        known_at: datetime | None = None,
    ) -> pd.DataFrame:
        """Stored FX rates (``base_currency, quote_currency,
        observation_date, rate``), oldest first. ``currencies`` keeps pairs
        whose both legs are in it; ``end`` keeps days on or before it.

        By default each day reads its settled rate (REQ-BOOKS-FX-8): the
        latest version seen within :data:`FX_SETTLE_DAYS` days of the day,
        else the first one seen, so a later revision never moves a past
        value. With ``known_at`` (naive UTC, or aware) it reads what was
        stored at that time, and leaves out days first seen later. A row
        with no version counts as seen on its day."""
        clauses: list[str] = []
        params: list[Any] = []
        if currencies is not None:
            codes = sorted({str(c).upper() for c in currencies})
            clauses.append("base_currency = ANY(?) AND quote_currency = ANY(?)")
            params += [codes, codes]
        if end is not None:
            clauses.append("observation_date <= ?")
            params.append(_as_calendar_date(end))
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        if known_at is None:
            chosen = (
                "COALESCE(arg_max(rate, known_at) FILTER (known_at <"
                f" observation_date + INTERVAL {FX_SETTLE_DAYS + 1} DAY), arg_min(rate, known_at))"
            )
            picked: list[Any] = []
            unseen, after = "c.rate", []
        else:
            stamp = known_at.astimezone(UTC).replace(tzinfo=None) if known_at.tzinfo else known_at
            chosen = "arg_max(rate, known_at) FILTER (known_at <= CAST(? AS TIMESTAMP))"
            picked = [stamp]
            unseen = "CASE WHEN c.observation_date <= CAST(? AS TIMESTAMP) THEN c.rate END"
            after = [stamp]
        df = self.con.execute(
            f"""
            SELECT * FROM (
                SELECT c.base_currency, c.quote_currency, c.observation_date,
                       CASE WHEN v.versions IS NULL THEN {unseen} ELSE v.rate END AS rate
                  FROM (SELECT * FROM fx_rates{where}) c
                  LEFT JOIN (SELECT base_currency, quote_currency, observation_date,
                                    {chosen} AS rate, count(*) AS versions
                               FROM fx_rates_versions{where}
                              GROUP BY base_currency, quote_currency, observation_date) v
                    ON v.base_currency = c.base_currency
                   AND v.quote_currency = c.quote_currency
                   AND v.observation_date = c.observation_date)
             WHERE rate IS NOT NULL
             ORDER BY observation_date
            """,
            [*after, *params, *picked, *params],
        ).fetchdf()
        return _dates_to_python(df, ("observation_date",))

    def upsert_borrow_rates(self, df: pd.DataFrame) -> int:
        """Upsert daily borrow rates keyed by ``(ticker, as_of, source)``
        (roadmap 19.3). Last write wins, so a re-run is a no-op."""
        if df.empty:
            return 0
        frame = df.copy()
        for col in self._BORROW_RATE_COLS:
            if col not in frame.columns:
                frame[col] = None
        return self._upsert(
            frame,
            table="borrow_rates",
            cols=self._BORROW_RATE_COLS,
            pk=("ticker", "as_of", "source"),
        )

    def get_borrow_rates(
        self,
        *,
        as_of: Any = None,
        tickers: Any = None,
        source: str | None = None,
    ) -> pd.DataFrame:
        """Stored borrow rates, oldest first. ``as_of`` keeps one day,
        ``tickers`` and ``source`` narrow the rows."""
        clauses: list[str] = []
        params: list[Any] = []
        if as_of is not None:
            clauses.append("as_of = ?")
            params.append(_as_calendar_date(as_of))
        if tickers is not None:
            clauses.append("ticker = ANY(?)")
            params.append(sorted({str(t) for t in tickers}))
        if source is not None:
            clauses.append("source = ?")
            params.append(source)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        df = self.con.execute(
            f"SELECT {', '.join(self._BORROW_RATE_COLS)} FROM borrow_rates{where}"
            " ORDER BY as_of, ticker, source",
            params,
        ).fetchdf()
        return _dates_to_python(df, ("as_of",))

    def borrow_rate(
        self,
        ticker: str,
        day: Any,
        *,
        source: str | None = None,
        max_age_days: int | None = None,
    ) -> dict[str, Any] | None:
        """The latest borrow rate of ``ticker`` on or before ``day`` (of
        ``source`` when given), or ``None``. With ``max_age_days``, a row
        older than that many days before ``day`` counts as missing."""
        when = _as_calendar_date(day)
        clauses = ["ticker = ?", "as_of <= ?"]
        params: list[Any] = [ticker, when]
        if source is not None:
            clauses.append("source = ?")
            params.append(source)
        if max_age_days is not None:
            clauses.append("as_of >= ?")
            params.append(when - timedelta(days=max_age_days))
        cur = self.con.execute(
            f"SELECT {', '.join(self._BORROW_RATE_COLS)} FROM borrow_rates"
            f" WHERE {' AND '.join(clauses)} ORDER BY as_of DESC, source LIMIT 1",
            params,
        )
        row = cur.fetchone()
        if row is None:
            return None
        out: dict[str, Any] = dict(zip(self._BORROW_RATE_COLS, row, strict=True))
        out["as_of"] = _as_calendar_date(out["as_of"])
        return out

    _FUND_HOLDING_COLS = (
        "fund",
        "holding",
        "as_of",
        "source",
        "weight",
        "name",
        "sector",
        "country",
    )

    def upsert_fund_holdings(self, df: pd.DataFrame, *, known_at: datetime | None = None) -> int:
        """Upsert fund holdings keyed by ``(fund, holding, as_of, source)``
        (roadmap 23.14). Each ``(fund, as_of, source)`` group in ``df`` is
        that snapshot in full: a stored holding missing from it has dropped
        out and leaves the current table.

        Every change is kept in ``fund_holdings_versions`` (DuckDB 025),
        stamped ``known_at`` (default now, naive UTC), and a holding that
        dropped out gets a ``removed`` version, so a point-in-time read sees
        a revision only from the time Stonks stored it (P12). The current
        table keeps each row's first ``known_at``.

        A stamp older than a holding's newest version (a replay or a
        backfill) adds versions in their place in time, compared with what
        was known then, and the snapshot's current rows go back to the
        newest versions, so the current table stays the latest view."""
        if df.empty:
            return 0
        frame = df.copy()
        for col in self._FUND_HOLDING_COLS:
            if col not in frame.columns:
                frame[col] = None
        frame = _last_per_key(
            frame.reindex(columns=list(self._FUND_HOLDING_COLS)),
            _FUND_HOLDING_PK,
        )
        stamp = (known_at or datetime.now(UTC)).replace(tzinfo=None)
        frame["known_at"] = stamp
        cols = [*self._FUND_HOLDING_COLS, "known_at"]
        values = ("weight", "name", "sector", "country")
        updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in values)
        snapshot = "s.fund = t.fund AND s.as_of = t.as_of AND s.source = t.source"
        listed = (
            "i.fund = t.fund AND i.holding = t.holding AND i.as_of = t.as_of"
            " AND i.source = t.source"
        )
        with self.transaction(), self._registered(frame.reindex(columns=cols)):
            self.con.execute(
                "CREATE OR REPLACE TEMP TABLE _fh_in AS"
                " SELECT * REPLACE (CAST(as_of AS DATE) AS as_of) FROM _in"
            )
            self.con.execute(
                "CREATE OR REPLACE TEMP TABLE _snapshots AS"
                " SELECT DISTINCT fund, as_of, source FROM _fh_in"
            )
            self.con.execute(
                f"INSERT INTO fund_holdings ({', '.join(cols)}) SELECT {', '.join(cols)} FROM _fh_in"
                f" ON CONFLICT (fund, holding, as_of, source) DO UPDATE SET {updates}"
            )
            self.con.execute(
                f"DELETE FROM fund_holdings t"
                f" WHERE EXISTS (SELECT 1 FROM _snapshots s WHERE {snapshot})"
                f" AND NOT EXISTS (SELECT 1 FROM _fh_in i WHERE {listed})"
            )
            # A re-run at the same stamp replaces its versions.
            self.con.execute(
                "DELETE FROM fund_holdings_versions t WHERE t.known_at = ?"
                f" AND EXISTS (SELECT 1 FROM _snapshots s WHERE {snapshot})",
                [stamp],
            )
            latest = f"""(SELECT * FROM (
                    SELECT t.*, row_number() OVER (
                               PARTITION BY fund, holding, as_of, source
                               ORDER BY known_at DESC) AS rn
                      FROM fund_holdings_versions t
                     WHERE EXISTS (SELECT 1 FROM _snapshots s WHERE {snapshot})
                       AND t.known_at <= CAST(? AS TIMESTAMP)
                ) WHERE rn = 1)"""
            unchanged = " AND ".join(f"t.{c} IS NOT DISTINCT FROM i.{c}" for c in values)
            vcols = ", ".join([*self._FUND_HOLDING_COLS, "known_at", "removed"])
            self.con.execute(
                f"""
                INSERT INTO fund_holdings_versions ({vcols})
                SELECT {", ".join(f"i.{c}" for c in self._FUND_HOLDING_COLS)},
                       CAST(? AS TIMESTAMP), false
                  FROM _fh_in i
                 WHERE NOT EXISTS (SELECT 1 FROM {latest} t
                                    WHERE {listed} AND NOT t.removed AND {unchanged})
                """,
                [stamp, stamp],
            )
            self.con.execute(
                f"""
                INSERT INTO fund_holdings_versions ({vcols})
                SELECT {", ".join(f"t.{c}" for c in self._FUND_HOLDING_COLS)},
                       CAST(? AS TIMESTAMP), true
                  FROM {latest} t
                 WHERE NOT t.removed AND NOT EXISTS (SELECT 1 FROM _fh_in i WHERE {listed})
                """,
                [stamp, stamp],
            )
            self._restore_newer_fund_holdings(stamp)
            self.con.execute("DROP TABLE IF EXISTS _snapshots")
            self.con.execute("DROP TABLE IF EXISTS _fh_in")
        return len(frame)

    def _restore_newer_fund_holdings(self, stamp: datetime) -> None:
        """Put back in ``fund_holdings`` each holding of ``_snapshots`` whose
        newest version is stamped after ``stamp``: its values, its absence
        when that version is a removal, and its row when an older snapshot
        just dropped it."""
        values = ("weight", "name", "sector", "country")
        key = (
            "c.fund = n.fund AND c.holding = n.holding AND c.as_of = n.as_of"
            " AND c.source = n.source"
        )
        newer = """(SELECT * FROM (
                SELECT v.*, row_number() OVER (
                           PARTITION BY fund, holding, as_of, source
                           ORDER BY known_at DESC) AS rn,
                       min(known_at) FILTER (WHERE NOT removed) OVER (
                           PARTITION BY fund, holding, as_of, source) AS first_known
                  FROM fund_holdings_versions v
                 WHERE EXISTS (SELECT 1 FROM _snapshots s
                                WHERE s.fund = v.fund AND s.as_of = v.as_of
                                  AND s.source = v.source)
            ) WHERE rn = 1 AND known_at > CAST(? AS TIMESTAMP))"""
        self.con.execute(
            f"DELETE FROM fund_holdings c WHERE EXISTS (SELECT 1 FROM {newer} n"
            f" WHERE {key} AND n.removed)",
            [stamp],
        )
        self.con.execute(
            f"UPDATE fund_holdings c SET {', '.join(f'{v} = n.{v}' for v in values)}"
            f" FROM {newer} n WHERE {key} AND NOT n.removed",
            [stamp],
        )
        cols = ", ".join(self._FUND_HOLDING_COLS)
        self.con.execute(
            f"INSERT INTO fund_holdings ({cols}, known_at)"
            f" SELECT {', '.join(f'n.{c}' for c in self._FUND_HOLDING_COLS)}, n.first_known"
            f" FROM {newer} n WHERE NOT n.removed"
            f" AND NOT EXISTS (SELECT 1 FROM fund_holdings c WHERE {key})",
            [stamp],
        )

    def fund_holdings(self, funds: Any, *, as_of: Any) -> pd.DataFrame:
        """Each fund's holdings known on ``as_of`` (roadmap 23.14, P12): per
        fund the latest ``as_of`` on or before the day whose rows Stonks had
        stored by the end of it, from one source (the first by name). Each
        holding reads its latest version stored by then (DuckDB 025), and a
        holding that had dropped out by then is left out. Columns
        ``_FUND_HOLDING_COLS``, largest weight first."""
        names = sorted({str(f) for f in funds})
        cols = ", ".join(f"h.{c}" for c in self._FUND_HOLDING_COLS)
        if not names:
            return pd.DataFrame(columns=list(self._FUND_HOLDING_COLS))
        day = _as_calendar_date(as_of)
        end = datetime.combine(day + timedelta(days=1), datetime.min.time())
        df = self.con.execute(
            f"""
            WITH v AS (
                SELECT * FROM fund_holdings_versions
                 WHERE fund = ANY(?) AND as_of <= ? AND known_at < ?
                UNION ALL BY NAME
                SELECT c.*, false AS removed FROM fund_holdings c
                 WHERE c.fund = ANY(?) AND c.as_of <= ? AND c.known_at < ?
                   AND NOT EXISTS (SELECT 1 FROM fund_holdings_versions x
                                    WHERE x.fund = c.fund AND x.holding = c.holding
                                      AND x.as_of = c.as_of AND x.source = c.source)
            ),
            latest AS (
                SELECT *, row_number() OVER (
                           PARTITION BY fund, holding, as_of, source
                           ORDER BY known_at DESC) AS rn
                  FROM v
            ),
            known AS (
                SELECT * FROM latest WHERE rn = 1 AND NOT removed
            ),
            pick AS (
                SELECT fund, max(as_of) AS as_of FROM known GROUP BY fund
            ),
            chosen AS (
                SELECT k.fund, k.as_of, min(k.source) AS source
                  FROM known k JOIN pick p ON k.fund = p.fund AND k.as_of = p.as_of
                 GROUP BY k.fund, k.as_of
            )
            SELECT {cols} FROM known h
              JOIN chosen c ON h.fund = c.fund AND h.as_of = c.as_of AND h.source = c.source
             ORDER BY h.fund, h.weight DESC, h.holding
            """,
            [names, day, end, names, day, end],
        ).fetchdf()
        return _dates_to_python(df, ("as_of",))

    def funds_with_holdings(self) -> list[str]:
        """Every fund with stored holdings, sorted."""
        rows = self.con.execute("SELECT DISTINCT fund FROM fund_holdings ORDER BY fund").fetchall()
        return [str(r[0]) for r in rows]

    def upsert_institutional_holders(self, df: pd.DataFrame) -> int:
        return self._upsert_on_change(
            df,
            table="institutional_holders",
            cols=list(self._INSTITUTIONAL_HOLDERS_COLS),
            identity_cols=["ticker", "holder_kind", "name"],
            value_cols=list(self._INSTITUTIONAL_HOLDERS_VALUE_COLS),
            snapshot_col="snapshot_date",
        )

    def upsert_earnings_announcements(self, df: pd.DataFrame) -> int:
        return self._upsert(
            df,
            table="earnings_announcements",
            cols=self._EARNINGS_ANNOUNCEMENTS_COLS,
            pk=("ticker", "period_end"),
        )

    _ANALYST_FORECASTS_PK = ("ticker", "period_end", "period_relative")

    def upsert_analyst_forecasts(
        self, df: pd.DataFrame, *, known_at: datetime | None = None
    ) -> int:
        """Upsert the latest estimates, and keep each changed row as a new
        version in ``analyst_forecasts_versions`` (DuckDB 037,
        REQ-LEAD-HIST-5) stamped ``known_at`` (now, naive UTC, by default),
        so the next refresh no longer erases the history."""
        if df.empty:
            return 0
        cols, pk = self._ANALYST_FORECASTS_COLS, self._ANALYST_FORECASTS_PK
        df = df.reindex(columns=list(cols))
        stamp = known_at if known_at is not None else SYSTEM_CLOCK.now().replace(tzinfo=None)
        same_key = " AND ".join(f"k.{c} = t.{c}" for c in pk)
        latest_key = " AND ".join(f"l.{c} = t.{c}" for c in pk)
        unchanged = " AND ".join(f"l.{c} IS NOT DISTINCT FROM t.{c}" for c in cols)
        with self.transaction():
            count = self._upsert(df, table="analyst_forecasts", cols=cols, pk=pk)
            keys = _last_per_key(df, pk)[list(pk)]
            with self._registered(pd.DataFrame(keys), "_keys"):
                self.con.execute(
                    "DELETE FROM analyst_forecasts_versions t WHERE t.known_at = ?"
                    f" AND EXISTS (SELECT 1 FROM _keys k WHERE {same_key})",
                    [stamp],
                )
                self.con.execute(
                    f"""
                    INSERT INTO analyst_forecasts_versions ({", ".join(cols)}, known_at)
                    SELECT {", ".join(f"t.{c}" for c in cols)}, CAST(? AS TIMESTAMP)
                      FROM analyst_forecasts t
                     WHERE EXISTS (SELECT 1 FROM _keys k WHERE {same_key})
                       AND NOT EXISTS (
                            SELECT 1
                              FROM (SELECT *, row_number() OVER (
                                        PARTITION BY {", ".join(pk)}
                                        ORDER BY known_at DESC) AS rn
                                      FROM analyst_forecasts_versions
                                     WHERE ticker IN (SELECT DISTINCT ticker FROM _keys)) l
                             WHERE l.rn = 1 AND {latest_key} AND {unchanged})
                    """,
                    [stamp],
                )
        return count

    def get_analyst_forecast_versions(self, ticker: str) -> pd.DataFrame:
        """Every stored version of ``ticker``'s estimates (DuckDB 037): the
        table's columns and ``known_at``, oldest first. Estimates seen
        before the versions existed are not here: nobody knows when they
        were seen (REQ-LEAD-HIST-5)."""
        return self.con.execute(
            "SELECT * FROM analyst_forecasts_versions WHERE ticker = ?"
            " ORDER BY period_end, period_relative, known_at",
            [ticker],
        ).fetchdf()

    def get_analyst_forecasts_as_of(self, ticker: str, known_by: datetime) -> pd.DataFrame:
        """Per estimate period, the newest version Stonks had seen by
        ``known_by``. Estimates are never filed, so unlike statements even
        the first version counts only once seen: before it there is no
        value (REQ-LEAD-HIST-5, P12)."""
        return estimates_known_by(self.get_analyst_forecast_versions(ticker), known_by)

    def first_estimate_seen(self) -> datetime | None:
        """When Stonks first stored an estimate version, ``None`` before
        any (the Data page's first date with estimate history)."""
        row = self.con.execute("SELECT MIN(known_at) FROM analyst_forecasts_versions").fetchone()
        return row[0] if row and row[0] is not None else None

    def record_estimate_refreshes(self, tickers: Sequence[str], at: datetime) -> None:
        """Note that the vendor was asked for ``tickers``' estimates at ``at``
        (naive UTC), whether or not they changed (REQ-LEAD-HIST-6)."""
        names = sorted(set(tickers))
        if not names:
            return
        self.con.executemany(
            "INSERT INTO estimate_refreshes (ticker, refreshed_at) VALUES (?, ?)"
            " ON CONFLICT (ticker) DO UPDATE SET refreshed_at = EXCLUDED.refreshed_at",
            [[t, at] for t in names],
        )

    def estimate_refreshed_at(self, tickers: Sequence[str]) -> dict[str, datetime]:
        """When each of ``tickers`` last had its estimates asked for. Names
        never asked are left out."""
        if not tickers:
            return {}
        rows = self.con.execute(
            "SELECT ticker, refreshed_at FROM estimate_refreshes WHERE ticker = ANY(?)",
            [list(tickers)],
        ).fetchall()
        return {str(t): at for t, at in rows}

    def upsert_esg_snapshots(self, df: pd.DataFrame) -> int:
        return self._upsert_on_change(
            df,
            table="esg_snapshots",
            cols=list(self._ESG_SNAPSHOTS_COLS),
            identity_cols=["ticker"],
            value_cols=list(self._ESG_SNAPSHOTS_VALUE_COLS),
            snapshot_col="rating_date",
        )

    def upsert_esg_activities(self, df: pd.DataFrame) -> int:
        return self._upsert(
            df,
            table="esg_activities",
            cols=self._ESG_ACTIVITIES_COLS,
            pk=("ticker", "rating_date", "activity"),
        )

    def upsert_cross_listings(self, df: pd.DataFrame) -> int:
        return self._upsert(
            df,
            table="cross_listings",
            cols=self._CROSS_LISTINGS_COLS,
            pk=("ticker", "exchange", "exchange_code"),
        )

    def upsert_officers(self, df: pd.DataFrame) -> int:
        """Replace the officer roster for each distinct ticker in ``df``.

        Officers don't carry per-officer dates from the vendor, so the table
        is current-state, not time-series. For each ticker present in the
        input, existing rows are deleted before the new roster is inserted —
        so departures show up as removed rows on the next fetch.
        """
        if df.empty:
            return 0
        frame = columns(df, self._OFFICERS_COLS)
        tickers = frame["ticker"].unique().tolist()
        if not tickers:
            return 0
        # Atomic delete-then-insert: if the INSERT fails (e.g. a NOT
        # NULL violation on a column the vendor unexpectedly returned
        # blank), we don't want the DELETE to have already wiped the
        # roster — wrap both statements in one transaction so the
        # caller either sees the new roster or the old one, never an
        # empty one.
        with self._registered(_last_per_key(frame, ("ticker", "name"))), self.transaction():
            placeholders = ",".join(["?"] * len(tickers))
            self.con.execute(
                f"DELETE FROM officers WHERE ticker IN ({placeholders})",
                tickers,
            )
            self.con.execute(
                f"INSERT INTO officers ({', '.join(self._OFFICERS_COLS)}) "
                f"SELECT {', '.join(self._OFFICERS_COLS)} FROM _in"
            )
        return len(df)

    def upsert_ticker_snapshots(self, df: pd.DataFrame) -> int:
        return self._upsert_on_change(
            df,
            table="ticker_snapshots",
            cols=list(self._TICKER_SNAPSHOTS_COLS),
            identity_cols=["ticker"],
            value_cols=list(self._TICKER_SNAPSHOTS_VALUE_COLS),
            snapshot_col="snapshot_date",
        )

    # ---- generic upsert helpers --------------------------------------------

    def _upsert(
        self,
        df: pd.DataFrame,
        *,
        table: str,
        cols: tuple[str, ...],
        pk: tuple[str, ...],
        natural_key_sql: str | None = None,
    ) -> int:
        """Last-write-wins upsert of ``cols`` keyed on ``pk``.

        With ``natural_key_sql``, the table's conflict target is a
        ``natural_key`` column computed from ``pk`` by that SQL expression
        (used where ``pk`` columns are nullable and a plain unique index
        would treat NULLs as distinct); ``pk`` still drives in-batch
        dedup and which columns are left alone on UPDATE.
        """
        if df.empty:
            return 0
        non_pk = [c for c in cols if c not in pk]
        if non_pk:
            action = "DO UPDATE SET " + ", ".join(f"{c} = EXCLUDED.{c}" for c in non_pk)
        else:
            action = "DO NOTHING"
        insert_cols = ", ".join(cols)
        select_cols = insert_cols
        conflict = ", ".join(pk)
        if natural_key_sql is not None:
            insert_cols += ", natural_key"
            select_cols += f", {natural_key_sql}"
            conflict = "natural_key"
        with self._registered(_last_per_key(columns(df, cols), pk)):
            self.con.execute(
                f"INSERT INTO {table} ({insert_cols}) "
                f"SELECT {select_cols} FROM _in "
                f"ON CONFLICT ({conflict}) {action}"
            )
        return len(df)

    @contextmanager
    def _registered(self, df: pd.DataFrame, name: str = "_in") -> Iterator[None]:
        """Expose ``df`` to SQL as the view ``name`` for the duration of
        the block, unregistering it even if the statement raises."""
        with registered(self.con, name, df):
            yield

    def _upsert_on_change(
        self,
        df: pd.DataFrame,
        *,
        table: str,
        cols: list[str],
        identity_cols: list[str],
        value_cols: list[str],
        snapshot_col: str,
    ) -> int:
        """Insert-on-change helper for snapshot tables (SCD-2-lite).

        Three behaviours, in one call:

        1. **First time seeing this identity** (no prior row) → INSERT.
        2. **Same ``snapshot_col`` as the latest prior row** → UPDATE the
           existing row's value columns (handles vendor corrections).
        3. **Newer ``snapshot_col`` than the latest prior row** → INSERT a
           new row only if at least one ``value_col`` differs from the
           latest prior row; otherwise NO-OP (the polling cadence
           outpaced the data's real change cadence).

        Backfill of older snapshot dates is permitted: rows whose
        ``snapshot_col`` is ``<=`` the latest stored row always pass the
        eligibility filter. If the exact ``(identity_cols..., snapshot_col)``
        row already exists, the ON CONFLICT branch UPDATEs it in place
        (vendor correction); otherwise it INSERTs a new historical row.

        Returns the *net* number of rows added to ``table`` (count after −
        count before) — **not** rows touched. ON CONFLICT updates and
        no-change skips both return 0, indistinguishable from each other
        at this layer; callers that need to disambiguate should query
        ``table`` directly before/after.

        ``identity_cols`` define the entity (e.g. ``["ticker", "name"]``);
        ``value_cols`` are the observable columns we compare for change;
        the rest of ``cols`` get persisted on INSERT but aren't part of
        the change check.

        Tables backed by this helper must declare a PRIMARY KEY of
        ``(identity_cols..., snapshot_col)`` so the ON CONFLICT clause
        has something to fire on.

        A batch may hold several snapshots of one identity (a history
        backfill). Rows newer than the stored latest are then judged in
        date order, each against the last row kept, so one batch stores
        exactly what the same rows sent one poll at a time would.
        """
        if df.empty:
            return 0

        cols = list(cols)
        key = (*identity_cols, snapshot_col)
        batch = _last_per_key(columns(df, cols), key)
        update_clause = ", ".join(
            f"{c} = EXCLUDED.{c}" for c in cols if c not in (*identity_cols, snapshot_col)
        )
        col_list = ", ".join(cols)
        pk_list = ", ".join(key)

        with self.transaction():
            latest = self._latest_snapshots(table, batch, identity_cols, snapshot_col)
            eligible = _changed_snapshots(batch, latest, identity_cols, value_cols, snapshot_col)
            before = int(fetch_scalar(self.con, f"SELECT COUNT(*) FROM {table}"))
            if not eligible.empty:
                with self._registered(eligible):
                    self.con.execute(
                        f"INSERT INTO {table} ({col_list}) SELECT {col_list} FROM _in "
                        f"ON CONFLICT ({pk_list}) DO UPDATE SET {update_clause}"
                    )
            after = int(fetch_scalar(self.con, f"SELECT COUNT(*) FROM {table}"))
            return after - before

    def _latest_snapshots(
        self,
        table: str,
        batch: pd.DataFrame,
        identity_cols: list[str],
        snapshot_col: str,
    ) -> pd.DataFrame:
        """The stored latest row of every identity present in ``batch``."""
        ids = columns(batch, identity_cols).drop_duplicates()
        in_batch = " AND ".join(f"_ids.{c} = {table}.{c}" for c in identity_cols)
        partition = ", ".join(identity_cols)
        with self._registered(ids, "_ids"):
            return self.con.execute(
                f"""
                SELECT * EXCLUDE (_rn) FROM (
                    SELECT *, ROW_NUMBER() OVER (
                               PARTITION BY {partition} ORDER BY {snapshot_col} DESC
                           ) AS _rn
                      FROM {table}
                     WHERE EXISTS (SELECT 1 FROM _ids WHERE {in_batch})
                ) WHERE _rn = 1
                """
            ).fetchdf()

    # ---- multi-asset helpers ------------------------------------------------

    def get_asset_classes(self, tickers: list[str]) -> dict[str, str]:
        """Return ``{ticker → asset_class}`` for every ticker that has a
        row in ``instruments``.

        Tickers with no instrument profile (price-bar landed before the
        profile fetch, or the profile fetch failed) are omitted from the
        result rather than defaulted — callers should treat the absence
        as "asset class unknown" and decide locally how to handle it.
        Used by the Ranker to drop universe tickers outside a strategy's
        ``applicable_asset_classes``.
        """
        if not tickers:
            return {}
        placeholders = ",".join(["?"] * len(tickers))
        rows = self.con.execute(
            f"SELECT id, asset_class FROM instruments "
            f"WHERE id IN ({placeholders}) AND asset_class IS NOT NULL",
            tickers,
        ).fetchall()
        return {row[0]: row[1] for row in rows}

    def bar_first_stamps(
        self, interval: Interval, *, tickers: Iterable[str] | None = None
    ) -> dict[str, datetime]:
        """``{ticker: first bar timestamp}`` for every ticker with bars at
        ``interval``, or only for ``tickers`` when given (the point-in-time
        lake lists a name only once its first bar exists, BL-49).

        On a Parquet lake whose ``bar_series`` index is ready this reads the
        index, never the store. Otherwise ``tickers`` names only their own
        files: the ``bars`` view over a full store lists millions of files
        first (P49, the lab run that never finished on 2026-12-06)."""
        names = None if tickers is None else list(dict.fromkeys(str(t) for t in tickers))
        if names is not None and not names:
            return {}
        if self.bar_series_ready():
            query = "SELECT ticker, first_bar AS first FROM bar_series WHERE interval = ?"
            params: list[Any] = [interval.code]
            if names is not None:
                query += " AND ticker = ANY(?)"
                params.append(names)
            rows = self.con.execute(query, params).fetchdf()
        elif names is not None:
            rows = self.sql(
                f"SELECT ticker, MIN(timestamp) AS first FROM {self.bars_for(names, interval)} "
                "WHERE interval = ? AND ticker = ANY(?) GROUP BY ticker",
                [interval.code, names],
            )
        else:
            rows = self.sql(
                "SELECT ticker, MIN(timestamp) AS first FROM bars WHERE interval = ? "
                "GROUP BY ticker",
                [interval.code],
            )
        out: dict[str, datetime] = {}
        for t, ts in zip(rows["ticker"], rows["first"], strict=True):
            if ts is None or pd.isna(ts):
                continue
            out[str(t)] = cast(datetime, pd.Timestamp(ts).to_pydatetime())
        return out

    def bar_tickers(self, interval: Interval) -> list[str]:
        """Tickers with bars at ``interval``, sorted."""
        return sorted(self.bar_first_stamps(interval))

    def instrument_sectors(self, tickers: list[str]) -> pd.DataFrame:
        """``id, sector, gic_sector`` of the ``instruments`` rows for
        ``tickers`` (static profile data, no time stamp)."""
        return self.sql(
            "SELECT id, sector, gic_sector FROM instruments WHERE id = ANY(?)", [list(tickers)]
        )

    def instrument_sector_versions(self, tickers: list[str]) -> pd.DataFrame:
        """``id, sector, gic_sector, known_at``: every sector label of
        ``tickers`` with the time Stonks first saw it, oldest first
        (migration 022)."""
        return self.sql(
            "SELECT ticker AS id, sector, gic_sector, known_at FROM instrument_sector_versions "
            "WHERE ticker = ANY(?) ORDER BY ticker, known_at",
            [list(tickers)],
        )

    # ---- escape hatch -------------------------------------------------------

    def sql(self, query: str, params: list | None = None) -> pd.DataFrame:
        cur = self.con.execute(query, params) if params else self.con.execute(query)
        return cur.fetchdf()


def _quarantine_filter(
    ticker: str | None,
    include_released: bool,
    start: date | None = None,
    end: date | None = None,
    reason: str | None = None,
) -> tuple[list[str], list[Any]]:
    """The ``WHERE`` terms and parameters of a quarantined bars listing.
    ``start`` and ``end`` are days of the bar itself, both included."""
    where = ["1 = 1"]
    params: list[Any] = []
    if ticker is not None:
        where.append("ticker = ?")
        params.append(ticker)
    if start is not None:
        where.append("timestamp >= ?")
        params.append(day_start(start))
    if end is not None:
        where.append("timestamp <= ?")
        params.append(day_end(end))
    if reason is not None:
        where.append("list_contains(string_split(reasons, ','), ?)")
        params.append(reason)
    if not include_released:
        where.append("released_at IS NULL")
    return where, params


def _naive_utc_stamp(value: Any) -> datetime:
    """``value`` as a naive UTC datetime, the lake's stamp form."""
    stamp = as_datetime(value)
    if stamp.tzinfo is not None:
        stamp = stamp.astimezone(UTC).replace(tzinfo=None)
    return stamp
