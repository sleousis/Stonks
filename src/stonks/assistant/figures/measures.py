"""What a figure measures: the words of an answer and the keys of a tool
result, read into the same small set of measures (CHAT-GRND-1).

A measure has a parent, so "price" in an answer fits the ``close`` of a bar,
and "return" fits a yearly return. Two measures that are not on one line of
the tree are different things: a P/E is never a price. A key or a word this
list does not know says nothing, and nothing is held against it.

The words are matched on folded text (:func:`stonks.assistant.figures.words.fold`):
lower case, no accents, one sigma. Order matters, the first pattern that
matches at a place wins, so "price to earnings" comes before "price".
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from functools import cache, lru_cache
from typing import Literal

from stonks.assistant.figures.words import fold

Unit = Literal["money", "percent", "ratio", "count", "any"]


@dataclass(frozen=True)
class Measure:
    id: str
    label: str
    #: ``ratio``: never money and never a percent. ``any``: says nothing.
    unit: Unit
    #: A pattern over the folded words of an answer ("" when no word names it).
    words: str
    #: A pattern over a result key as words ("pe ratio" for ``pe_ratio``).
    keys: str
    parent: str | None = None
    #: A plus is a gain and a minus a loss.
    signed: bool = False
    #: Measures whose words may also describe this one.
    also: tuple[str, ...] = ()
    #: A word for many things: "cost", "value", "worth".
    vague: bool = False
    #: +1 counts gains and -1 losses: "178 fell" is no number of advancers.
    leans: int = 0


def _end_of_range(word: str, greek: str) -> str:
    """The words for a day's high or low, and not "a high P/E"."""
    of = r"(?: (?:price|of|on|was|is|at|for)\b|:)"
    return (
        rf"(?<=the ){word}\b(?={of})|(?:(?:to)?day['’]?s|day|intraday|daily|session) {word}\b"
        rf"|{greek} (?:τησ )?ημερασ|ημερησιο {greek}"
    )


