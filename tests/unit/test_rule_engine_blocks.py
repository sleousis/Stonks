"""The parts of a rule spec the block engine added: formulas, scores across
names, longer candles, a rhythm, a share of names and a stored universe
(REQ-FLOW-BLOCK-2 to -6, -19). Each says what a test and the trading run do.
"""

from __future__ import annotations

import math
from datetime import date, datetime
from typing import Any

import numpy as np
import pandas as pd
import pytest

from stonks.core.entries import PositionEntry
from stonks.core.interval import Interval
from stonks.core.types import Portfolio
from stonks.factors.expression import ExpressionError
from stonks.strategies.rule_based import RULE_SCORE_CAP, RuleStrategy
from stonks.strategies.rules.formula import bars_needed, formula_node, formula_values
from stonks.strategies.rules.longer import closed_candles, period_ids
from stonks.strategies.rules.meaning import meaning_hash
from stonks.strategies.rules.rhythm import decides_on
from stonks.strategies.rules.sample import SampleLake
from stonks.strategies.rules.score import score_day
from stonks.strategies.rules.spec import RuleSpecError, validate_spec


def _cmp(left: Any, op: str, right: Any) -> dict[str, Any]:
    def side(v: Any) -> dict[str, Any]:
        if isinstance(v, str):
            return {"type": "indicator", "id": v}
        return {"type": "constant", "value": v}

    return {"type": "compare", "left": side(left), "op": op, "right": side(right)}


def _spec(**parts: Any) -> dict[str, Any]:
    return {
        "version": 1,
        "indicators": [{"id": "close", "kind": "close"}],
        "entry": _cmp("close", ">", 0),
        "rank": {"by": "close"},
        "sizing": {"max_positions": 10},
        **parts,
    }


def _frame(closes: list[float], start: str = "2026-01-05") -> pd.DataFrame:
    c = np.asarray(closes, dtype=float)
    return pd.DataFrame(
        {
            "timestamp": pd.bdate_range(start, periods=len(c)),
            "open": c,
            "high": c,
            "low": c,
            "close": c,
            "adj_close": c,
            "volume": np.full(len(c), 1000.0),
        }
    )


class _Lake(SampleLake):
    """A sample lake with the names traded and the members of each day."""

    def __init__(self, frames: Any, members: dict[str, tuple[date, date]] | None = None) -> None:
        super().__init__(frames)
        self.traded = frozenset(frames)
        self._members = members or {}

    def members_as_of(self, universe_id: str, day: date) -> list[str]:
        assert universe_id == "LIST"
        return [t for t, (first, out) in self._members.items() if first <= day < out]


def _day(frame: pd.DataFrame, i: int) -> datetime:
    return frame["timestamp"].iloc[i].to_pydatetime()


def _picks(s: RuleStrategy, lake: _Lake, at: datetime) -> list[tuple[float, str]]:
    found = [(s.estimate_return(t, at, lake), t) for t in sorted(lake.traded)]
    return [(score, t) for score, t in found if score is not None]


def _orders(s: RuleStrategy, lake: _Lake, at: datetime, book: Portfolio) -> set[tuple[str, str]]:
    prices = {t: float(lake.get_bars(t, "1d", at, at)["close"].iloc[-1]) for t in lake.traded}
    return {(o.side, o.ticker) for o in s.decide(_picks(s, lake, at), book, prices, at)}


# ---- formulas (REQ-FLOW-BLOCK-2) ---------------------------------------------------


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("Ref($close, -1)", "future"),
        ("$close + $volume", ""),
        ("CSRank($close)", "Score"),
        ("1 + 1", "no prices"),
        ("$nothing", "nothing"),
        ("Ref($close, 5000)", ""),
    ],
)
def test_a_formula_is_refused_in_the_factor_librarys_own_words(text: str, said: str) -> None:
    with pytest.raises(ExpressionError) as refused:
        formula_node(text)
    assert said in str(refused.value)
    with pytest.raises(RuleSpecError):
        validate_spec(
            _spec(
                indicators=[{"id": "f", "kind": "formula", "expression": text}],
                entry=_cmp("f", ">", 0),
                rank={"by": "f"},
            )
        )


