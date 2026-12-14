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
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING

from stonks.ingest.option_schemas import OptionQuoteRow
from stonks.ingest.redact import format_exception
from stonks.ingest.run_errors import known_cause
from stonks.ingest.sources.base import DataSource
from stonks.logging import get_logger
from stonks.options.store import OptionStore

if TYPE_CHECKING:  # pragma: no cover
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
    #: The underlyings not asked for because ``stop`` ended the run early.
    left: tuple[str, ...] = ()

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
) -> OptionIngestResult:
    """One ``ingest_runs`` row over ``underlyings``. ``stop`` is asked
    between underlyings: once true the run ends early and the rest are in
    ``left`` (a restart runs them later)."""
    store = OptionStore(lake)
    run_id = lake.open_ingest_run(source.source_id, "options")
    ok: list[str] = []
    failed: dict[str, str] = {}
    last_exc: BaseException | None = None
    total = 0
    left: tuple[str, ...] = ()
    finished = False
    try:
        for i, underlying in enumerate(underlyings):
            if i and stop is not None and stop():
                left = tuple(underlyings[i:])
                break
            try:
                rows = list(source.fetch_option_quotes(underlying, since, until))
                closes = (
                    _closes(lake, underlying, since, until) if strike_band is not None else None
                )
                rows = filter_rows(
                    rows, max_expiry_days=max_expiry_days, strike_band=strike_band, closes=closes
                )
                total += store.upsert_quotes(rows, source.source_id)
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
            ok.append(underlying)
            _log.info("options.ingest.ok", underlying=underlying, rows=len(rows), run_id=run_id)
        finished = True
    finally:
        # a cancel or a shutdown still closes the row
        status = "error" if not finished or (failed and not ok) else "partial" if failed else "ok"
        lake.close_ingest_run(
            run_id,
            len(ok),
            len(failed),
            status,
            # a plain sentence for everyone, the raw errors for admins (REQ-DATA-ING-10)
            error=_run_error(failed, len(ok) + len(failed), finished, last_exc),
            error_detail="\n".join(f"{u}: {e}" for u, e in failed.items()) or None,
        )
    return OptionIngestResult(run_id, status, total, tuple(ok), failed, left)


def _run_error(
    failed: dict[str, str], asked: int, finished: bool, last: BaseException | None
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
    names = list(failed)
    more = f" and {len(names) - _SHOWN} more" if len(names) > _SHOWN else ""
    return (
        f"{len(names)} of {asked} underlyings could not be loaded: "
        f"{', '.join(names[:_SHOWN])}{more}. The others are stored."
        if len(names) < asked
        else f"None of the {asked} underlyings could be loaded: {', '.join(names[:_SHOWN])}{more}."
    )
