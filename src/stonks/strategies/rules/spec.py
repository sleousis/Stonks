"""RuleSpec — the versioned, validated JSON document behind ``RuleStrategy``.

A spec is pure data: indicator definitions drawn from a closed registry,
entry / exit conditions as boolean expression trees over those
indicators, a ranking score, sizing and optional percentage stops. The
interpreter in :mod:`stonks.strategies.rules.interpreter` walks the
validated tree; nothing in a spec is ever evaluated as code.

Validation errors come back as a list of :class:`SpecIssue` with a dotted
path (``entry.conditions[1].left.id``) so a UI can point at the field.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Annotated, Any, ClassVar, Literal, get_args

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)
from pydantic import ValidationError as PydanticValidationError

from stonks.core.interval import Interval
from stonks.core.types import AssetClass
from stonks.strategies.rules.longer import Longer
from stonks.strategies.rules.rhythm import Rhythm
from stonks.strategies.rules.score import ScoreHow

SPEC_VERSION = 1
MAX_PERIOD = 1000
MAX_DEPTH = 16
MAX_NODES = 256
#: Values a person may mark tunable in one draft (owner decision STRAT6).
MAX_TUNABLES = 3
#: Market signs one regime gate may combine.
MAX_REGIME_CONDITIONS = 4

IndicatorId = Annotated[
    str,
    StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,31}$"),
]
PriceField = Literal["open", "high", "low", "close", "volume"]
ComparisonOp = Literal["<", "<=", ">", ">=", "crosses_above", "crosses_below"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---- indicators -------------------------------------------------------------


class _Indicator(_Strict):
    id: IndicatorId


def _none(value: Any) -> bool:
    return value is None


class _PriceIndicator(_Indicator):
    """Worked out from a name's bars."""

    #: Reads weekly or monthly candles instead of the ones the strategy
    #: decides on, only those already closed (REQ-FLOW-BLOCK-5). Left out of
    #: the JSON when none.
    every: Longer | None = Field(default=None, exclude_if=_none)


class CloseIndicator(_PriceIndicator):
    """The bar's close."""

    kind: Literal["close"]


class VolumeIndicator(_PriceIndicator):
    """The bar's volume."""

    kind: Literal["volume"]


class SmaIndicator(_PriceIndicator):
    """Simple moving average of ``source`` over ``period`` bars."""

    kind: Literal["sma"]
    period: int = Field(ge=1, le=MAX_PERIOD)
    source: PriceField = "close"


class EmaIndicator(_PriceIndicator):
    """Exponential moving average (span ``period``) of ``source``."""

    kind: Literal["ema"]
    period: int = Field(ge=1, le=MAX_PERIOD)
    source: PriceField = "close"


class RsiIndicator(_PriceIndicator):
    """Wilder RSI of closes (0..100)."""

    kind: Literal["rsi"]
    period: int = Field(ge=2, le=MAX_PERIOD)


class RocIndicator(_PriceIndicator):
    """Fractional change of closes over ``period`` bars (0.05 = +5%)."""

    kind: Literal["roc", "trailing_return"]
    period: int = Field(ge=1, le=MAX_PERIOD)


class ZScoreIndicator(_PriceIndicator):
    """Rolling z-score of ``source`` over ``period`` bars."""

    kind: Literal["zscore"]
    period: int = Field(ge=2, le=MAX_PERIOD)
    source: PriceField = "close"


class AtrIndicator(_PriceIndicator):
    """Average true range: mean of the true range over ``period`` bars."""

    kind: Literal["atr"]
    period: int = Field(ge=1, le=MAX_PERIOD)


class DonchianHighIndicator(_PriceIndicator):
    """Highest high of the ``period`` bars *before* the current one."""

    kind: Literal["donchian_high"]
    period: int = Field(ge=1, le=MAX_PERIOD)


class DonchianLowIndicator(_PriceIndicator):
    """Lowest low of the ``period`` bars *before* the current one."""

    kind: Literal["donchian_low"]
    period: int = Field(ge=1, le=MAX_PERIOD)


class EfficiencyRatioIndicator(_PriceIndicator):
    """Kaufman efficiency ratio of closes over ``period`` bars (0..1)."""

    kind: Literal["efficiency_ratio"]
    period: int = Field(default=10, ge=1, le=MAX_PERIOD)


