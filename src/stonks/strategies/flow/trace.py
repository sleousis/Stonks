"""Why did it buy this? The path to one decision, in words
(REQ-FLOW-TRACE-2, -3, docs/design/visual-studio.md section 11).

Pure: it reads the block values one preview worked out
(:mod:`stonks.strategies.flow.values`) and says, for the stock and day shown,
which blocks led to the decision, in order, each in a sentence with its real
number, and the decision in one sentence: "Bought because RSI was 27.4, under
your limit of 30, and the price was above its 50-day average. It was first of
3 candidates for 2 free places."

"Why did it not buy this?" names the first block that said no or did not
know, or the places that were already full. Over the days shown, a block
that said yes for none of the names is the one that stopped every name.
Only the rows that decided are a reason: a row of "any" that said no beside
one that said yes stopped nothing.

Never a performance figure (P2): numbers here are the values of blocks.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np

from stonks.strategies.flow import conditions
from stonks.strategies.flow.base import Node, RulesDraft
from stonks.strategies.flow.blocks.decide_hold import sign_words
from stonks.strategies.flow.blocks.decide_schedule import RHYTHM_WORDS
from stonks.strategies.flow.words import Words, listed

Decision = Literal["bought", "held", "sold", "waiting", "not_bought", "no_price", "not_member"]
Said = Literal["yes", "no", "unknown", "value"]

#: Why a held name was sold, as the holdings replay knows it.
SoldWhy = Literal["rule", "entry_false", "stop_loss", "take_profit", "trail"]

#: Why a name whose buy rule said yes was no candidate: the sell rule said yes
#: too, the number the candidates are ranked by had no value, the market
#: filter held back new buys, or the rules did not decide that day.
Blocked = Literal["sell_rule", "no_rank", "market", "schedule", "no_size"]


@dataclass(frozen=True)
class Day:
    """What the replay knows about the stock shown on the day."""

    decision: Decision
    #: The names that said buy and had a price, best first: bought, then
    #: waiting. Empty when they are not all known (a test of more names than
    #: are shown).
    order: Sequence[str]
    #: Places free before the day's buys, or ``None`` when not known.
    slots: int | None
    sold_why: SoldWhy | None = None
    #: Not bought although the buy rule said yes.
    blocked: Blocked | None = None
    #: The signs of the market filter that held back new buys on the day.
    signs: Sequence[Mapping[str, Any]] = ()
    #: How many names said yes, and how many could say, when too few did.
    share: tuple[int, int] | None = None
    #: A test bought it, but on today's prices and reports the rule says no.
    data_changed: bool = False


@dataclass(frozen=True)
class Pairs:
    """The value of each measure for the stock shown: the bar before the
    day and the day."""

    previous: Mapping[str, float | None]
    current: Mapping[str, float | None]


# ---- words ---------------------------------------------------------------------------

_ORDINALS_EN = (
    "first",
    "second",
    "third",
    "fourth",
    "fifth",
    "sixth",
    "seventh",
    "eighth",
    "ninth",
    "tenth",
)

#: How a row compared, by its operator and whether it held.
_RELATION: dict[tuple[str, bool], Words] = {
    ("<", True): Words("under", "κάτω από"),
    ("<", False): Words("not under", "όχι κάτω από"),
    ("<=", True): Words("at or under", "ίσο ή κάτω από"),
    ("<=", False): Words("over", "πάνω από"),
    (">", True): Words("over", "πάνω από"),
    (">", False): Words("not over", "όχι πάνω από"),
    (">=", True): Words("at or over", "ίσο ή πάνω από"),
    (">=", False): Words("under", "κάτω από"),
    ("crosses_above", True): Words("crossing above", "περνώντας πάνω από"),
    ("crosses_above", False): Words("not crossing above", "χωρίς να περάσει πάνω από"),
    ("crosses_below", True): Words("crossing below", "περνώντας κάτω από"),
    ("crosses_below", False): Words("not crossing below", "χωρίς να περάσει κάτω από"),
}

#: The side a row wants, for "never went under your limit of 30".
_NEVER: dict[str, Words] = {
    "<": Words("under", "κάτω από"),
    "<=": Words("to or under", "ίσο ή κάτω από"),
    ">": Words("over", "πάνω από"),
    ">=": Words("to or over", "ίσο ή πάνω από"),
}

_SAID: dict[str, Words] = {
    "yes": Words("It said yes.", "Είπε ναι."),
    "no": Words("It said no.", "Είπε όχι."),
    "unknown": Words("It could not say yes or no.", "Δεν μπορούσε να πει ναι ή όχι."),
}

_SOLD: dict[str, Words] = {
    "entry_false": Words(
        "Sold because the buy rule stopped being true.",
        "Πουλήθηκε επειδή ο κανόνας αγοράς έπαψε να ισχύει.",
    ),
    "stop_loss": Words(
        "Sold by the stop after a fall of {pct} from the price it paid.",
        "Πουλήθηκε από το stop μετά από πτώση {pct} από την τιμή αγοράς.",
    ),
    "take_profit": Words(
        "Sold after a gain of {pct} from the price it paid.",
        "Πουλήθηκε μετά από κέρδος {pct} από την τιμή αγοράς.",
    ),
    "trail": Words(
        "Sold by the stop that follows the price.",
        "Πουλήθηκε από το stop που ακολουθεί την τιμή.",
    ),
}


def number(value: float) -> Words:
    """A block's number as people read it, in both languages."""
    if not math.isfinite(value):
        return Words("unknown", "άγνωστο")
    size = abs(value)
    if size >= 1000 or value == int(value):
        en = f"{value:,.0f}"
    elif size >= 1 or value == 0:
        en = f"{value:.1f}".removesuffix(".0") if size >= 100 else f"{value:.1f}"
    else:
        en = f"{value:.3g}"
    return Words(en, _greek_number(en))


