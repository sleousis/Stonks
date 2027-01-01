"""The final check of a strategy (REQ-FLOW-HONEST-8, -9, REQ-FLOW-MIG-5):
once per strategy, on one frozen version, by its own maker, answered in
words before any figure."""

from __future__ import annotations

import copy
import json
from datetime import date, timedelta

import pytest

import stonks.app.lab as lab_module
from stonks.app.errors import ConflictError, NotFoundError, SaidError
from stonks.app.studio import (
    DraftBacktestRequest,
    DraftCreate,
    DraftLabRunRequest,
    DraftUpdate,
    studio_service,
)
from stonks.app.studio_lockbox import LockboxRequest
from stonks.core.protocols import SurvivalReport
from stonks.lab.lockbox_answers import first_answer, rules_key
from stonks.strategies.rule_based import RuleStrategy
from tests.integration.app.test_studio import TREND

pytestmark = pytest.mark.lockbox

TODAY = date(2027, 1, 15)
KEPT = date(2026, 1, 15)
NAMES = ["UP.US", "DOWN.US"]
WHY = "Slow investors chase a trend for weeks and pay the early ones"
RULES = {**TREND, "hypothesis": WHY}
STANDARD = {
    "universe": NAMES,
    "start": date(2025, 10, 6),
    "end": date(2026, 1, 14),
    "budget": 1,
    "preset": "standard",
    "hypothesis": WHY,
}


@pytest.fixture(autouse=True)
def _clock(monkeypatch):
    monkeypatch.setattr("stonks.app.lab_lockbox._today", lambda: TODAY)


class _Test:
    def __init__(self, test_id: str) -> None:
        self.id = test_id

    def run(self, strategy, context) -> SurvivalReport:
        return SurvivalReport(test_id=self.id, passed=False, metrics={"x": 1.0})


@pytest.fixture(autouse=True)
def _quick_suite(monkeypatch):
    """Every Standard test answers at once, and fails: a verdict is not asked
    for, a finished run is."""
    monkeypatch.setattr(
        lab_module, "build_survival_test", lambda name, options=None, **_: _Test(name)
    )


@pytest.fixture
def studio(services):
    return studio_service(services)


def _done(services, job):
    done = services.jobs.wait(job.id, timeout=120)
    assert done.status == "succeeded", done.error
    return done


def _ready(services, studio, **changes):
    draft = studio.create_draft(DraftCreate(name="t", spec=copy.deepcopy(RULES) | changes))
    _done(services, studio.submit_lab_run(draft.id, DraftLabRunRequest(**STANDARD)))
    return draft


def _waits(view) -> list[str]:
    return [w.code for w in view.waits_for]


def _go(revision=1, reason="before I put it on trial") -> LockboxRequest:
    return LockboxRequest(revision=revision, reason=reason)


def test_it_asks_for_a_reason_to_believe_and_a_standard_run_first(services, studio):
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND | {"hypothesis": ""}))
    view = studio.lockbox.view(draft.id)
    assert _waits(view) == ["hypothesis", "lab_run"] and not view.can_open
    assert (view.window_start, view.window_end) == (KEPT, TODAY)
    with pytest.raises(SaidError, match="why it should work"):
        studio.lockbox.open(draft.id, _go())

    studio.update_draft(draft.id, DraftUpdate(spec=RULES))
    assert _waits(studio.lockbox.view(draft.id)) == ["lab_run"]
    quick = DraftLabRunRequest(**(STANDARD | {"preset": "quick"}))
    _done(services, studio.submit_lab_run(draft.id, quick))
    assert _waits(studio.lockbox.view(draft.id)) == ["lab_run"], "a quick run is not enough"
    _done(services, studio.submit_lab_run(draft.id, DraftLabRunRequest(**STANDARD)))
    assert studio.lockbox.view(draft.id).can_open

    # other rules need a run of their own
    faster = copy.deepcopy(RULES)
    faster["indicators"][0]["period"] = 7
    studio.update_draft(draft.id, DraftUpdate(spec=faster))
    assert _waits(studio.lockbox.view(draft.id)) == ["lab_run"]