class KamaIndicator(_PriceIndicator):
    """Kaufman adaptive moving average of closes: efficiency ratio over
    ``period`` bars, smoothing between ``fast`` and ``slow`` EMA spans."""

    kind: Literal["kama"]
    period: int = Field(default=10, ge=1, le=MAX_PERIOD)
    fast: int = Field(default=2, ge=1, le=MAX_PERIOD)
    slow: int = Field(default=30, ge=2, le=MAX_PERIOD)

    @model_validator(mode="after")
    def _fast_below_slow(self) -> KamaIndicator:
        if self.fast >= self.slow:
            raise ValueError(f"kama fast ({self.fast}) must be below slow ({self.slow})")
        return self


class FundamentalIndicator(_Indicator):
    """A company figure from its reports, as known at the decision:
    earnings or free cash flow of the last twelve months per unit of market
    cap, return on equity, gross margin, or debts as a share of assets."""

    kind: Literal["earnings_yield", "fcf_yield", "roe", "gross_margin", "leverage"]


class FormulaIndicator(_PriceIndicator):
    """A formula in the factor library's language, on one name's bars
    (REQ-FLOW-BLOCK-2, :mod:`stonks.strategies.rules.formula`)."""

    kind: Literal["formula"]
    expression: str = Field(min_length=1, max_length=4000)

    @field_validator("expression")
    @classmethod
    def _reads(cls, value: str) -> str:
        from stonks.strategies.rules.formula import formula_node

        return str(formula_node(value))


class ForecastIndicator(_Indicator):
    """The change a forecasting model expects over the next ``horizon`` bars,
    from the last ``context`` bars (REQ-FLOW-BLOCK-10,
    :mod:`stonks.strategies.rules.forecast`)."""

    kind: Literal["forecast"]
    model: str = Field(default="theta", max_length=64)
    horizon: int = Field(default=5, ge=1, le=63)
    context: int = Field(default=128, ge=32, le=MAX_PERIOD)
    #: It reads the candles the strategy decides on.
    every: ClassVar[None] = None

    @field_validator("model")
    @classmethod
    def _known(cls, value: str) -> str:
        from stonks.features.forecasters import forecaster_names

        if value not in forecaster_names():
            raise ValueError(f"Stonks has no forecasting model {value!r}")
        return value


class ScoreIndicator(_Indicator):
    """Another indicator of all names of one day against each other
    (REQ-FLOW-BLOCK-3, :mod:`stonks.strategies.rules.score`)."""

    kind: Literal["score"]
    of: IndicatorId
    how: ScoreHow = "place"


Indicator = Annotated[
    CloseIndicator
    | VolumeIndicator
    | SmaIndicator
    | EmaIndicator
    | RsiIndicator
    | RocIndicator
    | ZScoreIndicator
    | AtrIndicator
    | DonchianHighIndicator
    | DonchianLowIndicator
    | EfficiencyRatioIndicator
    | KamaIndicator
    | FundamentalIndicator
    | FormulaIndicator
    | ForecastIndicator
    | ScoreIndicator,
    Field(discriminator="kind"),
]


def _kinds(model: type[BaseModel]) -> tuple[str, ...]:
    return tuple(get_args(model.model_fields["kind"].annotation))


#: Kinds read from a company's reports instead of its bars (P12).
FUNDAMENTAL_KINDS: tuple[str, ...] = _kinds(FundamentalIndicator)

#: Every indicator kind, read from the models of :data:`Indicator`, so a new
#: kind is added in one place.
INDICATOR_KINDS: tuple[str, ...] = tuple(
    kind for model in get_args(get_args(Indicator)[0]) for kind in _kinds(model)
)


# ---- expression trees -------------------------------------------------------


class IndicatorOperand(_Strict):
    type: Literal["indicator"]
    id: IndicatorId


class ConstantOperand(_Strict):
    type: Literal["constant"]
    value: float = Field(allow_inf_nan=False)


Operand = Annotated[IndicatorOperand | ConstantOperand, Field(discriminator="type")]


class CompareCondition(_Strict):
    """``left op right``. ``crosses_above`` is true on the one bar where
    ``left`` moves from ``<= right`` (previous bar) to ``> right``
    (current bar); ``crosses_below`` mirrors it."""

    type: Literal["compare"]
    left: Operand
    op: ComparisonOp
    right: Operand


class AllCondition(_Strict):
    type: Literal["all"]
    conditions: list[Condition] = Field(min_length=1, max_length=32)


