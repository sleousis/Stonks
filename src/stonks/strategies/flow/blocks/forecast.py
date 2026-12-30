"""What a forecasting model expects next (REQ-FLOW-BLOCK-10)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from datetime import date
from typing import Any, ClassVar

from pydantic import Field

from stonks.features.forecasters import forecaster_classes, forecaster_names
from stonks.strategies.flow.base import BlockSettings, Setting, SettingProblem
from stonks.strategies.flow.measure import Measure
from stonks.strategies.flow.questions import Question
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.spec import MAX_PERIOD

EXPECTED = Question("expected", Words("What does a model expect?", "Τι περιμένει ένα μοντέλο;"), 65)

#: The simple models in plain words. A trained model says its own name.
_SIMPLE = {
    "random_walk": Words("No change (the bar to beat)", "Καμία αλλαγή (το όριο για σύγκριση)"),
    "drift": Words("The average change goes on", "Η μέση αλλαγή συνεχίζεται"),
    "ets": Words("Back to a smoothed price", "Επιστροφή σε εξομαλυμένη τιμή"),
    "theta": Words("Half the trend goes on (Theta)", "Συνεχίζεται η μισή τάση (Theta)"),
}


def _model_words(name: str) -> Words:
    if name in _SIMPLE:
        return _SIMPLE[name]
    model = forecaster_classes()[name]
    title = name.replace("_", " ").capitalize()
    known = model.cutoff()
    if known is None:
        return Words(title, f"Μοντέλο {title}")
    return Words(
        f"{title}, trained on prices up to {known}",
        f"{title}, εκπαιδευμένο σε τιμές έως {known}",
    )


class Forecast(Measure):
    kind = "measure.forecast"
    question = EXPECTED
    place = 10
    name = Words("Forecast", "Πρόβλεψη")
    trade_name = Words("Time series forecast", "Πρόβλεψη χρονοσειράς")
    sentence = Words(
        "The change a model expects over the next candles. 0.01 means about 1% up. It is often "
        "wrong.",
        "Η αλλαγή που περιμένει ένα μοντέλο στα επόμενα κεριά. Το 0.01 σημαίνει περίπου 1% "
        "άνοδο. Συχνά κάνει λάθος.",
    )
    subject = Words("This forecast", "Αυτή η πρόβλεψη")
    usual_limit = (">", 0.0)
    #: A trained model may read the whole candle.
    reads = ("bars", "splits", "dividends")

    class Settings(BlockSettings):
        model: str = Field(default="theta", json_schema_extra={"enum": [*forecaster_names()]})
        horizon: int = Field(default=5, ge=1, le=63)
        context: int = Field(default=128, ge=32, le=MAX_PERIOD)

    settings: ClassVar[Mapping[str, Setting]] = {
        "model": Setting(
            Words("Model", "Μοντέλο"),
            Words(
                "A trained model may already know the prices of the years it learned from.",
                "Ένα εκπαιδευμένο μοντέλο μπορεί να ξέρει ήδη τις τιμές των ετών από τα οποία "
                "έμαθε.",
            ),
            choices={name: _model_words(name) for name in forecaster_names()},
        ),
        "horizon": Setting(
            Words("Looks ahead", "Κοιτάζει μπροστά"),
            Words("How many candles ahead.", "Πόσα κεριά μπροστά."),
            unit="candles",
        ),
        "context": Setting(
            Words("Learns from the last", "Μαθαίνει από τα τελευταία"),
            unit="candles",
        ),
    }

    def offers(self, setting: str, choice: str) -> bool:
        if setting != "model":
            return True
        # "No change" is the bar other models must beat. As a measure it is always 0.
        return choice != "random_walk" and forecaster_classes()[choice].is_available()

    def known_until(self, settings: Mapping[str, Any]) -> date | None:
        model = forecaster_classes().get(str(settings.get("model", "theta")))
        return None if model is None else model.cutoff()

    def problems(
        self, settings: Mapping[str, Any], inputs: Mapping[str, str]
    ) -> Iterator[SettingProblem]:
        name = settings.get("model", "theta")
        model = forecaster_classes().get(name) if isinstance(name, str) else None
        if model is None:
            yield SettingProblem(
                "model",
                Words("Stonks does not have this model.", "Το Stonks δεν έχει αυτό το μοντέλο."),
                Words("Choose another model.", "Επιλέξτε άλλο μοντέλο."),
                {"model": "theta"},
            )
            return
        if not model.is_available():
            yield SettingProblem(
                "model",
                Words(
                    "This model is not installed where Stonks runs.",
                    "Αυτό το μοντέλο δεν είναι εγκατεστημένο εκεί που τρέχει το Stonks.",
                ),
                Words(
                    "Choose another model, or install it first.",
                    "Επιλέξτε άλλο μοντέλο ή εγκαταστήστε το πρώτα.",
                ),
                {"model": "theta"},
            )
        context = settings.get("context", 128)
        if isinstance(context, int) and context < model.min_context:
            yield SettingProblem(
                "context",
                Words(
                    f"This model needs at least {model.min_context} candles.",
                    f"Αυτό το μοντέλο χρειάζεται τουλάχιστον {model.min_context} κεριά.",
                ),
                Words("Give it more candles.", "Δώστε του περισσότερα κεριά."),
                {"context": model.min_context},
            )
