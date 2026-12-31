"""Every route that shows how a rule strategy did counts the look and stops at
the practice end (REQ-FLOW-HONEST-2, -3, -7, -14, -15, -16)."""

from __future__ import annotations

import copy
import json
from datetime import date

import pytest

from stonks.accounts import Role
from stonks.accounts.users import UserRepository
from stonks.app.errors import SaidError, ValidationError
from stonks.app.lab import BacktestRequest, LabRunRequest
from stonks.app.signals import SignalICRequest
from stonks.app.strategies import StrategyRef
from stonks.app.studio import (
    DraftBacktestRequest,
    DraftCreate,
    DraftLabRunRequest,
    DraftUpdate,
    PracticeEndUpdate,
    ValidateRequest,
    studio_service,
)
from stonks.app.sweep import SweepRequest
from stonks.app.tearsheets import (
    TearSheetWindow,
    render_backtest_tear_sheet,
    tear_sheet_request,
    tear_sheet_sender,
)
from stonks.core.types import Portfolio
from stonks.lab.backtesting import LAB_INITIAL_CASH
from stonks.lab.lineage import LineageStore
from stonks.lab.lockbox_answers import rules_key
from stonks.strategies.flow import open_rules
from stonks.strategies.rule_based import RULE_STRATEGY_CLASS_PATH, RuleStrategy
from stonks.strategies.rules import TEMPLATES
from tests.integration.app.conftest import AUTH
from tests.integration.app.test_studio import TREND

pytestmark = pytest.mark.lockbox

#: The lab's clock in this module: the lockbox starts 2026-01-15.
TODAY = date(2027, 1, 15)
PRACTICE_END = date(2026, 1, 14)
WINDOW = {"universe": ["UP.US", "DOWN.US"], "start": date(2025, 10, 6), "end": date(2026, 4, 1)}
WHY = {"hypothesis": "Winners keep winning for months", "premortem": "Chop"}
LAB = {"budget": 5, "survival_tests": ["deflated_sharpe"], **WHY}
WRAPPER = "stonks.strategies.trailing_stop:TrailingStopWrapper"


@pytest.fixture(autouse=True)
def _clock(monkeypatch):
    monkeypatch.setattr("stonks.app.lab_lockbox._today", lambda: TODAY)


@pytest.fixture
def studio(services):
    return studio_service(services)


def _rule(**changes):
    return StrategyRef(
        class_path=RULE_STRATEGY_CLASS_PATH, params={"spec": copy.deepcopy(TREND) | changes}
    )


def _done(services, job):
    done = services.jobs.wait(job.id, timeout=120)
    assert done.status == "succeeded", done.error
    return done


def _lineages(services) -> list[dict]:
    """Each lineage with its looks, as ``(kind, window end)``."""
    with services.context.state() as state:
        rows = state.sql("SELECT * FROM flow_lineages WHERE merged_into IS NULL ORDER BY rowid")
        return [
            dict(r)
            | {
                "looks": [
                    (k["kind"], k["window_end"])
                    for k in state.sql(
                        "SELECT * FROM flow_looks k WHERE lineage_id = ? AND EXISTS (SELECT 1"
                        " FROM flow_look_runs x WHERE x.look_id = k.id AND x.status = 'shown')"
                        " ORDER BY id",
                        [r["id"]],
                    )
                ]
            }
            for r in rows
        ]


def _only(services, *kinds: str) -> None:
    (lineage,) = _lineages(services)
    assert lineage["practice_end"] == str(PRACTICE_END)
    assert lineage["looks"] == [(kind, str(PRACTICE_END)) for kind in kinds]


# ---- one test per route (REQ-FLOW-HONEST-14) --------------------------------


def test_a_studio_backtest(services, studio):
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    job = studio.submit_backtest(draft.id, DraftBacktestRequest(**WINDOW))
    assert job.params["end"] == str(PRACTICE_END)
    result = _done(services, job).result
    assert result["end"] == str(PRACTICE_END)
    assert result["equity"][-1]["timestamp"][:10] <= str(PRACTICE_END)
    assert result["checks"] == {
        "practice_end": str(PRACTICE_END),
        "asked_end": "2026-04-01",
        "new_check": True,
        "data_changed": False,
        "n_checks": 1,
        "n_tries": 1,
        "names_chosen": False,
        "names_chosen_on": None,
        "lockbox_opened": False,
        "lockbox_doubts": [],
    }
    _only(services, "backtest")
    (row,) = studio.backtests(draft.id, limit=5, offset=0).items
    assert row.end == PRACTICE_END


