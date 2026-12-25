"""The made-up content of the sample tour: one trading day, three
strategies and one lab result. Prices come from the demo book, so the
pages agree with each other. Nothing here is read from a lake or a state
database."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from stonks.accounts.demo import DemoBook, build_demo

#: The tour always shows the same sample book.
TOUR_SEED = 1


@dataclass(frozen=True)
class TapeRow:
    time: str
    event: str  # a key in the words table
    side: str | None  # "buy", "sell" or None
    ticker: str | None
    quantity: float | None
    price: float | None


@dataclass(frozen=True)
class SampleStrategy:
    name: str  # a key in the words table
    status: str  # "shadow", "active" or "retired"
    summary: str  # a key in the words table
    sharpe: float
    max_drop: float
    paper_days: int


@dataclass(frozen=True)
class SampleCheck:
    name: str  # a key in the words table
    passed: bool
    figure: str


@dataclass(frozen=True)
class SampleLab:
    strategy: str  # a key in the words table
    start: date
    end: date
    trials: int
    checks: tuple[SampleCheck, ...]


@dataclass(frozen=True)
class TourSample:
    book: DemoBook
    tape: tuple[TapeRow, ...]
    strategies: tuple[SampleStrategy, ...]
    lab: SampleLab


def build_sample(as_of: date) -> TourSample:
    """The whole sample for a tour marked on ``as_of``. Pure."""
    book = build_demo(seed=TOUR_SEED, as_of=as_of)
    price = {p.ticker: p.price for p in book.positions}
    first, second, third = (p.ticker for p in book.positions[:3])
    tape = (
        TapeRow("09:00", "tape_prices", None, None, None, None),
        TapeRow("09:05", "tape_signals", None, None, None, None),
        TapeRow("09:10", "tape_checks", None, None, None, None),
        TapeRow("15:30", "tape_filled", "buy", first, 12, price[first]),
        TapeRow("15:30", "tape_filled", "sell", second, 8, price[second]),
        TapeRow("15:31", "tape_skipped", "buy", third, None, None),
        TapeRow("22:15", "tape_summary", None, None, None, None),
    )
    strategies = (
        SampleStrategy("strat_momentum", "active", "strat_momentum_about", 0.91, -0.142, 20),
        SampleStrategy("strat_quality", "shadow", "strat_quality_about", 0.64, -0.118, 9),
        SampleStrategy("strat_dip", "retired", "strat_dip_about", 0.12, -0.271, 20),
    )
    lab = SampleLab(
        strategy="strat_quality",
        start=date(as_of.year - 6, 1, 1),
        end=date(as_of.year - 1, 12, 31),
        trials=48,
        checks=(
            SampleCheck("check_costs", True, "0.74"),
            SampleCheck("check_lockbox", True, "0.69"),
            SampleCheck("check_luck", True, "0.97"),
            SampleCheck("check_overfit", True, "0.21"),
            SampleCheck("check_regimes", False, "2 / 3"),
        ),
    )
    return TourSample(book=book, tape=tape, strategies=strategies, lab=lab)