class AnyCondition(_Strict):
    type: Literal["any"]
    conditions: list[Condition] = Field(min_length=1, max_length=32)


class NotCondition(_Strict):
    type: Literal["not"]
    condition: Condition


Condition = Annotated[
    CompareCondition | AllCondition | AnyCondition | NotCondition,
    Field(discriminator="type"),
]

for _model in (AllCondition, AnyCondition, NotCondition):
    _model.model_rebuild()


# ---- the rest of the spec ---------------------------------------------------


class UniverseFilter(_Strict):
    asset_classes: list[AssetClass] = Field(default_factory=lambda: ["equity"], min_length=1)
    #: Optional allow-list; ``None`` means every ticker of those classes.
    tickers: list[str] | None = None
    #: A stored universe: its members as of each day, in a test and in the
    #: trading run (REQ-FLOW-BLOCK-19, -20). Left out of the JSON when none.
    universe_id: str | None = Field(
        default=None, min_length=1, max_length=64, exclude_if=lambda v: v is None
    )

    @model_validator(mode="after")
    def _one_list(self) -> UniverseFilter:
        if self.tickers is not None and self.universe_id is not None:
            raise ValueError("name a stored universe or type the tickers, not both")
        return self


class RankSpec(_Strict):
    """Which indicator ranks entry candidates, and in which direction."""

    by: IndicatorId
    order: Literal["desc", "asc"] = "desc"


class _OwnSizing(_Strict):
    """Sizes the rules work out themselves (REQ-FLOW-BLOCK-8). They hold only
    in a portfolio that follows this one strategy."""

    #: The most one stock may take of the portfolio as it is bought.
    cap: float = Field(default=0.25, gt=0.0, le=1.0)


class VolatilitySizing(_OwnSizing):
    """``swing`` over a name's own yearly volatility: a calm name gets more."""

    kind: Literal["volatility"]
    swing: float = Field(default=0.03, gt=0.0, le=1.0)
    period: int = Field(default=20, ge=2, le=MAX_PERIOD)


class StopSizing(_OwnSizing):
    """The size that loses ``risk`` of the portfolio when the closest stop
    sells at its own price."""

    kind: Literal["stop"]
    risk: float = Field(default=0.01, gt=0.0, le=0.1)


class ScoreSizing(_OwnSizing):
    """The money of one decision, split by a score of the names it buys."""

    kind: Literal["score"]
    by: IndicatorId


OwnSizing = Annotated[VolatilitySizing | StopSizing | ScoreSizing, Field(discriminator="kind")]


class Sizing(_Strict):
    """Equal weight: each new position gets ``allocation * equity /
    max_positions`` (capped by cash). At most ``top_k`` new entries per
    decision (default: as many as free slots). ``own`` sizes each buy another
    way, and then ``allocation`` is the most that is invested in all."""

    max_positions: int = Field(default=5, ge=1, le=100)
    top_k: int | None = Field(default=None, ge=1, le=100)
    allocation: float = Field(default=1.0, gt=0.0, le=1.0)
    own: OwnSizing | None = Field(default=None, exclude_if=lambda v: v is None)


class PairRule(_Strict):
    """The two stocks of the rules trade as a pair, half the money each
    (REQ-FLOW-BLOCK-11)."""

    #: Sell the expensive one short, where the portfolio allows it too.
    short: bool = False


class RiskExits(_Strict):
    """Exits evaluated on closes.

    ``stop_loss_pct`` and ``take_profit_pct`` compare with the entry price.
    The trailing stops (Carver, *Leveraged Trading*) sit below the highest
    close since entry and never move down:

    - ``trailing_stop_vol_multiple`` x annualised volatility of close
      returns x price (Carver uses 0.5);
    - ``trailing_stop_atr_multiple`` x the average true range.

    Both read the last ``trailing_stop_period`` bars. When both are set the
    tighter one wins."""

    stop_loss_pct: float | None = Field(default=None, gt=0.0, lt=1.0)
    take_profit_pct: float | None = Field(default=None, gt=0.0, le=100.0)
    trailing_stop_vol_multiple: float | None = Field(default=None, ge=0.25, le=3.0)
    trailing_stop_atr_multiple: float | None = Field(default=None, ge=1.0, le=6.0)
    trailing_stop_period: int = Field(default=20, ge=2, le=MAX_PERIOD)

    @property
    def has_trailing_stop(self) -> bool:
        return (
            self.trailing_stop_vol_multiple is not None
            or self.trailing_stop_atr_multiple is not None
        )

    @property
    def has_price_exit(self) -> bool:
        """True when any exit compares with the entry price or its high."""
        return (
            self.stop_loss_pct is not None
            or self.take_profit_pct is not None
            or self.has_trailing_stop
        )