def test_a_studio_lab_run(services, studio):
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    job = studio.submit_lab_run(draft.id, DraftLabRunRequest(**WINDOW, **LAB))
    result = _done(services, job).result
    assert result["checks"]["asked_end"] == "2026-04-01"
    assert result["n_trials_run"] == 1
    _only(services, "lab_run")


def test_a_backtest_of_a_rule_spec(services):
    job = services.lab.submit_backtest(BacktestRequest(strategy=_rule(), **WINDOW))
    assert _done(services, job).result["end"] == str(PRACTICE_END)
    _only(services, "backtest")


def test_a_lab_run_of_a_rule_spec(services):
    job = services.lab.submit_lab_run(LabRunRequest(strategy=_rule(), **WINDOW, **LAB))
    view = _done(services, job).result
    assert view["checks"]["practice_end"] == str(PRACTICE_END)
    with services.context.state() as state:
        (run,) = state.sql("SELECT dataset_json FROM lab_runs")
    assert json.loads(run["dataset_json"])["full_window"][1] == str(PRACTICE_END)
    _only(services, "lab_run")


def test_a_backtest_and_a_lab_run_of_a_registered_rule(services, studio):
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    sid = studio.register_draft(draft.id).registered_strategy_id
    ref = StrategyRef(strategy_id=sid)
    _done(services, services.lab.submit_backtest(BacktestRequest(strategy=ref, **WINDOW)))
    _only(services, "backtest")
    request = LabRunRequest(strategy=ref, **(WINDOW | {"start": date(2025, 10, 7)}), **LAB)
    view = _done(services, services.lab.submit_lab_run(request)).result
    # its own rules, not the class's example rules
    assert view["best_params"]["spec"]["name"] == "trend"
    _only(services, "backtest", "lab_run")


def test_the_replay_of_a_plan_on_a_followed_rule(services, studio):
    """REQ-LEAD-SIM-4: it stops at the practice end and counts as a look.
    The same replay again is no new look, another amount is one."""
    from stonks.app.plan_strategy_replay import strategy_replay_request
    from stonks.plans.terms import PlanTerms

    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    sid = studio.register_draft(draft.id).registered_strategy_id

    def replay(amount: float) -> dict:
        terms = PlanTerms.model_validate(
            {
                "name": "Monthly",
                "amount": amount,
                "currency": "USD",
                "cadence": "monthly",
                "first_date": date(2025, 10, 6),
                "target": {"kind": "strategy", "strategy_id": sid},
            }
        )
        request = strategy_replay_request(
            terms,
            WINDOW["universe"],
            today=WINDOW["end"],
            start=WINDOW["start"],
        )
        return _done(services, services.lab.submit_backtest(request)).result

    first = replay(500.0)
    assert first["end"] == str(PRACTICE_END) and first["checks"]["asked_end"] == "2026-04-01"
    # October to January: the dates past the practice end put nothing in
    assert first["money"]["deposits"] == 4
    assert first["money"]["strategy"]["deposited"] == 2_000.0
    _only(services, "backtest")
    assert replay(500.0)["checks"]["new_check"] is False
    assert replay(700.0)["checks"]["n_checks"] == 2
    _only(services, "backtest", "backtest")


def test_a_backtest_of_a_rule_inside_a_wrapper(services):
    """The same rules with a trailing stop: the same strategy, another look."""
    params = {"inner_class_path": RULE_STRATEGY_CLASS_PATH, "inner_params": {"spec": TREND}}
    ref = StrategyRef(class_path=WRAPPER, params=params)
    for strategy in (_rule(), ref):
        _done(services, services.lab.submit_backtest(BacktestRequest(strategy=strategy, **WINDOW)))
    _only(services, "backtest", "backtest")


