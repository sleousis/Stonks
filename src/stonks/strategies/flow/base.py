"""What a block is.

A block module brings everything about its block: its words in English and
Greek, its types, its settings and bounds, its own checks, and how it reads
as a version 1 rule spec (REQ-FLOW-BLOCK-1, REQ-FLOW-LANG-1).
"""

from __future__ import annotations

from abc import ABC
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from dataclasses import field as default
from datetime import date
from typing import TYPE_CHECKING, Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict

from stonks.strategies.flow.questions import Question
from stonks.strategies.flow.types import FlowType
from stonks.strategies.flow.words import Words

if TYPE_CHECKING:
    from stonks.strategies.flow.document import FlowBlock

Lane = Literal["choose_from", "measure", "decide", "how_much", "holdings"]

LANE_WORDS: dict[Lane, Words] = {
    "choose_from": Words("Choose from", "Επιλογή από"),
    "measure": Words("Measure", "Μέτρηση"),
    "decide": Words("Decide", "Απόφαση"),
    "how_much": Words("How much", "Πόσα"),
    "holdings": Words("Holdings", "Θέσεις"),
}

#: What a setting counts, so a client can write "14 days" or "8%".
Unit = Literal["candles", "share", "names", "times"]


class BlockSettings(BaseModel):
    """Base of every block's settings. Bounds are declared once, here in the
    block, and the catalogue reads them from the schema."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


@dataclass(frozen=True)
class Setting:
    """How one setting reads."""

    label: Words
    help: Words | None = None
    unit: Unit | None = None
    choices: Mapping[str, Words] = default(default_factory=dict)
    #: The server writes it. An edit cannot.
    stamped: bool = False
    #: The lab may try a range of values of it, or of the numbers in its
    #: conditions (REQ-STRAT-STUDIO-20).
    can_try: bool = False


@dataclass(frozen=True)
class Input:
    """One thing a block reads. ``subject`` opens a sentence about it:
    "**Buy** needs a yes or no"."""

    name: str
    takes: FlowType
    label: Words
    subject: Words
    required: bool = True
    #: Kinds people most often connect here, first the likeliest.
    likely: tuple[str, ...] = ()


@dataclass(frozen=True)
class SettingProblem:
    """A problem a block found in its own settings."""

    field: str
    message: Words
    fix: Words
    #: New values that would repair it.
    set: Mapping[str, Any] = default(default_factory=dict)
    weight: Literal["refused", "unfinished"] = "unfinished"
    #: The input whose block takes :attr:`set`, instead of this one.
    on: str = ""


@dataclass(frozen=True)
class Node:
    """A checked block inside a document, with the blocks that feed it."""

    id: str
    block: Block
    settings: Any
    inputs: Mapping[str, Node]


@dataclass
class RulesDraft:
    """A version 1 rule spec while the blocks fill it in."""

    universe: dict[str, Any] = default(default_factory=dict)
    entry: dict[str, Any] | None = None
    exit: dict[str, Any] | None = None
    exit_when_entry_false: bool = False
    rank: dict[str, Any] = default(default_factory=dict)
    sizing: dict[str, Any] = default(default_factory=dict)
    risk: dict[str, Any] = default(default_factory=dict)
    #: The market filter on new buys (REQ-STRAT-STUDIO-21), or none.
    regime: dict[str, Any] | None = None
    #: The share of names that must say yes before any new buy.
    breadth: dict[str, Any] | None = None
    #: How often the rules decide.
    schedule: str | None = None
    #: Trades two stocks against each other (REQ-FLOW-BLOCK-11), or none.
    pair: dict[str, Any] | None = None
    #: Measures a block brings with it, not drawn as blocks of their own.
    indicators: list[dict[str, Any]] = default(default_factory=list)


#: The tables a block may read beside its inputs (REQ-FLOW-TIME-2). The
#: build tests cut off and scramble every one a block declares.
DataTable = Literal["bars", "splits", "dividends", "statements", "macro", "membership"]


class Block(ABC):
    """One kind of block. Subclass it in a module of
    :mod:`stonks.strategies.flow.blocks`."""

    kind: ClassVar[str]
    #: Goes up whenever the same settings would compute something else
    #: (REQ-FLOW-VER-4). The class before the change stays, marked
    #: ``superseded`` and named in :attr:`earlier` of the newest one, so a
    #: strategy already built keeps what it was built on.
    version: ClassVar[int] = 1
    superseded: ClassVar[bool] = False
    #: The versions before this one, newest first.
    earlier: ClassVar[tuple[type[Block], ...]] = ()
    #: What this version does differently, for the offer to move to it.
    changed: ClassVar[Words | None] = None
    lane: ClassVar[Lane]
    question: ClassVar[Question]
    #: Order inside its question.
    place: ClassVar[int] = 50
    #: The plain name, the name traders use, and one sentence.
    name: ClassVar[Words]
    trade_name: ClassVar[Words]
    sentence: ClassVar[Words]
    #: Opens a sentence about its result: "**The average price** is a number".
    subject: ClassVar[Words]
    outputs: ClassVar[tuple[FlowType, ...]]
    inputs: ClassVar[tuple[Input, ...]] = ()
    #: Takes any number of inputs of this type, each under a name of its own.
    named_inputs: ClassVar[FlowType | None] = None
    Settings: ClassVar[type[BlockSettings]] = BlockSettings
    settings: ClassVar[Mapping[str, Setting]] = {}
    #: In the Add list. A block kept only to open older rules is not.
    offered: ClassVar[bool] = True
    #: Another kind with the same maths, for the meaning.
    same_as: ClassVar[str | None] = None
    #: A limit people often use, offered with a new condition on its number.
    usual_limit: ClassVar[tuple[str, float] | None] = None
    #: The one asset class it has values for, or ``None`` for all.
    only_for: ClassVar[str | None] = None
    #: Offers the block where it would help. Default: ``Add “<name>”.``
    offer_words: ClassVar[Words | None] = None
    #: Said beside the block and its results, with the date it was stamped.
    hindsight: ClassVar[Words | None] = None
    #: The tables it reads. A block that reads only its inputs reads none.
    reads: ClassVar[tuple[DataTable, ...]] = ()
    #: Settings a new block starts with, when its defaults say nothing yet.
    start: ClassVar[Mapping[str, Any]] = {}
    #: The kinds :attr:`named_inputs` most often take.
    likely: ClassVar[tuple[str, ...]] = ()

    def input(self, name: str) -> Input | None:
        """The input called ``name``, declared or (for a block that takes
        any number of them) made up for that name."""
        declared = next((i for i in self.inputs if i.name == name), None)
        if declared is not None or self.named_inputs is None:
            return declared
        return Input(
            name, self.named_inputs, self.name, self.subject, required=False, likely=self.likely
        )

    @property
    def offer(self) -> Words:
        if self.offer_words is not None:
            return self.offer_words
        return Words(f"Add “{self.name.en}”.", f"Προσθέστε «{self.name.el}».")

    def settings_between(self, name: str, source: Block) -> dict[str, Any]:
        """Settings to start with when the block goes between ``source``
        (read through the input ``name``) and the block that refused it."""
        return {}

    @property
    def stamped(self) -> frozenset[str]:
        return frozenset(name for name, s in self.settings.items() if s.stamped)

    def stamp(
        self, settings: Mapping[str, Any], before: Mapping[str, Any] | None, today: str
    ) -> dict[str, Any]:
        """The values of the stamped settings after a change."""
        return {}

    def settings_from(self, settings: Mapping[str, Any], version: int) -> dict[str, Any]:
        """The settings of an earlier version, as this one names them."""
        return dict(settings)

    def offers(self, setting: str, choice: str) -> bool:
        """Whether this machine can use the choice. The others stay readable."""
        return True

    def known_until(self, settings: Mapping[str, Any]) -> date | None:
        """The last day a trained model behind the block may already know."""
        return None

    def problems(
        self, settings: Mapping[str, Any], inputs: Mapping[str, str]
    ) -> Iterator[SettingProblem]:
        """Checks the settings model cannot express. Both mappings are raw."""
        yield from ()

    def problems_behind(
        self, settings: Mapping[str, Any], sources: Mapping[str, FlowBlock]
    ) -> Iterator[SettingProblem]:
        """Checks of the blocks connected to this one, by input, as written."""
        yield from ()

    def meaning(self, settings: Mapping[str, Any], inputs: Mapping[str, str]) -> Any:
        """What the block does, as plain data. ``inputs`` maps each input to
        the digest of the block behind it, so block ids never count."""
        return {"set": dict(settings), "in": dict(inputs)}

    # ---- version 1 rules (until the block engine exists, REQ-FLOW-DOC-7) -----

    def indicator(self, settings: Any) -> dict[str, Any] | None:
        """This block as a version 1 indicator without its id, or ``None``."""
        return None

    def indicator_of(self, node: Node) -> dict[str, Any] | None:
        """:meth:`indicator`, for a block that reads another number too."""
        return self.indicator(node.settings)

    def condition(self, node: Node) -> dict[str, Any] | None:
        """This block as a version 1 condition, or ``None``."""
        return None

    def into_rules(self, node: Node, rules: RulesDraft) -> bool:
        """Fill in this block's part of the rules. ``False`` when version 1
        has nothing like it."""
        return False
