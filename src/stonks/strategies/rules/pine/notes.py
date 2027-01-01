"""What a script leaves out and what works differently, in English and Greek.

The script carries the English lines, the console shows them in the person's
language. Every note has a stable id, so a client never reads the words.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal

from stonks.core.interval import Interval
from stonks.strategies.rules.spec import FundamentalIndicator, RuleSpec
from stonks.strategies.rules.templates._base import Said

NoteKind = Literal["refused", "missing", "different"]


@dataclass(frozen=True)
class PineNote:
    id: str
    kind: NoteKind
    said: Said


def _said(note_id: str, kind: NoteKind, en: str, el: str, **values: object) -> PineNote:
    """The note in both languages. A value that is itself ``Said`` reads in its own."""
    in_en = {k: v.en if isinstance(v, Said) else v for k, v in values.items()}
    in_el = {k: v.el if isinstance(v, Said) else v for k, v in values.items()}
    return PineNote(note_id, kind, Said(en.format(**in_en), el.format(**in_el)))


_UNITS: dict[str, tuple[str, str, str, str]] = {
    "m": ("minute", "minutes", "λεπτό", "λεπτά"),
    "h": ("hour", "hours", "ώρα", "ώρες"),
    "d": ("day", "days", "ημέρα", "ημέρες"),
    "w": ("week", "weeks", "εβδομάδα", "εβδομάδες"),
    "mo": ("month", "months", "μήνας", "μήνες"),
    "y": ("year", "years", "έτος", "έτη"),
}


def candle(interval: Interval) -> Said:
    """``1 day``, ``4 hours``."""
    one, many, one_el, many_el = _UNITS[interval.unit]
    n = interval.amount
    return Said(f"{n} {one if n == 1 else many}", f"{n} {one_el if n == 1 else many_el}")


def percent(share: float) -> Said:
    """``0.025%``, with a decimal comma in Greek."""
    said = f"{share:.4f}".rstrip("0").rstrip(".") + "%"
    return Said(said, said.replace(".", ","))


# ---- no script at all ---------------------------------------------------------


def company_figure() -> PineNote:
    return _said(
        "company_figure",
        "refused",
        "The buy or sell rule reads a figure from the company's reports. TradingView's figures "
        "come from another source and another day, so the rule would not be yours. Take the "
        "company figure out of the rule to export the rest.",
        "Ο κανόνας αγοράς ή πώλησης διαβάζει ένα στοιχείο από τις εκθέσεις της εταιρείας. Τα "
        "στοιχεία του TradingView έρχονται από άλλη πηγή και άλλη ημέρα, οπότε ο κανόνας δεν θα "
        "ήταν ο δικός σας. Βγάλτε το στοιχείο της εταιρείας από τον κανόνα για να εξαγάγετε τα "
        "υπόλοιπα.",
    )


def unknown_measure(kind: str) -> PineNote:
    return _said(
        "unknown_measure",
        "refused",
        "Stonks has no TradingView form for the measure {measure} yet.",
        "Το Stonks δεν έχει ακόμη μορφή TradingView για τη μέτρηση {measure}.",
        measure=kind,
    )


def own_sizes() -> PineNote:
    return _said(
        "own_sizes",
        "refused",
        "The strategy gives each stock a size of its own. Stonks has no TradingView form for that "
        "yet.",
        "Η στρατηγική δίνει σε κάθε τίτλο δικό του μέγεθος. Το Stonks δεν έχει ακόμη μορφή "
        "TradingView γι' αυτό.",
    )


def a_pair() -> PineNote:
    return _said(
        "a_pair",
        "refused",
        "The strategy trades two stocks against each other, and a TradingView script trades one "
        "chart.",
        "Η στρατηγική συναλλάσσεται σε δύο τίτλους τον έναν απέναντι στον άλλον, ενώ ένα σενάριο "
        "TradingView σε ένα γράφημα.",
    )


def longer_candles() -> PineNote:
    return _said(
        "longer_candles",
        "refused",
        "The buy or sell rule reads weekly or monthly candles beside the candles of the strategy. "
        "Stonks has no TradingView form for that yet.",
        "Ο κανόνας αγοράς ή πώλησης διαβάζει εβδομαδιαία ή μηνιαία κεριά δίπλα στα κεριά της "
        "στρατηγικής. Το Stonks δεν έχει ακόμη μορφή TradingView για αυτό.",
    )


def set_days() -> PineNote:
    return _said(
        "set_days",
        "refused",
        "These rules decide on set days only. Stonks has no TradingView form for that yet, and a "
        "script that decides on every candle would buy and sell on other days.",
        "Αυτοί οι κανόνες αποφασίζουν μόνο σε ορισμένες ημέρες. Το Stonks δεν έχει ακόμη μορφή "
        "TradingView για αυτό, και ένας κώδικας που αποφασίζει σε κάθε κερί θα αγόραζε και θα "
        "πουλούσε άλλες ημέρες.",
    )


def no_such_chart(interval: Interval) -> PineNote:
    size = candle(interval)
    return PineNote(
        "no_such_chart",
        "refused",
        Said(
            f"TradingView has no chart with candles of {size.en}.",
            f"Το TradingView δεν έχει γράφημα με κεριά διάρκειας {size.el}.",
        ),
    )


# ---- left out -----------------------------------------------------------------


def missing(spec: RuleSpec) -> Iterator[PineNote]:
    """What Stonks does that this script does not, most important first."""
    top = spec.sizing.max_positions
    if top == 1:
        yield _said(
            "ranking",
            "missing",
            "Choosing between stocks. Stonks compares every name on its list each time and buys "
            "the best one. The script buys the one stock on your chart whenever the buy rule "
            "holds.",
            "Η επιλογή ανάμεσα σε μετοχές. Το Stonks συγκρίνει κάθε φορά όλα τα ονόματα της "
            "λίστας του και αγοράζει το καλύτερο. Ο κώδικας αγοράζει τη μία μετοχή του "
            "γραφήματός σας όποτε ισχύει ο κανόνας αγοράς.",
        )
    else:
        yield _said(
            "ranking",
            "missing",
            "Choosing between stocks. Stonks compares every name on its list each time, buys the "
            "best ones and holds up to {n}. The script buys the one stock on your chart whenever "
            "the buy rule holds, also when Stonks would have picked others.",
            "Η επιλογή ανάμεσα σε μετοχές. Το Stonks συγκρίνει κάθε φορά όλα τα ονόματα της "
            "λίστας του, αγοράζει τα καλύτερα και κρατά έως {n}. Ο κώδικας αγοράζει τη μία "
            "μετοχή του γραφήματός σας όποτε ισχύει ο κανόνας αγοράς, ακόμη και όταν το Stonks "
            "θα διάλεγε άλλες.",
            n=top,
        )
    if spec.regime is not None:
        yield _said(
            "market_filter",
            "missing",
            "The market filter. In Stonks it holds back new buys while the market looks risky. "
            "The script has no filter, so it buys on those days too.",
            "Το φίλτρο αγοράς. Στο Stonks κρατά πίσω τις νέες αγορές όσο η αγορά δείχνει "
            "επικίνδυνη. Ο κώδικας δεν έχει φίλτρο, άρα αγοράζει και εκείνες τις ημέρες.",
        )
    if spec.breadth is not None:
        yield _said(
            "enough_names",
            "missing",
            "The check that enough names say yes. In Stonks it holds back new buys while too few "
            "do. The script sees one name, so it buys on those days too.",
            "Ο έλεγχος ότι αρκετοί τίτλοι λένε ναι. Στο Stonks κρατά πίσω τις νέες αγορές όσο το "
            "λένε λίγοι. Ο κώδικας βλέπει έναν τίτλο, άρα αγοράζει και εκείνες τις ημέρες.",
        )
    by_id = {ind.id: ind for ind in spec.indicators}
    if isinstance(by_id.get(spec.rank.by), FundamentalIndicator):
        yield _said(
            "company_ranking",
            "missing",
            "The company figure that orders the names. Stonks also skips a company whose figure "
            "it does not know. The script cannot tell.",
            "Το στοιχείο της εταιρείας που βάζει τα ονόματα σε σειρά. Το Stonks παραλείπει επίσης "
            "μια εταιρεία της οποίας δεν ξέρει το στοιχείο. Ο κώδικας δεν μπορεί να το ξέρει.",
        )
    names = len(set(spec.universe.tickers or ()))
    if names:
        yield _said(
            "names",
            "missing",
            "Your list of names. It has {n} and the script does not say which. Pick a chart of "
            "one of them.",
            "Η λίστα με τα ονόματά σας. Έχει {n} και ο κώδικας δεν λέει ποια. Διαλέξτε το γράφημα "
            "ενός από αυτά.",
            n=names,
        )
    if spec.universe.universe_id is not None:
        yield _said(
            "stored_list",
            "missing",
            "The stored list your strategy chooses from. The script does not know its names, or "
            "when each joined and left. Pick a chart of one of them.",
            "Η αποθηκευμένη λίστα από την οποία επιλέγει η στρατηγική σας. Ο κώδικας δεν ξέρει "
            "τους τίτλους της, ούτε πότε μπήκε και βγήκε ο καθένας. Διαλέξτε το γράφημα ενός από "
            "αυτούς.",
        )
    yield _said(
        "risk_rules",
        "missing",
        "The safety limits of a Stonks portfolio, such as the cap on one name, the loss limits "
        "and Stop trading.",
        "Τα όρια ασφαλείας ενός χαρτοφυλακίου του Stonks, όπως το ανώτατο όριο για ένα όνομα, τα "
        "όρια ζημίας και η Διακοπή συναλλαγών.",
    )
    if spec.tunables:
        yield _said(
            "ranges",
            "missing",
            "The ranges you let the lab try. The script has today's values only.",
            "Τα εύρη που αφήσατε το εργαστήριο να δοκιμάσει. Ο κώδικας έχει μόνο τις σημερινές "
            "τιμές.",
        )


# ---- works differently ----------------------------------------------------------


def different(
    spec: RuleSpec, *, share: float, cost: float | None, heavy: bool, volume: bool
) -> Iterator[PineNote]:
    """What the script does in another way than Stonks. ``share`` is the part
    of the money in one buy and ``cost`` the flat cost of a trade, in percent."""
    interval = Interval.parse(spec.interval)
    yield _said(
        "prices",
        "different",
        "The prices. TradingView uses its own data, and leaves dividends out unless you turn on "
        "the ADJ button under the chart. Stonks reads prices with dividends counted in.",
        "Οι τιμές. Το TradingView έχει δικά του δεδομένα και αφήνει έξω τα μερίσματα, εκτός αν "
        "ανοίξετε το κουμπί ADJ κάτω από το γράφημα. Το Stonks διαβάζει τιμές που μετρούν και τα "
        "μερίσματα.",
    )
    if spec.risk.has_price_exit:
        yield _said(
            "stops",
            "different",
            "The stops. Stonks watches them on prices without dividends. With ADJ on, the stops "
            "of the script count dividends too, so one can sell on another day.",
            "Τα stop. Το Stonks τα παρακολουθεί σε τιμές χωρίς μερίσματα. Με ανοιχτό το "
            "ADJ, τα stop του κώδικα μετρούν και τα μερίσματα, οπότε κάποιο μπορεί να πουλήσει "
            "άλλη ημέρα.",
        )
    yield _said(
        "history",
        "different",
        "The history. A chart loads a limited number of candles, so the first trade can come on "
        "another day.",
        "Το ιστορικό. Ένα γράφημα φορτώνει περιορισμένο αριθμό κεριών, οπότε η πρώτη συναλλαγή "
        "μπορεί να γίνει άλλη ημέρα.",
    )
    if share >= 99.0:
        yield _said(
            "size",
            "different",
            "The size. Each buy uses all the money of the test, so TradingView may buy a little "
            "less or skip a trade when the price opens higher than it closed.",
            "Το μέγεθος. Κάθε αγορά χρησιμοποιεί όλα τα χρήματα της δοκιμής, οπότε το TradingView "
            "μπορεί να αγοράσει λίγο λιγότερο ή να παραλείψει μια συναλλαγή όταν η τιμή ανοίγει "
            "ψηλότερα από το κλείσιμο.",
        )
    else:
        yield _said(
            "size",
            "different",
            "The size. Each buy uses {share} of the money, the size of one holding in Stonks. "
            "The rest stays in cash here, while Stonks would hold other names with it.",
            "Το μέγεθος. Κάθε αγορά χρησιμοποιεί το {share} των χρημάτων, όσο μία θέση στο "
            "Stonks. Τα υπόλοιπα μένουν εδώ σε μετρητά, ενώ το Stonks θα κρατούσε με αυτά άλλα "
            "ονόματα.",
            share=percent(share),
        )
    if cost is None:
        yield _said(
            "costs",
            "different",
            "The costs. The script counts none. Set your own in its Properties.",
            "Τα κόστη. Ο κώδικας δεν μετρά κανένα. Ορίστε τα δικά σας στις ιδιότητές του.",
        )
    else:
        yield _said(
            "costs",
            "different",
            "The costs. The script takes a flat {cost} of each buy and each sell, for the spread "
            "and the fee. Stonks also counts how much an order moves the price, and your "
            "broker's own fees when they are set up.",
            "Τα κόστη. Ο κώδικας κρατά σταθερά {cost} από κάθε αγορά και κάθε πώληση, για το "
            "άνοιγμα τιμών και την προμήθεια. Το Stonks μετρά επίσης πόσο μετακινεί την τιμή μια "
            "εντολή, και τις χρεώσεις του χρηματιστή σας όταν έχουν οριστεί.",
            cost=percent(cost),
        )
    if spec.interval != "1d":
        size = candle(interval)
        yield PineNote(
            "candles",
            "different",
            Said(
                f"The candles. TradingView can start and end a candle of {size.en} at another "
                "time than Stonks.",
                f"Τα κεριά. Το TradingView μπορεί να αρχίζει και να τελειώνει ένα κερί διάρκειας "
                f"{size.el} άλλη ώρα από το Stonks.",
            ),
        )
    if volume:
        yield _said(
            "volume",
            "different",
            "The volume. It depends on which exchanges TradingView counts for the symbol.",
            "Ο όγκος. Εξαρτάται από τα χρηματιστήρια που μετρά το TradingView για το σύμβολο.",
        )
    if heavy:
        yield _said(
            "heavy",
            "different",
            "The speed. The rules read a very long window, so TradingView may stop the script "
            "for taking too long.",
            "Η ταχύτητα. Οι κανόνες διαβάζουν πολύ μεγάλο παράθυρο, οπότε το TradingView μπορεί "
            "να σταματήσει τον κώδικα επειδή αργεί.",
        )