def test_a_sweep_that_names_the_rule_strategy(services, monkeypatch):
    """A sweep takes class names only, so it can run the example rules."""
    from stonks.lab import catalog

    real = catalog.strategy_catalog

    def with_rules(*args, **kwargs):
        return real(*args, **kwargs) | {RuleStrategy.id: RuleStrategy}

    monkeypatch.setattr("stonks.lab.catalog.strategy_catalog", with_rules)
    # the lab's own lockbox starts later than this strategy's practice end
    first = services.lab.submit_backtest(
        BacktestRequest(strategy=StrategyRef(class_path=RULE_STRATEGY_CLASS_PATH), **WINDOW)
    )
    _done(services, first)
    monkeypatch.setattr("stonks.app.lab_lockbox._today", lambda: date(2027, 3, 15))
    monkeypatch.setattr(services.lab.lockbox, "_today", lambda: date(2027, 3, 15))
    job = services.lab.submit_sweep(
        SweepRequest(
            **(WINDOW | {"start": date(2025, 10, 7), "end": date(2026, 3, 1)}),
            strategies=[RuleStrategy.id],
            **LAB,
        )
    )
    (row,) = _done(services, job).result["rows"]
    assert row["verdict"] != "error", row["error"]
    _only(services, "backtest", "lab_run")


def test_a_tear_sheet(services, studio):
    """``stonks report --backtest``: by job it opens the same result again,
    by strategy it is a check."""
    from stonks.app.catalog import CatalogService
    from stonks.app.services import default_strategy_sources
    from stonks.app.studio import RuleStrategySource

    catalog = CatalogService([*default_strategy_sources(), RuleStrategySource()])
    context = services.context
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    job = _done(services, studio.submit_backtest(draft.id, DraftBacktestRequest(**WINDOW)))
    request = tear_sheet_request(context, job.id, TearSheetWindow())
    render_backtest_tear_sheet(context, request, catalog, sender=tear_sheet_sender(context, job.id))
    _only(services, "backtest")

    sid = studio.register_draft(draft.id).registered_strategy_id
    window = TearSheetWindow(start=date(2025, 10, 7), end=date(2026, 4, 1), universe=("UP.US",))
    page = render_backtest_tear_sheet(context, tear_sheet_request(context, sid, window), catalog)
    assert "2026-04-01" not in page
    # the verdict leads, and yearly figures of a few trades stay out
    assert page.index("Too few trades to judge.") < page.index("Strategy vs benchmark")
    assert "Holding the same stocks" in page
    assert "Sharpe" not in page
    _only(services, "backtest", "backtest")


def test_a_signal_study(services):
    request = SignalICRequest(strategy=_rule(), **WINDOW, horizons=[1], min_names=2)
    view = _done(services, services.signals.submit_signal_ic(request)).result
    assert view["checks"]["asked_end"] == "2026-04-01"
    assert view["window"][1][:10] <= str(PRACTICE_END)
    _only(services, "signal_ic")


def test_the_api_routes(client, services):
    """The console, MCP and the assistant's tools send these."""
    body = {**WINDOW, "start": "2025-10-06", "end": "2026-04-01", "strategy": _rule().model_dump()}
    for path, extra in (("/api/lab/backtests", {}), ("/api/lab/runs", LAB)):
        res = client.post(path, json=body | extra, headers=AUTH)
        assert res.status_code in (200, 201, 202), res.text
        assert res.json()["params"]["end"] == str(PRACTICE_END), path


def test_signals_checked_on_the_lake_stop_there_too(studio):
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    check = studio.validate_draft(draft.id, ValidateRequest(tickers=["UP.US"], bars=250))
    # 2025-10-01 to 2026-01-14 are 76 weekdays
    assert check.smoke.evaluations == 76


# ---- a look, and giving it back (REQ-FLOW-HONEST-2) -------------------------


def test_the_same_result_again_adds_nothing_and_changed_data_is_said(services, studio):
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    results = []
    for _ in range(2):
        job = studio.submit_backtest(draft.id, DraftBacktestRequest(**WINDOW))
        results.append(_done(services, job).result["checks"])
    with services.context.lake() as lake:
        lake.con.execute("UPDATE bars SET close = close * 1.01 WHERE ticker = 'UP.US'")
    job = studio.submit_backtest(draft.id, DraftBacktestRequest(**WINDOW))
    results.append(_done(services, job).result["checks"])
    assert [(r["n_checks"], r["new_check"], r["data_changed"]) for r in results] == [
        (1, True, False),
        (1, False, False),
        (1, False, True),
    ]