#: What a tunable may point at: an indicator's period (or KAMA's fast and
#: slow spans), a constant in an entry or exit comparison, or a risk exit.
TUNABLE_PATH = (
    r"^(?:indicators\[\d{1,2}\]\.(?:period|fast|slow)"
    r"|(?:entry|exit)(?:\.conditions\[\d{1,2}\]|\.condition){0,16}\.(?:left|right)\.value"
    r"|risk\.(?:stop_loss_pct|take_profit_pct|trailing_stop_vol_multiple"
    r"|trailing_stop_atr_multiple|trailing_stop_period))$"
)
_PATH_PART = r"([A-Za-z_]+)|\[(\d+)\]"


class Tunable(_Strict):
    """One value the lab run may tune between ``low`` and ``high``
    (REQ-STRAT-STUDIO-20). ``path`` names it the way validation issues do,
    ``indicators[0].period`` or ``entry.conditions[1].right.value``. The
    value in the spec is the default and must sit inside the range."""

    path: str = Field(max_length=200)
    low: float = Field(allow_inf_nan=False)
    high: float = Field(allow_inf_nan=False)

    @property
    def param_name(self) -> str:
        """The lab parameter name: the path in letters, digits and ``_``."""
        return "tune_" + re.sub(r"[^A-Za-z0-9]+", "_", self.path).strip("_")


class RegimeGate(_Strict):
    """Hold back new buys while the market is risk off (REQ-STRAT-STUDIO-21).

    ``conditions`` are regime conditions from the registry the regime
    wrappers use (:mod:`stonks.features.regime_conditions`), such as
    ``{"kind": "price_trend", "ticker": "SPY.US", "sma": 200}`` or a VIX
    level through the macro condition. Risk off when at least ``k`` of them
    trigger. Sells always pass: the gate only holds back buys."""

    conditions: list[dict[str, Any]] = Field(min_length=1, max_length=MAX_REGIME_CONDITIONS)
    k: int = Field(default=1, ge=1, le=MAX_REGIME_CONDITIONS)


class BreadthGate(_Strict):
    """Hold back new buys while too few names say yes: ``condition`` holds
    for less than ``at_least`` of the names it is known for on the day
    (REQ-FLOW-WIRE-3). Sells always pass, and a day on which no name can say
    holds back nothing."""

    condition: Condition
    at_least: float = Field(gt=0.0, le=1.0)


class RuleSpec(_Strict):
    version: Literal[1]
    name: str = Field(default="", max_length=100)
    description: str = Field(default="", max_length=2000)
    #: Why the rules should work: the edge and who pays for it (P1). The
    #: registered strategy shows it on its card.
    hypothesis: str = Field(default="", max_length=4000)
    interval: str = "1d"
    universe: UniverseFilter = Field(default_factory=UniverseFilter)
    indicators: list[Indicator] = Field(min_length=1, max_length=32)
    entry: Condition
    exit: Condition | None = None
    #: Sell a held ticker as soon as its entry condition is no longer true.
    exit_when_entry_false: bool = False
    rank: RankSpec
    sizing: Sizing = Field(default_factory=Sizing)
    risk: RiskExits = Field(default_factory=RiskExits)
    #: Up to three values the lab run tunes (left out of the JSON when none).
    tunables: list[Tunable] = Field(
        default_factory=list, max_length=MAX_TUNABLES, exclude_if=lambda v: not v
    )
    #: A market regime gate on new buys (left out of the JSON when none).
    regime: RegimeGate | None = Field(default=None, exclude_if=lambda v: v is None)
    #: The share of names that must say yes before any new buy.
    breadth: BreadthGate | None = Field(default=None, exclude_if=lambda v: v is None)
    #: How often the rules decide. Stops act on every bar (REQ-FLOW-BLOCK-6).
    schedule: Rhythm | None = Field(default=None, exclude_if=lambda v: v is None)
    #: The rules trade two stocks against each other.
    pair: PairRule | None = Field(default=None, exclude_if=lambda v: v is None)
    #: The version of each kind of block these rules were made from, for the
    #: record: a strategy on trial keeps them (REQ-FLOW-TEST-5).
    blocks: dict[str, int] = Field(default_factory=dict, exclude_if=lambda v: not v)
    #: The kinds of the blocks that were switched off, for the record: Put on
    #: trial and Follow name them (REQ-FLOW-WIRE-6).
    off: list[str] = Field(default_factory=list, max_length=100, exclude_if=lambda v: not v)

    @field_validator("interval")
    @classmethod
    def _interval(cls, value: str) -> str:
        try:
            return Interval.parse(value).code
        except (ValueError, TypeError) as exc:
            raise ValueError(f"unknown interval {value!r}: {exc}") from None

    @model_validator(mode="after")
    def _semantics(self) -> RuleSpec:
        issues = list(_semantic_issues(self))
        if issues:
            raise _SpecIssues(issues)
        return self

    def indicator_ids(self) -> list[str]:
        return [ind.id for ind in self.indicators]

    @property
    def uses_fundamentals(self) -> bool:
        return any(isinstance(ind, FundamentalIndicator) for ind in self.indicators)

    @property
    def scores(self) -> list[ScoreIndicator]:
        return [ind for ind in self.indicators if isinstance(ind, ScoreIndicator)]