#: Most specific first: the first pattern that matches at a place wins.
MEASURES: tuple[Measure, ...] = (
    # ---- valuation ratios
    Measure("pe_forward", "Forward P/E", "ratio", r"forward p\s?/\s?e(?:s|\b)|forward pe\b",
            r"forward pe|pe forward|forward p e", parent="pe"),
    Measure("pe", "P/E", "ratio",
            r"p\s?/\s?e(?:s|\b)|pe ratios?|pes?\b(?= of| is| at)|price[- /]to[- /]earnings"
            r"|price/earnings|earnings multiple|times (?:its |their )?earnings"
            r"|πολλαπλασιαστ\w+ κερδων|φορεσ τα κερδη",
            r"(?:trailing )?pe(?: ratio| ttm)?|p e(?: ratio)?|price to earnings|price earnings"
            r"(?: ratio)?", also=("earnings",)),
    Measure("pb", "P/B", "ratio", r"p\s?/\s?b\b|price[- ]to[- ]book(?: ratio)?|τιμη προσ λογιστικη",
            r"pb(?: ratio)?|p b(?: ratio)?|price to book"),
    Measure("ps", "P/S", "ratio", r"p\s?/\s?s\b|price[- ]to[- ]sales(?: ratio)?",
            r"ps(?: ratio)?|p s(?: ratio)?|price to sales", also=("revenue",)),
    Measure("peg", "PEG", "ratio", r"peg(?: ratio)?\b", r"peg(?: ratio)?"),
    Measure("ev_ebitda", "EV/EBITDA", "ratio", r"ev\s?/\s?ebitda", r"ev ebitda|ev to ebitda"),
    Measure("debt_to_equity", "Debt to equity", "any",
            r"debt[- ]to[- ]equity(?: ratio)?|d\s?/\s?e\b|ξενα προσ ιδια", r"debt to equity|de ratio"),
    # ---- accounts
    Measure("roe", "Return on equity", "percent",
            r"return on (?:shareholders'? )?equity|roe\b|αποδοση ιδιων κεφαλαιων",
            r"roe|return on equity"),
    Measure("roa", "Return on assets", "percent", r"return on assets|roa\b", r"roa|return on assets"),
    Measure("net_margin", "Net margin", "percent",
            r"net (?:profit )?margins?|καθαρο περιθωριο", r"net (?:profit )?margin|profit margin",
            parent="margin"),
    Measure("gross_margin", "Gross margin", "percent", r"gross margins?|μικτο περιθωριο",
            r"gross margin", parent="margin"),
    Measure("operating_margin", "Operating margin", "percent",
            r"operating margins?|λειτουργικο περιθωριο", r"operating margin", parent="margin"),
    Measure("broker_margin", "Margin at the broker", "money",
            r"(?:maintenance|initial) margin|margin requirement",
            r"(?:maintenance|initial) margin(?: change)?", parent="margin"),
    Measure("margin", "Margin", "any", r"margins?\b|περιθωρι\w+", r"margin", vague=True),
    Measure("dividend_yield", "Dividend yield", "percent",
            r"(?:dividend )?yields?\b|yielding|μερισματικ\w+ αποδοσ\w+|αποδοσ\w+ μερισματ\w+",
            r"(?:dividend |premium |annualized )?yield", also=("dividend",)),
    Measure("dividend", "Dividend", "money", r"dividends?\b|μερισμα\w*", r"dividends?|dps", vague=True),
    Measure("market_cap", "Market cap", "money",
            r"market[- ]cap(?:itali[sz]ation)?s?\b|κεφαλαιοποιησ\w+|χρηματιστηριακη αξια",
            r"market cap(?:italization)?|mcap", also=("value",)),
    Measure("eps", "Earnings per share", "money",
            r"eps\b|earnings per share|κερδη ανα μετοχη", r"eps(?: actual| estimate| diluted)?",
            parent="earnings"),
    Measure("net_income", "Net income", "money",
            r"net (?:income|profits?|earnings)|καθαρα κερδη", r"net (?:income|profit|earnings)",
            parent="earnings"),
    Measure("revenue", "Revenue", "money", r"revenues?\b|(?:net )?sales\b|εσοδα|πωλησεισ|κυκλο\w* εργασιων",
            r"revenues?|sales"),
    Measure("growth", "Growth", "percent", r"growth\b|αναπτυξη\w*", r"growth(?: yoy| \dy)?",
            parent="gain", signed=True),
    Measure("earnings", "Earnings", "money", r"earn(?:ings|ed|s)?\b", r"earnings", vague=True),
    # ---- risk and test results
    Measure("cagr", "Yearly return", "percent",
            r"cagr|annuali[sz]ed returns?|(?:annual|yearly) returns?|compound (?:annual )?(?:growth|return)"
            r"|ετησι\w+ αποδοσ\w+|αποδοσ\w+ ανα ετοσ",
            r"cagr|annuali[sz]ed return|annual return|yearly return(?: \w+)?", parent="return",
            signed=True),
    Measure("total_return", "Total return", "percent",
            r"(?:total|cumulative|final|overall) returns?|συνολικ\w+ αποδοσ\w+",
            r"(?:total|cumulative|final) return", parent="return", signed=True),
    Measure("drawdown", "Drawdown", "percent",
            r"(?:max(?:imum)?\.? )?draw-?downs?\b|max dd|μεγιστ\w+ πτωσ\w+|πτωσ\w+ απο (?:την )?κορυφ\w+",
            r"(?:max |current |largest )?draw ?down|max dd|worst drop", also=("gain", "loss")),
    Measure("implied_volatility", "Implied volatility", "percent",
            r"implied vol(?:atility)?|iv\b|τεκμαρτη μεταβλητοτητα", r"iv|implied vol(?:atility)?",
            parent="volatility"),
    Measure("volatility", "Volatility", "percent",
            r"volatilit(?:y|ies)|vol\b|standard deviation|μεταβλητοτητα\w*|τυπικη αποκλιση",
            r"volatility(?: \w+)?|vol|sigma"),
    Measure("deflated_sharpe", "Deflated Sharpe", "ratio",
            r"deflated sharpe(?: ratio)?|probabilistic sharpe(?: ratio)?", r"dsr|deflated sharpe|psr"),
    Measure("pbo", "Chance of overfitting", "any",
            r"pbo\b|(?:probability|chance|risk) of (?:backtest )?overfitting|overfitting (?:probability|risk)"
            r"|πιθανοτητα υπερπροσαρμογησ", r"pbo"),
    Measure("sharpe", "Sharpe ratio", "ratio", r"sharpe(?: ratio)?s?\b",
            r"(?:validation |rolling |benchmark |luck |residual )?sharpe"),
    Measure("sortino", "Sortino ratio", "ratio", r"sortino(?: ratio)?", r"sortino"),
    Measure("calmar", "Calmar ratio", "ratio", r"calmar(?: ratio)?", r"calmar"),
    Measure("profit_factor", "Profit factor", "ratio", r"profit factor|συντελεστ\w+ κερδουσ",
            r"(?:trade )?profit factor"),
    Measure("win_rate", "Win rate", "percent",
            r"win rate|hit rate|winning trades|of (?:them|the trades|trades|its trades) won"
            r"|(?:ποσοστο|μεριδιο) (?:επιτυχιασ|κερδοφορων\w*)(?: συναλλαγων)?", r"(?:win|hit) rate"),
    Measure("beta", "Beta", "ratio", r"beta\b|(?:δεικτη\w* )?βητα\b", r"beta"),
    Measure("correlation", "Correlation", "any", r"correlation\w*|συσχετισ\w+", r"correlation"),
    Measure("rsi", "RSI", "ratio", r"rsi\b", r"rsi(?: \d+)?"),
    # ---- money and holdings
    Measure("unrealised_pnl", "Unrealised profit or loss", "any",
            r"unreali[sz]ed (?:p&l|pnl|profits?|gains?|loss(?:es)?|return)"
            r"|μη πραγματοποιημεν\w+ (?:κερδ\w+|ζημι\w+)",
            r"unreali[sz]ed(?: pnl| pl| gain| loss)?(?: pct)?", parent="pnl", signed=True),
    Measure("realised_pnl", "Realised profit or loss", "any",
            r"reali[sz]ed (?:p&l|pnl|profits?|gains?|loss(?:es)?)",
            r"reali[sz]ed(?: pnl| pl| p l| gain| loss)?", parent="pnl", signed=True),
    Measure("pnl", "Profit or loss", "any",
            r"p&l|p&amp;l|pnl\b|(?:average |avg\.? )?win ?(?:/|and) ?loss|profits? (?:and|or|/|&) loss(?:es)?|gains? (?:and|or|/|&) loss(?:es)?"
            r"|κερδοζημι\w+|κερδ\w+ (?:και|η|/) ζημι\w+",
            r"(?:total |day |other day |avg |high water )?(?:pnl|p l|profit)(?: base| pct)?"
            r"|κερδ(?:οσ|η)(?: ?/ ?ζημι(?:α|εσ))?",
            parent="gain", signed=True, also=("return", "win", "loss"), vague=True),
    Measure("loss", "Loss", "any",
            r"(?:average|avg\.?|largest|biggest) (?:loss(?:es)?\b|loser\b|losing trade)|μεση ζημια",
            r"(?:avg |largest |max |hard )?loss(?:es)?(?: \w+)?|ζημι(?:α|εσ)", also=("gain", "pnl"), vague=True),
    Measure("win", "Win", "any",
            r"(?:average|avg\.?|largest|biggest) (?:win\b(?! ?(?:/|and) ?loss)|winner\b|winning trade)|μεσο κερδοσ",
            r"(?:avg |largest )?win", also=("gain", "pnl"), vague=True),
    Measure("weight", "Share of the portfolio", "percent",
            r"weights?\b|weightings?|allocations?|allocated"
            r"|of (?:the|your|my|its|this) (?:whole |total |entire )?(?:portfolio|book|account|holdings)"
            r"|βαρο\w*|σταθμισ\w+|του χαρτοφυλακιου|στο χαρτοφυλακιο",
            r"(?:target |current |top )?weight(?: after| before)?|allocation|share of portfolio"),
    Measure("avg_cost", "Average cost", "money",
            r"average (?:cost|price|entry)(?: per share| price)?|avg\.? (?:cost|price)|cost per share"
            r"|μεσ\w+ (?:κοστοσ|τιμη)(?: κτησησ| αγορασ)?",
            r"avg cost|average cost|cost per share", parent="price",
            also=("cost", "entry_price", "fill_price"), vague=True),
    Measure("cost_basis", "Cost basis", "money", r"cost basis|κοστοσ κτησησ", r"cost basis",
            also=("cost", "value")),
    Measure("buying_power", "Buying power", "money", r"buying power|αγοραστικη δυναμη",
            r"buying power(?: \w+)?|available funds"),
    Measure("cash", "Cash", "money", r"cash\b|μετρητ\w+|ρευστ\w+",
            r"(?:settled |initial |starting )?cash(?: before| after)?", vague=True),
    Measure("value", "Value", "money",
            r"(?:market |total |portfolio |account )?values?\b|worth\b|valued at|equity\b|nav\b|notional"
            r"|αξι(?:α|ζ)\w*|αποτιμα\w+",
            r"(?:market |total |positions |account |end |start |latest |direct |fund |previous |snapshot total )?"
            r"value(?: base)?|equity|nav|net liquidation|(?:filled |estimated )?notional", also=("cost",), vague=True),
    Measure("dollar_volume", "Traded value", "money", r"dollar volume|traded value|αξια συναλλαγων",
            r"dollar volume(?: \w+)?|traded value|adv notional", parent="volume"),
    Measure("volume", "Volume", "count", r"volumes?\b|shares traded|ογκο\w*", r"(?:avg )?volume|adv",
            also=("quantity",)),
    Measure("trade_count", "Trades", "count",
            r"(?:round[- ]trip )?trades\b(?! (?:at|near|around|for|above|below|between|in|on|under|over|up"
            r"|down|slightly|just)\b)|transactions|συναλλαγ\w+", r"(?:n |total )?trades|trade count"),
    Measure("quantity", "Shares held", "count",
            r"(?:number of )?shares (?:held|owned)|number of shares|quantit(?:y|ies)|qty|units held"
            r"|contracts\b|ποσοτητα\w*|τεμαχια|πληθοσ μετοχων",
            r"(?:filled |remaining |requested |target |original |current )?(?:quantity|qty|shares|contracts)", vague=True),
    Measure("fees", "Fees", "any", r"fees?\b|commissions?|slippage|προμηθει\w+",
            r"(?:total |est(?:imated)? |avg |average )?(?:fees?|commissions?|slippage)(?: paid| bps)?",
            parent="cost"),
    Measure("cost", "Cost", "any", r"(?:trading |transaction )?costs?\b|κοστ\w+|κοστιζ\w+|εξοδα",
            r"(?:total |trading |est(?:imated)? )?costs?", vague=True),
    Measure("advancers", "Stocks that rose", "count", r"advancers|gainers", r"advancers|gainers",
            also=("gain",), leans=1),
    Measure("decliners", "Stocks that fell", "count", r"decliners|losers|fallers",
            r"decliners|losers|fallers", also=("gain",), leans=-1),
    Measure("new_highs", "New highs", "count", r"new (?:\d+[- ]week )?highs?", r"new highs?",
            leans=1),
    Measure("new_lows", "New lows", "count", r"new (?:\d+[- ]week )?lows?", r"new lows?", leans=-1),
    # the length of a list: no word names it, "214 trades" may be one
    Measure("rows", "Count", "count", "", "", also=("trade_count",)),
    # ---- prices
    Measure("open", "Open", "money", r"opened\b|opening price|opens? at|open\b(?! (?:orders|positions|trades|interest))"
            r"|ανοιγμα|ανοιξ\w+", r"open(?:ing price)?", parent="price"),
    Measure("close", "Close", "money", r"clos(?:e|es|ed|ing)\b(?: prices?)?(?! to\b)|κλεισιμο\w*|εκλεισ\w+",
            r"(?:adj |last |vendor |prev(?:ious)? )?close(?: price)?", parent="price",
            also=("high", "low")),
    Measure("high", "Day high", "money", _end_of_range("high", "υψηλο"), r"high|day high", parent="price"),
    Measure("low", "Day low", "money", _end_of_range("low", "χαμηλο"), r"low|day low", parent="price"),
    Measure("limit_price", "Limit price", "money", r"limit price|limit orders? (?:at|for)|(?:at|against) (?:a|your|the) limit of|your limit (?:of|was|is)\b"
            r"|οριακη τιμη",
            r"limit price", parent="price"),
    Measure("stop_price", "Stop price", "money",
            r"stop price|stop[- ]loss (?:price|level|at)|stopped out at|τιμη stop",
            r"stop(?: price| level)?",
            parent="price"),
    Measure("target_price", "Target price", "money", r"price targets?|target prices?|τιμη στοχοσ",
            r"target price|price target", parent="price"),
    Measure("strike", "Strike", "money", r"strikes?\b", r"strike", parent="price"),
    Measure("fill_price", "Fill price", "money",
            r"fill price|(?:filled|executed)\s+(?:\w+\s+){0,3}?(?:at|for)\b|τιμη εκτελεσησ|εκτελεσ\w+ στ\w+",
            r"(?:avg |average )?fill(?:ed)? price", parent="price",
            also=("entry_price", "exit_price", "avg_cost"), vague=True),
    Measure("entry_price", "Entry price", "money",
            r"entry price|bought\s+(?:\w+\s+){0,2}at|in at|τιμη αγορασ|αγορασ\w+ στ\w+|αγορασ\w+\s+(?:\w+\s+){0,2}στα", r"entry(?: price| px)?",
            parent="price", also=("fill_price",), vague=True),
    Measure("exit_price", "Exit price", "money", r"exit price|sold\s+(?:\w+\s+){0,2}at|out at|τιμη πωλησησ|πουλησ\w+\s+(?:\w+\s+){0,2}στα",
            r"exit(?: price| px)?", parent="price", also=("fill_price",), vague=True),
    Measure("price", "Price", "money",
            r"(?:share |stock )?prices?\b|priced at|trad(?:es|ed|ing) (?:at|near|around|for)\b(?! (?:an? |its |about )*(?:\w+ )?(?:p\s?/|pe\b|multiple))"
            r"|quoted at"
            r"|τιμ(?:η|ησ|εσ|ων)\b|διαπραγματευετ\w+",
            r"(?:reference |last |arrival |decision |benchmark |market )?price|px|last|mark|quote|vwap", vague=True),
    # ---- gains
    Measure("benchmark_return", "Return of the benchmark", "percent",
            r"(?:benchmark|index|market)(?:'s)? returns?|αποδοσ\w+ του δεικτη",
            r"(?:benchmark|bench|index|market)(?: total)? (?:returns?|cagr|performance)",
            parent="return", signed=True),
    Measure("return", "Return", "percent", r"returns?\b|returned\b|performance|[ym]td\b|(?:year|month) to date|αποδοσ\w+|επιδοσ\w+",
            r"(?:\w+ )?(?:returns?|twr|mwr|performance)(?: pct| percent)?(?: \d+[dmwy]| ytd| mtd)?|mtd|ytd",
            parent="gain", signed=True, also=("pnl", "unrealised_pnl", "realised_pnl"), vague=True),
    Measure("gain", "Change", "any", r"μεταβολ\w+|changes?\b|moves?\b|surprise|εκπληξη",
            r"(?:(?:day|daily|week|weekly|month|monthly|year|price|net) )?(?:change|chg|gain|move)"
            r"(?: pct| percent)?(?: \d+[dmwy]| base)?|surprise percent",
            signed=True, vague=True),
)  # fmt: skip

