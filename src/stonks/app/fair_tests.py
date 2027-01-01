"""Fair counting of tests and the practice end (REQ-FLOW-HONEST-2 to -17).

Anything that shows how a rule strategy did goes through here: the Studio,
the lab, sweeps, reports and the command line share :func:`execute_lab_run
<stonks.app.lab.execute_lab_run>` and :func:`counted_backtest
<stonks.app.lab.counted_backtest>`, and both ask :class:`FairTests` three
things:

1. :meth:`FairTests.flow` which lineage the rules belong to. A Studio draft
   has one. A rule sent any other way is matched to the sender's by what it
   means, or starts one.
2. :meth:`FairTests.cut` where the window ends. No test reads
   past the lineage's practice end. An admin who opens the lockbox for a lab
   run does, and that is written down.
3. :meth:`FairTests.looking` to count the result: one look when the test
   starts, given back when it shows nothing.

A strategy with no rule spec inside has no lineage and is left alone.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, Field
from pydantic import ValidationError as PydanticValidationError

from stonks.app.errors import SaidError, ValidationError
from stonks.app.lab_lockbox import LabLockbox
from stonks.app.serialize import UtcDatetime
from stonks.app.studio_flow import document_of
from stonks.core.interval import Interval
from stonks.lab.backtesting import LAB_INITIAL_CASH
from stonks.lab.governance import add_months
from stonks.lab.lineage import Carried, Lineage, LineageStore, Look
from stonks.lab.trials import LineageEvidence
from stonks.logging import get_logger
from stonks.store.state import SqliteState
from stonks.strategies.flow import open_rules
from stonks.strategies.flow.notes import notes_of
from stonks.strategies.rules.meaning import RuleInside, meaning_hash, rule_inside, shipped_meanings
from stonks.strategies.rules.templates import Said

__all__ = [
    "ASKED_END",
    "ChosenNames",
    "FairTests",
    "Flow",
    "FlowChecksView",
    "LockboxDoubt",
    "PracticeMoveView",
    "Sender",
    "SignalWindow",
    "TestCheck",
    "Watch",
    "counted_signals",
]

_log = get_logger("stonks.app.fair_tests")

#: The lockbox of one strategy opens once, whoever asks (REQ-FLOW-HONEST-8).
ONCE = Said(
    "The final check of this strategy was already done, and it happens once. Copies and changed "
    "versions count as the same strategy.",
    "Ο τελικός έλεγχος αυτής της στρατηγικής έγινε ήδη, και γίνεται μία φορά. Τα αντίγραφα και "
    "οι αλλαγμένες εκδόσεις μετρούν ως η ίδια στρατηγική.",
)
#: The job parameter that keeps the end a person asked for when the practice
#: end cut it, so the result can say so.
ASKED_END = "asked_end"
#: How far back a person's own count goes.
PERSON_WINDOW = timedelta(days=365)


@dataclass(frozen=True)
class Sender:
    """Who asked for a test, and on which draft."""

    owner_id: str | None = None
    draft_id: str | None = None
    #: The job running it, so a job that goes on after a restart is one run.
    job_id: str | None = None
    #: The end the person asked for, when it was cut before the job started.
    asked_end: date | None = None


@dataclass(frozen=True)
class ChosenNames:
    """The strategy's names were chosen knowing what happened later
    (REQ-FLOW-BLOCK-16)."""

    #: The newest list, ``None`` when a list has no date.
    made_on: date | None


@dataclass(frozen=True)
class Past:
    """How often a strategy was checked before, as its file carries it."""

    lineage_id: str
    n_checks: int
    seen_until: date | None


@dataclass(frozen=True)
class Flow:
    """The lineage a test belongs to and the rule it runs."""

    lineage: Lineage
    rule: RuleInside
    names: ChosenNames | None = None


#: Why a check of the months kept back would not be clean: the names were
#: chosen after those months began, their list has no date, or an earlier test
#: already read those months.
LockboxDoubt = Literal["list_made_later", "list_undated", "months_seen"]


class TestCheck(BaseModel):
    """What the count says of one result."""

    __test__ = False  # not a pytest class

    #: The last day this strategy's tests may read; null when no months are
    #: kept back.
    practice_end: date | None = None
    #: The end that was asked for, when the practice end cut it.
    asked_end: date | None = None
    #: False when this very result was seen before: it added no check.
    new_check: bool = True
    #: The same test as before, on data that changed since.
    data_changed: bool = False
    #: Results of this strategy seen so far, this one included.
    n_checks: int = 1
    #: The same with every setting a lab run tried: what the luck bar counts.
    n_tries: int = 1
    #: The names do not change with time: chosen knowing what happened later.
    names_chosen: bool = False
    #: The day they were chosen, when it is known.
    names_chosen_on: date | None = None
    #: This test read the months kept back.
    lockbox_opened: bool = False
    #: Why that was not a clean check. Empty when it was one.
    lockbox_doubts: list[LockboxDoubt] = Field(default_factory=list)


class SignalWindow(BaseModel):
    """The window of a check that is neither a backtest nor a lab run (the
    signal IC)."""

    universe: list[str]
    start: date
    end: date
    interval: str = "1d"


class PracticeMoveView(BaseModel):
    from_day: date | None
    to_day: date
    moved_at: UtcDatetime


class FlowChecksView(BaseModel):
    """How often a strategy was checked and which months are kept back."""

    n_checks: int = Field(description="Results of this strategy seen so far, with its copies.")
    n_checks_before: int = Field(
        default=0,
        description="Results already seen of the strategy this one was copied from, when it was "
        "copied. 0 for a strategy that is no copy of somebody else's.",
    )
    n_checks_person: int = Field(
        description="Results its maker saw in the last 12 months, over all strategies."
    )
    practice_end: date | None = Field(
        description="The last day its tests may read. Null when no months are kept back."
    )
    practice_end_latest: date | None = Field(
        description="The latest day the practice end can move to, null when it cannot move."
    )
    moves: list[PracticeMoveView] = Field(
        default_factory=list, description="Every move of the practice end, oldest first."
    )
    seen_until: date | None = Field(
        description="Set when an earlier test read past the practice end: the last day it saw."
    )
    clean_from: date | None = Field(
        description="With seen_until: from this day on there are enough new months for a final check."
    )
    names_chosen: bool = Field(
        default=False, description="Its stocks were chosen knowing what happened later."
    )
    names_chosen_on: date | None = Field(
        default=None, description="With names_chosen: the day of the list, when it is known."
    )
    lockbox_doubts: list[LockboxDoubt] = Field(
        default_factory=list,
        description="Why a final check of the months kept back would not be clean today. Empty "
        "when it would be.",
    )
    earlier_checks: int = Field(
        default=0,
        description="Results other people had seen before the strategy file this came from.",
    )
    earlier_unknown: bool = Field(
        default=False,
        description="It came from a file that does not prove how often it was checked: show "
        "“Earlier checks unknown”.",
    )
    lockbox_opened_at: UtcDatetime | None = Field(
        default=None,
        description="When the months kept back were first seen. Every later change of the "
        "strategy was made after that.",
    )


@dataclass
class Watch:
    """Handed to the block that runs the test; ``show`` settles the count."""

    evidence: LineageEvidence | None = None
    check: TestCheck | None = None
    _show: Callable[..., TestCheck] | None = None

    def show(self, **result: Any) -> TestCheck | None:
        if self._show is not None:
            self.check = self._show(**result)
        return self.check


@dataclass
class _Context:
    """What :class:`LabLockbox` needs of an app context."""

    settings: Any
    _state: Any = field(repr=False)

    def state(self) -> Any:
        return nullcontext(self._state)


class FairTests:
    """Over one open ``SqliteState``."""

    def __init__(self, settings: Any, state: Any) -> None:
        self._settings = settings
        self._state = state
        self._store = LineageStore(state)
        self._lockbox = LabLockbox(_Context(settings, state))

    # ---- who ---------------------------------------------------------------

    def sender_of_job(self, job_id: str | None) -> Sender:
        """The person, the draft and the asked end behind a job."""
        if job_id is None:
            return Sender()
        rows = self._state.sql("SELECT owner_id, params_json FROM jobs WHERE id = ?", [job_id])
        if not rows:
            return Sender(job_id=job_id)
        params = json.loads(rows[0]["params_json"] or "{}")
        asked = params.get(ASKED_END)
        return Sender(
            owner_id=rows[0]["owner_id"],
            draft_id=params.get("draft_id"),
            job_id=job_id,
            asked_end=date.fromisoformat(asked) if asked else None,
        )

    # ---- which lineage -------------------------------------------------------

    def flow(
        self,
        strategy: Any,
        params: Any = None,
        *,
        sender: Sender,
        strategy_id: str | None = None,
    ) -> Flow | None:
        """The lineage of the rule ``strategy`` (a class or an instance)
        runs, ``None`` when it runs none."""
        rule = rule_inside(strategy, params)
        if rule is None:
            return None
        with self._state.transaction():
            lineage = self._lineage(rule, sender, strategy_id)
            self._store.add_meaning(lineage.id, rule.meaning)
        names = self._chosen_names(sender.draft_id, rule.spec, strategy_id)
        return Flow(lineage=lineage, rule=rule, names=names)

    def _chosen_names(
        self, draft_id: str | None, spec: dict[str, Any] | None, strategy_id: str | None
    ) -> ChosenNames | None:
        """Read off the notes every view shows beside the blocks: the
        draft's own, else those of the rules, dated by their registration."""
        rows = self._state.sql(
            "SELECT * FROM strategy_drafts WHERE id = ? AND kind = 'rule'", [draft_id]
        )
        if rows:
            document = document_of(rows[0])
        elif spec is None:
            return None
        else:
            made = self._state.sql("SELECT created_at FROM strategies WHERE id = ?", [strategy_id])
            made_on = str(made[0]["created_at"])[:10] if made else None
            document = open_rules(spec, made_on=made_on).document
        notes = notes_of(document)
        if not notes:
            return None
        days = [date.fromisoformat(n.made_on) for n in notes if n.made_on is not None]
        return ChosenNames(max(days) if len(days) == len(notes) else None)

    def _doubts(self, lineage: Lineage, names: ChosenNames | None) -> list[LockboxDoubt]:
        """Why reading the months kept back would not be a clean check
        (REQ-FLOW-BLOCK-16, REQ-FLOW-MIG-5)."""
        start, end = self._lockbox.start(), lineage.practice_end
        if start is None or end is None:
            return []
        doubts: list[LockboxDoubt] = []
        if names is not None and names.made_on is None:
            doubts.append("list_undated")
        elif names is not None and names.made_on is not None and names.made_on > end:
            doubts.append("list_made_later")
        if lineage.seen_until is not None and lineage.seen_until >= start:
            doubts.append("months_seen")
        return doubts

    def _lineage(self, rule: RuleInside, sender: Sender, strategy_id: str | None) -> Lineage:
        own = self._of_draft(sender.draft_id)
        owner = own.owner_id if own is not None else self._store.owner(sender.owner_id)
        same = self._same(owner, rule.meaning, from_draft=own is not None)
        if own is None and same is None:
            same = self._of_own_strategy(owner, strategy_id)
        if own is None:
            own = self._after_author(same or self._start(owner, strategy_id), strategy_id)
        elif same is not None and same.id != own.id:
            older, newer = sorted((own, same), key=lambda x: (x.created_at, x.id))
            own = self._store.join(newer, older)
        return self._with_practice_end(own)

    def _same(self, owner: str | None, meaning: str, *, from_draft: bool = True) -> Lineage | None:
        """A lineage of ``owner`` that meant the same. Two drafts that start
        from a template Stonks ships are not copies, so between drafts a
        template only counts once it was tested."""
        self._index(owner)
        looked = from_draft and meaning in shipped_meanings()
        return self._store.match(owner, meaning, looked_only=looked)

    def _of_own_strategy(self, owner: str | None, strategy_id: str | None) -> Lineage | None:
        """The lineage of the draft ``owner`` registered as ``strategy_id``.
        A lab run may have tuned the rules it registered (REQ-STRAT-STUDIO-20),
        so their meaning alone does not always lead back to the draft."""
        if strategy_id is None:
            return None
        rows = self._state.sql(
            "SELECT id FROM strategy_drafts WHERE registered_strategy_id = ?"
            " AND owner_id IS ? AND kind = 'rule' ORDER BY created_at, id LIMIT 1",
            [strategy_id, owner],
        )
        return self._of_draft(str(rows[0]["id"])) if rows else None

    def _index(self, owner: str | None) -> None:
        """Note what the drafts from before lineages mean."""
        rows = self._state.sql(
            "SELECT d.lineage_id, d.spec_json FROM strategy_drafts d"
            " WHERE d.owner_id IS ? AND d.lineage_id IS NOT NULL AND NOT EXISTS"
            " (SELECT 1 FROM flow_lineage_meanings m WHERE m.lineage_id = d.lineage_id)",
            [owner],
        )
        for row in rows:
            try:
                meaning = meaning_hash(json.loads(row["spec_json"] or "{}"))
            except ValueError:
                continue  # work in progress means nothing yet
            self._store.add_meaning(str(row["lineage_id"]), meaning)

    def _of_draft(self, draft_id: str | None) -> Lineage | None:
        if draft_id is None:
            return None
        rows = self._state.sql(
            "SELECT lineage_id, owner_id FROM strategy_drafts WHERE id = ? AND kind = 'rule'",
            [draft_id],
        )
        if not rows:
            return None
        if rows[0]["lineage_id"] is not None:
            with suppress(KeyError):  # gone with an erased person: start again
                return self._store.get(str(rows[0]["lineage_id"]))
        lineage = self._start(rows[0]["owner_id"], None)
        self._state.execute(
            "UPDATE strategy_drafts SET lineage_id = ? WHERE id = ?", [lineage.id, draft_id]
        )
        return lineage

    def _start(self, owner: str | None, strategy_id: str | None) -> Lineage:
        """A new lineage. A test of somebody's registered strategy keeps
        back at least the months its author's tests keep back."""
        end = self.latest_practice_end()
        if strategy_id is not None and end is not None:
            rows = self._state.sql(
                "SELECT MIN(l.practice_end) FROM strategy_drafts d"
                " JOIN flow_lineages l ON l.id = d.lineage_id"
                " WHERE d.registered_strategy_id = ?",
                [strategy_id],
            )
            if rows[0][0] is not None:
                end = min(end, date.fromisoformat(rows[0][0]))
        return self._store.start(owner, practice_end=end)

    def _after_author(self, lineage: Lineage, strategy_id: str | None) -> Lineage:
        """``lineage`` with what was already seen of ``strategy_id``, when
        somebody else made it (REQ-LEAD-LIB-6): the best of many tries stays
        the best of many tries, whoever tests it next."""
        if strategy_id is None:
            return lineage
        rows = self._state.sql(
            "SELECT lineage_id FROM strategy_drafts WHERE registered_strategy_id = ?"
            " AND kind = 'rule' AND lineage_id IS NOT NULL ORDER BY created_at, id LIMIT 1",
            [strategy_id],
        )
        if not rows:
            return lineage
        try:
            author = self._store.get(str(rows[0][0]))
        except KeyError:  # gone with an erased person
            return lineage
        if author.id == lineage.id or author.owner_id == lineage.owner_id:
            return lineage
        self._store.keep_copied(
            lineage.id,
            looks=self._store.n_looks(author.id) + author.copied_looks,
            tries=self._store.evidence(author.id).n_before,
        )
        return self._store.get(lineage.id)

    def _with_practice_end(self, lineage: Lineage) -> Lineage:
        """Fix the practice end at the first use after an upgrade, or after
        the lockbox is turned on."""
        latest = self.latest_practice_end()
        if lineage.practice_end is not None or latest is None:
            return lineage
        self._store.fix_practice_end(lineage.id, latest)
        return self._store.get(lineage.id)

    def latest_practice_end(self) -> date | None:
        """The day before the lab's lockbox, ``None`` when it is off."""
        start = self._lockbox.start()
        return None if start is None else start - timedelta(days=1)

    # ---- drafts ----------------------------------------------------------------

    def start_draft(
        self,
        draft_id: str,
        *,
        copy_of: str | None = None,
        strategy_id: str | None = None,
        carried: Carried | None = None,
    ) -> None:
        """Give a new rule draft its lineage: the one of the draft it is a
        copy of, else of the same strategy its maker had before, else a new
        one whose practice end is fixed now. ``strategy_id`` is the registered
        strategy its rules came from: a maker's own goes on counting, and one
        of somebody else keeps back the months its author's tests keep back.
        ``carried`` is the past of a copy another member sent: it starts a
        lineage of its own with those numbers (REQ-FLOW-SHARE-2)."""
        with self._state.transaction():
            rows = self._state.sql(
                "SELECT owner_id, spec_json FROM strategy_drafts WHERE id = ?", [draft_id]
            )
            owner = rows[0]["owner_id"]
            try:
                meaning = meaning_hash(json.loads(rows[0]["spec_json"] or "{}"))
            except ValueError:
                meaning = None
            same = self._of_draft(copy_of)
            if carried is not None:
                same = self._store.start_from(owner, carried)
            if same is None and meaning is not None:
                same = self._same(owner, meaning)
            if same is None:
                same = self._of_own_strategy(owner, strategy_id)
            lineage = self._with_practice_end(same or self._start(owner, strategy_id))
            self._after_author(lineage, strategy_id)
            if meaning is not None:
                self._store.add_meaning(lineage.id, meaning)
            self._state.execute(
                "UPDATE strategy_drafts SET lineage_id = ? WHERE id = ?", [lineage.id, draft_id]
            )

    def carry_over(self, draft_id: str, past: Past | None) -> None:
        """Give a draft made from a file the past the file proves
        (REQ-FLOW-HONEST-15). Its own maker's strategy goes on counting. For
        anybody else it starts a line of its own with the sender's numbers.
        A file that proves nothing says "Earlier checks unknown", unless the
        rules lead back to a strategy this person already had."""
        with self._state.transaction():
            lineage = self._of_draft(draft_id)
            if lineage is None:
                return
            if past is None:
                others = self._state.sql(
                    "SELECT 1 FROM strategy_drafts WHERE lineage_id = ? AND id != ? LIMIT 1",
                    [lineage.id, draft_id],
                )
                if not others and self._store.n_looks(lineage.id) == 0:
                    self._store.came_from_file(
                        lineage.id, checks=lineage.earlier_checks, unknown=True
                    )
                return
            try:
                source = self._store.get(past.lineage_id)
            except KeyError:
                source = None
            if source is not None and source.owner_id == lineage.owner_id:
                if source.id != lineage.id:
                    older, newer = sorted((source, lineage), key=lambda x: (x.created_at, x.id))
                    self._store.join(newer, older)
                return
            # an older file of the same strategy takes nothing back
            self._store.came_from_file(
                lineage.id,
                checks=max(lineage.earlier_checks, past.n_checks),
                unknown=lineage.earlier_unknown,
            )
            if past.seen_until is not None:
                self._store.saw_until(lineage.id, past.seen_until)

    def carried(self, draft_id: str) -> Carried:
        """The past a copy of the draft takes along, as it is now."""
        self._store.settle_stopped()
        lineage = self._of_draft(draft_id)
        if lineage is None:
            raise ValidationError("only a rule draft counts its checks")
        lineage = self._with_practice_end(lineage)
        return Carried(
            checks=self._store.n_looks(lineage.id) + lineage.checks_before,
            unknown=lineage.earlier_unknown,
            practice_end=lineage.practice_end,
            seen_until=lineage.seen_until,
            lockbox_opened_at=lineage.lockbox_opened_at,
        )

    def past_of(self, draft_id: str) -> Past | None:
        """What a file of the draft says of its past."""
        lineage = self._of_draft(draft_id)
        if lineage is None or lineage.earlier_unknown:
            return None
        seen = self._store.n_looks(lineage.id) + lineage.earlier_checks
        return Past(lineage.id, seen, lineage.seen_until)

    def known(
        self, strategy: Any, params: Any, *, owner: str | None, strategy_id: str | None = None
    ) -> str | None:
        """The lineage a test of ``strategy`` would count in, when it has one
        already. Writes no look and starts none."""
        rule = rule_inside(strategy, params)
        if rule is None:
            return None
        same = self._same(owner, rule.meaning, from_draft=False)
        same = same or self._of_own_strategy(owner, strategy_id)
        return same.id if same is not None else None

    def lineage_of(self, draft_id: str) -> str | None:
        """The id of the draft's lineage: shared by its copies and versions."""
        lineage = self._of_draft(draft_id)
        return None if lineage is None else lineage.id

    def practice_end_of(self, draft_id: str) -> date | None:
        """The draft's practice end: the last day a check of it may read."""
        lineage = self._of_draft(draft_id)
        return None if lineage is None else self._with_practice_end(lineage).practice_end

    def checks(self, draft_id: str) -> FlowChecksView:
        lineage = self._of_draft(draft_id)
        if lineage is None:
            raise ValidationError("only a rule draft counts its checks")
        self._store.settle_stopped()
        lineage = self._with_practice_end(lineage)
        latest = self.latest_practice_end()
        end, seen = lineage.practice_end, lineage.seen_until
        past = end is not None and seen is not None and seen > end
        months = int(self._settings.lab.lockbox.months)
        names = self._chosen_names(draft_id, None, None)
        return FlowChecksView(
            n_checks=self._store.n_looks(lineage.id),
            n_checks_before=lineage.copied_looks,
            n_checks_person=self._store.n_looks_of(
                lineage.owner_id, since=datetime.now(UTC).date() - PERSON_WINDOW
            ),
            practice_end=end,
            practice_end_latest=latest if end and latest and latest > end else None,
            moves=[
                PracticeMoveView(
                    from_day=m.from_day,
                    to_day=m.to_day,
                    moved_at=datetime.fromisoformat(m.moved_at),
                )
                for m in self._store.moves(lineage.id)
            ],
            seen_until=seen if past else None,
            clean_from=(
                add_months(seen, months) + timedelta(days=1) if past and seen and latest else None
            ),
            names_chosen=names is not None,
            names_chosen_on=names.made_on if names is not None else None,
            lockbox_doubts=self._doubts(lineage, names),
            earlier_checks=lineage.earlier_checks,
            earlier_unknown=lineage.earlier_unknown,
            lockbox_opened_at=(
                datetime.fromisoformat(lineage.lockbox_opened_at)
                if lineage.lockbox_opened_at
                else None
            ),
        )

    def move_practice_end(self, draft_id: str, day: date, *, moved_by: str | None) -> None:
        """REQ-FLOW-HONEST-16: forward only, to the day before the lab's
        lockbox at most."""
        lineage = self._of_draft(draft_id)
        if lineage is None:
            raise ValidationError("only a rule draft has a practice end")
        lineage = self._with_practice_end(lineage)
        latest = self.latest_practice_end()
        if latest is None or lineage.practice_end is None:
            raise ValidationError("no months are kept back here, so there is nothing to move")
        if day <= lineage.practice_end:
            raise ValidationError(
                f"your tests may already read up to {lineage.practice_end}. That day only moves "
                "forward, because months you have seen cannot become unseen"
            )
        if day > latest:
            raise ValidationError(
                f"the latest day you can move it to is {latest}: the months after it are kept "
                "back for the final check"
            )
        self._store.move_practice_end(lineage.id, day, moved_by=moved_by)
        _log.info("flow.practice_end_moved", lineage_id=lineage.id, to_day=str(day))

    def lockbox_start(self) -> date | None:
        """The first day the lab keeps back, ``None`` when it keeps none."""
        return self._lockbox.start()

    # ---- where the window ends ---------------------------------------------------

    def opens_lockbox(self, request: Any) -> bool:
        """Whether ``request`` reads the lockbox with an admin's reason. The
        reason was checked when the run was sent (:class:`LabLockbox`). A
        reason on a window that ends before the lockbox opens nothing."""
        start = self._lockbox.start()
        reason = (getattr(request, "open_lockbox_reason", None) or "").strip()
        return bool(reason) and start is not None and _as_day(request.end) >= start

    def cut(self, flow: Flow | None, request: Any, sender: Sender) -> tuple[Any, Sender]:
        """``request`` with its window cut at the practice end, and the
        ``sender`` remembering the end they asked for."""
        inside = self._within_practice(flow, request)
        if inside is request or sender.asked_end is not None:
            return inside, sender
        return inside, replace(sender, asked_end=_as_day(request.end))

    def _within_practice(self, flow: Flow | None, request: Any) -> Any:
        """Refused in words when nothing of the window is left."""
        if flow is None:
            return request
        if self.opens_lockbox(request):
            if flow.lineage.lockbox_opened_at is not None:
                raise SaidError(ONCE.en, ONCE.el)
            return request
        end, latest = flow.lineage.practice_end, self.latest_practice_end()
        if end is not None and latest is not None:
            end = min(end, latest)
        if end is None or _as_day(request.end) <= end:
            return request
        if _as_day(request.start) >= end:
            raise ValidationError(
                f"tests of this strategy read up to {end}. The months after it are kept back "
                f"for the final check, so start the window before {end}"
            )
        try:
            return type(request).model_validate(
                request.model_dump(exclude_unset=True) | {"end": end}
            )
        except PydanticValidationError:
            raise ValidationError(
                f"tests of this strategy read up to {end}, which leaves this window too short. "
                "Start it earlier"
            ) from None

    # ---- the count -----------------------------------------------------------------

    @contextmanager
    def looking(
        self,
        flow: Flow | None,
        request: Any,
        *,
        kind: str,
        costs: Any,
        sender: Sender,
        keep_open: tuple[type[BaseException], ...] = (),
    ) -> Iterator[Watch]:
        """Count the test the block runs. The block calls ``show`` with its
        result. A block that raises, or ends without one, gives the look
        back, except on ``keep_open`` (a job paused for a restart, which
        goes on as the same run)."""
        if flow is None:
            yield Watch()
            return
        store = self._store
        store.settle_stopped()
        look = store.open_look(
            flow.lineage.id,
            self._look_key(flow.rule, request, costs),
            meaning=flow.rule.meaning,
            kind=kind,
            start=_as_day(request.start),
            end=_as_day(request.end),
            run_key=sender.job_id,
        )
        evidence = store.evidence(flow.lineage.id, without=look.id)
        watch = Watch(
            evidence=evidence,
            _show=lambda **result: self._shown(
                flow, look, request, sender, n_before=evidence.n_before, **result
            ),
        )
        try:
            yield watch
        except keep_open:
            raise
        except BaseException:
            store.give_back(look)
            raise
        if watch.check is None:
            store.give_back(look)

    def _shown(
        self,
        flow: Flow,
        look: Look,
        request: Any,
        sender: Sender,
        *,
        n_before: int = 0,
        report: Any = None,
        fingerprint: str | None = None,
        n_trials: int = 1,
    ) -> TestCheck:
        returns, per_year = daily_returns(report, request.interval)
        changed = self._store.show(
            look,
            returns=returns,
            per_year=per_year,
            fingerprint=fingerprint,
            n_trials=n_trials,
        )
        opened = self.opens_lockbox(request)
        if opened:
            self._store.opened_lockbox(flow.lineage.id)
        asked = sender.asked_end
        return TestCheck(
            practice_end=flow.lineage.practice_end,
            asked_end=asked if asked is not None and asked > _as_day(request.end) else None,
            new_check=look.new,
            data_changed=changed,
            n_checks=self._store.n_looks(flow.lineage.id),
            n_tries=n_before + max(1, n_trials),
            names_chosen=flow.names is not None,
            names_chosen_on=flow.names.made_on if flow.names is not None else None,
            lockbox_opened=opened,
            # ``flow.lineage`` is from before this test read anything.
            lockbox_doubts=self._doubts(flow.lineage, flow.names) if opened else [],
        )

    def _look_key(self, rule: RuleInside, request: Any, costs: Any) -> str:
        """The set REQ-FLOW-HONEST-2 names. A lab run and a backtest of one
        set are one look. A lab run that splits the window its own way shows
        other figures, so its split counts."""
        backtest = self._settings.backtest
        split = None
        if hasattr(request, "train_ratio"):
            standard = type(request).model_fields["train_ratio"].default
            if request.train_ratio != standard or request.embargo_bars is not None:
                split = [request.train_ratio, request.embargo_bars]
        flat = [getattr(request, "slippage_bps", 0.0), getattr(request, "fee_per_trade", 0.0)]
        body = {
            "rule": [rule.meaning, rule.wrapped],
            "window": [str(request.start), str(request.end)],
            "names": sorted(set(getattr(request, "universe", None) or [])),
            "universe_id": getattr(request, "universe_id", None),
            "interval": Interval.parse(request.interval).code,
            "costs": flat if any(flat) else _plain(costs),
            "cash": float(getattr(request, "initial_cash", LAB_INITIAL_CASH)),
            "threshold": float(getattr(request, "threshold", 0.0)),
            "rebalance": int(getattr(request, "rebalance_every_bars", 1)),
            "fills": _plain(backtest.execution),
            "construction": _plain(backtest.construction),
            "lots": _plain(getattr(backtest, "lots", None)),
            "split": split,
        }
        currency = getattr(request, "account_currency", None)
        if currency:  # left out when not asked for, so an earlier look still matches
            body["currency"] = currency
        text = json.dumps(body, sort_keys=True, default=str)
        return hashlib.sha256(text.encode()).hexdigest()[:32]


