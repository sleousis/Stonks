"""The shared part of every Measure block: prices in, one number out."""

from __future__ import annotations

from typing import Any, ClassVar

from pydantic import Field

from stonks.strategies.flow.base import Block, BlockSettings, DataTable, Input, Lane, Setting
from stonks.strategies.flow.questions import COMPANY
from stonks.strategies.flow.types import FlowType
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.longer import Longer
from stonks.strategies.rules.spec import MAX_PERIOD, PriceField

PRICES = Input(
    "prices",
    "prices",
    Words("Prices of", "Τιμές από"),
    Words("This measure", "Αυτή η μέτρηση"),
)

LENGTH = Setting(
    Words("Length", "Διάρκεια"),
    Words("How many candles it looks back over.", "Πόσα κεριά πίσω κοιτάζει."),
    unit="candles",
    can_try=True,
)

SOURCE = Setting(
    Words("Worked out from", "Υπολογίζεται από"),
    Words("The part of each candle it reads.", "Το μέρος κάθε κεριού που διαβάζει."),
    choices={
        "open": Words("The opening price", "Η τιμή ανοίγματος"),
        "high": Words("The highest price", "Η υψηλότερη τιμή"),
        "low": Words("The lowest price", "Η χαμηλότερη τιμή"),
        "close": Words("The closing price", "Η τιμή κλεισίματος"),
        "volume": Words("The shares traded", "Οι μετοχές που άλλαξαν χέρια"),
    },
)


EVERY = Setting(
    Words("Reads", "Διαβάζει"),
    Words(
        "Weekly and monthly candles count once the week or month has ended.",
        "Τα εβδομαδιαία και μηνιαία κεριά μετρούν αφού τελειώσει η εβδομάδα ή ο μήνας.",
    ),
    choices={
        "1w": Words("Weekly candles", "Εβδομαδιαία κεριά"),
        "1mo": Words("Monthly candles", "Μηνιαία κεριά"),
    },
)


class PriceSettings(BlockSettings):
    """Settings of a measure on bars. ``every`` left out reads the candles
    the strategy decides on (REQ-FLOW-BLOCK-5)."""

    every: Longer | None = Field(default=None, exclude_if=lambda v: v is None)


class Measure(Block):
    """Subclass with words and settings. ``kind`` is ``measure.<indicator>``,
    and the settings have the names the version 1 indicator uses."""

    #: The indicator of the rules it runs as. A new version of the maths is a
    #: new indicator with a name of its own, so rules always say which one.
    rule_kind: ClassVar[str | None] = None

    lane: ClassVar[Lane] = "measure"
    inputs: ClassVar[tuple[Input, ...]] = (PRICES,)
    outputs: ClassVar[tuple[FlowType, ...]] = ("number",)
    #: Prices, adjusted for splits and dividends as of each bar.
    reads: ClassVar[tuple[DataTable, ...]] = ("bars", "splits", "dividends")
    Settings: ClassVar[type[BlockSettings]] = PriceSettings

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if "every" in cls.Settings.model_fields and "every" not in cls.settings:
            cls.settings = {**cls.settings, "every": EVERY}

    def indicator(self, settings: Any) -> dict[str, Any] | None:
        return {"kind": self.reads_as(), **settings.model_dump()}

    @classmethod
    def reads_as(cls) -> str:
        return cls.rule_kind or cls.kind.removeprefix("measure.")


class WithPeriod(PriceSettings):
    period: int = Field(default=20, ge=1, le=MAX_PERIOD)


class WithSource(WithPeriod):
    source: PriceField = "close"


class CompanyFigure(Measure):
    """A figure from a company's reports, as known on the day (P12)."""

    question = COMPANY
    Settings: ClassVar[type[BlockSettings]] = BlockSettings
    only_for: ClassVar[str | None] = "equity"
    #: The reports as known on the day, and the close for the market cap.
    reads: ClassVar[tuple[DataTable, ...]] = ("statements", "bars", "splits")