def test_a_formula_gives_the_number_the_arithmetic_gives() -> None:
    closes = np.exp(np.cumsum(np.random.default_rng(1).normal(0, 0.02, 60))) * 50
    text = "$close / Mean($close, 20) - 1"
    assert bars_needed(text) == 20
    got = formula_values(text, {"close": closes[None, :]}, last=1)[0, 0]
    assert got == pytest.approx(closes[-1] / closes[-20:].mean() - 1, rel=1e-12)
    short = formula_values(text, {"close": closes[None, :19]}, last=1)[0, 0]
    assert math.isnan(short)


# ---- scores (REQ-FLOW-BLOCK-3) -------------------------------------------------------


def test_a_score_skips_unknown_values_and_moves_nobody_elses() -> None:
    known = {"A": 1.0, "B": 2.0, "C": 4.0}
    assert score_day(known, "place") == {"A": 1 / 3, "B": 2 / 3, "C": 1.0}
    assert score_day({**known, "D": math.nan}, "place") == score_day(known, "place")
    far = score_day(known, "distance")
    assert far["A"] < 0 < far["C"]
    assert sum(far.values()) == pytest.approx(0)
    # one name has nobody to compare with
    assert math.isnan(score_day({"A": 3.0}, "distance").get("A", math.nan))


def test_a_rule_buys_the_names_that_score_best_of_the_day() -> None:
    frames = {t: _frame([p] * 10) for t, p in {"A": 10.0, "B": 20.0, "C": 30.0, "D": 40.0}.items()}
    lake = _Lake(frames)
    s = RuleStrategy(
        {
            "spec": _spec(
                indicators=[
                    {"id": "close", "kind": "close"},
                    {"id": "score", "kind": "score", "of": "close", "how": "place"},
                ],
                entry=_cmp("score", ">", 0.5),
                rank={"by": "score"},
            )
        }
    )
    picks = _picks(s, lake, _day(frames["A"], 8))
    assert {t for _, t in picks} == {"C", "D"}
    assert max(picks)[1] == "D"
    assert all(0 < score < RULE_SCORE_CAP for score, _ in picks)


def test_a_score_of_a_score_is_refused() -> None:
    with pytest.raises(RuleSpecError):
        validate_spec(
            _spec(
                indicators=[
                    {"id": "close", "kind": "close"},
                    {"id": "a", "kind": "score", "of": "close"},
                    {"id": "b", "kind": "score", "of": "a"},
                ]
            )
        )


# ---- longer candles (REQ-FLOW-BLOCK-5) -----------------------------------------------


def test_only_closed_weeks_are_read() -> None:
    frame = _frame([float(i) for i in range(1, 16)])  # three weeks from Monday
    stamps = frame["timestamp"].to_numpy(dtype="datetime64[us]")
    closes = frame["close"].to_numpy()

    def weeks(upto: int) -> list[float]:
        found = closed_candles(period_ids(stamps[:upto], "1w"), {"close": closes[:upto]}, 1)
        return [] if found is None else found["close"].tolist()

    assert weeks(5) == []  # the first Friday: its own week is still open
    assert weeks(6) == [5.0]
    assert weeks(10) == [5.0]
    assert weeks(11) == [10.0]


def test_a_weekly_average_does_not_move_inside_the_week() -> None:
    frame = _frame([10.0] * 5 + [20.0] * 5 + [99.0, 1.0, 50.0, 7.0, 3.0])
    lake = _Lake({"A": frame})
    spec = _spec(
        indicators=[
            {"id": "close", "kind": "close"},
            {"id": "avg", "kind": "sma", "period": 2, "every": "1w"},
        ],
        entry=_cmp("avg", "<", 15.5),
    )
    s = RuleStrategy({"spec": spec})
    assert all(s.estimate_return("A", _day(frame, i), lake) is not None for i in range(10, 15))