def test_a_lab_run_and_a_backtest_of_one_set_are_one_look(services, studio):
    """The second one is the same result again, on the same data."""
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    lab = studio.submit_lab_run(draft.id, DraftLabRunRequest(**WINDOW, **LAB))
    cash = _done(services, lab) and LAB_INITIAL_CASH
    request = DraftBacktestRequest(**WINDOW, initial_cash=cash)
    check = _done(services, studio.submit_backtest(draft.id, request)).result["checks"]
    assert (check["n_checks"], check["new_check"], check["data_changed"]) == (1, False, False)


@pytest.mark.parametrize(
    "change",
    [
        {"start": date(2025, 10, 7)},
        {"universe": ["UP.US"]},
        {"initial_cash": 5_000.0},
        {"fee_per_trade": 1.0},
        {"cost_model": "zero"},
        {"threshold": 0.5},
        {"rebalance_every_bars": 5},
    ],
)
def test_each_setting_of_the_test_makes_another_look(services, change):
    for window in (WINDOW, WINDOW | change):
        services.lab.run_backtest(BacktestRequest(strategy=_rule(), **window))
    _only(services, "backtest", "backtest")


def test_names_in_another_order_are_the_same_look(services):
    for names in (["UP.US", "DOWN.US"], ["DOWN.US", "UP.US"]):
        window = WINDOW | {"universe": names}
        services.lab.run_backtest(BacktestRequest(strategy=_rule(), **window))
    _only(services, "backtest")


def test_a_failed_test_gives_its_look_back(services, studio, monkeypatch):
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))

    def broken(*args, **kwargs):
        raise RuntimeError("no figures")

    monkeypatch.setattr("stonks.app.lab.backtest_report", broken)
    job = studio.submit_backtest(draft.id, DraftBacktestRequest(**WINDOW))
    assert services.jobs.wait(job.id, timeout=60).status == "failed"
    _only(services)
    assert studio.checks(draft.id).n_checks == 0


def test_a_test_whose_process_died_gives_its_look_back(services, studio):
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    with services.context.state() as state:
        state.execute(
            "INSERT INTO jobs (id, kind, params_json, status, created_at)"
            " VALUES ('gone', 'backtest', '{}', 'failed', '2026-12-01T00:00:00+00:00')"
        )
        lineage = state.sql("SELECT lineage_id FROM strategy_drafts")[0][0]
        store = LineageStore(state)
        window = {"start": WINDOW["start"], "end": PRACTICE_END}
        store.open_look(lineage, "k", meaning="m", kind="backtest", run_key="gone", **window)
        assert store.n_looks(lineage) == 1
    assert studio.checks(draft.id).n_checks == 0


def test_a_stopped_lab_run_that_scored_a_trial_keeps_its_look(services, studio, monkeypatch):
    """Its trials can be read while it runs, so its result was seen."""
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))

    def broken(*args, **kwargs):
        raise RuntimeError("stopped in the tests")

    # a crashing survival test only fails that test (REQ-LAB-RUN-9), so the
    # whole suite stops here, after the trials were scored
    monkeypatch.setattr("stonks.lab.survival.base.SurvivalSuite.run", broken)
    job = studio.submit_lab_run(draft.id, DraftLabRunRequest(**WINDOW, **LAB))
    assert services.jobs.wait(job.id, timeout=120).status == "failed"
    assert studio.checks(draft.id).n_checks == 1


def test_lab_runs_are_judged_by_every_look(services, studio):
    """REQ-FLOW-HONEST-4, through the whole path."""
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    bars = []
    for day in (6, 7, 8):
        window = WINDOW | {"start": date(2025, 10, day)}
        job = studio.submit_lab_run(draft.id, DraftLabRunRequest(**window, **LAB))
        (report,) = _done(services, job).result["survival_reports"]
        bars.append((report["metrics"]["n_trials"], report["metrics"]["sr0_per_bar"]))
    assert [n for n, _ in bars] == [1, 2, 3]
    assert bars[0][1] == 0 < bars[2][1]


# ---- what follows a strategy (REQ-FLOW-HONEST-3, -15) ------------------------


