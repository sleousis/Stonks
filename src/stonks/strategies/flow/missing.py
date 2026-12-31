"""What people ask of a strategy and no block can do (REQ-FLOW-AI-2).

The assistant names these instead of putting a simpler rule in their place.
A model may overlook one, so the server reads the person's own words too:
:func:`asked_for` finds what a sentence asks for. A word that says the
opposite just before it ("without news") is no request.

A new block that does one of these takes its entry out of :data:`MISSING`.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from stonks.strategies.flow.words import Words


@dataclass(frozen=True)
class Missing:
    id: str
    #: What is missing, as the start of a sentence in both languages.
    name: Words
    #: What to look for, in lower case with accents removed.
    pattern: str


MISSING: tuple[Missing, ...] = (
    Missing(
        "news",
        Words("News and what people write", "Οι ειδήσεις και όσα γράφει ο κόσμος"),
        r"\b(?:news|headlines?|tweets?|twitter|reddit|sentiment|social media)\b"
        r"|\b(?:ειδησε\w*|ειδησ\w*|τιτλοι ειδησεων|δημοσιευμα\w*|κοινωνικα δικτυα)\b",
    ),
    Missing(
        "earnings_day",
        Words("The day a company reports results", "Η ημέρα που μια εταιρεία δίνει αποτελέσματα"),
        r"\b(?:earnings (?:day|date|report|release|announcement|call|surprise|season)s?"
        r"|(?:before|after|around) (?:the )?earnings|reports? (?:its )?(?:earnings|results))\b"
        r"|\b(?:ανακοινωσ\w* (?:των )?(?:αποτελεσματων|κερδων)"
        r"|(?:πριν|μετα) (?:απο )?τα αποτελεσματα)\b",
    ),
    Missing(
        "dividends",
        Words("Dividends", "Τα μερίσματα"),
        r"\bdividends?\b|\bμερισμα\w*\b",
    ),
    Missing(
        "insiders",
        Words("What insiders and analysts do", "Οι κινήσεις των στελεχών και των αναλυτών"),
        r"\b(?:insiders?|analysts?|price targets?|upgrades? by|hedge funds? (?:buy|hold)\w*)\b"
        r"|\b(?:αναλυτ\w*|στελεχ\w* (?:της εταιρειας )?(?:αγορα\w*|πουλ\w*))\b",
    ),
    Missing(
        "options",
        Words("Options", "Τα δικαιώματα (options)"),
        r"\b(?:call options?|put options?|covered calls?|options? (?:contracts?|trades?|strategy)"
        r"|(?:buy|sell|write|trade) (?:calls|puts|options))\b|\bδικαιωματα (?:αγορας|πωλησης)\b",
    ),
    Missing(
        "short",
        Words(
            "Selling short, outside the Pairs block",
            "Οι ανοιχτές πωλήσεις, εκτός από το μπλοκ Ζευγάρια",
        ),
        r"\b(?:short[- ]sell\w*|sell(?:ing)? short|go(?:es|ing)? short|shorts?"
        r" (?:the|a|any|every|stocks|names|it|them|those)|short (?:positions?|side|legs?))\b"
        r"|\bbet(?:s|ting)? against\b|\b(?:σορταρ\w*|ανοιχτ\w* πωλησ\w*)\b",
    ),
    Missing(
        "borrowed",
        Words("Trading with borrowed money", "Οι συναλλαγές με δανεικά"),
        r"\b(?:on margin|leveraged?|with leverage|\d+x leverage|borrow(?:ed|ing)? money)\b"
        r"|\b(?:μοχλευσ\w*|με δανεικα)\b",
    ),
    Missing(
        "days_held",
        Words("Selling after a set number of days", "Η πώληση μετά από συγκεκριμένο αριθμό ημερών"),
        r"\b(?:sells?|exits?|closes?|gets? out)(?: \w+){0,4} after (?:\d+|a|one|two|three|five|ten)"
        r" (?:trading )?(?:days?|weeks?|months?|bars?)\b"
        r"|\bholds?(?: \w+){0,3} for (?:exactly |only )?\d+ (?:trading )?(?:days?|weeks?|months?)\b"
        r"|\bπουλ\w*(?: \w+){0,4} μετα απο \d+ (?:ημερ\w*|μερ\w*|εβδομαδ\w*|μην\w*)\b",
    ),
    Missing(
        "in_parts",
        Words("Buying or selling in parts", "Η αγορά ή η πώληση σε μέρη"),
        r"\b(?:scale (?:in|out)|sell half|take half|partial (?:profits?|exits?|sales?)"
        r"|add to (?:the )?winners?|average down|pyramid\w*)\b"
        r"|\b(?:πουλ\w* τ\w+ μισ\w+|σταδιακ\w* (?:αγορ\w*|πωλησ\w*))\b",
    ),
    Missing(
        "limit_orders",
        Words("A price limit on the order itself", "Όριο τιμής στην ίδια την εντολή"),
        r"\blimit orders?\b|\bοριακ\w* εντολ\w*\b",
    ),
    Missing(
        "sectors",
        Words("Sectors and how much goes into each", "Οι κλάδοι και το πόσο πάει στον καθένα"),
        r"\b(?:sectors?|industr(?:y|ies))\b|\bκλαδ(?:ος|ου|ο|οι|ων|ους)\b",
    ),
    Missing(
        "company_size",
        Words("How big a company is", "Το μέγεθος της εταιρείας"),
        r"\b(?:market cap(?:itali[sz]ation)?|small[- ]caps?|large[- ]caps?|mid[- ]caps?)\b"
        r"|\b(?:κεφαλαιοποιησ\w*)\b",
    ),
    Missing(
        "time_of_day",
        Words(
            "A time of the day, such as the first half hour",
            "Μια ώρα της ημέρας, όπως το πρώτο μισάωρο",
        ),
        r"\b(?:opening range|first (?:half )?hour|last (?:half )?hour|first \d+ minutes"
        r"|at (?:the )?(?:market )?open(?:ing)? bell|vwap)\b"
        r"|\b(?:πρωτ\w+ (?:μισαωρο|ωρα)|τελευται\w+ (?:μισαωρο|ωρα))\b",
    ),
    Missing(
        "own_model",
        Words("Training a model of your own", "Η εκπαίδευση δικού σας μοντέλου"),
        r"\b(?:train(?:ed|ing)? (?:a |an |my |your )?(?:\w+ )?(?:model|network|classifier)"
        r"|neural network|machine learning|gradient boost\w*|reinforcement learning)\b"
        r"|\b(?:νευρωνικ\w* δικτυ\w*|μηχανικ\w* μαθησ\w*|εκπαιδευ\w* (?:ενα )?μοντελο)\b",
    ),
    Missing(
        "chart_shapes",
        Words("Shapes in a chart", "Τα σχήματα σε ένα γράφημα"),
        r"\b(?:head and shoulders|cup and handle|double (?:top|bottom)|triangles?|flags?"
        r"|pennants?|wedges?|harmonic|fibonacci|elliott|trend ?lines?|candlestick patterns?)\b"
        r"|\b(?:κεφαλι και ωμοι|διπλ\w+ (?:κορυφη|πυθμενας)|φιμπονατσι|γραμμ\w+ τασης)\b",
    ),
)

_FOUND = {m.id: re.compile(m.pattern) for m in MISSING}
#: A word up to three words before that turns a request around.
_NOT = re.compile(
    r"\b(?:without|not|no|never|don't|do not|ignore|ignoring|skip|forget|leave out|instead of"
    r"|except|χωρις|οχι|μην|μη|δεν|αγνοησε|αντι για|εκτος απο)\s+(?:\S+\s+){0,2}$"
    # "drop the news", but not "when prices drop on news"
    r"|\bdrop\s+(?:(?:the|any|all)\s+)?$"
)
#: The Pairs block sells one of its two names short.
_PAIR = re.compile(r"\bpairs?\b|\bζευγ\w*")


def _plain(text: str) -> str:
    spread = unicodedata.normalize("NFD", text.lower().replace("\u2019", "'"))
    return "".join(c for c in spread if unicodedata.category(c) != "Mn")


def asked_for(text: str) -> list[Missing]:
    """Everything ``text`` asks for that no block can do, in the order of
    :data:`MISSING`."""
    plain = _plain(text)
    out: list[Missing] = []
    for item in MISSING:
        if item.id == "short" and _PAIR.search(plain):
            continue
        for found in _FOUND[item.id].finditer(plain):
            if _NOT.search(plain[: found.start()]) is None:
                out.append(item)
                break
    return out