def apart(a: float, b: float) -> tuple[Words, Words]:
    """The two sides of a comparison, with as many decimals as it takes to
    read apart: "151.2, over the average at 151.2" reads as a mistake."""
    left, right = number(a), number(b)
    if a == b or not (math.isfinite(a) and math.isfinite(b)):
        return left, right
    for digits in range(1, 9):
        if _read(left) != _read(right):
            break
        left, right = _decimals(a, digits), _decimals(b, digits)
    return left, right


def _read(words: Words) -> float:
    return float(words.en.replace(",", ""))


def _decimals(value: float, digits: int) -> Words:
    en = f"{value:,.{digits}f}"
    return Words(en, _greek_number(en))


def _greek_number(en: str) -> str:
    return en.replace(",", "\u0000").replace(".", ",").replace("\u0000", ".")


def _pct(share: float) -> Words:
    text = f"{share * 100:.0f}%" if share * 100 >= 1 else f"{share * 100:.1f}%"
    return Words(text, text.replace(".", ","))


def _lower(words: Words) -> Words:
    """``words`` inside a sentence: "The average" -> "the average", "RSI" stays."""

    def low(text: str) -> str:
        if len(text) > 1 and text[0].isupper() and (text[1].islower() or text[1] == " "):
            return text[0].lower() + text[1:]
        return text

    return Words(low(words.en), low(words.el))


def _ordinal(k: int) -> Words:
    en = _ORDINALS_EN[k - 1] if 1 <= k <= len(_ORDINALS_EN) else f"number {k}"
    return Words(en, f"{k}ος")


def _places(rank: int, of: int, slots: int) -> Words:
    """ "first of 3 candidates for 2 free places"."""
    places = Words(
        "free place" if slots == 1 else "free places",
        "ελεύθερη θέση" if slots == 1 else "ελεύθερες θέσεις",
    )
    if of == 1:
        return Words(
            "the only candidate for {slots} {places}",
            "η μόνη υποψήφια για {slots} {places}",
        ).fill(slots=slots, places=places)
    return Words(
        "{rank} of {of} candidates for {slots} {places}",
        "{rank} από {of} υποψήφιους για {slots} {places}",
    ).fill(rank=_ordinal(rank), of=of, slots=slots, places=places)


# ---- rows ------------------------------------------------------------------------------


def _free_places(slots: int) -> Words:
    """What a buy took, when the other candidates are not all known."""
    if slots == 1:
        return Words("It took the last free place.", "Πήρε την τελευταία ελεύθερη θέση.")
    return Words("It took one of {n} free places.", "Πήρε μία από τις {n} ελεύθερες θέσεις.").fill(
        n=slots
    )


@dataclass(frozen=True)
class _Row:
    path: str
    op: str
    #: (block id or None, the number) of each side; the measure comes first.
    left: tuple[str | None, float | None]
    right: tuple[str | None, float | None]
    truth: bool | None


