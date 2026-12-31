"""The nine things a connection can carry (REQ-FLOW-WIRE-1).

Seven are about names. ``market`` is one yes or no for the whole market, so
it never passes for the yes or no of a name (REQ-FLOW-WIRE-3), and ``days``
is the rhythm of the decisions (REQ-FLOW-BLOCK-6)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, get_args

from stonks.strategies.flow.words import Words

FlowType = Literal[
    "names", "prices", "number", "yes_no", "score", "picks", "targets", "market", "days"
]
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
        Words("Stocks", "Τίτλοι"),
        Words("gives a list of stocks", "δίνει μια λίστα τίτλων"),
        Words("needs a list of stocks", "χρειάζεται μια λίστα τίτλων"),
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
        Words("gives the stocks to hold", "δίνει τους τίτλους προς κατοχή"),
        Words("needs the stocks to hold", "χρειάζεται τους τίτλους προς κατοχή"),
    ),
    "targets": TypeWords(
        Words("Targets", "Στόχοι"),
        Words(
            "gives a share of the money for each stock", "δίνει ένα ποσοστό των χρημάτων ανά τίτλο"
        ),
        Words(
            "needs a share of the money for each stock",
            "χρειάζεται ένα ποσοστό των χρημάτων ανά τίτλο",
        ),
    ),
    "market": TypeWords(
        Words("Yes or no for the market", "Ναι ή όχι για την αγορά"),
        Words("is one yes or no for the whole market", "είναι ένα ναι ή όχι για όλη την αγορά"),
        Words(
            "needs one yes or no for the whole market",
            "χρειάζεται ένα ναι ή όχι για όλη την αγορά",
        ),
    ),
    "days": TypeWords(
        Words("Days", "Ημέρες"),
        Words("gives the days to decide on", "δίνει τις ημέρες των αποφάσεων"),
        Words("needs the days to decide on", "χρειάζεται τις ημέρες των αποφάσεων"),
    ),
}