def test_it_runs_once_answers_in_words_and_marks_what_comes_later(services, studio):
    draft = _ready(services, studio)
    view = studio.lockbox.view(draft.id)
    assert view.clean and view.times == 0
    job = studio.lockbox.open(draft.id, _go(view.revision))
    with pytest.raises(SaidError):  # a second tab
        studio.lockbox.open(draft.id, _go(view.revision))
    answer = _done(services, job).result
    # the seeded bars end in April 2026: far under half a year of new days
    assert answer["answer"] == "too_little"
    assert answer["headline"]["en"] == "Too little to tell" and answer["headline"]["el"]
    assert "needs at least 120 days" in answer["reason"]["en"]
    assert answer["kept_back"]["start"] == str(KEPT) and answer["practice"]["end"] == "2026-01-14"

    # the evidence level reads the same answer (REQ-LEAD-LIB-2)
    with services.context.state() as state:
        key = rules_key(RuleStrategy({"spec": copy.deepcopy(RULES)}))
        assert first_answer(state, key).answer == "too_little"

    after = studio.lockbox.view(draft.id)
    assert _waits(after) == ["done"] and after.opened.status == "answered"
    assert after.opened.result.answer == "too_little" and after.opened.revision == view.revision
    assert after.times == 1 and "1 time" in after.times_text.en
    checks = studio.checks(draft.id)
    assert checks.lockbox_opened_at is not None and checks.seen_until is not None

    # a copy, and the same rules typed again, are the same strategy
    copied = studio.duplicate_draft(draft.id)
    assert _waits(studio.lockbox.view(copied.id)) == ["done"]
    typed = studio.create_draft(DraftCreate(name="again", spec=RULES))
    assert _waits(studio.lockbox.view(typed.id)) == ["done"]

    faster = copy.deepcopy(RULES)
    faster["indicators"][0]["period"] = 7
    studio.update_draft(draft.id, DraftUpdate(spec=faster))
    newest, *_, first = studio.revisions(draft.id, limit=10, offset=0).items
    assert newest.after_lockbox and not first.after_lockbox
    assert first.tested, "the version that was checked is kept"
    # and its tests stop where they stopped before
    again = studio.submit_backtest(
        draft.id, DraftBacktestRequest(universe=NAMES, start="2025-10-06", end="2026-04-01")
    )
    assert again.params["end"] == "2026-01-14"


def test_it_leaves_one_record_without_the_rules(services, studio):
    draft = _ready(services, studio)
    job = studio.lockbox.open(draft.id, _go(reason="  last look  "))
    _done(services, job)
    with services.context.state() as state:
        (opening,) = state.sql("SELECT * FROM lab_lockbox_openings")
        (kept,) = state.sql("SELECT * FROM flow_lockbox")
        (audit,) = state.sql("SELECT * FROM audit_log WHERE action = 'lab.lockbox_opened'")
    assert opening["strategy_class"] == f"studio_draft:{draft.id}"
    assert (opening["reason"], kept["reason"]) == ("last look", "last look")
    assert "indicators" not in json.dumps([dict(opening), dict(audit), dict(kept)], default=str)


def test_it_keeps_the_money_in_the_currency_that_was_tested(services, studio):
    """REQ-LAB-DATA-15: the one look is at the test the person ran."""
    draft = studio.create_draft(DraftCreate(name="t", spec=copy.deepcopy(RULES)))
    tested = DraftLabRunRequest(**STANDARD, account_currency="EUR")
    _done(services, studio.submit_lab_run(draft.id, tested))
    job = studio.lockbox.open(draft.id, _go())
    assert job.params["request"]["account_currency"] == "EUR"
    _done(services, job)


def test_a_run_that_showed_nothing_gives_the_check_back(services, studio, monkeypatch):
    draft = _ready(services, studio)

    def broken(*args, **kwargs):
        raise RuntimeError("no bars today")

    with monkeypatch.context() as m:
        m.setattr("stonks.app.studio_lockbox.counted_backtest", broken)
        job = studio.lockbox.open(draft.id, _go())
        assert services.jobs.wait(job.id, timeout=60).status == "failed"
    view = studio.lockbox.view(draft.id)
    assert view.can_open and view.times == 0 and view.opened is None
    _done(services, studio.lockbox.open(draft.id, _go()))


