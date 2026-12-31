"""When to buy or sell: nested conditions over numbers."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any, ClassVar

from pydantic import Field

from stonks.strategies.flow import conditions
from stonks.strategies.flow.base import Block, BlockSettings, Lane, Node, Setting, SettingProblem
from stonks.strategies.flow.questions import WHEN
from stonks.strategies.flow.types import FlowType
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.spec import MAX_DEPTH, MAX_NODES

_ADD_ROW = Words("Add a condition.", "Προσθέστε μια συνθήκη.")
_REMOVE_ROWS = Words("Remove some conditions.", "Αφαιρέστε μερικές συνθήκες.")


class DecideWhen(Block):
    kind = "decide.when"
    lane: ClassVar[Lane] = "decide"
    question = WHEN
    place = 10
    name = Words("Buy or sell when", "Αγορά ή πώληση όταν")
    trade_name = Words("Entry or exit rule", "Κανόνας εισόδου ή εξόδου")
    sentence = Words(
        "Compares numbers and says yes or no. Connect it to Buy or to Sell.",
        "Συγκρίνει αριθμούς και λέει ναι ή όχι. Συνδέστε το με την αγορά ή την πώληση.",
    )
    subject = Words("This condition", "Αυτή η συνθήκη")
    outputs: ClassVar[tuple[FlowType, ...]] = ("yes_no",)
    offer_words = Words("Add a comparison?", "Να προστεθεί μια σύγκριση;")
    named_inputs: ClassVar[FlowType | None] = "number"
    likely = (
        "measure.rsi",
        "measure.close",
        "measure.sma",
        "measure.roc",
        "measure.score",
        "measure.formula",
    )

    class Settings(BlockSettings):
        all_: list[Any] | None = Field(default=None, alias="all")
        any_: list[Any] | None = Field(default=None, alias="any")
        not_: Any = Field(default=None, alias="not")
        is_: list[Any] | None = Field(default=None, alias="is")

    settings: ClassVar[Mapping[str, Setting]] = {
        "all": Setting(Words("All of these are true", "Ισχύουν όλα αυτά"), can_try=True),
        "any": Setting(Words("Any of these is true", "Ισχύει κάποιο από αυτά"), can_try=True),
        "not": Setting(Words("This is not true", "Δεν ισχύει αυτό"), can_try=True),
        "is": Setting(Words("This is true", "Ισχύει αυτό"), can_try=True),
    }

    def problems(
        self, settings: Mapping[str, Any], inputs: Mapping[str, str]
    ) -> Iterator[SettingProblem]:
        filled = [k for k in conditions.FORMS if settings.get(k) is not None]
        if not filled:
            yield SettingProblem(
                "all",
                Words("This rule has no condition yet.", "Ο κανόνας δεν έχει ακόμη συνθήκη."),
                _ADD_ROW,
            )
        elif len(filled) > 1:
            yield SettingProblem(
                filled[1],
                Words(
                    "A rule starts with one group, and this one has several.",
                    "Ένας κανόνας ξεκινά με μία ομάδα, και αυτός έχει περισσότερες.",
                ),
                Words(
                    "Keep the first group and put the others inside it.",
                    "Κρατήστε την πρώτη ομάδα και βάλτε τις άλλες μέσα της.",
                ),
                weight="refused",
            )
        else:
            yield from self._row_problems(settings, inputs)

    def _row_problems(
        self, settings: Mapping[str, Any], inputs: Mapping[str, str]
    ) -> Iterator[SettingProblem]:
        missing: dict[str, str] = {}
        for count, (path, form, value, depth) in enumerate(conditions.walk(settings), start=1):
            if depth > MAX_DEPTH or count > MAX_NODES:
                yield SettingProblem(
                    path.split("[")[0],
                    Words(
                        f"This rule is too large: at most {MAX_NODES} parts and {MAX_DEPTH} "
                        "levels.",
                        f"Ο κανόνας είναι πολύ μεγάλος: το πολύ {MAX_NODES} μέρη και {MAX_DEPTH} "
                        "επίπεδα.",
                    ),
                    _REMOVE_ROWS,
                    weight="refused",
                )
                return
            if form in conditions.GROUPS and not value:
                yield SettingProblem(
                    path,
                    Words("This group has no condition yet.", "Η ομάδα δεν έχει ακόμη συνθήκη."),
                    _ADD_ROW,
                )
            elif form in conditions.GROUPS and len(value) > conditions.MAX_ROWS:
                yield SettingProblem(
                    path,
                    Words(
                        f"A group holds at most {conditions.MAX_ROWS} conditions.",
                        f"Μια ομάδα χωρά το πολύ {conditions.MAX_ROWS} συνθήκες.",
                    ),
                    _REMOVE_ROWS,
                    weight="refused",
                )
            elif form == "?" or (form == "is" and not conditions.is_row(value)):
                yield SettingProblem(
                    path,
                    Words("This condition cannot be read.", "Η συνθήκη δεν μπορεί να διαβαστεί."),
                    Words(
                        'Write a measure, a comparison and a number, such as ["rsi", "<", 30].',
                        'Γράψτε μια μέτρηση, μια σύγκριση και έναν αριθμό, όπως ["rsi", "<", 30].',
                    ),
                )
            elif form == "is":
                sides = [s for s in (value[0], value[2]) if isinstance(s, str)]
                if not sides:
                    yield SettingProblem(
                        path,
                        Words(
                            "This condition compares two fixed numbers.",
                            "Η συνθήκη συγκρίνει δύο σταθερούς αριθμούς.",
                        ),
                        Words("Put a measure on one side.", "Βάλτε μια μέτρηση στη μία πλευρά."),
                    )
                for side in sides:
                    if side not in inputs:
                        missing.setdefault(side, path)
        for name, path in missing.items():
            yield SettingProblem(
                path,
                Words(
                    f"A condition reads “{name}”, and nothing is connected there.",
                    f"Μια συνθήκη διαβάζει το «{name}», και δεν είναι συνδεδεμένο κάτι εκεί.",
                ),
                Words(
                    "Connect a measure to it or remove the condition.",
                    "Συνδέστε μια μέτρηση ή αφαιρέστε τη συνθήκη.",
                ),
            )

    def meaning(self, settings: Mapping[str, Any], inputs: Mapping[str, str]) -> Any:
        return conditions.meaning(settings, inputs)

    def settings_between(self, name: str, source: Block) -> dict[str, Any]:
        if source.usual_limit is None:
            return {}
        op, value = source.usual_limit
        return {"all": [[name, op, value]]}

    def condition(self, node: Node) -> dict[str, Any] | None:
        raw = node.settings.model_dump(by_alias=True, exclude_none=True)
        return conditions.to_rule(raw, {name: n.id for name, n in node.inputs.items()})
