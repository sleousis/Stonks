"""The last answer of a turn that stops early (CHAT-FAIL-1).

A turn can run out of time or steps, or repeat itself. It still ends with
an answer: the model gets one call without tools to say what it found and
what is missing. When that call gives nothing, the code writes a short
answer itself from what ran.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from stonks.assistant import catalog, job_wait

#: The ending of a turn whose time ran out.
DEADLINE = "deadline"
REQUEST = (
    "Stop calling tools now. In plain markdown, summarise what you found so far and what is "
    "still open, in the language the person writes in. Do not call any tool."
)
SHORT_OF_TIME = "The time for this answer is nearly over, so keep it short. "
#: The reason code of a call the turn had no time for, and what the model reads.
OUT_OF_TIME_REASON = "out_of_time"
OUT_OF_TIME = "Not run: the time for this answer ran out."
#: What Keep going asks for: the turn before it ended on a summary.
KEEP_GOING = "Keep going: do what was still open, then give the full answer."
#: A job the turn saw unfinished. It may have ended since, so this says when.
STILL_RUNNING = "(still running when last checked)"

#: A Greek word. One letter is a symbol (a beta, a delta), not a language.
_GREEK_WORD = re.compile(r"[\u0370-\u03ff\u1f00-\u1fff]{2,}")

#: The loop's own tools and the looks at a job say nothing about what was read.
_NOT_READ = frozenset({*catalog.META_TOOLS, *job_wait.JOB_READERS})


def _labels(tools: Iterable[Any]) -> list[str]:
    """The tools in people's words, each once."""
    return list(dict.fromkeys(catalog.label(str(t)) for t in tools if t not in _NOT_READ))


def done(payloads: Sequence[Mapping[str, Any]]) -> list[str]:
    """What the turn's tools did, in plain words."""
    return _labels(p["tool"] for p in payloads)


def missing(
    trace: Sequence[Mapping[str, Any]],
    payloads: Sequence[Mapping[str, Any]],
    not_started: Sequence[str],
) -> list[str]:
    """What the turn did not get, in plain words: calls that failed and were
    not tried again with success, calls it had no time for (``not_started``)
    and jobs that had not ended when the turn last saw them."""
    worked = {(t["tool"], t["argumentsSha256"]) for t in trace if t["status"] == "done"}
    failed = [
        t["tool"]
        for t in trace
        if t["status"] in ("failed", "timed_out")
        and (t["tool"], t["argumentsSha256"]) not in worked
    ]
    jobs: dict[str, str | None] = {}
    for p in payloads:
        job = job_wait.job_of(p.get("result"))
        if job is not None:
            running = job["status"] in job_wait.RUNNING_STATUSES
            kind = str(job["kind"]).replace("_", " ")
            jobs[str(job["id"])] = f"the {kind} {STILL_RUNNING}" if running else None
    return [*_labels([*failed, *not_started]), *dict.fromkeys(j for j in jobs.values() if j)]


def request(ending: str, open_items: Sequence[str]) -> str:
    """The note that asks the model for its last answer."""
    first = SHORT_OF_TIME if ending == DEADLINE else ""
    still = f" Not finished: {', '.join(open_items)}. Say so." if open_items else ""
    return first + REQUEST + still


def is_greek(text: str) -> bool:
    """Whether a person's message is written in Greek."""
    return _GREEK_WORD.search(text) is not None


def by_code(
    ending: str, read: Sequence[str], open_items: Sequence[str], *, greek: bool = False
) -> str:
    """The answer when the model wrote none. It names steps and holds no figure."""
    jobs = [i for i in open_items if i.endswith(STILL_RUNNING)]
    if greek:
        return _by_code_greek(ending, read, len(open_items) > len(jobs), bool(jobs))
    lines = [
        "There was no time left to write a full answer."
        if ending == DEADLINE
        else "The model did not write an answer.",
        "",
        f"- Done: {', '.join(read) if read else 'nothing yet'}.",
    ]
    if open_items:
        lines.append(f"- Not finished: {', '.join(open_items)}.")
    if jobs:
        lines.append("- A job goes on by itself. Its result will be on the Jobs page.")
    if read:
        lines += ["", "Open the steps above to see what they found."]
    return "\n".join(lines)


def _by_code_greek(ending: str, read: Sequence[str], steps_open: bool, job_open: bool) -> str:
    """The same answer in Greek. The step names have Greek words only on the
    page, so this points at the steps above instead of naming them."""
    lines = [
        "Δεν έμεινε χρόνος για μια πλήρη απάντηση."
        if ending == DEADLINE
        else "Το μοντέλο δεν έγραψε απάντηση.",
        "",
        "- Ανοίξτε τα βήματα παραπάνω για να δείτε τι βρήκαν."
        if read
        else "- Δεν έχει διαβαστεί τίποτα ακόμη.",
    ]
    if steps_open:
        lines.append("- Κάποια βήματα δεν ολοκληρώθηκαν. Θα τα δείτε και αυτά παραπάνω.")
    if job_open:
        lines.append(
            "- Μια εργασία συνεχίζεται μόνη της. Το αποτέλεσμά της θα είναι στη σελίδα Εργασίες."
        )
    return "\n".join(lines)