def _rows(node: Node, pairs: Pairs) -> list[_Row]:
    raw = node.settings.model_dump(by_alias=True, exclude_none=True)
    found: list[_Row] = []
    for path, form, value, _depth in conditions.walk(raw):
        if form != "is" or not conditions.is_row(value):
            continue
        left, op, right = value
        if not isinstance(left, str) and isinstance(right, str):
            flipped = {
                "<": ">",
                "<=": ">=",
                ">": "<",
                ">=": "<=",
                "crosses_above": "crosses_below",
                "crosses_below": "crosses_above",
            }
            left, op, right = right, flipped[op], left
        sides = [_side(node, s, pairs) for s in (left, right)]
        found.append(
            _Row(
                path=path,
                op=op,
                left=sides[0][:2],
                right=sides[1][:2],
                truth=_holds(op, sides[0][1], sides[1][1], sides[0][2], sides[1][2]),
            )
        )
    return found


def _reasons(node: Node, pairs: Pairs, said: bool) -> list[_Row]:
    """The rows that made ``node`` say ``said``, in the order written. None
    when it says something else on these values."""
    rows = {r.path: r for r in _rows(node, pairs)}
    raw = node.settings.model_dump(by_alias=True, exclude_none=True)
    answer, paths = conditions.deciding_rows(raw, lambda path: rows[path].truth)
    return [rows[p] for p in paths] if answer is said else []


def _side(node: Node, side: Any, pairs: Pairs) -> tuple[str | None, float | None, float | None]:
    """(block id, today's value, the bar before's value) of one side of a row."""
    if isinstance(side, str):
        source = node.inputs.get(side)
        if source is None:
            return (None, None, None)
        return (source.id, pairs.current.get(source.id), pairs.previous.get(source.id))
    return (None, float(side), float(side))


def _holds(
    op: str, a: float | None, b: float | None, a_before: float | None, b_before: float | None
) -> bool | None:
    if a is None or b is None:
        return None
    if op == "<":
        return a < b
    if op == "<=":
        return a <= b
    if op == ">":
        return a > b
    if op == ">=":
        return a >= b
    if a_before is None or b_before is None:
        return None
    if op == "crosses_above":
        return a_before <= b_before and a > b
    return a_before >= b_before and a < b


# ---- the trace -------------------------------------------------------------------------


