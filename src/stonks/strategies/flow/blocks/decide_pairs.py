"""Two stocks traded against each other (REQ-FLOW-BLOCK-11)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any, ClassVar

from pydantic import Field

from stonks.strategies.flow.base import (
    Block,
    BlockSettings,
    Input,
    Lane,
    Node,
    RulesDraft,
    Setting,
    SettingProblem,
)
from stonks.strategies.flow.document import FlowBlock
from stonks.strategies.flow.questions import HOW_MANY
from stonks.strategies.flow.types import FlowType
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.spec import MAX_PERIOD


def _than(gap: str, op: str, value: float) -> dict[str, Any]:
    return {
        "type": "compare",
        "left": {"type": "indicator", "id": gap},
        "op": op,
        "right": {"type": "constant", "value": value},
    }


class DecidePairs(Block):
    """The gap of a pair is how far one stock moved from its own average less
    how far the other did. It is a measure of each stock and a score of the two
    (``gap``), so the rules run on the one engine every strategy uses."""

    kind = "decide.pairs"
    lane: ClassVar[Lane] = "decide"
    question = HOW_MANY
    place = 60
    name = Words("Pairs", "Ζευγάρια")
    trade_name = Words("Pairs trading", "Συναλλαγές ζευγαριών")
    sentence = Words(
        "Buys the cheaper of two stocks that usually move together, and sells once they are close "
        "again.",
        "Αγοράζει τον φθηνότερο από δύο τίτλους που συνήθως κινούνται μαζί, και πουλά όταν "
        "έρθουν πάλι κοντά.",
    )
    subject = Words("This pair", "Αυτό το ζευγάρι")
    outputs: ClassVar[tuple[FlowType, ...]] = ("picks",)
    inputs: ClassVar[tuple[Input, ...]] = (
        Input(
            "names",
            "names",
            Words("The two stocks", "Οι δύο τίτλοι"),
            Words("The pair", "Το ζευγάρι"),
        ),
    )
    reads = ("bars", "splits", "dividends")

    class Settings(BlockSettings):
        length: int = Field(default=60, ge=5, le=MAX_PERIOD)
        open_at: float = Field(default=0.08, gt=0.0, le=1.0)
        close_at: float = Field(default=0.01, ge=0.0, le=1.0)
        give_up_at: float | None = Field(default=None, gt=0.0, le=5.0)
        also_short: bool = False

    settings: ClassVar[Mapping[str, Setting]] = {
        "length": Setting(
            Words("Compare with the average of", "Σύγκριση με τον μέσο όρο των"),
            Words(
                "How many candles of both stocks it looks back over.",
                "Πόσα κεριά πίσω κοιτάζει και στους δύο τίτλους.",
            ),
            unit="candles",
        ),
        "open_at": Setting(
            Words("Buy when one falls behind by", "Αγορά όταν ο ένας μείνει πίσω κατά"),
            Words(
                "How much further one stock fell from its average than the other.",
                "Πόσο περισσότερο έπεσε ο ένας τίτλος από τον μέσο όρο του σε σχέση με τον άλλον.",
            ),
            unit="share",
        ),
        "close_at": Setting(
            Words("Sell when the gap is under", "Πώληση όταν η διαφορά πέσει κάτω από"),
            unit="share",
        ),
        "give_up_at": Setting(
            Words("Give up when the gap grows to", "Εγκατάλειψη όταν η διαφορά φτάσει"),
            Words(
                "Two stocks can part for good. Leave it empty to wait.",
                "Δύο τίτλοι μπορεί να χωρίσουν για πάντα. Αφήστε το κενό για αναμονή.",
            ),
            unit="share",
        ),
        "also_short": Setting(
            Words("Sell the dearer one short", "Ανοιχτή πώληση του ακριβότερου"),
            Words(
                "Only in a portfolio that allows shorts. Elsewhere the bought half trades alone.",
                "Μόνο σε χαρτοφυλάκιο που επιτρέπει ανοιχτές πωλήσεις. Αλλού το μισό της αγοράς "
                "γίνεται μόνο του.",
            ),
        ),
    }

    def problems(
        self, settings: Mapping[str, Any], inputs: Mapping[str, str]
    ) -> Iterator[SettingProblem]:
        opens, closes = settings.get("open_at", 0.08), settings.get("close_at", 0.01)
        gives_up = settings.get("give_up_at")
        numbers = [v for v in (opens, closes, gives_up) if v is not None]
        if not all(isinstance(v, int | float) and not isinstance(v, bool) for v in numbers):
            return  # the settings model says so
        if closes >= opens:
            yield SettingProblem(
                "close_at",
                Words(
                    "The gap to sell at must be smaller than the gap to buy at.",
                    "Η διαφορά για πώληση πρέπει να είναι μικρότερη από τη διαφορά για αγορά.",
                ),
                Words("Sell at a smaller gap.", "Βάλτε μικρότερη διαφορά για πώληση."),
            )
        if gives_up is not None and gives_up <= opens:
            yield SettingProblem(
                "give_up_at",
                Words(
                    "It would give up the moment it buys.",
                    "Θα εγκατέλειπε τη στιγμή που αγοράζει.",
                ),
                Words("Give up at a larger gap.", "Βάλτε μεγαλύτερη διαφορά για εγκατάλειψη."),
            )

    def problems_behind(
        self, settings: Mapping[str, Any], sources: Mapping[str, FlowBlock]
    ) -> Iterator[SettingProblem]:
        names = sources.get("names")
        if names is None:
            return
        tickers = names.set.get("tickers")
        if names.kind != "names.typed" or not isinstance(tickers, list) or len(set(tickers)) != 2:
            yield SettingProblem(
                "in.names",
                Words(
                    "A pair needs a list of exactly two stocks.",
                    "Ένα ζευγάρι χρειάζεται μια λίστα με ακριβώς δύο τίτλους.",
                ),
                Words(
                    "Connect “Stocks you type” with two stocks.",
                    "Συνδέστε το «Τίτλοι που γράφετε» με δύο τίτλους.",
                ),
            )

    def into_rules(self, node: Node, rules: RulesDraft) -> bool:
        s = node.settings
        move, gap = f"{node.id[:26]}_move", f"{node.id[:26]}_gap"
        rules.indicators += [
            {
                "id": move,
                "kind": "formula",
                "expression": f"Log($close) - Mean(Log($close), {s.length})",
            },
            {"id": gap, "kind": "score", "of": move, "how": "gap"},
        ]
        rules.entry = _than(gap, "<", -s.open_at)
        rules.exit = _than(gap, ">", -s.close_at)
        if s.give_up_at is not None:
            rules.exit = {
                "type": "any",
                "conditions": [rules.exit, _than(gap, "<", -s.give_up_at)],
            }
        rules.rank = {"by": gap, "order": "asc"}
        rules.sizing |= {"max_positions": 1}
        rules.pair = {"short": s.also_short}
        return True


def pair_settings(spec: Mapping[str, Any]) -> dict[str, Any] | None:
    """The settings that compile to the pair of ``spec``, or ``None`` when no
    settings say exactly these rules."""
    try:
        indicators = {i["id"]: i for i in spec["indicators"]}
        gap = indicators[spec["rank"]["by"]]
        text = str(indicators[gap["of"]]["expression"])
        leaves = spec["exit"]
        found = {
            "length": int(text.rsplit(",", 1)[1].strip(" )")),
            "open_at": -spec["entry"]["right"]["value"],
            "also_short": bool(spec["pair"]["short"]),
        }
        if leaves["type"] == "any":
            leaves, gives_up = leaves["conditions"]
            found["give_up_at"] = -gives_up["right"]["value"]
        found["close_at"] = -leaves["right"]["value"] or 0.0
        return found
    except (KeyError, IndexError, TypeError, ValueError):
        return None