BY_ID: dict[str, Measure] = {m.id: m for m in MEASURES}
#: Measures that are a gain or a loss already: "the average winner made 182.40".
SIDED = frozenset({"drawdown", "win", "loss"})
#: What something stands at, which nobody wins or loses as such.
_LEVELS = frozenset({"cash", "buying_power", "value", "price", "market_cap", "cost_basis"})

_WORDS = re.compile("|".join(f"(?P<{m.id}>(?<!\\w)(?:{m.words}))" for m in MEASURES if m.words))
_KEYS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (m.id, re.compile(rf"(?:{m.keys})")) for m in MEASURES
)
#: Words of a key that say how a value was worked out, not what it is.
_KEY_NOISE = re.compile(r"\b(?:pct|percent|usd|eur|gbp|value of|base)\b")
_SPLIT = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|[^A-Za-z0-9&/%]+")
#: Keys that name the unit of the value beside them, or say it themselves.
_PERCENT_KEY = re.compile(
    r"(?:^|_)(?:pct|percent|(?<!per_)share|fraction)$|(?<!fx)(?<!exchange)_rate$|(?:^|_)pct_|percent"
)
_COUNT_KEY = re.compile(
    r"^(?:n_\w+|\w*_?count|rows|days|limit|offset|matched|candidates|members|wins|losses"
    r"|advancers|decliners|unchanged|new_highs|new_lows|sessions|bars|holdings|orders|fills)$"
)