@contextmanager
def counted_signals(
    settings: Any,
    strategy: Any,
    request: Any,
    *,
    job_id: str | None = None,
    strategy_id: str | None = None,
) -> Iterator[tuple[Any, Watch]]:
    """Count a look at how a strategy's signals did (a signal study, ``stonks
    lab ic``), and hand back ``request`` with the window it may read. The
    state is opened for a rule strategy only: nothing else is counted."""
    if rule_inside(strategy) is None:
        yield request, Watch()
        return
    with SqliteState(settings.state.path) as state:
        state.migrate()
        fair = FairTests(settings, state)
        sender = fair.sender_of_job(job_id)
        flow = fair.flow(strategy, sender=sender, strategy_id=strategy_id)
        request, sender = fair.cut(flow, request, sender)
        with fair.looking(
            flow, request, kind="signal_ic", costs=settings.backtest.costs, sender=sender
        ) as watch:
            yield request, watch


def daily_returns(report: Any, interval: str) -> tuple[np.ndarray | None, float | None]:
    """The returns a look keeps, one per day (one per bar for longer bars),
    and how many of them make a year."""
    dates: Sequence[Any] = getattr(report, "equity_dates", None) or ()
    equity = np.asarray(getattr(report, "equity_curve", None) or (), dtype=float)
    if len(dates) != equity.size or equity.size < 3:
        return None, None
    per_year = float(getattr(report, "periods_per_year", 252.0))
    if Interval.parse(interval).is_intraday:
        last = {_as_day(day): i for i, day in enumerate(dates)}
        kept = sorted(last.values())
        # the day's first return starts from the capital before the first bar
        per_year *= len(kept) / equity.size
        equity = equity[[0, *kept]] if kept[0] != 0 else equity[kept]
    with np.errstate(divide="ignore", invalid="ignore"):
        returns = equity[1:] / equity[:-1] - 1.0
    returns = returns[np.isfinite(returns)]
    return (returns, per_year) if returns.size else (None, None)


def _plain(model: Any) -> Any:
    dump = getattr(model, "model_dump", None)
    return dump(mode="json") if callable(dump) else model


def _as_day(value: Any) -> date:
    return value.date() if isinstance(value, datetime) else value
