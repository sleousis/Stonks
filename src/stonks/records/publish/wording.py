"""Words a public record may never use (REQ-LEAD-PUB-5): a promise
(guaranteed, safe profit) or a push to act (join now), in English and
Greek. The label the owner writes goes through here before it is public,
and ``tests/unit/test_records_publish_words.py`` puts every fixed text of
the public pages through it on each CI run.
"""

from __future__ import annotations

import re
import unicodedata

_EN = (
    r"guarante\w*",
    r"risk[ -]?free",
    r"no risk",
    r"without (?:any )?risk",
    r"(?:safe|sure|certain|easy|assured) (?:profits?|gains?|returns?|money|win|wins|thing)",
    r"(?:can(?:'|’)?t|cannot|never|won(?:'|’)?t) (?:lose|fail)",
    r"get rich",
    r"double your money",
    r"(?:join|buy|act|sign up|subscribe|invest|start|copy (?:it|this|me)) (?:now|today)",
    r"join (?:us|me)",
    r"hurry",
    r"last chance",
    r"limited time",
    r"(?:do not|don(?:'|’)?t) miss",
    r"will (?:earn|double|make you|profit)",
)
#: Without accents: :func:`_plain` takes them away first.
_EL = (
    r"εγγυημεν\w*",
    r"εγγυηση\w*",
    r"εγγυ(?:ωμαι|ομαστε|αται|ουμαι|ουμαστε)",
    r"(?:χωρις|διχως|μηδενικ\w+) (?:κανενα |καμια )?(?:ρισκο|κινδυνο)",
    r"(?:ασφαλ\w+|σιγουρ\w+|βεβαι\w+|ευκολ\w+) (?:κερδ\w+|αποδοσ\w+|χρημα\w*|λεφτα)",
    r"δεν (?:χανει|χανεις|χανετε|μπορει να χασει)",
    r"(?:μπειτε|μπες|εγγραφειτε|εγγραψου|αγοραστε|επενδυστε|ξεκινηστε|αντιγραψτε) (?:τωρα|σημερα)",
    r"βιαστ\w+",
    r"τελευταια ευκαιρια",
    r"μη(?:ν)? (?:το |την )?χασ\w+",
    r"πλουτιστε|γινετε πλουσι\w+",
    r"διπλασιαστε",
)
_WORDS = re.compile(r"(?<!\w)(?:" + "|".join((*_EN, *_EL)) + r")(?!\w)")


def _plain(text: str) -> str:
    """Lower case, one space between words, without accents."""
    split = unicodedata.normalize("NFD", text)
    bare = "".join(c for c in split if not unicodedata.combining(c))
    return " ".join(bare.lower().split())


def promising_words(text: str) -> list[str]:
    """Each promise or push to act in ``text``, as it was found."""
    return sorted({m.group(0) for m in _WORDS.finditer(_plain(text))})
