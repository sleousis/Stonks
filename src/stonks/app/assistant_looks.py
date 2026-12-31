"""How the assistant's tests of a strategy count (REQ-FLOW-AI-4, -5, -6).

A test the assistant runs is a look like any other: the lab writes it to the
strategy's own lineage. This module adds the words around it, written by the
server so that no model can leave them out:

- before a test, how often the strategy was checked so far;
- after :data:`ASK_FROM` looks of the assistant's own on one strategy within
  a day, every further test waits for the person's yes, whatever they said
  before about not asking again;
- under an answer with figures of the strategy, how often it was checked,
  the sentence about luck, and every test the assistant ran on it in the last
  day with its result. A test that went badly stands there too.

The answer of a final check is never read here.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from stonks.app.context import AppContext
from stonks.app.fair_tests import FairTests
from stonks.assistant.figures.facts import ToolData
from stonks.assistant.turn.types import BeforeTest
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK
from stonks.lab.lineage import LineageStore
from stonks.logging import get_logger
from stonks.strategies._wrapping import import_strategy_class
from stonks.strategies.flow.words import Words

__all__ = ["ASK_FROM", "AssistantLooks"]

_log = get_logger("stonks.app.assistant_looks")

#: Looks of the assistant's own on one strategy in a day after which each
#: further test asks first.
ASK_FROM = 10
_DAY = timedelta(hours=24)
#: Tests named under an answer. Older ones are counted, never dropped silently.
_NAMED = 20

#: Tools that start a test of one strategy.
TESTS = frozenset(
    {"run_draft_backtest", "run_draft_lab", "run_backtest", "run_lab", "run_signal_ic"}
)
#: Tools that test several at once.
SWEEPS = frozenset({"run_sweep"})

_BEFORE = Words(
    "Checks of this strategy so far: {n}. This test adds one. The assistant's own in the last "
    "24 hours: {mine}.",
    "Έλεγχοι αυτής της στρατηγικής ως τώρα: {n}. Αυτή η δοκιμή προσθέτει έναν. Του ίδιου του "
    "βοηθού τις τελευταίες 24 ώρες: {mine}.",
)
_AFTER = Words(
    "Checks of this strategy so far: {n}. The more you check, the likelier a good result is luck. "
    "Past prices promise nothing.",
    "Έλεγχοι αυτής της στρατηγικής ως τώρα: {n}. Όσο περισσότερο ελέγχετε, τόσο πιθανότερο ένα "
    "καλό αποτέλεσμα να είναι τύχη. Οι παλιές τιμές δεν υπόσχονται τίποτα.",
)
_AT_LEAST = Words("at least {n}", "τουλάχιστον {n}")
_ALL = Words(
    "Every test the assistant ran on it in the last 24 hours: {tests}",
    "Κάθε δοκιμή που έτρεξε ο βοηθός σε αυτήν τις τελευταίες 24 ώρες: {tests}",
)
_MORE = Words("and earlier ones: {n}", "και παλαιότερες: {n}")
_RESULT = Words(
    "{start} to {end}, return {made}, Sharpe {sharpe}, worst drop {drop}",
    "{start} έως {end}, απόδοση {made}, Sharpe {sharpe}, χειρότερη πτώση {drop}",
)
_LAB = Words("lab run, {verdict}", "έλεγχος στο εργαστήριο, {verdict}")
_SURVIVED = Words("survived its tests", "άντεξε στις δοκιμές")
_FELL = Words("did not survive its tests", "δεν άντεξε στις δοκιμές")
_FAILED = Words("ended without a result", "τελείωσε χωρίς αποτέλεσμα")
_RUNS = Words("still running", "τρέχει ακόμη")


@dataclass(frozen=True)
class _Count:
    n: Words
    mine: int


class AssistantLooks:
    """For one person's chat. Reads and never writes a look."""

    def __init__(self, context: AppContext, principal: Principal) -> None:
        self._ctx = context
        self._who = principal

    # ---- before a test --------------------------------------------------------------

    def before(self, tool: str, arguments: Mapping[str, Any]) -> BeforeTest | None:
        """What to say before ``tool`` runs, and whether it must ask first.
        ``None`` when it tests no strategy made of blocks or rules."""
        if tool not in TESTS and tool not in SWEEPS:
            return None
        with self._ctx.state() as state:
            fair = FairTests(self._ctx.settings, state)
            counts = [self._count(state, line) for line in self._lines(state, fair, arguments)]
        if not counts:
            return None
        most = max(counts, key=lambda c: c.mine)
        said = _BEFORE.fill(n=most.n, mine=most.mine)
        return BeforeTest(en=said.en, el=said.el, must_ask=most.mine >= ASK_FROM)

    def _lines(self, state: Any, fair: FairTests, args: Mapping[str, Any]) -> list[str]:
        """The lineages a call with ``args`` tests or reads."""
        owner = LineageStore(state).owner(self._who.user_id)
        found: dict[str, None] = {}

        def add(line: str | None) -> None:
            if line is not None:
                found[line] = None

        if args.get("draft_id"):
            rows = state.sql(
                "SELECT owner_id FROM strategy_drafts WHERE id = ?", [str(args["draft_id"])]
            )
            if rows and rows[0]["owner_id"] == self._who.user_id:
                add(fair.lineage_of(str(args["draft_id"])))
        for job in (args.get("job_id"), args.get("run_id")):
            if job:
                add(self._line_of_job(state, str(job)))
        named = [args.get("strategy_id"), *(args.get("strategies") or [])]
        for strategy_id in (str(s) for s in named if s):
            rows = state.sql(
                "SELECT class_path, params_json FROM strategies WHERE id = ?", [strategy_id]
            )
            if rows:
                params = json.loads(rows[0]["params_json"] or "{}")
                add(self._known(fair, owner, rows[0]["class_path"], params, strategy_id))
        if args.get("class_path"):
            params = args.get("params") or {}
            add(self._known(fair, owner, str(args["class_path"]), params, None))
        return list(found)

    def _known(
        self, fair: FairTests, owner: str | None, path: str, params: Any, strategy_id: str | None
    ) -> str | None:
        try:
            cls = import_strategy_class(path)
        except Exception:  # the tool itself says what is wrong with the path
            return None
        return fair.known(cls, params, owner=owner, strategy_id=strategy_id)

    def _line_of_job(self, state: Any, job_id: str) -> str | None:
        """By a job's id, or the id of its lab run in the ledger."""
        rows = state.sql(
            "SELECT k.lineage_id FROM flow_look_runs r JOIN flow_looks k ON k.id = r.look_id"
            " JOIN flow_lineages l ON l.id = k.lineage_id WHERE (r.run_key = ? OR r.run_key ="
            " (SELECT job_id FROM lab_runs WHERE id = ?)) AND l.owner_id IS ?",
            [job_id, job_id, LineageStore(state).owner(self._who.user_id)],
        )
        return str(rows[0][0]) if rows else None

    def _count(self, state: Any, line: str) -> _Count:
        store = LineageStore(state)
        lineage = store.get(line)
        n = store.n_looks(line) + lineage.earlier_checks
        words = Words(str(n), str(n))
        return _Count(
            _AT_LEAST.fill(n=n) if lineage.earlier_unknown else words, self._mine(state, line)
        )

    def _mine(self, state: Any, line: str) -> int:
        """Looks the assistant opened in the last day, each result once, with
        the tests it queued that have not opened theirs yet."""
        since = (SYSTEM_CLOCK.now() - _DAY).isoformat()
        made = (
            "SELECT 1 FROM assistant_created_objects a WHERE a.kind = 'job' AND a.user_id = ?"
            " AND a.object_id = {job} AND a.created_at >= ?"
        )
        opened = state.sql(
            "SELECT COUNT(DISTINCT k.id) FROM flow_looks k JOIN flow_look_runs r"
            " ON r.look_id = k.id WHERE k.lineage_id = ? AND r.status != 'returned'"
            f" AND EXISTS ({made.format(job='r.run_key')})",
            [line, self._who.user_id, since],
        )[0][0]
        waiting = state.sql(
            "SELECT COUNT(*) FROM jobs j JOIN strategy_drafts d"
            " ON d.id = json_extract(j.params_json, '$.draft_id')"
            " WHERE d.lineage_id = ? AND j.status IN ('queued', 'running')"
            " AND NOT EXISTS (SELECT 1 FROM flow_look_runs r WHERE r.run_key = j.id)"
            f" AND EXISTS ({made.format(job='j.id')})",
            [line, self._who.user_id, since],
        )[0][0]
        return int(opened) + int(waiting)

    # ---- after an answer ------------------------------------------------------------

    def after(self, tools: Sequence[ToolData]) -> Words | None:
        """What stands under an answer that gives figures of the strategies
        ``tools`` read. ``None`` when they read none."""
        with self._ctx.state() as state:
            fair = FairTests(self._ctx.settings, state)
            lines: dict[str, None] = {}
            for tool in tools:
                args = dict(tool.arguments)
                result = tool.result
                if isinstance(result, Mapping):
                    result = result.get("result", result)  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
                if isinstance(result, Mapping) and tool.tool in TESTS | SWEEPS:
                    args["job_id"] = result.get("id")
                lines.update(dict.fromkeys(self._lines(state, fair, args)))
            said = [s for line in lines if (s := self._line_words(state, line)) is not None]
        if not said:
            return None
        return Words(" ".join(w.en for w in said), " ".join(w.el for w in said))

    def _line_words(self, state: Any, line: str) -> Words | None:
        store = LineageStore(state)
        if not store.n_looks(line) and not store.get(line).earlier_checks:
            return None
        said = _AFTER.fill(n=self._count(state, line).n)
        tests = self._tests(state, line)
        if tests:
            both = Words("; ".join(t.en for t in tests), "· ".join(t.el for t in tests))
            every = _ALL.fill(tests=both)
            said = Words(f"{said.en} {every.en}.", f"{said.el} {every.el}.")
        return said

    def _tests(self, state: Any, line: str) -> list[Words]:
        since: datetime = SYSTEM_CLOCK.now() - _DAY
        rows = state.sql(
            "SELECT DISTINCT j.id, j.kind, j.status, j.created_at,"
            " json_extract(j.result_json, '$.start') AS start,"
            " json_extract(j.result_json, '$.end') AS end,"
            " json_extract(j.result_json, '$.final_return') AS made,"
            " json_extract(j.result_json, '$.sharpe') AS sharpe,"
            " json_extract(j.result_json, '$.max_drawdown') AS fell,"
            " json_extract(j.result_json, '$.verdict') AS verdict"
            " FROM jobs j JOIN assistant_created_objects a ON a.object_id = j.id AND a.kind = 'job'"
            " JOIN flow_look_runs r ON r.run_key = j.id JOIN flow_looks k ON k.id = r.look_id"
            " WHERE k.lineage_id = ? AND a.user_id = ? AND a.created_at >= ?"
            " AND j.kind != 'studio_lockbox' ORDER BY j.created_at DESC, j.id",
            [line, self._who.user_id, since.isoformat()],
        )
        out = [_test_words(r) for r in rows[:_NAMED]][::-1]
        if len(rows) > _NAMED:
            out.insert(0, _MORE.fill(n=len(rows) - _NAMED))
        return out


def _test_words(row: Any) -> Words:
    if row["status"] in ("queued", "running"):
        return _RUNS
    if row["status"] != "succeeded":
        return _FAILED
    if row["verdict"] is not None:
        return _LAB.fill(verdict=_SURVIVED if row["verdict"] == "pass" else _FELL)
    if row["made"] is None:
        return _FAILED
    return _RESULT.fill(
        start=str(row["start"])[:10],
        end=str(row["end"])[:10],
        made=_percent(row["made"]),
        sharpe="-" if row["sharpe"] is None else f"{float(row['sharpe']):.2f}",
        drop=_percent(row["fell"]),
    )


def _percent(value: Any) -> str:
    return "-" if value is None else f"{float(value) * 100:+.1f}%"
