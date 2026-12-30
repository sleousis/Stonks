"""A number worked out by a formula: one of the factor library, or a typed one."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any, ClassVar

from pydantic import Field

from stonks.factors.base import ExpressionFactor
from stonks.factors.expression import ExpressionError
from stonks.factors.registry import factor_catalog
from stonks.strategies.flow.base import Setting, SettingProblem
from stonks.strategies.flow.measure import Measure, PriceSettings
from stonks.strategies.flow.questions import OWN_FORMULA
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.formula import formula_node


def formula_of(settings: Mapping[str, Any]) -> str | None:
    """The formula the settings mean, or ``None`` when they name none.
    Raises :class:`~stonks.factors.expression.ExpressionError` for one that
    cannot be used, in the factor library's own words."""
    factor, typed = settings.get("factor"), settings.get("expression")
    if factor:
        found = factor_catalog().get(factor)
        if found is None:
            raise ExpressionError(f"the factor library has no {factor!r}")
        if not isinstance(found, ExpressionFactor):
            raise ExpressionError(
                f"{found.id!r} is worked out from company reports and not by a formula"
            )
        return str(formula_node(found.expression))
    return str(formula_node(typed)) if typed else None


class Formula(Measure):
    kind = "measure.formula"
    question = OWN_FORMULA
    place = 10
    name = Words("Formula", "Τύπος")
    trade_name = Words("Factor or custom indicator", "Παράγοντας ή δικός σας δείκτης")
    sentence = Words(
        "Works out a number with a formula from the factor library, or with one you type.",
        "Υπολογίζει έναν αριθμό με έναν τύπο από τη βιβλιοθήκη παραγόντων ή με δικό σας.",
    )
    subject = Words("This formula", "Αυτός ο τύπος")

    start: ClassVar[Mapping[str, Any]] = {"expression": "$close / Mean($close, 20) - 1"}

    class Settings(PriceSettings):
        factor: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
        expression: str = Field(default="", max_length=4000)

    settings: ClassVar[Mapping[str, Setting]] = {
        "factor": Setting(
            Words("From the library", "Από τη βιβλιοθήκη"),
            Words(
                "The name of a factor, such as mom_12_1. Leave it empty to type a formula.",
                "Το όνομα ενός παράγοντα, όπως mom_12_1. Αφήστε το κενό για να γράψετε τύπο.",
            ),
        ),
        "expression": Setting(
            Words("Your formula", "Ο τύπος σας"),
            Words(
                "For example $close / Mean($close, 20) - 1. It reads the bars up to the "
                "decision and nothing later.",
                "Για παράδειγμα $close / Mean($close, 20) - 1. Διαβάζει τα κεριά ως την απόφαση "
                "και τίποτα μεταγενέστερο.",
            ),
        ),
    }

    def problems(
        self, settings: Mapping[str, Any], inputs: Mapping[str, str]
    ) -> Iterator[SettingProblem]:
        factor, typed = settings.get("factor"), settings.get("expression")
        if factor and typed:
            yield SettingProblem(
                "expression",
                Words(
                    "Choose a factor or type a formula, not both.",
                    "Επιλέξτε παράγοντα ή γράψτε τύπο, όχι και τα δύο.",
                ),
                Words("Keep the factor.", "Κρατήστε τον παράγοντα."),
                {"expression": ""},
            )
            return
        if not factor and not (isinstance(typed, str) and typed.strip()):
            yield SettingProblem(
                "expression",
                Words("The formula is empty.", "Ο τύπος είναι κενός."),
                Words(
                    "Choose a factor or type a formula.", "Επιλέξτε παράγοντα ή γράψτε έναν τύπο."
                ),
            )
            return
        try:
            formula_of(settings)
        except ExpressionError as exc:
            said = str(exc).rstrip(".")
            yield SettingProblem(
                "factor" if factor else "expression",
                Words(
                    f"{said[:1].upper()}{said[1:]}.",
                    f"Ο τύπος δεν γίνεται δεκτός. Η βιβλιοθήκη λέει: {said}.",
                ),
                Words("Change the formula.", "Αλλάξτε τον τύπο."),
            )
        except (TypeError, AttributeError):
            return  # a value of another shape: the settings model says so

    def meaning(self, settings: Mapping[str, Any], inputs: Mapping[str, str]) -> Any:
        """A factor means its formula, so the library and a typed copy are one."""
        try:
            text = formula_of(settings)
        except ExpressionError:
            text = str(settings.get("expression") or settings.get("factor"))
        rest = {k: v for k, v in settings.items() if k not in ("factor", "expression")}
        return super().meaning({**rest, "expression": text}, inputs)

    def indicator(self, settings: Any) -> dict[str, Any] | None:
        values = settings.model_dump()
        text = formula_of(values)
        if text is None:
            return None
        return {"kind": "formula", "expression": text, "every": values.get("every")}