# ---- validation -------------------------------------------------------------


@dataclass(frozen=True)
class SpecIssue:
    path: str
    message: str


class RuleSpecError(ValueError):
    """A spec failed validation; ``issues`` pinpoints every problem."""

    def __init__(self, issues: list[SpecIssue]) -> None:
        self.issues = issues
        joined = "; ".join(f"{i.path or '<root>'}: {i.message}" for i in issues)
        super().__init__(f"invalid rule spec: {joined}")


class _SpecIssues(ValueError):
    def __init__(self, issues: list[SpecIssue]) -> None:
        self.issues = issues
        super().__init__("; ".join(f"{i.path}: {i.message}" for i in issues))


_TAGS = frozenset(INDICATOR_KINDS) | {"compare", "all", "any", "not", "indicator", "constant"}


def validate_spec(data: Any) -> RuleSpec:
    """Parse ``data`` (a mapping or a JSON string) into a :class:`RuleSpec`,
    raising :class:`RuleSpecError` with every issue found."""
    if isinstance(data, RuleSpec):
        return data
    if isinstance(data, str | bytes):
        try:
            data = json.loads(data)
        except ValueError as exc:
            raise RuleSpecError([SpecIssue("", f"not valid JSON: {exc}")]) from None
    if not isinstance(data, dict):
        raise RuleSpecError([SpecIssue("", "a rule spec must be a JSON object")])
    try:
        return RuleSpec.model_validate(data)
    except PydanticValidationError as exc:
        raise RuleSpecError(_issues_from(exc)) from None


def _issues_from(exc: PydanticValidationError) -> list[SpecIssue]:
    issues: list[SpecIssue] = []
    for err in exc.errors():
        original = (err.get("ctx") or {}).get("error")
        if isinstance(original, _SpecIssues):
            issues.extend(original.issues)
            continue
        loc = [p for p in err["loc"] if not (isinstance(p, str) and p in _TAGS)]
        if err["type"] in ("union_tag_invalid", "union_tag_not_found"):
            loc.append(str((err.get("ctx") or {}).get("discriminator", "")).strip("'"))
        issues.append(SpecIssue(_format_path(loc), err["msg"]))
    return issues


def _format_path(loc: list[Any]) -> str:
    out = ""
    for part in loc:
        if isinstance(part, int):
            out += f"[{part}]"
        else:
            out += f".{part}" if out else str(part)
    return out