def _look(studio, services, draft, **window):
    _done(services, studio.submit_backtest(draft.id, DraftBacktestRequest(**(WINDOW | window))))


def test_a_copy_a_new_name_and_a_deleted_draft_keep_the_count(services, studio):
    first = studio.create_draft(DraftCreate(name="t", spec=TREND))
    _look(studio, services, first)
    copied = studio.create_draft(DraftCreate(name="copy", spec=TREND | {"name": "other"}))
    assert studio.checks(copied.id).n_checks == 1
    studio.update_draft(copied.id, DraftUpdate(name="renamed"))
    _look(studio, services, copied, start=date(2025, 10, 7))
    assert studio.checks(first.id).n_checks == 2
    studio.delete_draft(first.id)
    studio.delete_draft(copied.id)
    again = studio.create_draft(DraftCreate(name="typed again", spec=TREND))
    assert studio.checks(again.id).n_checks == 2


def test_a_draft_edited_into_an_old_strategy_joins_it(services, studio):
    old = studio.create_draft(DraftCreate(name="old", spec=TREND))
    _look(studio, services, old)
    other = copy.deepcopy(TREND)
    other["indicators"][0]["period"] = 6
    new = studio.create_draft(DraftCreate(name="new", spec=other))
    _look(studio, services, new)
    assert studio.checks(new.id).n_checks == 1
    studio.update_draft(new.id, DraftUpdate(spec=TREND))
    _look(studio, services, new, start=date(2025, 10, 7))
    assert studio.checks(new.id).n_checks == studio.checks(old.id).n_checks == 3


def test_one_template_twice_is_two_strategies_until_tested(services, studio):
    spec = TEMPLATES["sma_trend_following"].spec
    drafts = [studio.create_draft(DraftCreate(name=n, spec=spec)) for n in "ab"]
    with services.context.state() as state:
        rows = state.sql("SELECT DISTINCT lineage_id FROM strategy_drafts")
    assert len(rows) == 2
    for day, draft in enumerate(drafts, start=6):
        _look(studio, services, draft, start=date(2025, 10, day))
    assert studio.checks(drafts[0].id).n_checks == 2


def test_another_person_has_their_own_count(services, studio):
    with services.context.state() as state:
        users = UserRepository(state)
        people = [users.create(display_name=n, role=Role.TRADER, actor="test").id for n in "ab"]
    drafts = [studio.create_draft(DraftCreate(name="t", spec=TREND), owner_id=p) for p in people]
    job = studio.submit_backtest(drafts[0].id, DraftBacktestRequest(**WINDOW), owner_id=people[0])
    _done(services, job)
    views = [studio.checks(d.id) for d in drafts]
    assert [(v.n_checks, v.n_checks_person) for v in views] == [(1, 1), (0, 0)]


def test_a_persons_checks_add_up_over_their_strategies(services, studio):
    other = copy.deepcopy(TREND)
    other["indicators"][0]["period"] = 6
    drafts = [studio.create_draft(DraftCreate(name="t", spec=s)) for s in (TREND, other)]
    for draft in drafts:
        _look(studio, services, draft)
    with services.context.state() as state:
        state.execute("UPDATE flow_looks SET created_at = '2020-01-01' WHERE id = 1")
    view = studio.checks(drafts[0].id)
    assert (view.n_checks, view.n_checks_person) == (1, 1)


# ---- the practice end (REQ-FLOW-HONEST-7, -16) --------------------------------


def test_a_window_after_the_practice_end_is_refused_in_words(studio):
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    late = DraftBacktestRequest(**(WINDOW | {"start": date(2026, 2, 1)}))
    with pytest.raises(ValidationError, match="read up to 2026-01-14"):
        studio.submit_backtest(draft.id, late)


