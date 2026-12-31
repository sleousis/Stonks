"""The final check of a strategy: its lockbox, opened once (REQ-FLOW-HONEST-8,
-9, owner FLOW18).

A trader opens the months kept back of their own strategy without an admin.
It takes a finished Standard lab run of exactly the rules as they are, a
hypothesis and a reason, and it happens once per lineage, so a copy or a
changed version cannot try again. One job runs that frozen version over the
practice years and the kept back months together, and answers in words before
any figure.

The answer also says how often this person opened any part of those months
over all their strategies: twenty strategies opened on one year are twenty
looks at it.

A run that ended before it showed anything gives the check back. Every
opening leaves a row in ``flow_lockbox``, one in ``lab_lockbox_openings`` and
one in the audit log, with who and why and never the rules.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from stonks.app.draft_history import keep_revision
from stonks.app.errors import ConflictError, NotFoundError, SaidError
from stonks.app.fair_tests import ONCE, FairTests
from stonks.app.jobs import Job, JobContext
from stonks.app.lab import (
    BacktestRequest,
    LabRunView,
    counted_backtest,
)
from stonks.app.lab_lockbox import LockboxOpening
from stonks.app.ownership import check_owner
from stonks.app.serialize import FiniteFloat, UtcDatetime
from stonks.app.strategies import StrategyRef
from stonks.app.studio_flow import Text
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK
from stonks.insights.lockbox import LockboxAnswer as KeptAnswer
from stonks.lab.backtesting import LAB_INITIAL_CASH
from stonks.lab.final_check import MIN_DAYS, MIN_TRADES, FinalAnswer, FinalCheck, day_ends, judge
from stonks.lab.governance import says_too_little
from stonks.lab.lineage import LineageStore
from stonks.lab.lockbox_answers import keep_answer, rules_key
from stonks.lab.survival.registry import SUITE_PRESETS
from stonks.strategies.flow.notes import notes_of
from stonks.strategies.flow.words import Words
from stonks.strategies.rule_based import RULE_STRATEGY_CLASS_PATH, RuleStrategy
from stonks.strategies.rules import RuleSpecError
from stonks.strategies.rules.meaning import meaning_hash

if TYPE_CHECKING:  # pragma: no cover
    from stonks.app.studio import StudioService

STUDIO_LOCKBOX_JOB = "studio_lockbox"

#: From this many openings of the same months on, the check is not clean.
NOT_CLEAN_FROM = 3
#: How long an opening may wait for the id of its job.
_QUEUE_GRACE = timedelta(minutes=5)
#: Finished lab runs looked through for one of the rules as they are.
_RUNS_READ = 20

WaitCode = Literal[
    "not_yours", "off", "done", "running", "seen", "unfinished", "hypothesis", "lab_run"
]


class LockboxWait(BaseModel):
    """One thing that is missing before the final check can run."""

    code: WaitCode
    text: Text


class LockboxStretch(BaseModel):
    start: date
    end: date
    made: FiniteFloat
    worst_drop: FiniteFloat
    n_trades: int = Field(description="Finished trades.")


class LockboxAnswer(BaseModel):
    """The answer in words first. The figures below it are only its reason."""

    answer: FinalAnswer
    headline: Text
    reason: Text
    advice: Text
    practice: LockboxStretch
    kept_back: LockboxStretch


class LockboxOpened(BaseModel):
    status: Literal["open", "answered"]
    revision: int = Field(description="The version that was checked.")
    reason: str
    opened_at: UtcDatetime
    window_start: date
    window_end: date
    job_id: str | None
    result: LockboxAnswer | None = None


class LockboxCheckView(BaseModel):
    """``GET /api/studio/drafts/{id}/lockbox``."""

    can_open: bool
    waits_for: list[LockboxWait] = Field(description="What is missing, the first to do first.")
    window_start: date | None = Field(description="The first day kept back.")
    window_end: date | None
    revision: int | None = Field(
        description="The version that would be checked. Send it when opening."
    )
    times: int = Field(
        description="How often this person opened any part of these months, over all their "
        "strategies."
    )
    times_text: Text
    clean: bool = Field(description="False when it is, or would be, no longer a clean check.")
    unclean: list[Text] = Field(description="Why it is not a clean check.")
    opened: LockboxOpened | None = None


#: Shortest reason, spaces not counted.
MIN_REASON = 3


class LockboxRequest(BaseModel):
    revision: int = Field(ge=1, description="The version to check, as the last read gave it.")
    reason: str = Field(
        min_length=MIN_REASON, max_length=1_000, description="Why now. It is recorded."
    )


class _Run(BacktestRequest):
    """What the job runs. The reason lets it past the practice end, and no
    request a client can send carries it."""

    open_lockbox_reason: str


_WAITS: dict[WaitCode, Words] = {
    "not_yours": Words(
        "Only the person who made this strategy can do its final check.",
        "Μόνο το άτομο που έφτιαξε αυτή τη στρατηγική μπορεί να κάνει τον τελικό έλεγχο.",
    ),
    "off": Words(
        "This server keeps no months back, so there is no final check.",
        "Αυτός ο διακομιστής δεν κρατά μήνες στην άκρη, οπότε δεν υπάρχει τελικός έλεγχος.",
    ),
    "done": Words(ONCE.en, ONCE.el),
    "running": Words("The final check is running.", "Ο τελικός έλεγχος εκτελείται."),
    "seen": Words(
        "Your earlier tests already read these months, so they cannot give a clean check. New "
        "months are enough from {day}.",
        "Παλαιότερες δοκιμές σας διάβασαν ήδη αυτούς τους μήνες, οπότε δεν μπορούν να δώσουν "
        "καθαρό έλεγχο. Οι νέοι μήνες αρκούν από τις {day}.",
    ),
    "unfinished": Words(
        "Finish the strategy first. The final check runs one complete version.",
        "Ολοκληρώστε πρώτα τη στρατηγική. Ο τελικός έλεγχος τρέχει μία πλήρη έκδοση.",
    ),
    "hypothesis": Words(
        "Write down why it should work, before you see how it did.",
        "Γράψτε γιατί θα έπρεπε να αποδίδει, πριν δείτε πώς πήγε.",
    ),
    "lab_run": Words(
        "Finish a Standard lab run of the rules exactly as they are now.",
        "Ολοκληρώστε μια δοκιμή Standard στο εργαστήριο με τους κανόνες ακριβώς όπως είναι τώρα.",
    ),
}

_HEADLINES: dict[FinalAnswer, Words] = {
    "worse": Words("Worse than the practice years", "Χειρότερα από τα χρόνια εξάσκησης"),
    "same": Words("About the same as the practice years", "Περίπου όπως στα χρόνια εξάσκησης"),
    "too_little": Words("Too little to tell", "Πολύ λίγα για συμπέρασμα"),
}
_REASONS: dict[str, Words] = {
    "lost": Words(
        "It made money in the practice years and lost money in the months kept back.",
        "Κέρδισε χρήματα στα χρόνια εξάσκησης και έχασε στους μήνες που κρατήθηκαν στην άκρη.",
    ),
    "worse": Words(
        "For the risk it took, it made clearly less in the months kept back.",
        "Για τον κίνδυνο που πήρε, απέδωσε σαφώς λιγότερο στους μήνες που κρατήθηκαν στην άκρη.",
    ),
    "same": Words(
        "Nothing in the months kept back says it stopped working. One year is little, so this is "
        "no proof either.",
        "Τίποτα στους μήνες που κρατήθηκαν στην άκρη δεν δείχνει ότι σταμάτησε να αποδίδει. Ένας "
        "χρόνος είναι λίγος, οπότε ούτε αυτό είναι απόδειξη.",
    ),
    "too_little": Words(
        "The months kept back hold {days} days and {trades} finished trades. An answer needs at "
        "least {min_days} days and {min_trades} trades.",
        "Οι μήνες που κρατήθηκαν στην άκρη έχουν {days} ημέρες και {trades} ολοκληρωμένες "
        "συναλλαγές. Μια απάντηση χρειάζεται τουλάχιστον {min_days} ημέρες και {min_trades} "
        "συναλλαγές.",
    ),
}
_ADVICE: dict[FinalAnswer, Words] = {
    "worse": Words(
        "Do not keep changing it until this looks better: these months are seen now, and a fix would "
        "only fit them.",
        "Μην την αλλάζετε μέχρι να δείχνει καλύτερη: αυτοί οι μήνες φάνηκαν πια, και μια "
        "διόρθωση απλώς θα ταίριαζε σε αυτούς.",
    ),
    "same": Words(
        "Put it on trial next. Paper trading on new days is the only check left.",
        "Βάλτε τη τώρα σε δοκιμή. Οι εικονικές συναλλαγές σε νέες ημέρες είναι ο "
        "μόνος έλεγχος που απομένει.",
    ),
    "too_little": Words(
        "Put it on trial and let new days answer.",
        "Βάλτε τη σε δοκιμή και αφήστε τις νέες ημέρες να απαντήσουν.",
    ),
}
_TIMES_NONE = Words(
    "You have not opened these months for any strategy yet.",
    "Δεν έχετε ανοίξει ακόμη αυτούς τους μήνες για καμία στρατηγική.",
)
_TIMES_ONE = Words(
    "You have opened some of these months 1 time, over all your strategies.",
    "Έχετε ανοίξει μέρος αυτών των μηνών 1 φορά, σε όλες τις στρατηγικές σας.",
)
_TIMES = Words(
    "You have opened some of these months {n} times, over all your strategies.",
    "Έχετε ανοίξει μέρος αυτών των μηνών {n} φορές, σε όλες τις στρατηγικές σας.",
)
_UNCLEAN_TIMES = Words(
    "No longer a clean check: after {n} looks at the same months, some strategy looks good by luck.",
    "Δεν είναι πια καθαρός έλεγχος: μετά από {n} ματιές στους ίδιους μήνες, κάποια στρατηγική "
    "φαίνεται καλή από τύχη.",
)
_UNCLEAN_LIST = Words(
    "Not a clean check: its list of stocks was made on {day}, knowing part of these months.",
    "Δεν είναι καθαρός έλεγχος: η λίστα τίτλων έγινε στις {day}, ενώ ήταν γνωστό μέρος αυτών "
    "των μηνών.",
)
_UNCLEAN_MODEL = Words(
    "Not a clean check: its forecasting model learned from prices up to {day}, so it may already "
    "know part of these months.",
    "Δεν είναι καθαρός έλεγχος: το μοντέλο πρόβλεψης έμαθε από τιμές έως {day}, οπότε ίσως "
    "ξέρει ήδη μέρος αυτών των μηνών.",
)
_UNCLEAN_UNDATED = Words(
    "Not a clean check: nobody knows when its list of stocks was made.",
    "Δεν είναι καθαρός έλεγχος: κανείς δεν ξέρει πότε έγινε η λίστα τίτλων του.",
)
_UNCLEAN_EARLIER = Words(
    "Earlier checks unknown: it came from a file that does not say how often it was checked.",
    "Άγνωστοι παλαιότεροι έλεγχοι: ήρθε από αρχείο που δεν λέει πόσες φορές ελέγχθηκε.",
)


class StudioLockbox:
    def __init__(self, studio: StudioService) -> None:
        self._studio = studio
        self._ctx = studio._ctx  # pyright: ignore[reportPrivateUsage]
        self._lab = studio._lab  # pyright: ignore[reportPrivateUsage]
        self._runner = studio._runner  # pyright: ignore[reportPrivateUsage]
        self._runner.register(STUDIO_LOCKBOX_JOB, self._handle, cancellable=True, restart="wait")

    # ---- reading ------------------------------------------------------------------

    def view(self, draft_id: str, principal: Principal | None = None) -> LockboxCheckView:
        with self._ctx.state() as state:
            draft = self._draft(state, draft_id, principal)
        rules = self._rules(draft_id)
        tested = None if rules is None else self._standard_run(draft_id, rules)
        with self._ctx.state() as state:
            view = self._view(state, draft, rules, tested, principal)
        if principal is not None and principal.via == "assistant" and view.opened is not None:
            # that it was opened is said, what it showed is the person's (REQ-FLOW-AI-5)
            view.opened = view.opened.model_copy(update={"result": None})
        return view

    def _known_days(self, state: Any, draft_id: str) -> tuple[date | None, date | None]:
        """The day a list of stocks that does not change with time was made,
        and the last day a forecasting model may already know."""
        _, document = self._studio.flow.document(draft_id, state=state)
        notes = notes_of(document)

        def latest(days: list[str | None]) -> date | None:
            return max((date.fromisoformat(d) for d in days if d), default=None)

        return latest([n.made_on for n in notes]), latest([n.known_until for n in notes])

    def _draft(self, state: Any, draft_id: str, principal: Principal | None) -> Any:
        missing = f"no draft with id {draft_id!r}"
        rows = state.sql("SELECT * FROM strategy_drafts WHERE id = ?", [draft_id])
        if not rows or rows[0]["kind"] != "rule":
            raise NotFoundError(missing)
        check_owner(rows[0]["owner_id"], principal, missing)
        return rows[0]

    def _rules(self, draft_id: str) -> dict[str, Any] | None:
        from stonks.app.errors import ValidationError

        try:
            draft = self._studio.get_draft(draft_id)
            return self._studio._rules(draft)  # pyright: ignore[reportPrivateUsage]
        except ValidationError:
            return None

    def _view(
        self,
        state: Any,
        draft: Any,
        rules: dict[str, Any] | None,
        tested: dict[str, Any] | None,
        principal: Principal | None,
    ) -> LockboxCheckView:
        fair = FairTests(self._ctx.settings, state)
        checks = fair.checks(draft["id"])
        lineage = fair.lineage_of(draft["id"])
        self._settle(state)
        opened = self._opened(state, lineage)
        # Once opened, the months are the ones that were opened, not new ones.
        done = opened is not None or checks.lockbox_opened_at is not None
        start = opened.window_start if opened else self._first_kept(checks, seen=not done)
        end = opened.window_end if opened else self._lab.lockbox.today()
        waits: list[LockboxWait] = []

        def wait(code: WaitCode, **values: str) -> None:
            waits.append(LockboxWait(code=code, text=Text.of(_WAITS[code].fill(**values))))

        owner = LineageStore(state).owner(None if principal is None else principal.user_id)
        if draft["owner_id"] is not None and draft["owner_id"] != owner:
            wait("not_yours")
        if self._lab.lockbox.start() is None or start is None:
            wait("off")
        elif opened is not None and opened.status == "open":
            wait("running")
        elif done:
            wait("done")
        elif (kept := self._lab.lockbox.start()) is not None and start > kept:
            wait("seen", day=str(checks.clean_from or ""))
        if not waits:
            if rules is None:
                wait("unfinished")
            else:
                if says_too_little(rules.get("hypothesis")):
                    wait("hypothesis")
                if tested is None:
                    wait("lab_run")
        made_on, known_until = self._known_days(state, draft["id"])
        times = 0 if start is None else self._times(state, draft["owner_id"], start, end)
        return LockboxCheckView(
            can_open=not waits,
            waits_for=waits,
            window_start=start,
            window_end=end if start is not None else None,
            revision=_newest(state, draft["id"]),
            times=times,
            times_text=Text.of(_times_words(times)),
            **self._clean(
                made_on,
                known_until,
                start,
                times,
                opened=opened is not None,
                undated="list_undated" in checks.lockbox_doubts,
                earlier_unknown=checks.earlier_unknown,
            ),
            opened=opened,
        )

    def _first_kept(self, checks: Any, *, seen: bool) -> date | None:
        """The first day nobody read for this strategy: after the practice
        end and, with ``seen``, after everything an older test already saw."""
        if checks.practice_end is None:
            return None
        last = (checks.seen_until or date.min) if seen else date.min
        return max(checks.practice_end, last) + timedelta(days=1)

    def _clean(
        self,
        made_on: date | None,
        known_until: date | None,
        start: date | None,
        times: int,
        *,
        opened: bool,
        undated: bool,
        earlier_unknown: bool,
    ) -> dict[str, Any]:
        """Whether the check is a clean one, counting the opening to come."""
        why: list[Text] = []
        n = times if opened else times + 1
        if n >= NOT_CLEAN_FROM:
            why.append(Text.of(_UNCLEAN_TIMES.fill(n=n)))
        if made_on is not None and start is not None and made_on >= start:
            why.append(Text.of(_UNCLEAN_LIST.fill(day=str(made_on))))
        if known_until is not None and start is not None and known_until >= start:
            why.append(Text.of(_UNCLEAN_MODEL.fill(day=str(known_until))))
        if undated:
            why.append(Text.of(_UNCLEAN_UNDATED))
        if earlier_unknown:
            why.append(Text.of(_UNCLEAN_EARLIER))
        return {"clean": not why, "unclean": why}

    def _times(self, state: Any, owner_id: str | None, start: date, end: date) -> int:
        """Openings by this person that read any day of ``start`` to ``end``,
        through the Studio or the lab. One that showed nothing is given back."""
        actor = f"user:{owner_id}" if owner_id else "system"
        return int(
            state.sql(
                "SELECT COUNT(DISTINCT COALESCE(o.job_id, o.id)) FROM lab_lockbox_openings o"
                " WHERE o.opened_by = ? AND o.window_end >= ? AND o.lockbox_start <= ?"
                " AND NOT EXISTS (SELECT 1 FROM flow_lockbox f"
                "   WHERE f.job_id = o.job_id AND f.status = 'returned')",
                [actor, start.isoformat(), end.isoformat()],
            )[0][0]
        )

    def _opened(self, state: Any, lineage_id: str | None) -> LockboxOpened | None:
        rows = state.sql(
            "SELECT * FROM flow_lockbox WHERE lineage_id = ? AND status != 'returned'"
            " ORDER BY id LIMIT 1",
            [lineage_id],
        )
        if not rows:
            return None
        row = rows[0]
        return LockboxOpened(
            status=row["status"],
            revision=row["revision"],
            reason=row["reason"],
            opened_at=datetime.fromisoformat(row["opened_at"]),
            window_start=date.fromisoformat(row["window_start"]),
            window_end=date.fromisoformat(row["window_end"]),
            job_id=row["job_id"],
            result=None
            if row["answer_json"] is None
            else LockboxAnswer.model_validate_json(row["answer_json"]),
        )

    def _settle(self, state: Any) -> None:
        """Give back the check of a run that ended without an answer."""
        state.execute(
            "UPDATE flow_lockbox SET status = 'returned' WHERE status = 'open' AND EXISTS"
            " (SELECT 1 FROM jobs j WHERE j.id = flow_lockbox.job_id"
            "   AND j.status IN ('failed', 'cancelled', 'interrupted'))"
        )
        # one whose job was never queued: the app stopped in between
        state.execute(
            "UPDATE flow_lockbox SET status = 'returned' WHERE status = 'open'"
            " AND job_id IS NULL AND opened_at < ?",
            [(SYSTEM_CLOCK.now() - _QUEUE_GRACE).isoformat(timespec="seconds")],
        )

    def _standard_run(self, draft_id: str, rules: dict[str, Any]) -> dict[str, Any] | None:
        """The request of the newest finished lab run that answered every
        Standard test on exactly these rules. Passing is not asked for: the
        answer of the lab run stands on its own."""
        from stonks.app.studio import STUDIO_LAB_RUN_JOB, DraftLabRunRequest

        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT j.id FROM jobs j WHERE j.kind = ? AND j.status = 'succeeded'"
                " AND json_extract(j.params_json, '$.draft_id') = ?"
                " ORDER BY j.created_at DESC, j.rowid DESC LIMIT ?",
                [STUDIO_LAB_RUN_JOB, draft_id, _RUNS_READ],
            )
        wanted = meaning_hash(rules)
        for row in rows:
            job = self._runner.store.get(row["id"])
            if job is None or not isinstance(job.result, dict):
                continue
            try:
                view = LabRunView.model_validate(job.result)
                request = DraftLabRunRequest.model_validate(job.params["request"])
                ran = view.best_params.get("spec") or job.params["spec"]
                same = meaning_hash(ran) == wanted
            except (ValueError, KeyError, RuleSpecError):
                continue
            if same and set(SUITE_PRESETS["standard"]) <= set(request.suite()):
                return request.model_dump(mode="json")
        return None

    # ---- opening ------------------------------------------------------------------

    def open(self, draft_id: str, body: LockboxRequest, principal: Principal | None = None) -> Job:
        """Queue the one final check. Everything is asked again here, in one
        transaction with the claim, so two tabs cannot open it twice."""
        with self._ctx.state() as state:
            draft = self._draft(state, draft_id, principal)
        reason = body.reason.strip()
        if len(reason) < MIN_REASON:
            raise SaidError(
                "Write a short reason. It is kept with the check.",
                "Γράψτε έναν σύντομο λόγο. Κρατιέται μαζί με τον έλεγχο.",
            )
        owner_id = draft["owner_id"]
        rules = self._rules(draft_id)
        tested = None if rules is None else self._standard_run(draft_id, rules)
        view = self.view(draft_id, principal)
        if view.waits_for:
            first = view.waits_for[0].text
            raise SaidError(first.en, first.el)
        assert rules is not None and tested is not None
        assert view.window_start is not None and view.window_end is not None
        run = _Run(
            strategy=StrategyRef(class_path=RULE_STRATEGY_CLASS_PATH, params={"spec": rules}),
            universe=tested.get("universe") or [],
            universe_id=tested.get("universe_id"),
            start=tested["start"],
            end=view.window_end,
            interval=tested.get("interval") or "1d",
            cost_model=tested.get("cost_model"),
            initial_cash=LAB_INITIAL_CASH,
            account_currency=tested.get("account_currency"),
            open_lockbox_reason=reason,
        )
        self._lab.check_lab_quota(owner_id)
        self._lab.check_request_limits(run, owner_id=owner_id)
        with self._ctx.state() as state, state.transaction():
            now = self._draft(state, draft_id, principal)
            again = self._view(state, now, rules, tested, principal)
            if again.waits_for:
                first = again.waits_for[0].text
                raise SaidError(first.en, first.el)
            if body.revision != again.revision or now["revision"] != draft["revision"]:
                raise ConflictError(
                    "this strategy changed since you opened the page, so nothing was checked. "
                    "Read it again first"
                )
            lineage = FairTests(self._ctx.settings, state).lineage_of(draft_id)
            opening = state.execute(
                "INSERT INTO flow_lockbox (lineage_id, draft_id, revision, reason, window_start,"
                " window_end, status, opened_at) VALUES (?, ?, ?, ?, ?, ?, 'open', ?)",
                [
                    lineage,
                    draft_id,
                    body.revision,
                    run.open_lockbox_reason,
                    view.window_start.isoformat(),
                    run.end.isoformat(),
                    _now(),
                ],
            ).lastrowid
            keep_revision(state, draft_id, "tested")
        try:
            job = self._runner.submit(
                STUDIO_LOCKBOX_JOB,
                {
                    "draft_id": draft_id,
                    "opening": opening,
                    "first_kept": view.window_start.isoformat(),
                    "request": run.model_dump(mode="json"),
                },
                owner_id=owner_id,
            )
        except BaseException:
            with self._ctx.state() as state:
                state.execute("UPDATE flow_lockbox SET status = 'returned' WHERE id = ?", [opening])
            raise
        with self._ctx.state() as state:
            state.execute("UPDATE flow_lockbox SET job_id = ? WHERE id = ?", [job.id, opening])
        self._lab.lockbox.record(
            LockboxOpening(
                lockbox_start=view.window_start,
                reason=run.open_lockbox_reason,
                opened_by=f"user:{owner_id}" if owner_id else "system",
            ),
            strategy_classes=[f"studio_draft:{draft_id}"],
            start=run.start,
            end=run.end,
            job_id=job.id,
        )
        return job

    def _handle(self, params: dict[str, Any], ctx: JobContext) -> LockboxAnswer:
        run = _Run.model_validate(params["request"])
        first_kept = date.fromisoformat(params["first_kept"])
        strategy: Any = RuleStrategy(run.strategy.params)
        with self._ctx.lake() as lake, self._ctx.state() as state:
            with ctx.interrupting(lake.interrupt):
                ran = counted_backtest(
                    self._ctx.settings,
                    strategy,
                    run,
                    lake,
                    state,
                    sender=FairTests(self._ctx.settings, state).sender_of_job(ctx.job_id),
                )
            report = ran.report
            days, equity = day_ends(report)
            per_year = report.sessions_per_year
            found = judge(
                days,
                equity,
                [t.exit_ts.date() for t in report.trades if not t.is_open],
                first_kept=first_kept,
                per_year=per_year,
            )
            answer = _answer(found, run, first_kept)
            with state.transaction():
                state.execute(
                    "UPDATE flow_lockbox SET status = 'answered', answer = ?, answer_json = ?,"
                    " answered_at = ? WHERE id = ?",
                    [found.answer, answer.model_dump_json(), _now(), params["opening"]],
                )
                # the evidence level reads it like the answer of a lab run (REQ-LEAD-LIB-2)
                keep_answer(
                    state,
                    rules_key(strategy),
                    KeptAnswer(found.answer, found.kept_back.days, answer.reason.en),
                    run_id=ctx.job_id,
                    lockbox_start=first_kept,
                    window_end=run.end,
                )
        return answer


def _answer(found: FinalCheck, run: _Run, first_kept: date) -> LockboxAnswer:
    why = found.answer
    lost = found.practice.made > 0 > found.kept_back.made
    reason = _REASONS["lost" if why == "worse" and lost else why].fill(
        days=found.kept_back.days,
        trades=found.kept_back.trades,
        min_days=MIN_DAYS,
        min_trades=MIN_TRADES,
    )

    def stretch(part: Any, start: date, end: date) -> LockboxStretch:
        return LockboxStretch(
            start=start, end=end, made=part.made, worst_drop=part.worst_drop, n_trades=part.trades
        )

    return LockboxAnswer(
        answer=why,
        headline=Text.of(_HEADLINES[why]),
        reason=Text.of(reason),
        advice=Text.of(_ADVICE[why]),
        practice=stretch(found.practice, run.start, first_kept - timedelta(days=1)),
        kept_back=stretch(found.kept_back, first_kept, run.end),
    )


def _times_words(n: int) -> Words:
    return _TIMES_NONE if n == 0 else _TIMES_ONE if n == 1 else _TIMES.fill(n=n)


def _newest(state: Any, draft_id: str) -> int | None:
    return state.sql("SELECT MAX(number) FROM draft_revisions WHERE draft_id = ?", [draft_id])[0][0]


def _now() -> str:
    return SYSTEM_CLOCK.now().isoformat(timespec="seconds")


__all__ = [
    "NOT_CLEAN_FROM",
    "STUDIO_LOCKBOX_JOB",
    "LockboxAnswer",
    "LockboxCheckView",
    "LockboxRequest",
    "StudioLockbox",
]
