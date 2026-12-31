"""Option chain ingest (roadmap 17.1).

``ingest_option_quotes`` asks a :class:`DataSource` for the EOD option
quotes of each underlying and writes them through :class:`OptionStore`.
One ``ingest_runs`` row (kind ``options``) per run. A failing underlying
is a soft fail whatever the error: it is logged and counted, and the others
still load. The run row says in plain words how many failed, and keeps the
raw errors (with keys scrubbed) in ``error_detail`` for admins.

Size control (design section 2): ``max_expiry_days`` drops far expiries
and ``strike_band`` keeps strikes within that fraction of the
underlying's price (the vendor's ``underlying_price``, else the lake's
close of the day). Both are off when ``None``.

A long range loads in windows of a week (``options.data.windows``): each is
filtered and stored before the next is asked for. An underlying that breaks
off part way counts as failed, its stored windows stay, and the run row and
``OptionIngestResult.resume`` name the day to go on from.

Data care (REQ-ADV-OPTDATA-*): each row's quote quality is checked and the
flags are counted on the run row (``quality_json``), the run row records
the quote rows stored (``rows_written``), every stored day is reduced to
its at-the-money vol history (``options.data.iv_history``), and with a
``budget`` the run asks for room before it starts, meters every request
and stops softly when the allowance runs out or the vendor answers
HTTP 402 (``options.data.budget``).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import TYPE_CHECKING

from stonks.core.cancel import Cancelled, checkpoint
from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.clock import today as clock_today
from stonks.core.progress import step
from stonks.ingest.backfill.budget import BudgetExhausted
from stonks.ingest.option_schemas import OptionQuoteRow
from stonks.ingest.redact import format_exception
from stonks.ingest.run_errors import QUOTA_MESSAGE, known_cause
from stonks.ingest.sources.base import DataSource, QuotaExceededError
from stonks.logging import get_logger
from stonks.options.data.budget import refused_sentence, stopped_sentence
from stonks.options.data.iv_history import lake_market, record_iv_history
from stonks.options.data.quality import QualityTally, quote_flag
from stonks.options.data.windows import load_windows
from stonks.options.store import OptionStore

if TYPE_CHECKING:  # pragma: no cover
    from stonks.ingest.backfill.budget import CallBudget
    from stonks.options.market import PricingMarket
    from stonks.store.lake import DuckDBLake

_log = get_logger("stonks.options.ingest")

#: Underlyings a run's error names before it says "and N more".
_SHOWN = 5


@dataclass(frozen=True)
class OptionIngestResult:
    run_id: int
    status: str
    rows: int
    ok: tuple[str, ...] = ()
    #: Underlying -> its raw error, keys scrubbed (the CLI and admins).
    failed: dict[str, str] = field(default_factory=dict[str, str])
    #: Failed underlyings that are stored in part -> the first day missing.
    resume: dict[str, date] = field(default_factory=dict[str, date])
    #: The underlyings not asked for because ``stop`` ended the run early.
    left: tuple[str, ...] = ()
    #: The quote quality summary stored on the run row (REQ-ADV-OPTDATA-11).
    quality: str | None = None
    #: The budget refused the run before any request (REQ-ADV-OPTDATA-15).
    refused: bool = False

    @property
    def kind(self) -> str:
        return "options"

    @property
    def tickers_ok(self) -> int:
        return len(self.ok)

    @property
    def tickers_failed(self) -> int:
        return len(self.failed)


def filter_rows(
    rows: Iterable[OptionQuoteRow],
    *,
    max_expiry_days: int | None = None,
    strike_band: float | None = None,
    closes: dict[date, float] | None = None,
) -> list[OptionQuoteRow]:
    """The rows inside the expiry horizon and the strike band."""
    out: list[OptionQuoteRow] = []
    for r in rows:
        if r.expiry < r.as_of:
            continue
        if max_expiry_days is not None and (r.expiry - r.as_of).days > max_expiry_days:
            continue
        if strike_band is not None:
            spot = r.underlying_price or (closes or {}).get(r.as_of)
            if spot and abs(r.strike / spot - 1.0) > strike_band:
                continue
        out.append(r)
    return out


def _closes(
    lake: DuckDBLake, ticker: str, since: date | None, until: date | None
) -> dict[date, float]:
    frame = lake.get_prices(ticker, since or date(1900, 1, 1), until or date(2999, 12, 31))
    return {d: float(c) for d, c in zip(frame["date"], frame["close"], strict=True)}


def ingest_option_quotes(
    source: DataSource,
    lake: DuckDBLake,
    underlyings: Sequence[str],
    *,
    since: date | None = None,
    until: date | None = None,
    max_expiry_days: int | None = None,
    strike_band: float | None = None,
    stop: Callable[[], bool] | None = None,
    budget: CallBudget | None = None,
    calls_needed: int | None = None,
    iv_history: bool = True,
    today: date | None = None,
) -> OptionIngestResult:
    """One ``ingest_runs`` row over ``underlyings``. ``stop`` is asked
    between underlyings: once true the run ends early and the rest are in
    ``left`` (a restart runs them later). With ``budget`` the run first
    asks for ``calls_needed`` calls (one per underlying when unset) and
    does not start without them (at least one per window of a long range);
    underlyings the allowance does not reach
    are failed with a plain reason, so a restart does not spin on them.

    Progress counts the underlyings, and a cancelled job stops before the
    next one: what is stored stays and the row ends ``cancelled``
    (REQ-ADV-XC-6)."""
    store = OptionStore(lake)
    windows = load_windows(source.source_id, since, until, today or clock_today(SYSTEM_CLOCK))
    run_id = lake.open_ingest_run(source.source_id, "options")
    if budget is not None:
        try:
            needed = calls_needed if calls_needed is not None else len(underlyings)
            if needed and len(windows) > 1:
                needed = max(needed, len(underlyings) * len(windows))
            budget.ensure_room(needed)
        except BudgetExhausted as exc:
            return _refused(lake, run_id, underlyings, exc)
        source.set_request_meter(budget)
    ok: list[str] = []
    failed: dict[str, str] = {}
    resume: dict[str, date] = {}
    last_exc: BaseException | None = None
    total = 0
    left: tuple[str, ...] = ()
    finished = False
    cancelled = False
    out_of_calls: str | None = None
    tally = QualityTally()
    market = lake_market(lake) if iv_history else None
    fetching = step("fetch", "Fetching", total=len(underlyings), unit="ticker")
    try:
        with fetching as progress:
            for i, underlying in enumerate(underlyings):
                if i and stop is not None and stop():
                    left = tuple(underlyings[i:])
                    break
                checkpoint()
                progress.update(done=i, detail=underlying)
                loaded = 0
                try:
                    for first, last in windows:
                        rows = list(source.fetch_option_quotes(underlying, first, last))
                        closes = (
                            _closes(lake, underlying, first, last)
                            if strike_band is not None
                            else None
                        )
                        rows = filter_rows(
                            rows,
                            max_expiry_days=max_expiry_days,
                            strike_band=strike_band,
                            closes=closes,
                        )
                        loaded += store.upsert_quotes(rows, source.source_id)
                        if loaded and last is not None and last != windows[-1][1]:
                            resume[underlying] = last + timedelta(days=1)
                        tally.add(
                            quote_flag(r.contract, r.bid, r.ask, _spot(r, closes)) for r in rows
                        )
                        if iv_history and rows:
                            _record_history(lake, underlying, rows, market, run_id)
                except (BudgetExhausted, QuotaExceededError) as exc:
                    # the allowance is spent: this and every later underlying wait
                    if isinstance(exc, QuotaExceededError) and budget is not None:
                        budget.exhaust()
                    out_of_calls = (
                        stopped_sentence(len(underlyings) - i, exc)
                        if isinstance(exc, BudgetExhausted)
                        else QUOTA_MESSAGE
                    )
                    for rest in underlyings[i:]:
                        failed[rest] = format_exception(exc)
                    last_exc = exc
                    _log.warning(
                        "options.ingest.out_of_calls",
                        underlying=underlying,
                        left=len(underlyings) - i,
                        run_id=run_id,
                    )
                    break
                except Exception as exc:  # one underlying never stops the others
                    failed[underlying] = format_exception(exc)
                    last_exc = exc
                    _log.warning(
                        "options.ingest.failed",
                        underlying=underlying,
                        error=failed[underlying],
                        run_id=run_id,
                    )
                    continue
                finally:
                    total += loaded
                ok.append(underlying)
                resume.pop(underlying, None)
                _log.info("options.ingest.ok", underlying=underlying, rows=loaded, run_id=run_id)
        finished = True
    except Cancelled:
        cancelled = True
        raise
    finally:
        if budget is not None:
            source.set_request_meter(None)
        # a cancel or a shutdown still closes the row
        nothing = failed and not ok and not resume
        status = (
            "cancelled"
            if cancelled
            else "error"
            if not finished or nothing
            else "partial"
            if failed
            else "ok"
        )
        plain = out_of_calls or _run_error(failed, resume, len(ok), finished, last_exc)
        quality = json.dumps(tally.as_dict())
        _store_quality(lake, run_id, quality)
        lake.close_ingest_run(
            run_id,
            len(ok),
            len(failed),
            status,
            # a plain sentence for everyone, the raw errors for admins (REQ-DATA-ING-10)
            error="cancelled"
            if cancelled
            else " ".join(s for s in (plain, _resume_sentence(resume)) if s) or None,
            error_detail="\n".join(f"{u}: {e}" for u, e in failed.items()) or None,
            rows_written=total,
        )
    return OptionIngestResult(run_id, status, total, tuple(ok), failed, resume, left, quality)


def _spot(row: OptionQuoteRow, closes: dict[date, float] | None) -> float | None:
    return row.underlying_price or (closes or {}).get(row.as_of)


def _record_history(
    lake: DuckDBLake,
    underlying: str,
    rows: Sequence[OptionQuoteRow],
    market: PricingMarket | None,
    run_id: int,
) -> None:
    """The vol history of the days just stored. A failure here is logged:
    the quotes are stored and the next run works the history out again."""
    try:
        record_iv_history(lake, underlying, {r.as_of for r in rows}, market=market)
    except Exception as exc:
        _log.warning(
            "options.iv_history.failed",
            underlying=underlying,
            error=format_exception(exc),
            run_id=run_id,
        )


def _store_quality(lake: DuckDBLake, run_id: int, quality: str) -> None:
    try:
        lake.con.execute("UPDATE ingest_runs SET quality_json = ? WHERE id = ?", [quality, run_id])
    except Exception as exc:  # the run row still closes
        _log.warning("options.ingest.quality_not_stored", error=str(exc), run_id=run_id)


def _refused(
    lake: DuckDBLake, run_id: int, underlyings: Sequence[str], exc: BudgetExhausted
) -> OptionIngestResult:
    """Close the run row of a run the budget refused: nothing was asked for."""
    reason = f"not started: {exc.reason}"
    failed = dict.fromkeys(underlyings, reason)
    lake.close_ingest_run(
        run_id,
        0,
        len(failed),
        "error",
        error=refused_sentence(exc),
        error_detail=reason,
        rows_written=0,
    )
    _log.warning("options.ingest.refused", reason=exc.reason, run_id=run_id)
    return OptionIngestResult(run_id, "error", 0, (), failed, refused=True)


def _resume_sentence(resume: dict[str, date]) -> str | None:
    """Where to go on with the underlyings that broke off part way."""
    if not resume:
        return None
    names = [f"{u} from {day.isoformat()}" for u, day in resume.items()]
    more = f" and {len(names) - _SHOWN} more" if len(names) > _SHOWN else ""
    return f"The days before are stored, go on with {', '.join(names[:_SHOWN])}{more}."


def _run_error(
    failed: dict[str, str],
    resume: dict[str, date],
    loaded: int,
    finished: bool,
    last: BaseException | None,
) -> str | None:
    """The run row's plain sentence, or ``None`` when every underlying
    loaded. A refused key or a spent allowance is named as the cause."""
    if not finished:
        return "The options load was stopped before it finished."
    if not failed:
        return None
    cause = known_cause(last) if last is not None else None
    if cause is not None:
        return cause
    names, asked = list(failed), loaded + len(failed)
    more = f" and {len(names) - _SHOWN} more" if len(names) > _SHOWN else ""
    if resume and not loaded:
        return (
            f"{len(names)} of {asked} underlyings did not load in full: "
            f"{', '.join(names[:_SHOWN])}{more}."
        )
    return (
        f"{len(names)} of {asked} underlyings could not be loaded: "
        f"{', '.join(names[:_SHOWN])}{more}. The others are stored."
        if len(names) < asked
        else f"None of the {asked} underlyings could be loaded: {', '.join(names[:_SHOWN])}{more}."
    )
