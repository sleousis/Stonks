"""The seven things a connection can carry (REQ-FLOW-WIRE-1)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, get_args

from stonks.strategies.flow.words import Words

FlowType = Literal["names", "prices", "number", "yes_no", "score", "picks", "targets"]
FLOW_TYPES: tuple[FlowType, ...] = get_args(FlowType)


@dataclass(frozen=True)
class TypeWords:
    """How a type reads: its ``name``, "The average price **is a number**"
    (``gives``) and "Buy **needs a yes or no**" (``needs``)."""

    name: Words
    gives: Words
    needs: Words


TYPE_WORDS: dict[FlowType, TypeWords] = {
    "names": TypeWords(
        Words("Names", "Τίτλοι"),
        Words("gives a list of names", "δίνει μια λίστα τίτλων"),
        Words("needs a list of names", "χρειάζεται μια λίστα τίτλων"),
    ),
    "prices": TypeWords(
        Words("Prices", "Τιμές"),
        Words("gives prices", "δίνει τιμές"),
        Words("needs prices", "χρειάζεται τιμές"),
    ),
    "number": TypeWords(
        Words("Number", "Αριθμός"),
        Words("is a number", "είναι αριθμός"),
        Words("needs a number", "χρειάζεται έναν αριθμό"),
    ),
    "yes_no": TypeWords(
        Words("Yes or no", "Ναι ή όχι"),
        Words("is a yes or no", "είναι ένα ναι ή όχι"),
        Words("needs a yes or no", "χρειάζεται ένα ναι ή όχι"),
    ),
    "score": TypeWords(
        Words("Score", "Βαθμολογία"),
        Words("is a score", "είναι βαθμολογία"),
        Words("needs a score", "χρειάζεται μια βαθμολογία"),
    ),
    "picks": TypeWords(
        Words("Picks", "Επιλογές"),
        Words("gives the names to hold", "δίνει τους τίτλους προς κατοχή"),
        Words("needs the names to hold", "χρειάζεται τους τίτλους προς κατοχή"),
    ),
    "targets": TypeWords(
        Words("Targets", "Στόχοι"),
        Words(
            "gives a share of the money for each name", "δίνει ένα ποσοστό των χρημάτων ανά τίτλο"
        ),
        Words(
            "needs a share of the money for each name",
            "χρειάζεται ένα ποσοστό των χρημάτων ανά τίτλο",
        ),
    ),
}