# ---- the rhythm (REQ-FLOW-BLOCK-6) ---------------------------------------------------


def test_the_week_ends_on_thursday_when_friday_is_closed() -> None:
    daily = Interval.parse("1d")

    def week(day: str) -> bool:
        return decides_on("week", "AAPL.US", "equity", datetime.fromisoformat(day), daily)

    assert week("2026-04-02")  # Good Friday is the next day
    assert not week("2026-04-01")
    assert week("2026-04-10") and not week("2026-04-09")
    assert decides_on("month", "AAPL.US", "equity", datetime(2026, 4, 30), daily)
    assert not decides_on("month", "AAPL.US", "equity", datetime(2026, 4, 29), daily)


def test_a_monthly_rule_waits_and_its_stop_does_not() -> None:
    frame = _frame([100.0] * 10 + [80.0] * 20)
    lake = _Lake({"A.US": frame})
    s = RuleStrategy({"spec": _spec(schedule="month", risk={"stop_loss_pct": 0.1})})
    empty = Portfolio(cash=1000.0, positions={}, entries={})
    assert _orders(s, lake, _day(frame, 5), empty) == set()
    assert _orders(s, lake, datetime(2026, 1, 30), empty) == {("buy", "A.US")}
    held = Portfolio(
        cash=0.0,
        positions={"A.US": 1.0},
        entries={"A.US": PositionEntry(price=100.0, opened_at=_day(frame, 3), unit=1.0)},
    )
    assert _orders(s, lake, _day(frame, 12), held) == {("sell", "A.US")}


# ---- the share of names (REQ-FLOW-BLOCK-4, REQ-FLOW-WIRE-3) ------------------------------


def test_too_few_names_hold_back_new_buys_and_never_a_sale() -> None:
    frames = {t: _frame([p] * 10) for t, p in {"A": 5.0, "B": 5.0, "C": 50.0}.items()}
    lake = _Lake(frames)
    at = _day(frames["A"], 8)
    spec = _spec(
        breadth={"condition": _cmp("close", ">", 10), "at_least": 0.5}, exit=_cmp("close", "<", 1)
    )
    empty = Portfolio(cash=1000.0, positions={}, entries={})
    assert _orders(RuleStrategy({"spec": spec}), lake, at, empty) == set()
    spec["breadth"]["at_least"] = 0.3
    assert {t for _, t in _orders(RuleStrategy({"spec": spec}), lake, at, empty)} == {"A", "B", "C"}
    selling = {
        **spec,
        "breadth": {"condition": _cmp("close", ">", 10), "at_least": 1.0},
        "entry": _cmp("close", ">", 20),
        "exit": _cmp("close", "<", 10),
    }
    held = Portfolio(cash=0.0, positions={"A": 1.0}, entries={})
    assert _orders(RuleStrategy({"spec": selling}), lake, at, held) == {("sell", "A")}


def _buys(s: RuleStrategy, lake: _Lake, at: datetime) -> set[str]:
    empty = Portfolio(cash=1000.0, positions={}, entries={})
    prices = dict.fromkeys(lake.traded, 10.0)
    return {o.ticker for o in s.decide(_picks(s, lake, at), empty, prices, at)}