def _semantic_issues(spec: RuleSpec) -> Iterator[SpecIssue]:
    known: set[str] = set()
    for i, ind in enumerate(spec.indicators):
        if ind.id in known:
            yield SpecIssue(f"indicators[{i}].id", f"duplicate indicator id {ind.id!r}")
        known.add(ind.id)
        if isinstance(ind, FundamentalIndicator) and "equity" not in spec.universe.asset_classes:
            yield SpecIssue(
                f"indicators[{i}].kind",
                "company figures exist only for equities: add them to the asset classes",
            )
        if isinstance(ind, _PriceIndicator) and ind.every is not None:
            yield from _longer_issues(spec, ind, f"indicators[{i}]")
    kinds = {ind.id: ind for ind in spec.indicators}
    for i, ind in enumerate(spec.indicators):
        if isinstance(ind, ScoreIndicator):
            base = kinds.get(ind.of)
            if base is None:
                yield SpecIssue(f"indicators[{i}].of", f"unknown indicator {ind.of!r}")
            elif isinstance(base, ScoreIndicator):
                yield SpecIssue(f"indicators[{i}].of", "a score cannot score another score")
    if spec.rank.by not in known:
        yield SpecIssue("rank.by", f"unknown indicator {spec.rank.by!r}")
    for name in ("entry", "exit"):
        cond = getattr(spec, name)
        if cond is None:
            continue
        depth, nodes = _shape(cond)
        if depth > MAX_DEPTH:
            yield SpecIssue(name, f"condition nested too deep ({depth} > {MAX_DEPTH} levels)")
            continue
        if nodes > MAX_NODES:
            yield SpecIssue(name, f"condition has too many nodes ({nodes} > {MAX_NODES})")
            continue
        yield from _condition_issues(cond, name, known)
    if spec.breadth is not None:
        where = "breadth.condition"
        depth, nodes = _shape(spec.breadth.condition)
        if depth > MAX_DEPTH or nodes > MAX_NODES:
            yield SpecIssue(where, "the condition is too large")
        else:
            yield from _condition_issues(spec.breadth.condition, where, known)
    yield from _sizing_issues(spec, kinds)
    yield from _tunable_issues(spec)
    yield from _regime_issues(spec)


def _sizing_issues(spec: RuleSpec, kinds: Mapping[str, Any]) -> Iterator[SpecIssue]:
    own = spec.sizing.own
    if isinstance(own, StopSizing) and not (
        spec.risk.stop_loss_pct is not None or spec.risk.has_trailing_stop
    ):
        yield SpecIssue("sizing.own", "sizing by the stop needs a stop")
    if isinstance(own, ScoreSizing) and not isinstance(kinds.get(own.by), ScoreIndicator):
        yield SpecIssue("sizing.own.by", f"{own.by!r} is not a score")
    if spec.pair is None:
        return
    if len(set(spec.universe.tickers or ())) != 2:
        yield SpecIssue("universe.tickers", "a pair needs exactly two stocks")
    if own is not None:
        yield SpecIssue("sizing.own", "a pair is bought in halves and takes no other sizes")
    if spec.sizing.max_positions != 1:
        yield SpecIssue("sizing.max_positions", "a pair holds one bought stock at a time")


def _longer_issues(spec: RuleSpec, ind: _PriceIndicator, where: str) -> Iterator[SpecIssue]:
    from stonks.strategies.rules.indicators import MAX_WINDOW, window_bars

    if spec.interval != "1d":
        yield SpecIssue(f"{where}.every", "weekly and monthly candles need rules that decide daily")
    elif window_bars(ind) > MAX_WINDOW:
        yield SpecIssue(f"{where}.period", "that many longer candles reach back too far")


def _tunable_issues(spec: RuleSpec) -> Iterator[SpecIssue]:
    if not spec.tunables:
        return
    data = spec.model_dump(mode="json")
    seen: set[str] = set()
    for i, tunable in enumerate(spec.tunables):
        where = f"tunables[{i}]"
        if not re.fullmatch(TUNABLE_PATH, tunable.path):
            yield SpecIssue(
                f"{where}.path",
                "only an indicator period, a number in a rule or a risk exit can be tuned",
            )
            continue
        if tunable.path in seen:
            yield SpecIssue(f"{where}.path", f"{tunable.path} is marked tunable twice")
            continue
        seen.add(tunable.path)
        try:
            value = read_path(data, tunable.path)
        except (KeyError, IndexError, TypeError):
            yield SpecIssue(f"{where}.path", f"{tunable.path} is not in the rules")
            continue
        if isinstance(value, bool) or not isinstance(value, int | float):
            yield SpecIssue(f"{where}.path", f"{tunable.path} is not a number in the rules")
            continue
        if tunable.low >= tunable.high:
            yield SpecIssue(where, "the lowest value must be below the highest")
            continue
        if isinstance(value, int) and not (
            float(tunable.low).is_integer() and float(tunable.high).is_integer()
        ):
            yield SpecIssue(where, f"{tunable.path} is a whole number: use whole numbers")
            continue
        if not tunable.low <= value <= tunable.high:
            yield SpecIssue(
                where,
                f"{tunable.path} is {value:g}, outside {tunable.low:g} to {tunable.high:g}",
            )