def test_from_the_third_time_it_is_no_longer_a_clean_check(services, studio):
    for period in (6, 7, 8):
        spec = copy.deepcopy(RULES)
        spec["indicators"][0]["period"] = period
        draft = _ready(services, studio, indicators=spec["indicators"])
        view = studio.lockbox.view(draft.id)
        assert view.clean is (period != 8)
        _done(services, studio.lockbox.open(draft.id, _go()))
    view = studio.lockbox.view(draft.id)
    assert view.times == 3 and not view.clean
    assert view.unclean[0].en.startswith("No longer a clean check")


def test_months_an_older_test_saw_wait_for_new_ones(services, studio):
    draft = _ready(services, studio)
    with services.context.state() as state:
        state.execute("UPDATE flow_lineages SET seen_until = '2026-03-01'")
    view = studio.lockbox.view(draft.id)
    assert _waits(view) == ["seen"]
    assert str(studio.checks(draft.id).clean_from) in view.waits_for[0].text.en


def test_a_list_made_after_the_practice_end_is_not_a_clean_check(services, studio):
    flow = {
        "format": "stonks.flow",
        "version": 1,
        **dict(studio.flow.get(_ready(services, studio).id).document.as_json().items()),
    }
    flow["blocks"][0] = {"id": "names", "kind": "names.typed", "set": {"tickers": NAMES}}
    draft = studio.create_draft(DraftCreate(name="typed", flow=flow))
    view = studio.lockbox.view(draft.id)
    assert not view.clean and view.unclean[0].en.startswith("Not a clean check: its list")

    # a list nobody can date is no better
    flow["blocks"][0]["set"]["made_on"] = None
    with services.context.state() as state:
        state.execute(
            "UPDATE strategy_drafts SET flow_json = ? WHERE id = ?", [json.dumps(flow), draft.id]
        )
    view = studio.lockbox.view(draft.id)
    assert not view.clean and "nobody knows when" in view.unclean[0].en


def test_a_model_that_knows_these_months_is_not_a_clean_check(services, studio, monkeypatch):
    """REQ-FLOW-BLOCK-10: the check says the last day the model learned from."""
    from stonks.features.forecasters.registry import get_forecaster_class

    flow = {
        "format": "stonks.flow",
        "version": 1,
        **dict(studio.flow.get(_ready(services, studio).id).document.as_json().items()),
    }
    measure = next(b for b in flow["blocks"] if b["kind"].startswith("measure."))
    measure.update(kind="measure.forecast", v=1, set={"model": "theta"})
    draft = studio.create_draft(DraftCreate(name="model", flow=flow))
    assert studio.lockbox.view(draft.id).clean
    monkeypatch.setattr(
        get_forecaster_class("theta"), "cutoff", classmethod(lambda cls: date(2026, 3, 1))
    )
    view = studio.lockbox.view(draft.id)
    assert not view.clean and "2026-03-01" in view.unclean[0].en


def test_only_its_maker_does_it(services, studio):
    from stonks.accounts import Role
    from stonks.accounts.users import UserRepository

    draft = _ready(services, studio)
    with services.context.state() as state:
        people = UserRepository(state)
        bob = people.create(
            email="b@example.com", display_name="B", role=Role.TRADER, actor="system"
        )
        state.execute("UPDATE strategy_drafts SET owner_id = ? WHERE id = ?", [bob.id, draft.id])
    assert _waits(studio.lockbox.view(draft.id)) == ["not_yours"]
    with pytest.raises(NotFoundError):
        studio.lockbox.view("draft_nope")


def test_a_version_that_moved_on_is_not_checked(services, studio):
    draft = _ready(services, studio)
    with pytest.raises(ConflictError, match="changed since"):
        studio.lockbox.open(draft.id, _go(revision=7))
    assert studio.lockbox.view(draft.id).can_open


def test_the_kept_back_months_never_overlap_the_practice_years(services, studio):
    draft = _ready(services, studio)
    checks, view = studio.checks(draft.id), studio.lockbox.view(draft.id)
    assert view.window_start == checks.practice_end + timedelta(days=1)
