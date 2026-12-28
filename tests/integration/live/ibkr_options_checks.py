"""The options contract checks against IBKR (REQ-ADV-OPTLIVE-13).

One set of checks, run two ways: hermetically on ``FakeIbGateway``
(``tests/unit/test_ibkr_options_contract_checks.py``) and against a real IB
Gateway with the options data add-on (``test_ibkr_options_live.py`` in this
folder). Each check raises :class:`ContractCheckError` with the plain cause,
so a live run that fails says whether the add-on is missing, the quotes are
delayed or the answer has the wrong shape.

Nothing here sends an order: the combo check is a what-if only.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date

from stonks.core.combos import ComboLeg, ComboOrder
from stonks.execution.brokers.base import MarginPreview
from stonks.ingest.option_schemas import OptionQuoteRow
from stonks.options.chain import OptionQuote


class ContractCheckError(AssertionError):
    """An IBKR answer that breaks the options contract, with its cause."""


def check_chain(
    broker: object,
    underlying: str,
    as_of: date,
    *,
    max_expiry_days: int = 60,
    strike_band: float = 0.1,
) -> list[OptionQuoteRow]:
    """Today's chain of ``underlying``: rows with two-sided quotes and
    IBKR's model Greeks in range."""
    rows: list[OptionQuoteRow] = broker.option_chain(  # type: ignore[attr-defined]
        underlying, as_of, max_expiry_days=max_expiry_days, strike_band=strike_band
    )
    if not rows:
        raise ContractCheckError(
            f"no option quotes for {underlying}: the IBKR options data add-on (OPRA) "
            "is not active on this login, or the market is closed"
        )
    quoted = [r for r in rows if r.bid is not None and r.ask is not None and r.ask >= r.bid > 0]
    if not quoted:
        raise ContractCheckError(f"no row of the {underlying} chain has a two-sided quote")
    for r in quoted:
        if r.underlying != underlying or r.as_of != as_of:
            raise ContractCheckError(f"{r.contract_id}: wrong underlying or day")
        if r.delta is not None and not -1.0 <= r.delta <= 1.0:
            raise ContractCheckError(f"{r.contract_id}: delta {r.delta} out of range")
        if r.iv is not None and not (math.isfinite(r.iv) and r.iv > 0):
            raise ContractCheckError(f"{r.contract_id}: implied vol {r.iv} is not positive")
    if all(r.delta is None for r in quoted):
        raise ContractCheckError(f"no {underlying} quote carries IBKR's model Greeks")
    return rows


def check_quotes(
    broker: object, contract_ids: Sequence[str], as_of: date
) -> dict[str, OptionQuote]:
    """Quotes of ``contract_ids``: live (not delayed) with a positive mid."""
    quotes: dict[str, OptionQuote] = broker.option_quotes(  # type: ignore[attr-defined]
        list(contract_ids), as_of
    )
    if not quotes:
        raise ContractCheckError("no option quotes came back: is the data add-on active?")
    delayed = sorted(cid for cid, q in quotes.items() if q.delayed)
    if delayed:
        raise ContractCheckError(
            f"{len(delayed)} quotes are delayed ({delayed[0]} first): the add-on gives "
            "live OPRA quotes, so it is not active on this login"
        )
    if not any(q.mid is not None and q.mid > 0 for q in quotes.values()):
        raise ContractCheckError("no quote has a positive mid")
    return quotes


def vertical_spread(rows: Sequence[OptionQuoteRow], *, client_id: str) -> ComboOrder:
    """A one-lot call debit spread from the nearest expiry with two quoted
    calls, the two strikes closest to spot. Only ever previewed."""
    calls = [r for r in rows if r.right == "call" and r.bid is not None and r.ask is not None]
    by_expiry: dict[date, list[OptionQuoteRow]] = {}
    for r in calls:
        by_expiry.setdefault(r.expiry, []).append(r)
    for expiry in sorted(by_expiry):
        group = by_expiry[expiry]
        if len(group) < 2:
            continue
        spot = next((r.underlying_price for r in group if r.underlying_price), None)
        near = sorted(group, key=lambda r: abs(r.strike - spot) if spot else r.strike)[:2]
        low, high = sorted(near, key=lambda r: r.strike)
        return ComboOrder(
            client_id=client_id,
            legs=(
                ComboLeg("buy", 1, contract=low.contract),
                ComboLeg("sell", 1, contract=high.contract),
            ),
            quantity=1.0,
            structure="vertical_spread",
            # far from the market: a what-if needs a price, nothing is sent
            net_limit=0.01,
        )
    raise ContractCheckError("the chain has no expiry with two quoted calls for a spread")


def check_what_if(broker: object, combo: ComboOrder) -> MarginPreview:
    """IBKR's what-if of ``combo`` (one ``BAG``): finite margin figures."""
    preview: MarginPreview = broker.what_if_combo(combo)  # type: ignore[attr-defined]
    figures = (
        preview.initial_margin_change,
        preview.maintenance_margin_change,
        preview.equity_with_loan_after,
    )
    if not all(math.isfinite(x) for x in figures):
        raise ContractCheckError(f"the what-if of {combo.client_id} has no margin figures")
    if preview.equity_with_loan_after <= 0:
        raise ContractCheckError("the what-if shows no equity with loan after the combo")
    return preview