def in_words(folded: str) -> list[tuple[int, int, str]]:
    """The measures the folded text names: ``(start, end, id)`` in order."""
    return [(m.start(), m.end(), str(m.lastgroup)) for m in _WORDS.finditer(folded)]


def key_words(key: str) -> str:
    """A result key or a column header as lower case words."""
    return " ".join(p for p in _SPLIT.split(key) if p).lower()


def of_name(name: str) -> str | None:
    """The one measure ``name`` is a name of: "Dividend yield" and not
    "Value tilt"."""
    # a Greek column header keeps its letters: "Κέρδος"
    plain = key_words(name) if name.isascii() else fold(name).strip()
    for text in (plain, " ".join(_KEY_NOISE.sub(" ", plain).split())):
        for mid, pattern in _KEYS:
            if text and pattern.fullmatch(text):
                return mid
    return None


@lru_cache(maxsize=4096)
def of_key(key: str) -> frozenset[str]:
    """What the value under ``key`` measures. Empty: the key does not say."""
    whole = of_name(key)
    if whole is not None:
        return frozenset((whole,))
    # two measures in one key: "revenue_growth" is both
    found = {mid for _, _, mid in in_words(fold(key.replace("_", " ")))}
    return frozenset(found)


def unit_of(key: str, measures: Iterable[str], *, whole: bool) -> Unit:
    """The unit of a value from its key and measures. ``whole``: the value
    is a whole number, so a key such as ``total`` may be a count."""
    low = "_".join(key_words(key).split())
    if _PERCENT_KEY.search(low):
        return "percent"
    if whole and _COUNT_KEY.match(low):
        return "count"
    held = set(measures)
    units: set[Unit] = {BY_ID[m].unit for m in held if BY_ID[m].unit != "any"}
    if "percent" in units:  # "revenue_growth" is a percent, not money
        return "percent"
    # "volume_change" may be a number of shares or a percent
    return next(iter(units)) if len(held) == 1 and units else "any"


