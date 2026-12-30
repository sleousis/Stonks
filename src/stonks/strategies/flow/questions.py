"""The questions the Add list is grouped by (REQ-FLOW-BLOCK-17).

A block module names one of these, or brings its own :class:`Question`.
Groups show in the order of ``place``.
"""

from __future__ import annotations

from dataclasses import dataclass

from stonks.strategies.flow.words import Words


@dataclass(frozen=True)
class Question:
    id: str
    words: Words
    place: int


WHICH_NAMES = Question(
    "which_names", Words("What may it choose from?", "Από πού μπορεί να διαλέξει;"), 10
)
PRICE_NOW = Question("price_now", Words("What is the price now?", "Ποια είναι η τιμή τώρα;"), 20)
FALLEN = Question("fallen", Words("Has it fallen too far?", "Έχει πέσει πάρα πολύ;"), 30)
RISING = Question("rising", Words("Is it rising?", "Ανεβαίνει;"), 40)
NEW_EXTREME = Question(
    "new_extreme", Words("Is it at a new high or low?", "Είναι σε νέο υψηλό ή χαμηλό;"), 50
)
MOVES = Question("moves", Words("How much does it move?", "Πόσο κινείται;"), 60)
COMPANY = Question(
    "company",
    Words("Is it a good company at a fair price?", "Είναι καλή εταιρεία σε λογική τιμή;"),
    70,
)
OWN_FORMULA = Question("own_formula", Words("Do you have a formula?", "Έχετε έναν τύπο;"), 75)
COMPARE = Question(
    "compare", Words("How does it compare with the others?", "Πώς συγκρίνεται με τους άλλους;"), 77
)
WHEN = Question("when", Words("When should it buy or sell?", "Πότε να αγοράζει ή να πουλά;"), 80)
MARKET = Question(
    "market", Words("Is it a good time to buy at all?", "Είναι καν καλή στιγμή για αγορές;"), 85
)
HOW_MANY = Question(
    "how_many",
    Words("How many should it hold, and for how long?", "Πόσους τίτλους να κρατά και για πόσο;"),
    90,
)
HOW_MUCH = Question(
    "how_much", Words("How much money goes into each?", "Πόσα χρήματα μπαίνουν στον καθένα;"), 100
)
RESULT = Question("result", Words("What does it hold in the end?", "Τι κρατά στο τέλος;"), 110)
