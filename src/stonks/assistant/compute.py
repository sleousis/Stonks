"""The compute tool (CHAT-GRND-8, CHAT-GRND-15, CHAT-GRND-22).

A money or return figure in a chat answer must come from Stonks, not from
the model's own arithmetic. ``compute_figure`` is a meta tool the chat loop
answers itself: it does one of the named sums of :data:`SUMS` in Stonks code.

Every input is traced before the sum runs (:func:`sources`). It must be a
value a tool returned in this turn, under a name that fits the input, and the
inputs must be about one instrument in one currency. A number the model made
up, or took from the wrong row, is refused. Only what a person decides (a
stop, a target weight) may come from their own words, and the first four sums
also take the figures a person typed.

The console's "Compute it" on a figure marked "Not from Stonks data" asks the
model to call it.

Pure functions only: no tool, store or model call.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from stonks.assistant.figures import measures
from stonks.assistant.figures.facts import Fact
from stonks.assistant.model import ToolSpec

COMPUTE_TOOL = "compute_figure"

#: How far an input may sit from a Stonks value: the model rounds what it read.
INPUT_SLACK = 0.005
INPUT_REL_SLACK = 1e-6
#: Days in a year, for a yearly return.
YEAR_DAYS = 365.25
#: The shortest period a yearly return says something about.
MIN_YEAR_SHARE = 0.25


class ComputeError(ValueError):
    """Inputs the compute tool cannot use. The message is for the model."""


@dataclass(frozen=True)
class Input:
    name: str
    #: What the value it is taken from may be, by the measures of
    #: :mod:`stonks.assistant.figures.measures`. Empty: any.
    fits: frozenset[str] = frozenset()
    #: Words its key must hold, for a value no measure knows.
    key: str = ""
    #: A person may say it themselves: a figure of their own or a choice.
    said: bool = False
    #: A day (YYYY-MM-DD), the one the value of this input stands at.
    day_of: str | None = None
    #: The sign counts: a loss is no profit.
    signed: bool = False


@dataclass(frozen=True)
class Sum:
    #: One line for the model.
    about: str
    inputs: tuple[Input, ...]
    work: Callable[[dict[str, Any]], dict[str, Any]]
    #: The inputs must be about one instrument.
    one_ticker: bool = True


def _in(name: str, *fits: str, key: str = "", said: bool = False, signed: bool = False) -> Input:
    return Input(name, frozenset(fits), key=key, said=said, signed=signed)


def _above_zero(n: Mapping[str, float], *names: str) -> None:
    for name in names:
        if n[name] <= 0:
            raise ComputeError(f"{name} must be above zero")


def _money(value: float) -> dict[str, Any]:
    return {"value": round(value, 4)}


def _percent(share: float) -> dict[str, Any]:
    return {"value": round(share * 100.0, 4), "unit": "%"}


def _times(value: float) -> dict[str, Any]:
    return {"value": round(value, 4), "unit": "times"}


# ---- the sums --------------------------------------------------------------------------


def _return(n: dict[str, Any]) -> dict[str, Any]:
    if n["start_value"] == 0:
        raise ComputeError("start_value is zero: a return needs a non-zero start")
    return _percent(n["end_value"] / n["start_value"] - 1.0)


def _position_size(n: dict[str, Any]) -> dict[str, Any]:
    _above_zero(n, "price")
    shares = math.floor(n["equity"] * n["weight_pct"] / 100.0 / n["price"])
    return {"value": shares, "unit": "shares", "notional": round(shares * n["price"], 4)}


def _cagr(n: dict[str, Any]) -> dict[str, Any]:
    _above_zero(n, "start_value", "end_value")
    years = (n["end_day"] - n["start_day"]).days / YEAR_DAYS
    if years < MIN_YEAR_SHARE:
        raise ComputeError(
            "end_day must be at least three months after start_day: use return for a shorter time"
        )
    return _percent((n["end_value"] / n["start_value"]) ** (1.0 / years) - 1.0)


def _drawdown(n: dict[str, Any]) -> dict[str, Any]:
    _above_zero(n, "peak_value")
    if n["low_value"] > n["peak_value"]:
        raise ComputeError("low_value is above peak_value: a drawdown is a fall from a peak")
    return _percent(n["low_value"] / n["peak_value"] - 1.0)


def _portfolio_weight(n: dict[str, Any]) -> dict[str, Any]:
    _above_zero(n, "portfolio_value")
    return _percent(n["holding_value"] / n["portfolio_value"])


def _price_to_earnings(n: dict[str, Any]) -> dict[str, Any]:
    if n["earnings_per_share"] <= 0:
        raise ComputeError("earnings_per_share is not above zero: a P/E of a loss says nothing")
    return _times(n["price"] / n["earnings_per_share"])


def _dividend_yield(n: dict[str, Any]) -> dict[str, Any]:
    _above_zero(n, "price")
    return _percent(n["yearly_dividend"] / n["price"])


def _net_margin(n: dict[str, Any]) -> dict[str, Any]:
    _above_zero(n, "revenue")
    return _percent(n["net_income"] / n["revenue"])


def _return_on_equity(n: dict[str, Any]) -> dict[str, Any]:
    _above_zero(n, "shareholder_equity")
    return _percent(n["net_income"] / n["shareholder_equity"])


def _debt_to_equity(n: dict[str, Any]) -> dict[str, Any]:
    _above_zero(n, "shareholder_equity")
    return _times(n["total_debt"] / n["shareholder_equity"])


def _risk_reward(n: dict[str, Any]) -> dict[str, Any]:
    risk, reward = n["entry_price"] - n["stop_price"], n["target_price"] - n["entry_price"]
    if risk * reward <= 0:  # both change sign for a short
        raise ComputeError("the entry must lie between the stop and the target")
    return _times(reward / risk)


_EQUITY = _in("shareholder_equity", "value")
_NET_INCOME = _in("net_income", "net_income", signed=True)
_DEBT = _in("total_debt", key="total debt|debt total|^debt$|borrowings")
_SHARES = _in("shares_outstanding", key="outstanding|shares? issued|common shares|share count")

#: The sums the tool knows, by their kind.
SUMS: dict[str, Sum] = {
    "return": Sum("change in %", (_in("start_value", said=True), _in("end_value", said=True)),
                  _return),
    "pnl": Sum(
        "profit or loss of a trade",
        tuple(_in(n, said=True) for n in ("entry_price", "exit_price", "quantity")),
        lambda n: _money((n["exit_price"] - n["entry_price"]) * n["quantity"]),
    ),
    "position_value": Sum(
        "what a holding is worth", (_in("quantity", said=True), _in("price", said=True)),
        lambda n: _money(n["quantity"] * n["price"]),
    ),
    "position_size": Sum(
        "whole shares for a target weight",
        (_in("equity", said=True), _in("weight_pct", said=True), _in("price", said=True)),
        _position_size,
    ),
    "cagr": Sum(
        "yearly return in %",
        (_in("start_value"), Input("start_day", day_of="start_value"),
         _in("end_value"), Input("end_day", day_of="end_value")),
        _cagr,
    ),
    "drawdown": Sum("fall from a peak in %", (_in("peak_value"), _in("low_value")), _drawdown),
    "portfolio_weight": Sum(
        "share of a portfolio in %", (_in("holding_value", "value"), _in("portfolio_value", "value")),
        _portfolio_weight, one_ticker=False,
    ),
    "price_to_earnings": Sum(
        "P/E, with twelve months of earnings",
        (_in("price", "price"), _in("earnings_per_share", "eps", signed=True)), _price_to_earnings,
    ),
    "dividend_yield": Sum(
        "in %, with twelve months of dividends",
        (_in("yearly_dividend", "dividend"), _in("price", "price")), _dividend_yield,
    ),
    "market_cap": Sum(
        "company value", (_in("price", "price"), _SHARES),
        lambda n: _money(n["price"] * n["shares_outstanding"]),
    ),
    "enterprise_value": Sum(
        "company value with its debt, less its cash",
        (_in("market_cap", "market_cap"), _DEBT, _in("cash", "cash")),
        lambda n: _money(n["market_cap"] + n["total_debt"] - n["cash"]),
    ),
    "net_margin": Sum("net profit per sale in %", (_NET_INCOME, _in("revenue", "revenue")),
                      _net_margin),
    "return_on_equity": Sum("in %", (_NET_INCOME, _EQUITY), _return_on_equity),
    "debt_to_equity": Sum("debt per unit of equity", (_DEBT, _EQUITY), _debt_to_equity),
    "free_cash_flow": Sum(
        "operating cash less investment", (_in("operating_cash_flow", key="operating|operations", signed=True),
                                         _in("capex", key="cap ?ex|capital exp")),
        # a statement may write the money spent with a minus
        lambda n: _money(n["operating_cash_flow"] - abs(n["capex"])),
    ),
    "risk_reward": Sum(
        "gain at the target per unit lost at the stop",
        (_in("entry_price", said=True), _in("stop_price", said=True),
         _in("target_price", said=True)),
        _risk_reward,
    ),
}  # fmt: skip


def _read(kind: str, inputs: Mapping[str, Any]) -> dict[str, Any]:
    if kind not in SUMS:
        raise ComputeError(f"unknown kind {kind!r}: choose one of {sorted(SUMS)}")
    out: dict[str, Any] = {}
    for need in SUMS[kind].inputs:
        if need.name not in inputs:
            raise ComputeError(f"{kind} needs {need.name}")
        value = inputs[need.name]
        if need.day_of is not None:
            try:
                out[need.name] = date.fromisoformat(str(value))
            except ValueError:
                raise ComputeError(f"{need.name} must be a day, YYYY-MM-DD") from None
            continue
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ComputeError(f"{need.name} must be a number")
        if not math.isfinite(value):
            raise ComputeError(f"{need.name} must be a finite number")
        out[need.name] = float(value)
    return out


def compute(kind: str, inputs: Mapping[str, Any]) -> dict[str, Any]:
    """The figure of ``kind`` from ``inputs``, wherever they come from.
    :class:`ComputeError` when an input is missing or unusable."""
    read = _read(kind, inputs)
    try:
        done = SUMS[kind].work(read)
    except OverflowError:
        raise ComputeError("the result is too large") from None
    if not math.isfinite(done["value"]):
        raise ComputeError("the result is too large")
    shown = {k: v.isoformat() if isinstance(v, date) else v for k, v in read.items()}
    return {"kind": kind, "inputs": shown, **done}


def figure(
    kind: str, inputs: Mapping[str, Any], told: Sequence[Fact], person: Sequence[Fact]
) -> dict[str, Any]:
    """:func:`compute` over inputs that :func:`sources` can trace, with the
    instrument they share and the currency of an amount."""
    out = compute(kind, inputs)
    shared = sources(kind, inputs, told, person)
    if out.get("unit") in ("%", "times"):
        shared.pop("currency", None)
    return {**out, **shared}


# ---- where the inputs come from ---------------------------------------------------------


def _same(value: float, fact: Fact, *, signed: bool) -> bool:
    slack = max(INPUT_SLACK, INPUT_REL_SLACK * abs(value))
    if signed and not fact.worded:
        return abs(fact.value - value) <= slack
    return abs(fact.size - abs(value)) <= slack


def _fits(need: Input, fact: Fact) -> bool:
    """Whether the data's name for a value allows it as this input."""
    if need.said:
        return True
    if fact.worded or "rows" in fact.measures:  # words of a text, the length of a list
        return False
    if need.key and not re.search(need.key, measures.key_words(fact.field)):
        return False
    units = {measures.BY_ID[m].unit for m in need.fits}
    if units and "any" not in {*units, fact.unit} and fact.unit not in units:
        return False
    return measures.agree(need.fits, fact.measures)