class Tracer:
    """The path to the decision about ``ticker`` on the day."""

    def __init__(
        self,
        nodes: Mapping[str, Node],
        values: Mapping[str, Mapping[str, Any]],
        pairs: Pairs,
        *,
        ticker: str,
        n_names: int,
        daily: bool = True,
    ) -> None:
        self.daily = daily
        self.nodes = nodes
        self.values = values
        self.pairs = pairs
        self.ticker = ticker
        self.n_names = n_names
        self.hold = next((n for n in nodes.values() if "picks" in n.block.outputs), None)

    # ---- the path ----------------------------------------------------------------------

    def _ancestors(self, node: Node | None) -> list[str]:
        """``node`` and every block that feeds it, the feeding ones first."""
        order: list[str] = []
        if node is None:
            return order
        stack: list[tuple[Node, bool]] = [(node, False)]
        seen: set[str] = set()
        while stack:
            current, done = stack.pop()
            if done:
                order.append(current.id)
                continue
            if current.id in seen:
                continue
            seen.add(current.id)
            stack.append((current, True))
            for source in reversed(list(current.inputs.values())):
                if source.id not in seen:
                    stack.append((source, False))
        return order

    def _after(self, block_id: str) -> list[str]:
        """The blocks that read ``block_id``, and the ones after them."""
        out: list[str] = []
        frontier = [block_id]
        while frontier:
            here = frontier.pop(0)
            for node in self.nodes.values():
                if node.id in out:
                    continue
                if any(source.id == here for source in node.inputs.values()):
                    out.append(node.id)
                    frontier.append(node.id)
        return out

    def path(self, day: Day) -> list[str]:
        hold = self.hold
        if hold is None:
            return []
        if day.decision == "sold":
            before = self._ancestors(hold.inputs.get("sell")) if day.sold_why == "rule" else []
            names = hold.inputs.get("names")
            lead = ([names.id] if names is not None else []) + before
        else:
            lead = self._ancestors(hold.inputs.get("buy"))
            if day.decision in ("bought", "waiting") or day.blocked in (
                "no_rank",
                "market",
                "schedule",
            ):
                lead += self._ancestors(hold.inputs.get("rank"))
                lead += self._ancestors(hold.inputs.get("market"))
                lead += self._ancestors(hold.inputs.get("days"))
            if day.blocked == "sell_rule":
                lead += self._ancestors(hold.inputs.get("sell"))
            names = hold.inputs.get("names")
            if names is not None:
                lead = [names.id, *lead]
        return list(dict.fromkeys([*lead, hold.id, *self._after(hold.id)]))

    # ---- words per block ---------------------------------------------------------------

    def _said(self, block_id: str) -> Said:
        value = self.values.get(block_id, {}).get("value")
        if isinstance(value, bool):
            return "yes" if value else "no"
        kind = self.values.get(block_id, {}).get("kind")
        if kind == "yes_no":
            return "unknown"
        return "value"

    def _subject(self, block_id: str) -> Words:
        node = self.nodes[block_id]
        return node.block.subject

    def _row_words(self, row: _Row) -> Words | None:
        measure, value = row.left
        if measure is None:
            return None
        subject = self._subject(measure)
        if value is None:
            return Words("{s} had no value", "{s} δεν είχε τιμή").fill(s=subject)
        relation = _RELATION.get((row.op, bool(row.truth))) if row.truth is not None else None
        right_id, right = row.right
        if relation is None:
            return Words("{s} was {v}", "{s} ήταν {v}").fill(s=subject, v=number(value))
        if right_id is None:
            assert right is not None
            v, limit = apart(value, right)
            return Words(
                "{s} was {v}, {rel} your limit of {limit}",
                "{s} ήταν {v}, {rel} το όριό σας, το {limit}",
            ).fill(s=subject, v=v, rel=relation, limit=limit)
        other = self._subject(right_id)
        if right is None:
            return Words(
                "{s} was {v}, and {o} had no value", "{s} ήταν {v}, και {o} δεν είχε τιμή"
            ).fill(s=subject, v=number(value), o=_lower(other))
        name = self.nodes[right_id].block.name
        v, w = apart(value, right)
        return Words(
            "{s} was {v}, {rel} {o} at {w}",
            "{s} ήταν {v}, {rel} το {w} του «{name}»",
        ).fill(s=subject, v=v, rel=relation, o=_lower(other), w=w, name=name)

    def _step(self, block_id: str, day: Day) -> Words:
        node = self.nodes[block_id]
        value = self.values.get(block_id, {})
        outputs = set(node.block.outputs)
        if "names" in outputs:
            if day.decision == "not_member":
                return Words(
                    "{t} is not on the list the strategy chose from on this day.",
                    "Η {t} δεν είναι στη λίστα από την οποία διάλεξε η στρατηγική αυτή την ημέρα.",
                ).fill(t=self.ticker)
            return Words(
                "{t} was one of the {n} stocks shown.",
                "Η {t} ήταν μία από τις {n} μετοχές που φαίνονται.",
            ).fill(t=self.ticker, n=self.n_names)
        if "number" in outputs:
            number_ = value.get("value")
            if isinstance(number_, int | float) and not isinstance(number_, bool):
                return Words("{s} was {v}.", "{s} ήταν {v}.").fill(
                    s=node.block.subject, v=number(float(number_))
                )
            return Words("{s} had no value on this day.", "{s} δεν είχε τιμή αυτή την ημέρα.").fill(
                s=node.block.subject
            )
        if "yes_no" in outputs:
            parts = [w for w in (self._row_words(r) for r in _rows(node, self.pairs)) if w]
            said = _SAID.get(self._said(block_id), _SAID["unknown"])
            if not parts:
                return said
            text = Words(
                ". ".join(p.en for p in parts) + ". ", ". ".join(p.el for p in parts) + ". "
            )
            return Words(text.en + said.en, text.el + said.el)
        if "market" in outputs:
            return self._market_words(block_id, day)
        if "days" in outputs:
            when = RHYTHM_WORDS[node.settings.every]
            return Words(
                "The rules decide {w}, and stops act on every candle.",
                "Οι κανόνες αποφασίζουν {w}, και τα stop ενεργούν σε κάθε κερί.",
            ).fill(w=when)
        if "picks" in outputs:
            return self._hold_words(day)
        if "targets" in outputs:
            holdings = next(
                (v.get("holdings") for v in self.values.values() if v.get("holdings")), None
            )
            if holdings and "weights" in holdings:
                mine = holdings["weights"].get(self.ticker)
                if mine is None:
                    return Words(
                        "{t} gets no money on this day.",
                        "Η {t} δεν παίρνει χρήματα αυτή την ημέρα.",
                    ).fill(t=self.ticker)
                return Words(
                    "{t} gets {pct} of the money when it is bought.",
                    "Η {t} παίρνει {pct} των χρημάτων όταν αγοράζεται.",
                ).fill(t=self.ticker, pct=_pct(float(mine)))
            if holdings:
                return Words(
                    "Each held stock gets an equal part, {pct} of the money.",
                    "Κάθε μετοχή που κρατά παίρνει ίσο μέρος, {pct} των χρημάτων.",
                ).fill(pct=_pct(float(holdings["weight"])))
        if not outputs:
            return self._held_words()
        return node.block.name

    def _market_words(self, block_id: str, day: Day) -> Words:
        """What a check of the whole market said, with its own numbers."""
        value = self.values.get(block_id, {})
        said = _SAID.get(self._said(block_id), _SAID["unknown"])
        count = value.get("count")
        if count:
            known = int(count["of"]) - int(count.get("unknown", 0))
            return Words(
                "{y} of {n} stocks said yes. {s}", "{y} από τις {n} μετοχές είπαν ναι. {s}"
            ).fill(y=int(count["yes"]), n=known, s=said)
        signs = self._signs_of(block_id, day)
        if signs:
            why = listed([sign_words(s) for s in signs]).first_upper()
            return Words("{w}. {s}", "{w}. {s}").fill(w=why, s=said)
        return said

    def _signs_of(self, block_id: str, day: Day) -> list[Mapping[str, Any]]:
        node, draft = self.nodes[block_id], RulesDraft()
        node.block.into_rules(node, draft)
        mine = (draft.regime or {}).get("conditions", [])
        return [s for s in day.signs if s in mine]

    def _held_words(self) -> Words:
        """The end of the path: is the name held on the day, and how full the places are."""
        holdings = next(
            (v.get("holdings") for v in self.values.values() if v.get("holdings")), None
        )
        if not holdings:
            return Words("What the strategy would hold.", "Τι θα κρατούσε η στρατηγική.")
        held, places = list(holdings["held"]), int(holdings["places"])
        if held == [self.ticker]:
            return Words(
                "{t} is the only stock it would hold, out of {p} places.",
                "Η {t} είναι η μόνη μετοχή που θα κρατούσε, σε {p} θέσεις.",
            ).fill(t=self.ticker, p=places)
        if self.ticker in held:
            return Words(
                "{t} is one of the {n} stocks it would hold, out of {p} places.",
                "Η {t} είναι μία από τις {n} μετοχές που θα κρατούσε, σε {p} θέσεις.",
            ).fill(t=self.ticker, n=len(held), p=places)
        if len(held) == 1:
            return Words(
                "{t} is not held. 1 of the {p} places is taken.",
                "Η {t} δεν κρατιέται. Είναι πιασμένη 1 από τις {p} θέσεις.",
            ).fill(t=self.ticker, p=places)
        return Words(
            "{t} is not held. {n} of the {p} places are taken.",
            "Η {t} δεν κρατιέται. Είναι πιασμένες {n} από τις {p} θέσεις.",
        ).fill(t=self.ticker, n=len(held), p=places)

    def _hold_words(self, day: Day) -> Words:
        where = self._rank(day)
        if day.decision == "bought":
            if where is not None:
                return Words("It was {w}.", "Ήταν {w}.").fill(w=where)
            if day.slots:
                return _free_places(day.slots)
            return Words("The test bought it.", "Η δοκιμή το αγόρασε.")
        if day.decision == "waiting" and where is not None:
            return Words(
                "It was {w}, so it waited: the places were full.",
                "Ήταν {w}, οπότε περίμενε: οι θέσεις ήταν γεμάτες.",
            ).fill(w=where)
        if day.decision == "held":
            return Words("It was already held.", "Ήταν ήδη στις θέσεις.")
        if day.decision == "sold":
            return self._sold_words(day)
        if day.blocked == "market":
            return Words(
                "The market filter held back new buys on this day. Sells still go through.",
                "Το φίλτρο της αγοράς συγκράτησε τις νέες αγορές αυτή την ημέρα. Οι πωλήσεις "
                "γίνονται κανονικά.",
            )
        if day.blocked == "schedule":
            return Words(
                "It said buy on a day the rules do not decide.",
                "Είπε αγορά σε ημέρα που οι κανόνες δεν αποφασίζουν.",
            )
        if day.decision == "no_price":
            return Words(
                "It said buy, but it had no price on this day.",
                "Είπε αγορά, αλλά δεν είχε τιμή αυτή την ημέρα.",
            )
        return Words(
            "Nothing to buy from this stock on this day.",
            "Τίποτα για αγορά από αυτή τη μετοχή αυτή την ημέρα.",
        )

    def _sold_words(self, day: Day) -> Words:
        why = day.sold_why or "rule"
        if why == "rule":
            hold = self.hold
            sell = hold.inputs.get("sell") if hold is not None else None
            parts = self._why(sell, True) if sell is not None else []
            if parts:
                return Words("Sold because {why}.", "Πουλήθηκε επειδή {why}.").fill(
                    why=listed([_lower(p) for p in parts])
                )
            return Words(
                "Sold because the sell rule said yes.",
                "Πουλήθηκε επειδή ο κανόνας πώλησης είπε ναι.",
            )
        settings = self.hold.settings if self.hold is not None else None
        if why == "stop_loss" and settings is not None and settings.stop_loss is not None:
            return _SOLD[why].fill(pct=_pct(float(settings.stop_loss)))
        if why == "take_profit" and settings is not None and settings.take_profit is not None:
            return _SOLD[why].fill(pct=_pct(float(settings.take_profit)))
        return _SOLD.get(why, _SOLD["trail"]).fill(pct="")

    def _why(self, node: Node, said: bool) -> list[Words]:
        """The rows that made ``node`` say yes or no, in words."""
        rows = _reasons(node, self.pairs, said)
        return [w for w in (self._row_words(r) for r in rows) if w is not None]

    def _rank(self, day: Day) -> Words | None:
        """ "first of 3 candidates for 2 free places", when the test or the
        replay knows it."""
        if day.slots is None or self.ticker not in day.order:
            return None
        return _places(list(day.order).index(self.ticker) + 1, len(day.order), day.slots)

    # ---- the decision ------------------------------------------------------------------

    def first_no(self, path: Sequence[str]) -> str | None:
        """The first block on the path that said no or did not know."""
        for block_id in path:
            node = self.nodes[block_id]
            if "yes_no" in node.block.outputs and self._said(block_id) in ("no", "unknown"):
                return block_id
            if (
                "number" in node.block.outputs
                and self.values.get(block_id, {}).get("value") is None
            ):
                return block_id
        return None

    def sentence(self, day: Day, path: Sequence[str], first_no: str | None) -> Words:
        hold = self.hold
        where = self._rank(day)
        if day.decision == "bought":
            if day.data_changed:
                return Words(
                    "The test bought it. Prices or reports changed since, and now the buy rule "
                    "says no on this day.",
                    "Η δοκιμή το αγόρασε. Οι τιμές ή οι εκθέσεις άλλαξαν από τότε, και τώρα ο "
                    "κανόνας αγοράς λέει όχι αυτή την ημέρα.",
                )
            buy = hold.inputs.get("buy") if hold is not None else None
            parts = self._why(buy, True) if buy is not None else []
            why = (
                listed([_lower(p) for p in parts])
                if parts
                else Words("the buy rule said yes", "ο κανόνας αγοράς είπε ναι")
            )
            if where is not None:
                return Words(
                    "Bought because {why}. It was {w}.", "Αγοράστηκε επειδή {why}. Ήταν {w}."
                ).fill(why=why, w=where)
            bought = Words("Bought because {why}.", "Αγοράστηκε επειδή {why}.").fill(why=why)
            if not day.slots:
                return bought
            return Words("{a} {b}", "{a} {b}").fill(a=bought, b=_free_places(day.slots))
        if day.decision == "waiting":
            assert where is not None  # a waiting name is one of the candidates
            return Words(
                "Not bought because the places were full. It said buy, and was {w}.",
                "Δεν αγοράστηκε επειδή οι θέσεις ήταν γεμάτες. Είπε αγορά, και ήταν {w}.",
            ).fill(w=where)
        if day.decision == "held":
            return Words(
                "Held: it was bought before this day and nothing sold it.",
                "Διακρατήθηκε: αγοράστηκε πριν από αυτή την ημέρα και τίποτα δεν το πούλησε.",
            )
        if day.decision == "sold":
            return self._sold_words(day)
        if day.decision == "not_member":
            return Words(
                "Not bought: this stock is not on the list the strategy chose from on this day.",
                "Δεν αγοράστηκε: αυτή η μετοχή δεν είναι στη λίστα από την οποία διάλεξε η "
                "στρατηγική αυτή την ημέρα.",
            )
        if day.decision == "no_price":
            return Words(
                "Not bought: it said buy, but it had no price on this day.",
                "Δεν αγοράστηκε: είπε αγορά, αλλά δεν είχε τιμή αυτή την ημέρα.",
            )
        if day.blocked is not None:
            return self._blocked_words(day.blocked, day)
        return self._not_bought(first_no)

    def _blocker(self, blocked: Blocked, day: Day | None = None) -> Node | None:
        """The block that kept a name out although the buy rule said yes."""
        if self.hold is None:
            return None
        if blocked == "market":
            return self._market_blocker(day) or self.hold  # its own setting
        if blocked == "schedule":
            return self.hold.inputs.get("days")
        if blocked == "no_size":
            return next((n for n in self.nodes.values() if "targets" in n.block.outputs), None)
        return self.hold.inputs.get("sell" if blocked == "sell_rule" else "rank")

    def _market_blocker(self, day: Day | None) -> Node | None:
        """The market check that said no. Without a day, the first one."""
        assert self.hold is not None
        found = [
            self.nodes[i]
            for i in self._ancestors(self.hold.inputs.get("market"))
            if "market" in self.nodes[i].block.outputs
        ]
        if day is None:
            return found[0] if found else None
        if day.share is not None:
            return next((n for n in found if "says" in n.inputs), None)
        return next((n for n in found if self._signs_of(n.id, day)), None)

    def _blocked_words(self, blocked: Blocked, day: Day) -> Words:
        signs = day.signs
        if blocked == "schedule":
            node = self._blocker(blocked)
            when = RHYTHM_WORDS[node.settings.every if node is not None else "day"]
            return Words(
                "Not bought: the buy rule said yes, but the rules decide only {w}.",
                "Δεν αγοράστηκε: ο κανόνας αγοράς είπε ναι, αλλά οι κανόνες αποφασίζουν μόνο {w}.",
            ).fill(w=when)
        if blocked == "market" and day.share is not None:
            return Words(
                "Not bought: the buy rule said yes, but only {y} of {n} stocks passed the market "
                "check, too few for new buys.",
                "Δεν αγοράστηκε: ο κανόνας αγοράς είπε ναι, αλλά μόνο {y} από τις {n} μετοχές "
                "πέρασαν τον έλεγχο της αγοράς, πολύ λίγες για νέες αγορές.",
            ).fill(y=day.share[0], n=day.share[1])
        if blocked == "market":
            held_back = Words(
                "Not bought: the buy rule said yes, but the market filter held back new buys",
                "Δεν αγοράστηκε: ο κανόνας αγοράς είπε ναι, αλλά το φίλτρο της αγοράς συγκράτησε "
                "τις νέες αγορές",
            )
            if not signs:
                return Words("{a}.", "{a}.").fill(a=held_back)
            return Words("{a}, because {why}.", "{a}, επειδή {why}.").fill(
                a=held_back, why=listed([sign_words(s) for s in signs])
            )
        if blocked == "no_size":
            return Words(
                "Not bought: the buy rule said yes, but its size could not be worked out on this "
                "day.",
                "Δεν αγοράστηκε: ο κανόνας αγοράς είπε ναι, αλλά το μέγεθός της δεν μπορούσε να "
                "υπολογιστεί αυτή την ημέρα.",
            )
        node = self._blocker(blocked)
        if blocked == "no_rank":
            subject = (
                _lower(node.block.subject) if node is not None else Words("the rank", "η σειρά")
            )
            return Words(
                "Not bought: the buy rule said yes, but {s} had no value to rank it by on this day.",
                "Δεν αγοράστηκε: ο κανόνας αγοράς είπε ναι, αλλά {s} δεν είχε τιμή για να μπει σε "
                "σειρά αυτή την ημέρα.",
            ).fill(s=subject)
        parts = self._why(node, True) if node is not None else []
        if not parts:
            return Words(
                "Not bought: the buy rule said yes, and so did the sell rule.",
                "Δεν αγοράστηκε: ο κανόνας αγοράς είπε ναι, αλλά το ίδιο και ο κανόνας πώλησης.",
            )
        return Words(
            "Not bought: the buy rule said yes, and so did the sell rule, because {why}.",
            "Δεν αγοράστηκε: ο κανόνας αγοράς είπε ναι, αλλά το ίδιο και ο κανόνας πώλησης, επειδή "
            "{why}.",
        ).fill(why=listed([_lower(p) for p in parts]))

    def _not_bought(self, first_no: str | None) -> Words:
        if first_no is None:
            return Words(
                "Not bought: the buy rule said no.",
                "Δεν αγοράστηκε: ο κανόνας αγοράς είπε όχι.",
            )
        node = self.nodes[first_no]
        if "number" in node.block.outputs:
            return Words(
                "Not bought because {s} had no value on this day.",
                "Δεν αγοράστηκε επειδή {s} δεν είχε τιμή αυτή την ημέρα.",
            ).fill(s=_lower(node.block.subject))
        if self._said(first_no) == "unknown":
            return Words(
                "Not bought because {s} could not say yes or no on this day.",
                "Δεν αγοράστηκε επειδή {s} δεν μπορούσε να πει ναι ή όχι αυτή την ημέρα.",
            ).fill(s=_lower(node.block.subject))
        parts = self._why(node, False)
        if not parts:
            return Words(
                "Not bought because {s} said no.", "Δεν αγοράστηκε επειδή {s} είπε όχι."
            ).fill(s=_lower(node.block.subject))
        return Words("Not bought because {why}.", "Δεν αγοράστηκε επειδή {why}.").fill(
            why=listed([_lower(p) for p in parts])
        )

    def trace(self, day: Day) -> dict[str, Any] | None:
        if self.hold is None:
            return None
        path = self.path(day)
        first_no = self.first_no(path) if day.decision == "not_bought" else None
        if day.decision == "not_member":
            names = self.hold.inputs.get("names")
            first_no = names.id if names is not None else None
        elif day.blocked is not None:
            blocker = self._blocker(day.blocked, day)
            first_no = blocker.id if blocker is not None else None
        steps = [
            {
                "id": block_id,
                "name": self.nodes[block_id].block.name.__dict__,
                "said": "no"
                if block_id == first_no
                and (day.decision == "not_member" or day.blocked in ("market", "schedule"))
                else self._said(block_id),
                "text": self._step(block_id, day).__dict__,
            }
            for block_id in path
        ]
        return {
            "decision": day.decision,
            "path": path,
            "steps": steps,
            "sentence": self.sentence(day, path, first_no).__dict__,
            "first_no": first_no,
        }

    # ---- the block that stopped every name ---------------------------------------------

    def stopped_by(
        self,
        truths: Mapping[str, Mapping[str, np.ndarray]],
        measures: Mapping[str, Mapping[str, Any]],
        n_days: int,
        *,
        market_shut: bool = False,
    ) -> dict[str, Any] | None:
        """Over the days shown, the first condition on the buy path that said
        yes for none of the names, with a row it needed that never held. Else
        the block whose market filter held back every buy (``market_shut``)."""
        hold = self.hold
        if hold is None:
            return None
        shown = (
            Words("In the {d} days shown", "Στις {d} ημέρες που φαίνονται")
            if self.daily
            else Words("In the {d} candles shown", "Στα {d} κεριά που φαίνονται")
        ).fill(d=n_days)
        for block_id in self._ancestors(hold.inputs.get("buy")):
            per_name = truths.get(block_id)
            if per_name is None or any(bool(np.any(t == 1.0)) for t in per_name.values()):
                continue
            text = Words(
                "{shown}, this never said yes for any of these {n} stocks.",
                "{shown}, αυτό δεν είπε ποτέ ναι για καμία από αυτές τις {n} μετοχές.",
            ).fill(shown=shown, n=len(per_name))
            row = self._never_row(self.nodes[block_id], measures)
            if row is not None:
                text = Words("{a} {b}", "{a} {b}").fill(a=text, b=row)
            return {"id": block_id, "text": text.__dict__}
        if market_shut:
            text = Words(
                "{shown}, the market filter held back every new buy.",
                "{shown}, το φίλτρο της αγοράς συγκράτησε κάθε νέα αγορά.",
            ).fill(shown=shown)
            return {"id": (self._market_blocker(None) or hold).id, "text": text.__dict__}
        return None

    def _never_row(self, node: Node, measures: Mapping[str, Mapping[str, Any]]) -> Words | None:
        raw = node.settings.model_dump(by_alias=True, exclude_none=True)
        for left, op, right in conditions.needed_rows(raw):
            if not (isinstance(left, str) and conditions.is_number(right)) or op not in _NEVER:
                continue
            source = node.inputs.get(left)
            per_name = measures.get(source.id) if source is not None else None
            if not per_name:
                continue
            limit = float(right)
            ever = False
            for pair in per_name.values():
                with np.errstate(invalid="ignore"):
                    current = pair.current
                    hit = {
                        "<": current < limit,
                        "<=": current <= limit,
                        ">": current > limit,
                        ">=": current >= limit,
                    }[op]
                if bool(np.any(hit)):
                    ever = True
                    break
            if not ever:
                assert source is not None
                return Words(
                    "{s} never went {rel} your limit of {limit}.",
                    "{s} δεν βρέθηκε ποτέ {rel} το όριό σας, το {limit}.",
                ).fill(s=source.block.subject, rel=_NEVER[op], limit=number(limit))
        return None


__all__ = ["Blocked", "Day", "Decision", "Pairs", "SoldWhy", "Tracer", "apart", "number"]
