"""Numbers of an answer that are part of a name or a time span, not figures:
"S&P 500", "the last 30 days", "50-day average", "top 10", "VaR 95%"."""

from __future__ import annotations

import re

from stonks.assistant.figures.words import fold

_INDEX = re.compile(
    r"\b(?:s&p|s&amp;p|s and p|sp|spx|nasdaq|ndx|russell|ftse|msci|dax|mdax|cac|nikkei|topix"
    r"|(?:euro )?stoxx(?: europe)?|asx|csi|kospi|tsx|ibex|smi|aex|omx\w*|dow(?: jones)?|crsp|wilshire"
    r"|fortune|ftse/athex)[ -]?\d{2,4}\b(?![.,]\d|%)"
)
_SPAN_UNIT = r"(?:(?:trading|calendar|business) )?(?:minute|hour|day|session|week|month|quarter|year|bar)s?\b"
_GREEK_SPAN = (
    r"(?:λεπτ\w+|ωρ(?:εσ|ων)|ημερ(?:εσ|ων)|μερεσ|συνεδριασε\w+|εβδομαδ\w+|μην(?:εσ|ων)|τριμην\w+"
    r"|χρον(?:ια|ων)|ετ(?:η|ων))\b"
)
#: Forms in which a number only says how long or how many were asked for.
_SPANS = re.compile(
    rf"(?<!\d)(?P<a>\d{{1,6}})-{_SPAN_UNIT}"
    rf"|\b(?:last|past|next|previous|prior|trailing|rolling|over|within|every|first|τελευται\w+"
    rf"|επομεν\w+|προηγουμεν\w+)\s+(?:the\s+)?(?:(?:last|past|next)\s+)?(?P<b>\d+)[ -]"
    rf"(?:{_SPAN_UNIT}|{_GREEK_SPAN})"
    rf"|(?<!\d)(?P<c>\d{{1,6}})[ -]{_SPAN_UNIT}(?= (?:moving|simple|exponential|average|high|low|return|window|volatility|range|change))"
    rf"|\b(?:returns?|change|performance|volatility|volume|average|growth|high|low),? \(?(?P<g>\d+)[ -]?"
    rf"(?:{_SPAN_UNIT}|{_GREEK_SPAN}|[dwmy]\b)"
    r"|(?<!\d)(?P<d>\d{1,6}) (?:ημερων|εβδομαδων|μηνων|ετων|χρονων)\b"
    r"|\b(?:top|bottom|κορυφαι\w+|πρωτ(?:οι|εσ|α|ουσ))\s+(?P<e>\d+)\b(?![.,]\d|%)"
    r"|(?<!\d)(?P<h>\d{1,6})[-/]\d+ (?:months? )?(?:momentum|reversal|cross|crossover|split)\b|\b(?:1|one) in (?P<i>\d+)\b"
    r"|\b(?:rsi|sma|ema|atr|macd|adx)\s?\(\s?(?P<f>\d+)"
    # the level of a "VaR 95%", a "95% confidence interval" and "on 95% of days"
    r"|\bvar \(?(?P<j>9\d(?:[.,]\d)?)\s?%|(?P<k>9\d(?:[.,]\d)?)\s?% (?:var|confiden(?:ce|t)|ci"
    r"|of (?:(?:the|all) )?(?:trading )?days|των ημερων|βεβαιοτητα|εμπιστοσυνη\w*)\b"
)


def index_names(text: str) -> list[tuple[int, int]]:
    """Where the text names an index with a number in its name."""
    return [m.span() for m in _INDEX.finditer(fold(text))]


def time_spans(text: str) -> frozenset[int]:
    """Where each number starts that is a length of time or a "top 10"."""
    return frozenset(
        m.start(group) for m in _SPANS.finditer(fold(text)) for group in "abcdefghijk" if m[group]
    )


__all__ = ["index_names", "time_spans"]