def _line(mid: str) -> tuple[str, ...]:
    """The measure and its parents."""
    out: list[str] = []
    at: str | None = mid
    while at is not None:
        out.append(at)
        at = BY_ID[at].parent
    return tuple(out)


@cache
def fits(said: str, held: str) -> bool:
    """Whether the words of measure ``said`` may describe a value of ``held``."""
    up = _line(held)
    return said in up or held in _line(said) or any(said in BY_ID[m].also for m in up)


def is_level(held: Collection[str]) -> bool:
    """Whether a value is only what something stands at: cash, a price."""
    return bool(held) and all(_LEVELS.intersection(_line(m)) for m in held)


def narrows(said: str, held: str) -> bool:
    """Whether ``said`` is one kind of ``held``: "average cost" for a price."""
    return said != held and held in _line(said)


def agree(said: Iterable[str], held: Iterable[str]) -> bool:
    """Whether any measure said fits any measure held. True when either side
    does not say."""
    a, b = tuple(said), tuple(held)
    return not a or not b or any(fits(x, y) for x in a for y in b)


def is_signed(measures: Iterable[str]) -> bool:
    return any(BY_ID[m].signed for m in measures)


def leaning(measures: Iterable[str]) -> int:
    """+1 for a count of gains, -1 for one of losses, 0 for anything else."""
    return next((BY_ID[m].leans for m in measures if BY_ID[m].leans), 0)


def label_of(measures: Iterable[str]) -> tuple[str, str] | None:
    """``(id, label)`` of a value's measure for the reader, or None: the
    first measure in the list's order, so the most specific one."""
    held = set(measures)
    for m in MEASURES:
        if m.id in held:
            return m.id, m.label
    return None


__all__ = [
    "BY_ID",
    "MEASURES",
    "SIDED",
    "Measure",
    "Unit",
    "agree",
    "fits",
    "in_words",
    "is_level",
    "is_signed",
    "key_words",
    "label_of",
    "leaning",
    "narrows",
    "of_key",
    "of_name",
    "unit_of",
]