@pytest.mark.parametrize("whole", [False, True])
def test_a_name_that_stopped_trading_no_longer_says_yes(
    whole: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its last price stays in the lake for good, and would vote for good."""
    monkeypatch.setattr(RuleStrategy, "use_whole_series", whole)
    frames = {
        "GONE": _frame([20.0] * 10),
        "A": _frame([20.0] * 40),
        "B": _frame([5.0] * 40),
        "C": _frame([5.0] * 40),
    }
    lake = _Lake(frames)
    gate = {"condition": _cmp("close", ">", 10), "at_least": 0.5}
    s = RuleStrategy({"spec": _spec(breadth=gate)})
    assert _buys(s, lake, _day(frames["A"], 9))  # two of four say yes
    for i in (30, 31):  # one of the three that still trade does
        assert _buys(s, lake, _day(frames["A"], i)) == set()


@pytest.mark.parametrize("interval", ["1w", "1mo"])
def test_longer_candles_still_count_between_two_of_them(interval: str) -> None:
    """The last whole month ended up to a month ago. That is no stopped name."""
    freq = {"1w": "W-MON", "1mo": "MS"}[interval]
    frames = {t: _frame([p] * 12) for t, p in (("A", 20.0), ("B", 5.0), ("C", 5.0))}
    for frame in frames.values():
        frame["timestamp"] = pd.date_range("2025-01-01", periods=12, freq=freq)
    lake = _Lake(frames)
    gate = {"condition": _cmp("close", ">", 10), "at_least": 0.5}
    s = RuleStrategy({"spec": _spec(breadth=gate, interval=interval)})
    late = frames["A"]["timestamp"].iloc[-1] + pd.Timedelta(days=12 if interval == "1w" else 40)
    assert _buys(s, lake, late.to_pydatetime()) == set()


# ---- a stored universe (REQ-FLOW-BLOCK-19) -----------------------------------------------


def test_members_of_the_day_are_chosen_from_and_a_leaver_is_sold() -> None:
    frames = {t: _frame([10.0] * 15) for t in ("STAY", "LEFT", "LATE")}
    ever = date(2100, 1, 1)
    out = _day(frames["STAY"], 8).date()
    lake = _Lake(
        frames,
        {
            "STAY": (date(2000, 1, 1), ever),
            "LEFT": (date(2000, 1, 1), out),
            "LATE": (out, ever),
        },
    )
    s = RuleStrategy({"spec": _spec(universe={"asset_classes": ["equity"], "universe_id": "LIST"})})
    assert s.own_universe() == "LIST"
    before, after = _day(frames["STAY"], 5), _day(frames["STAY"], 10)
    assert {t for _, t in _picks(s, lake, before)} == {"STAY", "LEFT"}
    assert {t for _, t in _picks(s, lake, after)} == {"STAY", "LATE"}
    held = Portfolio(
        cash=0.0,
        positions={"LEFT": 1.0},
        entries={"LEFT": PositionEntry(price=10.0, opened_at=before, unit=1.0)},
    )
    assert _orders(s, lake, after, held) == {("sell", "LEFT")}


def test_a_name_another_strategy_bought_is_left_alone() -> None:
    frames = {t: _frame([10.0] * 15) for t in ("STAY", "OTHER")}
    lake = _Lake(frames, {"STAY": (date(2000, 1, 1), date(2100, 1, 1))})
    s = RuleStrategy({"spec": _spec(universe={"asset_classes": ["equity"], "universe_id": "LIST"})})
    at = _day(frames["STAY"], 10)
    held = Portfolio(
        cash=0.0,
        positions={"OTHER": 1.0},
        entries={"OTHER": PositionEntry(price=10.0, opened_at=_day(frames["STAY"], 2), unit=1.0)},
    )
    assert _orders(s, lake, at, held) == set()


# ---- what counts as another strategy ---------------------------------------------------


def test_each_part_changes_the_meaning_and_the_record_does_not() -> None:
    plain = meaning_hash(validate_spec(_spec()))
    for part in (
        {"universe": {"asset_classes": ["equity"], "universe_id": "LIST"}},
        {"breadth": {"condition": _cmp("close", ">", 10), "at_least": 0.5}},
        {"schedule": "month"},
    ):
        assert meaning_hash(validate_spec(_spec(**part))) != plain, part
    record = _spec(blocks={"decide.hold": 1}, off=["decide.market"])
    assert meaning_hash(validate_spec(record)) == plain
    assert "blocks" not in validate_spec(_spec()).model_dump(mode="json")
    assert "off" not in validate_spec(_spec()).model_dump(mode="json")