def _regime_issues(spec: RuleSpec) -> Iterator[SpecIssue]:
    gate = spec.regime
    if gate is None:
        return
    from stonks.features.regime_conditions import build_condition

    for i, condition in enumerate(gate.conditions):
        try:
            build_condition(condition)
        except ValueError as exc:
            yield SpecIssue(f"regime.conditions[{i}]", str(exc))
    if gate.k > len(gate.conditions):
        yield SpecIssue("regime.k", f"k is {gate.k} but the gate has {len(gate.conditions)} signs")


def _path_parts(path: str) -> list[str | int]:
    return [name if name else int(index) for name, index in re.findall(_PATH_PART, path)]


def read_path(data: Any, path: str) -> Any:
    """The value at ``path`` (``entry.conditions[0].right.value``) in a
    spec's JSON; ``KeyError``, ``IndexError`` or ``TypeError`` when absent."""
    return _walk(data, _path_parts(path))


def _walk(data: Any, parts: list[str | int]) -> Any:
    node = data
    for part in parts:
        node = node[part]
    return node


def apply_tunables(spec: Any, values: Mapping[str, Any]) -> dict[str, Any]:
    """The spec's JSON with each tunable named in ``values`` (by
    :attr:`Tunable.param_name`) set to its value. Raises ``ValueError`` for
    a value outside its range, a fraction for a whole number, or rules that
    no longer hold together (a KAMA fast span above its slow one)."""
    parsed = validate_spec(spec)
    data = parsed.model_dump(mode="json")
    for tunable in parsed.tunables:
        if tunable.param_name not in values:
            continue
        value = values[tunable.param_name]
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ValueError(f"{tunable.param_name}: expected a number, got {value!r}")
        if not tunable.low <= value <= tunable.high:
            raise ValueError(
                f"{tunable.param_name}: {value!r} is outside {tunable.low:g} to {tunable.high:g}"
            )
        parts = _path_parts(tunable.path)
        parent = _walk(data, parts[:-1])
        old = parent[parts[-1]]
        if isinstance(old, int):
            if not float(value).is_integer():
                raise ValueError(f"{tunable.param_name}: {value!r} is not a whole number")
            value = int(value)
        else:
            value = float(value)
        parent[parts[-1]] = value
    return validate_spec(data).model_dump(mode="json")


def _shape(cond: Any) -> tuple[int, int]:
    """(depth, node count) of a condition tree, iteratively."""
    max_depth, nodes = 0, 0
    stack = [(cond, 1)]
    while stack:
        node, depth = stack.pop()
        nodes += 1
        max_depth = max(max_depth, depth)
        if isinstance(node, AllCondition | AnyCondition):
            stack.extend((c, depth + 1) for c in node.conditions)
        elif isinstance(node, NotCondition):
            stack.append((node.condition, depth + 1))
    return max_depth, nodes


def _condition_issues(cond: Any, path: str, known: set[str]) -> Iterator[SpecIssue]:
    if isinstance(cond, AllCondition | AnyCondition):
        for i, child in enumerate(cond.conditions):
            yield from _condition_issues(child, f"{path}.conditions[{i}]", known)
    elif isinstance(cond, NotCondition):
        yield from _condition_issues(cond.condition, f"{path}.condition", known)
    else:
        sides = (("left", cond.left), ("right", cond.right))
        if all(isinstance(op, ConstantOperand) for _, op in sides):
            yield SpecIssue(path, "at least one side of a comparison must be an indicator")
        for side, operand in sides:
            if isinstance(operand, IndicatorOperand) and operand.id not in known:
                yield SpecIssue(f"{path}.{side}.id", f"unknown indicator {operand.id!r}")


def rule_spec_json_schema() -> dict[str, Any]:
    """JSON Schema of :class:`RuleSpec` for the UI rule builder."""
    return RuleSpec.model_json_schema()


def referenced_indicators(cond: Any) -> set[str]:
    """Indicator ids a condition tree reads."""
    found: set[str] = set()
    stack = [cond]
    while stack:
        node = stack.pop()
        if node is None:
            continue
        if isinstance(node, AllCondition | AnyCondition):
            stack.extend(node.conditions)
        elif isinstance(node, NotCondition):
            stack.append(node.condition)
        else:
            for operand in (node.left, node.right):
                if isinstance(operand, IndicatorOperand):
                    found.add(operand.id)
    return found