def _held_as(facts: Sequence[Fact]) -> str:
    """What the data calls a value, for a refusal."""
    names = {label[1] for f in facts if (label := measures.label_of(f.measures))}
    return " or ".join(sorted(names)) or "something else"


def sources(
    kind: str, inputs: Mapping[str, Any], told: Sequence[Fact], person: Sequence[Fact]
) -> dict[str, Any]:
    """Trace every input of a sum. ``told``: the figures of the turn's tool
    results. ``person``: those the person wrote. Gives the ``ticker`` and the
    ``currency`` the inputs share, when the data says so. :class:`ComputeError`
    names the input that comes from nowhere, or the ones that do not belong
    together."""
    done = SUMS[kind]
    read = _read(kind, inputs)
    found: dict[str, list[Fact]] = {}
    for need in done.inputs:
        if need.day_of is not None:
            continue
        value = read[need.name]
        same = [f for f in told if _same(value, f, signed=need.signed)]
        fitting = [f for f in same if _fits(need, f)]
        if need.said and not fitting:
            fitting = [f for f in person if _same(value, f, signed=False)]
        if not fitting and same:
            raise ComputeError(
                f"{need.name}: this turn's data holds {value:g} as {_held_as(same)}, not as this input"
            )
        if not fitting:
            if need.said:
                raise ComputeError(
                    f"{need.name} not found in this turn's Stonks data or the person's messages: "
                    "read the value with a tool first, or ask the person"
                )
            raise ComputeError(
                f"{need.name} not found in this turn's Stonks data: read the value with a tool "
                "first. Never make one up"
            )
        found[need.name] = fitting
    for need in done.inputs:
        if need.day_of is not None:
            days = {f.day for f in found[need.day_of] if f.day is not None}
            if read[need.name] not in days:
                raise ComputeError(
                    f"{need.name}: this turn's data has no {need.day_of} of that day"
                )
            found[need.day_of] = [f for f in found[need.day_of] if f.day == read[need.name]]
    shared: dict[str, Any] = {}
    if done.one_ticker:
        shared["ticker"] = _shared(found, lambda f: f.ticker, "instruments")
    shared["currency"] = _shared(found, lambda f: f.currency, "currencies")
    return {k: v for k, v in shared.items() if v is not None}


