"""The stored results of ``stonks assistant eval`` and the gate over them
(CHAT-OBS-8, CHAT-OBS-9).

An entry of ``eval_baseline.json`` is one whole run of the eval set by one
model: its rates, the names of the cases it ran and why each failed one
failed. The gate refuses a run that scores lower than an earlier one, and a
run that left out cases the earlier one had, because a set that lost its hard
cases scores higher without the model being better.
"""

from __future__ import annotations

import json
from collections.abc import Collection
from pathlib import Path
from typing import Any

BASELINE_FILE = Path(__file__).with_name("eval_baseline.json")

#: Cases taken out of the eval set on purpose. A name that disappears from
#: the set without being listed here fails the gate.
RETIRED_CASES: frozenset[str] = frozenset()


def load_baseline(path: Path | None = None) -> list[dict[str, Any]]:
    """Every stored result, oldest first (``path``: another file, for tests)."""
    try:
        data = json.loads((path or BASELINE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [e for e in data if isinstance(e, dict)] if isinstance(data, list) else []


def latest(entries: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The newest entry of one model. A matrix run records two at the same
    time, thinking off and on (CHAT-THINK-11): the lower rates count, so
    neither setting can hide behind the other."""
    if not entries:
        return None
    at = max(str(e.get("run_at", "")) for e in entries)
    same = [e for e in entries if str(e.get("run_at", "")) == at]
    lowest = {
        key: min(float(e.get(key, 0)) for e in same) for key in ("pass_rate", "tool_call_validity")
    }
    return {**same[0], **lowest}


def missing_cases(mine: dict[str, Any], ref: dict[str, Any]) -> list[str]:
    """The cases ``ref`` ran and ``mine`` did not, without the retired ones.
    Entries from before case names were stored compare by their counts."""
    before, now = ref.get("case_names"), mine.get("case_names")
    if before is not None and now is not None:
        return sorted(set(before) - set(now) - RETIRED_CASES)
    short = int(ref.get("cases") or 0) - int(mine.get("cases") or 0)
    if short <= 0 or not mine.get("cases"):
        return []
    return [f"{short} unnamed"]


def worse(mine: dict[str, Any], ref: dict[str, Any]) -> str | None:
    """Why ``mine`` is worse than ``ref``: a lower rate, or cases it left
    out. None when it is not worse."""
    for key in ("pass_rate", "tool_call_validity"):
        if float(mine.get(key, 0)) < float(ref.get(key, 0)):
            return f"scores lower on {key.replace('_', ' ')}"
    gone = missing_cases(mine, ref)
    return f"left out these cases: {', '.join(gone)}" if gone else None


def part_run(entry: dict[str, Any], suite: Collection[str]) -> str | None:
    """Why ``entry`` is not a run of today's whole eval set, or None. A few
    easy cases score high and say nothing about the rest."""
    names = entry.get("case_names")
    if not names:
        return "has an eval that does not name its cases"
    gone = sorted(set(suite) - set(names))
    if not gone:
        return None
    more = f" and {len(gone) - 3} more" if len(gone) > 3 else ""
    return f"has an eval without these cases: {', '.join(gone[:3])}{more}"


def newly_failing(mine: dict[str, Any], ref: dict[str, Any]) -> list[str]:
    """The cases that passed in ``ref`` and fail in ``mine``."""
    passed = set(ref.get("case_names") or ()) - set(ref.get("failed") or {})
    return sorted(passed & set(mine.get("failed") or {}))


def eval_candidates(
    entries: list[dict[str, Any]], current: str, suite: Collection[str] = ()
) -> list[dict[str, Any]]:
    """Every model with a recorded eval, best first (CHAT-OBS-8): its latest
    entry, and whether it passes, that is no worse than the current default's
    latest entry and ran every case of ``suite``. Among the passing ones the first is the one to
    pick: the highest pass rate, then tool-call validity."""
    by_model: dict[str, list[dict[str, Any]]] = {}
    for e in entries:
        if e.get("source") == "fake" or not e.get("model"):
            continue  # the fake checks the safety code, not a model
        by_model.setdefault(str(e["model"]), []).append(e)
    ref = latest(by_model.get(current, []))
    out: list[dict[str, Any]] = []
    for model, mine in by_model.items():
        last = latest(mine)
        assert last is not None
        out.append(
            {
                "model": model,
                "pass_rate": float(last.get("pass_rate", 0)),
                "tool_call_validity": float(last.get("tool_call_validity", 0)),
                "run_at": str(last.get("run_at", "")),
                "digest": last.get("digest"),
                "passes": (ref is None or worse(last, ref) is None)
                and (not suite or part_run(last, suite) is None),
                "current": model == current,
            }
        )
    out.sort(key=lambda c: (not c["passes"], -c["pass_rate"], -c["tool_call_validity"]))
    return out


def baseline_allows(
    entries: list[dict[str, Any]], model: str, previous: str, suite: Collection[str] = ()
) -> str | None:
    """None when ``model`` may become the default, else why not (CHAT-OBS-8):
    it needs an eval entry whose rates are not lower than the current one's
    and that left out none of its cases, nor any case of ``suite`` (today's
    set, so a first result counts only when it is whole), and no other passing model may have a
    higher pass rate."""
    # the scripted model checks the safety code, never a real model
    mine = [e for e in entries if e.get("model") == model and e.get("source") != "fake"]
    if not mine:
        return f"No eval is recorded for {model}. Run: stonks assistant eval --base-url URL --model {model} --record"
    best = latest(mine)
    assert best is not None
    part = part_run(best, suite) if suite else None
    if part is not None:
        return f"{model} {part}. Run the whole set again: stonks assistant eval --model {model} --record"
    ref = latest([e for e in entries if e.get("model") == previous])
    if ref is not None:
        why = worse(best, ref)
        if why is not None:
            return f"{model} {why} (compared with {previous})."
    rivals = [
        c
        for c in eval_candidates(entries, previous, suite)
        if c["passes"] and c["model"] != model and c["pass_rate"] > float(best.get("pass_rate", 0))
    ]
    if rivals:
        top = rivals[0]
        return f"{top['model']} passes with a higher pass rate than {model}: pick that one."
    return None


def eval_status(
    entries: list[dict[str, Any]], model: str, digest: str | None
) -> tuple[bool, str | None, float | None]:
    """``(verified, last run time, pass rate)`` of ``model`` (CHAT-OBS-9).

    Verified needs a recorded eval of this very model, with this digest when
    the server reports one, that is no worse than the model's previous eval.
    A new digest after ``ollama pull`` is unverified until it is evaluated.
    The time and rate are those of the model's latest eval of any digest, so the status shows when it was last checked."""
    mine = [e for e in entries if e.get("model") == model and e.get("source") != "fake"]
    last = latest(mine)
    if last is None:
        return False, None, None
    run_at = str(last.get("run_at") or "") or None
    rate = float(last.get("pass_rate", 0))
    same = [e for e in mine if digest is None or e.get("digest") == digest]
    this = latest(same)
    if this is None:
        return False, run_at, rate
    before = latest([e for e in mine if str(e.get("run_at", "")) < str(this.get("run_at", ""))])
    verified = before is None or worse(this, before) is None
    return verified, run_at, rate