def test_the_practice_end_stays_while_the_lockbox_moves_on(services, studio, monkeypatch):
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    monkeypatch.setattr("stonks.app.lab_lockbox._today", lambda: date(2027, 3, 15))
    view = studio.checks(draft.id)
    assert (view.practice_end, view.practice_end_latest) == (PRACTICE_END, date(2026, 3, 14))
    with pytest.raises(ValidationError, match="only moves forward"):
        studio.move_practice_end(draft.id, PracticeEndUpdate(practice_end=date(2026, 1, 1)))
    with pytest.raises(ValidationError, match="latest day you can move it to is 2026-03-14"):
        studio.move_practice_end(draft.id, PracticeEndUpdate(practice_end=date(2026, 3, 15)))
    moved = studio.move_practice_end(draft.id, PracticeEndUpdate(practice_end=date(2026, 2, 1)))
    assert moved.practice_end == date(2026, 2, 1)
    assert [(m.from_day, m.to_day) for m in moved.moves] == [(PRACTICE_END, date(2026, 2, 1))]
    assert moved.seen_until is None  # the months it released are practice months
    with services.context.state() as state:
        assert state.sql("SELECT seen_until FROM flow_lineages")[0][0] == "2026-02-01"
    copied = studio.create_draft(DraftCreate(name="copy", spec=TREND))
    assert studio.checks(copied.id).moves == moved.moves
    job = studio.submit_backtest(draft.id, DraftBacktestRequest(**WINDOW))
    assert job.params["end"] == "2026-02-01"


def test_a_lab_run_cannot_open_the_months_kept_back(studio):
    """The final check opens them, once (REQ-FLOW-HONEST-8)."""
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    request = DraftLabRunRequest(**WINDOW, **LAB, open_lockbox_reason="the final check")
    with pytest.raises(ValidationError, match="opened by the final check"):
        studio.submit_lab_run(draft.id, request)


def _answers(services) -> list[tuple]:
    with services.context.state() as state:
        rows = state.sql("SELECT * FROM lab_lockbox_answers ORDER BY id")
    return [(r["rules_key"], r["lockbox_start"], r["window_end"], r["answer"]) for r in rows]


def test_a_run_that_opened_the_lockbox_keeps_what_it_said(services, studio):
    """REQ-LEAD-LIB-2: the answer is on record for these rules, whoever runs
    them, and a run that stayed out of the lockbox answers nothing."""
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    _done(services, studio.submit_lab_run(draft.id, DraftLabRunRequest(**WINDOW, **LAB)))
    assert _answers(services) == []
    _final_check(services, studio, draft.id)
    key = rules_key(RuleStrategy({"spec": TREND | {"name": "typed again"}}))
    # a few weeks of a test year are too little to tell
    assert _answers(services) == [(key, "2026-01-15", "2026-04-01", "too_little")]


def _typed(day: str) -> dict:
    """The trend rules on a typed list, as blocks."""
    spec = copy.deepcopy(TREND) | {
        "universe": {"asset_classes": ["equity"], "tickers": ["UP.US", "DOWN.US"]}
    }
    return open_rules(spec, made_on=day).document.as_json()


def _final_check(services, studio, draft_id: str) -> dict:
    """An admin's lab run of the draft's rules that reads the lockbox."""
    ref = StrategyRef(
        class_path=RULE_STRATEGY_CLASS_PATH, params={"spec": studio.get_draft(draft_id).spec}
    )
    request = LabRunRequest(strategy=ref, **WINDOW, **LAB, open_lockbox_reason="the final check")
    return _done(services, services.lab.submit_lab_run(request)).result["checks"]


def _date_list(services, draft_id: str, day: str) -> None:
    """The draft as if its list was typed on ``day``."""
    with services.context.state() as state:
        state.execute(
            "UPDATE strategy_drafts SET flow_json = ? WHERE id = ?",
            [json.dumps(_typed(day)), draft_id],
        )


def test_a_result_on_chosen_names_says_so_with_the_day(services, studio):
    """REQ-FLOW-BLOCK-16, beside every result."""
    draft = studio.create_draft(DraftCreate(name="t", flow=_typed("2025-01-01")))
    _date_list(services, draft.id, "2025-03-04")
    checks = _done(
        services, studio.submit_backtest(draft.id, DraftBacktestRequest(**WINDOW))
    ).result["checks"]
    assert (checks["names_chosen"], checks["names_chosen_on"]) == (True, "2025-03-04")
    view = studio.checks(draft.id)
    assert (view.names_chosen, view.names_chosen_on) == (True, date(2025, 3, 4))
    # rules sent without a draft have no day to say
    rules = json.loads(json.dumps(studio.get_draft(draft.id).spec))
    ref = StrategyRef(class_path=RULE_STRATEGY_CLASS_PATH, params={"spec": rules})
    job = services.lab.submit_backtest(BacktestRequest(strategy=ref, **WINDOW))
    checks = _done(services, job).result["checks"]
    assert (checks["names_chosen"], checks["names_chosen_on"]) == (True, None)


