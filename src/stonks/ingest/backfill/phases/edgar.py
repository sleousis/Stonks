"""SEC EDGAR, a free source with its own rate limit (no EODHD budget):
every filing and the Form 4 insider trades of each active US stock (and,
with ``facts`` in ``edgar_kinds``, its statement figures as filed), plus
the 13F holdings of the managers in ``edgar_filers``, each with its
acceptance time as ``known_at``.

With ``facts``, the US stocks delisted since 2009 whose profile holds an
SEC number are loaded too (REQ-LEAD-HIST-11, P14), keyed
``D:<CIK>:<ticker>``: EDGAR's ticker list names live tickers only, so the
stored number is the match, never the symbol. Only their figures as filed
are read.

The SEC asks every client to name itself, so the phase skips with a clear
message until ``[sources.edgar] user_agent`` (or
``STONKS_EDGAR_USER_AGENT``) holds a name and a contact address. A ticker
EDGAR does not list is done with nothing stored.

A refresh asks for the reports filed since the last fetch, a week over."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import timedelta
from typing import Any

from stonks.ingest.backfill.base import (
    BackfillContext,
    BackfillPhase,
    Outcome,
    instrument_priority,
    instrument_rows,
    pipeline_outcome,
)
from stonks.ingest.backfill.replay import ReplaySource
from stonks.ingest.backfill.state import Unit, UnitSpec
from stonks.ingest.sources.base import DataSourceError

SOURCE = "edgar"
#: Unit keys of 13F managers start with this.
FILER = "13F:"
#: Unit keys of delisted companies start with this, then ``<CIK>:<ticker>``.
DELISTED = "D:"
#: How far before its last fetch a refresh asks again: a report can show up
#: in EDGAR's lists days after its filing date.
OVERLAP = timedelta(days=7)
_KINDS = ("common_stock", "adr", "preferred_stock")


class EdgarPhase(BackfillPhase):
    phase_id = "edgar"
    order = 70
    title = "SEC filings, insider trades and 13F holdings (free)"
    batch_size = 4
    refresh_after = timedelta(days=7)
    metered = False

    def ready(self, ctx: BackfillContext) -> str | None:
        try:
            ctx.source_for(SOURCE)
        except DataSourceError as exc:
            return f"SEC EDGAR is not set up: {exc}"
        return None

    def list_units(self, ctx: BackfillContext) -> Iterable[UnitSpec]:
        # EDGAR's ticker list names current tickers only
        rows = instrument_rows(ctx, security_types=_KINDS, exchanges=["US"], include_delisted=False)
        for ticker, _cls, kind, delisted in rows:
            yield UnitSpec(ticker, "US", instrument_priority(kind, delisted))
        skipped = {e.upper() for e in ctx.settings.skip_exchanges}
        if "facts" in ctx.settings.edgar_kinds and "US" not in skipped:
            from stonks.ingest.sec_match import delisted_us_ciks

            for ticker, cik in delisted_us_ciks(ctx.lake).items():
                key = f"{DELISTED}{cik}:{ticker}"
                yield UnitSpec(key, "US", instrument_priority("common_stock", True), refresh=False)
        for cik in ctx.settings.edgar_filers:
            digits = cik.strip()
            if digits.isdigit():
                yield UnitSpec(f"{FILER}{int(digits)}", None, priority=0)

    def estimate(self, unit: Unit) -> int:
        return 0  # free

    def fetch(self, ctx: BackfillContext, unit: Unit) -> dict[str, list[Any]]:
        source = ctx.source_for(SOURCE)
        # a refresh reads the reports filed since, not twenty years of them,
        # unless the company had none stored yet
        known = unit.fetched_at if unit.rows else None
        since = (known - OVERLAP).date() if known is not None else None
        if unit.key.startswith(FILER):
            cik = unit.key[len(FILER) :]
            return {f"holdings:{cik}": list(source.fetch_institutional_holdings(cik, since=since))}
        gone = delisted_unit(unit.key)
        if gone is not None:
            ticker, cik = gone
            source.use_ciks({ticker: cik})  # type: ignore[attr-defined]
            return {f"facts:{ticker}": list(source.fetch_filed_facts(ticker))}
        out: dict[str, list[Any]] = {}
        kinds = set(ctx.settings.edgar_kinds)
        if "filings" in kinds:
            out[f"filings:{unit.key}"] = list(source.fetch_filings(unit.key, since=since))
        if "insiders" in kinds:
            out[f"insiders:{unit.key}"] = list(source.fetch_insider_filings(unit.key, since=since))
        if "facts" in kinds:
            out[f"facts:{unit.key}"] = list(source.fetch_filed_facts(unit.key))
        return out

    def write(
        self, ctx: BackfillContext, fetched: Sequence[tuple[Unit, Any]]
    ) -> dict[str, Outcome]:
        out: dict[str, Outcome] = {}
        for unit, results in fetched:
            pipeline = ctx.make_pipeline(ReplaySource(SOURCE, results))
            problems: list[str] = []
            for key in results:
                kind, _, name = key.partition(":")
                if kind == "holdings":
                    result = pipeline.run_institutional_holdings([name])
                elif kind == "filings":
                    result = pipeline.run_filings([name])
                elif kind == "facts":
                    result = pipeline.run_filed_facts([name])
                else:
                    result = pipeline.run_insider_filings([name])
                error = pipeline_outcome(result, name, 0).error
                if error is not None:
                    problems.append(f"{kind}: {error}")
            rows = sum(len(v) for v in results.values())
            out[unit.key] = Outcome(error="; ".join(problems)) if problems else Outcome(rows=rows)
        return out


def delisted_unit(key: str) -> tuple[str, str] | None:
    """``(ticker, CIK)`` of a delisted company's unit key, else ``None``."""
    if not key.startswith(DELISTED):
        return None
    cik, _, ticker = key[len(DELISTED) :].partition(":")
    return (ticker, cik) if cik and ticker else None
