"""The currency next to a price or an amount (REQ-UX-MONEY-10).

Orders, fills, decisions and trade costs are stored as plain numbers in the
instrument's currency, the major unit production trades in (pounds, not
pence, see ``fx.units``). Their views carry that currency, so no reader has
to guess one. An unknown currency stays null: nothing here falls back to
dollars.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field

from stonks.fx.units import instrument_currencies, quote_units
from stonks.logging import get_logger

if TYPE_CHECKING:
    from stonks.app.context import AppContext

_log = get_logger("app.price_currency")


class Priced(BaseModel):
    """A view with a ``ticker`` whose money is in the instrument's currency."""

    currency: str | None = Field(
        default=None,
        description="ISO 4217 code of the prices and amounts here: the instrument's "
        "currency, or the portfolio's when the instrument has none. Null when unknown.",
    )


def quoted_currencies(context: AppContext, tickers: Iterable[str]) -> dict[str, str]:
    """The unit the lake quotes each ticker in (``GBX`` for pence), for
    figures that were never converted, such as a price alert's level."""
    return _lookup(context, tickers, quote_units) or {}


def trade_currencies(context: AppContext, tickers: Iterable[str]) -> dict[str, str]:
    """The currency orders and fills of each ticker are in (``GBP``). An
    unknown one is left out."""
    return _lookup(context, tickers) or {}


def _lookup(
    context: AppContext,
    tickers: Iterable[str],
    read: Callable[[Any, Iterable[str]], dict[str, str]] = instrument_currencies,
) -> dict[str, str] | None:
    """The instruments' currencies, or ``None`` when the lake cannot say now:
    a busy lake never takes the page down with it."""
    wanted = {t for t in tickers if t}
    if not wanted:
        return {}
    try:
        with context.lake() as lake:
            return read(lake, wanted)
    except Exception as exc:
        _log.warning("price_currency.unavailable", error=type(exc).__name__)
        return None


def price_views[V: Priced](
    context: AppContext, views: Sequence[V], *, portfolio_id: str | None = None
) -> Sequence[V]:
    """Set ``currency`` on every view from its ``ticker``. An instrument the
    lake has no currency for trades in its portfolio's (docs/tax.md): the
    view's own ``portfolio_id``, else the one given here."""
    if not views:
        return views
    found = _lookup(context, (getattr(v, "ticker", "") for v in views))
    if found is None:
        return views
    books = [getattr(v, "portfolio_id", None) or portfolio_id for v in views]
    missing = {
        b for v, b in zip(views, books, strict=True) if b and getattr(v, "ticker", "") not in found
    }
    bases = base_currencies(context, missing)
    for view, book in zip(views, books, strict=True):
        view.currency = found.get(getattr(view, "ticker", ""), bases.get(book or ""))
    return views


def base_currencies(context: AppContext, portfolio_ids: Iterable[str]) -> dict[str, str]:
    ids = sorted(set(portfolio_ids))
    if not ids:
        return {}
    marks = ", ".join("?" for _ in ids)
    with context.state() as state:
        rows = state.sql(f"SELECT id, base_currency FROM portfolios WHERE id IN ({marks})", ids)
    return {str(r["id"]): str(r["base_currency"]).upper() for r in rows if r["base_currency"]}


def model_book_currencies(
    context: AppContext,
    state: Any,
    strategy_ids: Iterable[str],
    *,
    read: Callable[[Any, Iterable[str]], dict[str, str]] = instrument_currencies,
) -> dict[str, str]:
    """The currency each strategy's model book is kept in. A model book does
    not convert, so it has one only while every instrument it decided on
    shares it. Strategies with a mixed, unknown or empty book are left out.
    ``read=quote_units`` names the lake's unit, for a backtest's figures."""
    ids = sorted(set(strategy_ids))
    if not ids:
        return {}
    marks = ", ".join("?" for _ in ids)
    held: dict[str, set[str]] = {}
    for r in state.sql(
        f"SELECT DISTINCT strategy_id, ticker FROM shadow_decisions WHERE strategy_id IN ({marks})",
        ids,
    ):
        held.setdefault(str(r["strategy_id"]), set()).add(str(r["ticker"]))
    found = _lookup(context, {t for tickers in held.values() for t in tickers}, read) or {}
    out: dict[str, str] = {}
    for sid, tickers in held.items():
        units = {found.get(t) for t in tickers}
        if len(units) == 1 and (only := units.pop()):
            out[sid] = only
    return out