def test_a_list_made_after_the_practice_end_gives_no_clean_check(services, studio):
    """REQ-FLOW-BLOCK-16."""
    draft = studio.create_draft(DraftCreate(name="t", flow=_typed("2025-01-01")))
    assert studio.checks(draft.id).lockbox_doubts == ["list_made_later"]  # typed today
    result = _final_check(services, studio, draft.id)
    assert result["lockbox_opened"] is True
    # rules sent to the lab without their draft have no day to say
    assert result["lockbox_doubts"] == ["list_undated"]


def test_a_final_check_is_clean_once_and_months_seen_cannot_be_clean(services, studio):
    """REQ-FLOW-MIG-5: the months are read once, and once seen are no longer clean."""
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    assert studio.checks(draft.id).lockbox_doubts == []
    first = _final_check(services, studio, draft.id)
    assert (first["lockbox_opened"], first["lockbox_doubts"]) == (True, [])
    assert studio.checks(draft.id).lockbox_doubts == ["months_seen"]
    with pytest.raises(SaidError):
        _final_check(services, studio, draft.id)


def test_months_seen_are_new_again_after_the_wait(services, studio, monkeypatch):
    """REQ-FLOW-MIG-5: twelve months of new data end the doubt."""
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    _final_check(services, studio, draft.id)
    clean_from = studio.checks(draft.id).clean_from
    assert clean_from == date(2027, 4, 2)
    for day, doubts in ((date(2027, 4, 1), ["months_seen"]), (clean_from, [])):
        monkeypatch.setattr("stonks.app.lab_lockbox._today", lambda day=day: day)
        assert studio.checks(draft.id).lockbox_doubts == doubts


def test_going_back_to_a_version_keeps_what_was_seen(services, studio, monkeypatch):
    """REQ-FLOW-HONEST-3: a restore changes the rules and none of the count,
    the practice end with its moves, or the opened lockbox."""
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    _done(services, studio.submit_backtest(draft.id, DraftBacktestRequest(**WINDOW)))
    monkeypatch.setattr("stonks.app.lab_lockbox._today", lambda: date(2027, 3, 15))
    studio.move_practice_end(draft.id, PracticeEndUpdate(practice_end=date(2026, 2, 1)))
    _final_check(services, studio, draft.id)
    slower = copy.deepcopy(TREND)
    slower["indicators"][1]["period"] = 30
    studio.update_draft(draft.id, DraftUpdate(spec=slower))
    _done(services, studio.submit_backtest(draft.id, DraftBacktestRequest(**WINDOW)))
    before = studio.checks(draft.id)
    (lineage,) = _lineages(services)
    assert before.n_checks >= 3 and before.moves and before.seen_until

    restored = studio.restore_revision(draft.id, 1)
    assert restored.spec["indicators"][1]["period"] == 20
    assert studio.checks(draft.id) == before
    assert _lineages(services) == [lineage]
    assert lineage["lockbox_opened_at"]
    # the old rules again: the same result was seen before
    again = _done(services, studio.submit_backtest(draft.id, DraftBacktestRequest(**WINDOW)))
    assert again.params["end"] == "2026-02-01"


def test_a_reason_on_a_window_before_the_lockbox_opens_nothing(services, studio, monkeypatch):
    """No way round the practice end for somebody who is not an admin."""
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    monkeypatch.setattr("stonks.app.lab_lockbox._today", lambda: date(2027, 3, 15))
    window = WINDOW | {"end": date(2026, 3, 1)}
    request = DraftLabRunRequest(**window, **LAB, open_lockbox_reason="let me in")
    job = studio.submit_lab_run(draft.id, request)
    assert job.params["request"]["end"] == str(PRACTICE_END)


def test_a_strategy_without_rules_is_left_alone(services, seeded):
    ref = StrategyRef(strategy_id=seeded["active_id"])
    job = services.lab.submit_backtest(BacktestRequest(strategy=ref, **WINDOW))
    result = _done(services, job).result
    assert (result["end"], result["checks"]) == ("2026-04-01", None)
    assert _lineages(services) == []