def _shared(
    found: Mapping[str, Sequence[Fact]], of: Callable[[Fact], str | None], what: str
) -> str | None:
    """The one ticker or currency every input can have, None when the data
    does not say or leaves several open."""
    held = [{of(f) for f in facts} for facts in found.values()]
    known = [h for h in held if None not in h]
    if not known:
        return None
    both = set[str | None].intersection(*known)
    if not both:
        named = ", ".join(sorted({str(x) for h in known for x in h}))
        raise ComputeError(f"the inputs are of different {what} ({named})")
    return next(iter(both)) if len(both) == 1 else None


def spec() -> ToolSpec:
    """The meta tool every chat request carries."""
    fields: dict[str, dict[str, str]] = {}
    for done in SUMS.values():
        for need in done.inputs:
            fields[need.name] = {"type": "string" if need.day_of else "number"}
    kinds = " ".join(
        f"{kind} ({done.about}): {', '.join(i.name for i in done.inputs)}."
        for kind, done in SUMS.items()
    )
    return ToolSpec(
        COMPUTE_TOOL,
        "Work out a figure in Stonks instead of doing the sum yourself. Copy every input exactly "
        "from a tool result of this turn, of one instrument. Never estimate one. " + kinds,
        {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": list(SUMS)},
                "inputs": {"type": "object", "properties": fields},
            },
            "required": ["kind", "inputs"],
        },
    )


__all__ = ["COMPUTE_TOOL", "SUMS", "ComputeError", "compute", "figure", "sources", "spec"]
