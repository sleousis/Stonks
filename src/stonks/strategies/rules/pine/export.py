"""A rule spec as a Pine Script version 6 strategy.

The script decides like :class:`~stonks.strategies.rule_based.RuleStrategy`
does for one name: after a candle closes it works out every measure over the
last ``window`` candles, buys when the buy rule holds and the sell rule does
not, and sells by the sell rule, when the buy rule ends (if the rules say so)
or by a stop. Orders fill at the open of the next candle, which is also what
TradingView does with a market order made at a close.

Pine facts this relies on (tradingview.com/pine-script-docs, read December
2026): comparisons with ``na`` are false and a bool is never ``na``, ``and``
and ``or`` stop early (so every ``ta.`` call sits on a line of its own), a
wrapped line inside parentheses may use any indent, a counting loop runs
backwards when its end is below its start, and a script may look back 5,000
candles.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date

from stonks.backtest.calendar import calendar_for
from stonks.core.interval import Interval
from stonks.strategies.rules.indicators import required_bars
from stonks.strategies.rules.interpreter import used_indicators, window_size
from stonks.strategies.rules.pine import notes as words
from stonks.strategies.rules.pine import text
from stonks.strategies.rules.pine.measures import FORMS, HELPERS, PineMeasure
from stonks.strategies.rules.pine.notes import PineNote
from stonks.strategies.rules.spec import (
    AllCondition,
    AnyCondition,
    CloseIndicator,
    CompareCondition,
    ConstantOperand,
    FundamentalIndicator,
    KamaIndicator,
    NotCondition,
    RuleSpec,
    VolumeIndicator,
    referenced_indicators,
)

PINE_VERSION = 6
#: The most candles Pine keeps of a value.
MAX_BARS_BACK = 5000
#: KAMA works through its window again at every candle. Above this many
#: candles the page warns that TradingView may stop the script.
HEAVY_WINDOW = 1000
MONEY = 100_000
_LINE = 96
_COLORS = ("blue", "orange", "purple", "teal", "maroon", "olive")
_COMPARE = {"<", "<=", ">", ">="}


@dataclass(frozen=True)
class PineSource:
    """Which rules these are, for the header and the file name."""

    name: str
    #: ``draft, version 3`` or ``strategy ride_the_trend_1a2b3c4d``.
    version: str
    made_on: date
    #: A short tail for the file name, ``v3``.
    tag: str = ""


@dataclass(frozen=True)
class PineCosts:
    """The flat cost of a trade, as a fraction of its value."""

    each_way: float


@dataclass(frozen=True)
class PineExport:
    """The script, or ``refused`` and no script."""

    script: str | None
    filename: str
    refused: tuple[PineNote, ...] = ()
    missing: tuple[PineNote, ...] = ()
    different: tuple[PineNote, ...] = ()


def export_pine(spec: RuleSpec, source: PineSource, costs: PineCosts | None = None) -> PineExport:
    """``spec`` as a Pine script, with what it leaves out."""
    filename = _filename(source)
    refused = tuple(_refusals(spec))
    if refused:
        return PineExport(None, filename, refused=refused)
    writer = _Writer(spec, source, costs)
    return PineExport(writer.script(), filename, missing=writer.missing, different=writer.different)


def _filename(source: PineSource) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", source.name.lower()).strip("-")[:60].strip("-")
    tag = re.sub(r"[^a-z0-9]+", "-", source.tag.lower()).strip("-")
    return "-".join(p for p in (slug or "strategy", tag) if p) + ".pine"


def _rule_ids(spec: RuleSpec) -> set[str]:
    return referenced_indicators(spec.entry) | referenced_indicators(spec.exit)


def _refusals(spec: RuleSpec) -> Iterator[PineNote]:
    in_rules, used = _rule_ids(spec), used_indicators(spec)
    if any(isinstance(i, FundamentalIndicator) and i.id in in_rules for i in spec.indicators):
        yield words.company_figure()
    unknown = {
        ind.kind
        for ind in spec.indicators
        if ind.id in used and type(ind) not in FORMS and not isinstance(ind, FundamentalIndicator)
    }
    for kind in sorted(unknown):
        yield words.unknown_measure(kind)
    if any(ind.id in used and getattr(ind, "every", None) for ind in spec.indicators):
        yield words.longer_candles()
    if spec.sizing.own is not None:
        yield words.own_sizes()
    if spec.pair is not None:
        yield words.a_pair()
    # "every day" on daily candles is every candle, which is what a script does
    if spec.schedule is not None and (spec.schedule, spec.interval) != ("day", "1d"):
        yield words.set_days()
    interval = Interval.parse(spec.interval)
    if _chart(interval) is None:
        yield words.no_such_chart(interval)


def _chart(interval: Interval) -> str | None:
    """The Pine test for a chart of this interval, ``None`` when there is no
    such chart (1 to 1440 minutes, 365 days, 52 weeks or 12 months)."""
    unit, n = interval.unit, interval.amount
    if unit == "h":
        unit, n = "m", 60 * n
    if unit == "y":
        unit, n = "mo", 12 * n
    flag, most = {
        "m": ("isminutes", 1440),
        "d": ("isdaily", 365),
        "w": ("isweekly", 52),
        "mo": ("ismonthly", 12),
    }[unit]
    return f"timeframe.{flag} and timeframe.multiplier == {n}" if n <= most else None


class _Writer:
    """Writes the script of one spec, section by section."""

    def __init__(self, spec: RuleSpec, source: PineSource, costs: PineCosts | None) -> None:
        self.spec = spec
        self.source = source
        self.interval = Interval.parse(spec.interval)
        used = used_indicators(spec)
        #: The measures the rules and the ranking read. A price measure that
        #: only ranks still counts: Stonks waits until it is known.
        self.used = [
            ind
            for ind in spec.indicators
            if ind.id in used and not isinstance(ind, FundamentalIndicator)
        ]
        self.forms: dict[str, PineMeasure] = {i.id: FORMS[type(i)](i) for i in self.used}
        self.window = window_size(spec)
        self.share = 100.0 * spec.sizing.allocation / spec.sizing.max_positions
        self.cost = None if costs is None else 100.0 * costs.each_way
        self.has_kama = any(isinstance(i, KamaIndicator) for i in self.used)
        self.volume = any(f.volume for f in self.forms.values())
        self.missing = tuple(words.missing(spec))
        self.different = tuple(
            words.different(
                spec,
                share=self.share,
                cost=self.cost,
                heavy=self.has_kama and self.window > HEAVY_WINDOW,
                volume=self.volume,
            )
        )

    def script(self) -> str:
        parts = [
            [f"//@version={PINE_VERSION}", *self._header()],
            self._declaration(),
            self._checks(),
            *self._helpers(),
            self._measures(),
            self._rules(),
            self._stops(),
            self._orders(),
            self._plots(),
        ]
        return "\n\n".join("\n".join(part) for part in parts if part) + "\n"

    # ---- the top ---------------------------------------------------------------

    def _header(self) -> list[str]:
        name = text.plain(self.source.name)[: text.MAX_TITLE] or "Strategy"
        size = words.candle(self.interval).en
        out = [
            *text.comment(f"Strategy: {name}"),
            *text.comment(
                f"Exported from Stonks on {self.source.made_on.isoformat()}: {self.source.version}"
            ),
            "//",
            *text.comment(
                "Results here will differ from Stonks, because the price data and the fills "
                "differ. This is a copy of the rules to study, not advice, and nothing here "
                "reaches Stonks or a broker."
            ),
            "//",
            *text.comment(
                f"To use it: open a chart with candles of {size}, open the Pine Editor, "
                "paste all of this and press Add to chart. Each candle decides at its close "
                "and the order fills at the next open, as in Stonks."
            ),
        ]
        for title, notes in (
            ("Not in this script", self.missing),
            ("Different from Stonks", self.different),
        ):
            out += ["//", f"// {title}:"]
            for note in notes:
                out += text.comment(note.said.en, first="- ", rest="  ")
        return out

    def _declaration(self) -> list[str]:
        name = text.plain(self.source.name)[: text.MAX_TITLE] or "Strategy"
        settings = [
            f"title = {text.string(name)}",
            "overlay = true",
            f"initial_capital = {MONEY}",
            "default_qty_type = strategy.percent_of_equity",
            f"default_qty_value = {text.number(round(self.share, 6))}",
            "pyramiding = 0",
            "commission_type = strategy.commission.percent",
            f"commission_value = {text.number(round(self.cost or 0.0, 6))}",
            "calc_on_every_tick = false",
            "process_orders_on_close = false",
        ]
        if self.has_kama:
            # its loop looks further back as the chart fills up
            settings.append(f"max_bars_back = {min(self.window, MAX_BARS_BACK)}")
        return ["strategy(", *(f"     {s}," for s in settings[:-1]), f"     {settings[-1]})"]

    def _checks(self) -> list[str]:
        size = words.candle(self.interval).en
        out = [
            "// The rules only mean something on the candles they were made for.",
            f"if barstate.isfirst and not ({_chart(self.interval)})",
            f"    runtime.error({text.string(f'These rules read candles of {size}. Change the chart to {size}.')})",
            "if barstate.isfirst and not chart.is_standard",
            f"    runtime.error({text.string('Use normal candles. Heikin Ashi, Renko and similar charts show prices nobody traded at.')})",
        ]
        if self.volume:
            out += [
                "float allVolume = ta.cum(nz(volume))",
                "if barstate.islast and allVolume == 0",
                f"    runtime.error({text.string('These rules read the volume, and this symbol has none.')})",
            ]
        return out

    # ---- the numbers -----------------------------------------------------------

    def _helpers(self) -> list[list[str]]:
        wanted: set[str] = set()

        def want(name: str) -> None:
            if name not in wanted:
                wanted.add(name)
                for other in HELPERS[name][1]:
                    want(other)

        for form in self.forms.values():
            if form.helper:
                want(form.helper)
        if self.spec.risk.trailing_stop_vol_multiple is not None:
            want("spread")
        return [HELPERS[name][0].split("\n") for name in HELPERS if name in wanted]

    def _measures(self) -> list[str]:
        out: list[str] = []
        if any(form.pair for form in self.forms.values()):
            out += [
                "// How many candles each decision reads, this one included.",
                f"int WINDOW = {self.window}",
                "",
            ]
        out.append("// The measures.")
        for ind in self.used:
            form = self.forms[ind.id]
            out += text.comment(f"{ind.id}: {form.label}")
            if form.pair:
                out.append(f"[now_{ind.id}, was_{ind.id}] = {form.code}")
            else:
                out.append(f"float now_{ind.id} = {form.code}")
        needed = max((required_bars(i) for i in self.used), default=1)
        known = [f"bar_index >= {needed - 1}", *(f"not na(now_{i.id})" for i in self.used)]
        out += [
            "",
            "// Nothing is decided until every measure is known.",
            *_assign("bool ready", _joined(known, "and")),
        ]
        return out

    # ---- the rules -------------------------------------------------------------

    def _rules(self) -> list[str]:
        spec = self.spec
        out = ["// The rules.", *_assign("bool buyRule", self._condition(spec.entry))]
        if spec.exit is not None:
            out += _assign("bool sellRule", self._condition(spec.exit))
            out.append("bool wanted = ready and buyRule and not sellRule")
        else:
            out.append("bool wanted = ready and buyRule")
        out.append("bool holding = strategy.position_size > 0")
        return out

    def _condition(self, node: object) -> list[str]:
        if isinstance(node, AllCondition | AnyCondition):
            word = "and" if isinstance(node, AllCondition) else "or"
            children = [self._condition(c) for c in node.conditions]
            return _joined(children, word)
        if isinstance(node, NotCondition):
            inner = self._condition(node.condition)
            return (
                [f"not ({inner[0]}", *inner[1:-1], f"{inner[-1]})"]
                if len(inner) > 1
                else [f"not ({inner[0]})"]
            )
        if isinstance(node, CompareCondition):
            return [self._compare(node)]
        raise TypeError(f"not a condition node: {type(node).__name__}")

    def _compare(self, node: CompareCondition) -> str:
        left, left_was = self._operand(node.left)
        right, right_was = self._operand(node.right)
        if node.op in _COMPARE:
            return f"{left} {node.op} {right}"
        before, after = ("<=", ">") if node.op == "crosses_above" else (">=", "<")
        return f"({left_was} {before} {right_was} and {left} {after} {right})"

    def _operand(self, operand: object) -> tuple[str, str]:
        """An operand now and one candle ago."""
        if isinstance(operand, ConstantOperand):
            value = text.number(operand.value)
            return value, value
        name = operand.id  # type: ignore[attr-defined]
        pair = self.forms[name].pair
        return f"now_{name}", f"was_{name}" if pair else f"now_{name}[1]"

    # ---- selling ---------------------------------------------------------------

    def _stops(self) -> list[str]:
        risk = self.spec.risk
        if not risk.has_price_exit:
            return []
        out = ["// The stops compare the close with the price paid, as Stonks does."]
        hits: list[str] = []
        if risk.stop_loss_pct is not None:
            level = text.number(risk.stop_loss_pct)
            out.append(f"bool lossStop = close <= strategy.position_avg_price * (1 - {level})")
            hits.append("lossStop")
        if risk.has_trailing_stop:
            out += self._trailing()
            hits.append("trailStop")
        if risk.take_profit_pct is not None:
            level = text.number(risk.take_profit_pct)
            out.append(f"bool profitStop = close >= strategy.position_avg_price * (1 + {level})")
            hits.append("profitStop")
        out.append(f"bool stopped = holding and {_joined(hits, 'or')[0]}")
        return out

    def _trailing(self) -> list[str]:
        risk, period = self.spec.risk, self.spec.risk.trailing_stop_period
        out = [
            "// The trailing stop sits below the best close since the buy and never moves down.",
        ]
        widths: list[str] = []
        if risk.trailing_stop_vol_multiple is not None:
            multiple = text.number(risk.trailing_stop_vol_multiple)
            out += [
                f"float YEAR = {self._candles_per_year()}  // candles in a year",
                f"float moves = stonksSpread(math.log(close / close[1]), {period})",
                f"float swingWidth = {multiple} * moves * math.sqrt(YEAR) * close",
            ]
            widths.append("swingWidth")
        if risk.trailing_stop_atr_multiple is not None:
            multiple = text.number(risk.trailing_stop_atr_multiple)
            out.append(f"float rangeWidth = {multiple} * ta.sma(ta.tr(true), {period})")
            widths.append("rangeWidth")
        width = widths[0] if len(widths) == 1 else f"math.min({', '.join(widths)})"
        out += [
            f"float stopWidth = bar_index >= {period} ? {width} : na",
            "var float best = na",
            "var float trail = na",
            "if holding and nz(strategy.position_size[1]) <= 0",
            "    best := strategy.position_avg_price",
            "    trail := na",
            "if holding",
            "    best := math.max(best, close)",
            "    if not na(stopWidth)",
            "        trail := math.max(nz(trail), best - stopWidth)",
            "bool trailStop = close <= trail",
        ]
        return out

    def _candles_per_year(self) -> str:
        classes = set(self.spec.universe.asset_classes)
        rates = {c: calendar_for(c).periods_per_year(self.interval) for c in sorted(classes)}
        if len(set(rates.values())) == 1:
            return text.number(next(iter(rates.values())))
        other = next(rate for name, rate in rates.items() if name != "crypto")
        return f'syminfo.type == "crypto" ? {text.number(rates["crypto"])} : {text.number(other)}'

    def _orders(self) -> list[str]:
        spec = self.spec
        why = []
        if spec.exit is not None:
            why.append(("ready and sellRule", "Sell rule"))
        if spec.exit_when_entry_false:
            why.append(("not wanted", "Buy rule ended"))
        out = ["// The orders. A market order made at the close fills at the next open."]
        if spec.risk.has_price_exit:
            out += ["if stopped", '    strategy.close("Long", comment = "Stop")']
        for i, (test, label) in enumerate(why):
            word = "if" if i == 0 and not spec.risk.has_price_exit else "else if"
            out += [
                f"{word} holding and {test}",
                f'    strategy.close("Long", comment = {text.string(label)})',
            ]
        out += ["if not holding and wanted", '    strategy.entry("Long", strategy.long)']
        return out

    def _plots(self) -> list[str]:
        out = [
            "// Averages and channels are drawn on the chart. Every measure is in the Data Window,",
            "// so you can compare it with the value Stonks shows for the same day.",
        ]
        drawn = 0
        for ind in self.used:
            if isinstance(ind, CloseIndicator | VolumeIndicator):
                continue  # the chart shows these itself
            title = text.string(ind.id)
            if self.forms[ind.id].on_price:
                color = _COLORS[drawn % len(_COLORS)]
                out.append(f"plot(now_{ind.id}, {title}, color = color.{color})")
                drawn += 1
            else:
                out.append(f"plot(now_{ind.id}, {title}, display = display.data_window)")
        if self.spec.risk.has_trailing_stop:
            out.append(
                'plot(holding ? trail : na, "Trailing stop", color = color.red, '
                "style = plot.style_linebr)"
            )
        return out


def _joined(parts: list[str] | list[list[str]], word: str) -> list[str]:
    """``(a and b)``, on several lines when it is long. Inside parentheses a
    wrapped line may have any indent."""
    blocks = [[p] if isinstance(p, str) else p for p in parts]
    if len(blocks) == 1:
        return blocks[0]
    one = f"({f' {word} '.join(b[0] for b in blocks)})"
    if all(len(b) == 1 for b in blocks) and len(one) <= _LINE - 20:
        return [one]
    lines = ["("]
    for i, block in enumerate(blocks):
        tail = f" {word}" if i < len(blocks) - 1 else ")"
        lines += [f"  {line}" for line in block[:-1]] + [f"  {block[-1]}{tail}"]
    return lines


def _assign(target: str, lines: list[str]) -> list[str]:
    return [f"{target} = {lines[0]}", *(f"     {line}" for line in lines[1:])]