def test_the_trading_run_is_not_cut(services):
    """Paper and real results read every day (REQ-FLOW-HONEST-7)."""
    strategy = RuleStrategy({"spec": TREND})
    with services.context.lake() as lake:
        assert strategy.estimate_return("UP.US", date(2026, 3, 31), lake) is not None
        strategy.decide([], Portfolio(cash=1.0, positions={}), {}, date(2026, 3, 31))


def test_a_draft_tested_before_says_which_months_it_saw(services, studio):
    """REQ-FLOW-MIG-5: an old result ended after the practice end."""
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    with services.context.state() as state:
        # as the migration leaves a draft from before
        state.execute("UPDATE strategy_drafts SET lineage_id = 'lin_old'")
        state.execute(
            "INSERT INTO flow_lineages (id, owner_id, seen_until, created_at)"
            " SELECT 'lin_old', owner_id, '2026-12-20', created_at FROM strategy_drafts"
        )
        state.execute("DELETE FROM flow_lineages WHERE id != 'lin_old'")
    view = studio.checks(draft.id)
    assert view.practice_end == PRACTICE_END
    assert view.seen_until == date(2026, 12, 20)
    assert view.clean_from == date(2027, 12, 21)
    # the rules it had are known from the first test on
    copied = studio.create_draft(DraftCreate(name="copy", spec=TREND))
    assert studio.checks(copied.id).seen_until == date(2026, 12, 20)


# ---- the honest summary (REQ-FLOW-HONEST-10 to -12, REQ-FLOW-TEST-8, -9) -----


def test_a_result_has_its_summary_and_few_trades_hide_the_yearly_figures(services, studio):
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    request = DraftBacktestRequest(**WINDOW, benchmark="none")
    result = _done(services, studio.submit_backtest(draft.id, request)).result
    summary = result["summary"]
    assert summary["verdict"]["code"] == "too_few"
    assert summary["next"]["code"] == "longer"
    # beside holding the same stocks, asked for or not
    assert [c["kind"] for c in summary["comparisons"]] == ["names"]
    assert summary["data_until"] <= str(PRACTICE_END)
    assert summary["tunable_numbers"] == 3
    for figure in ("cagr", "sharpe", "sortino", "calmar", "fitness"):
        assert result[figure] is None
    assert result["trade_stats"]["win_rate"] is None
    assert result["final_return"] is not None
    (row,) = studio.backtests(draft.id, limit=5, offset=0).items
    assert row.sharpe is None


def test_a_lab_run_has_the_same_summary(services, studio):
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    job = studio.submit_lab_run(draft.id, DraftLabRunRequest(**WINDOW, **LAB))
    result = _done(services, job).result
    assert result["summary"]["verdict"]["code"] in ("too_few", "no_trades")
    assert result["summary"]["judged"] is False
    assert result["benchmark"] is None or result["benchmark"]["benchmark_cagr"] is None
    with services.context.state() as state:
        (row,) = state.sql("SELECT result_json FROM lab_run_results")
    assert json.loads(row["result_json"])["validation_sharpe"] is None
    assert json.loads(row["result_json"])["haircut_sharpe"] is None
    assert result["validation_sharpe"] is None and result["haircut_sharpe"] is None


def test_enough_trades_show_every_figure(services, studio, monkeypatch):
    monkeypatch.setattr("stonks.app.flow_result.MIN_TRADES", 0)
    monkeypatch.setattr("stonks.app.flow_result.MIN_DAYS", 1)
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    costs_off = DraftBacktestRequest(**WINDOW, cost_model="zero")
    result = _done(services, studio.submit_backtest(draft.id, costs_off)).result
    assert result["summary"]["judged"] is True
    assert result["summary"]["verdict"]["code"] == "costs_off"
    assert None not in (result["cagr"], result["sharpe"])


def test_a_strategy_without_rules_has_no_summary(services, seeded):
    ref = StrategyRef(strategy_id=seeded["active_id"])
    result = _done(services, services.lab.submit_backtest(BacktestRequest(strategy=ref, **WINDOW)))
    assert result.result["summary"] is None
    assert result.result["sharpe"] is not None
