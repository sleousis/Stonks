"""StudioService: drafts CRUD, validation, backtest / lab-run jobs,
registration and enable / disable, plus the opt-in code strategies."""

from __future__ import annotations

import copy
import sys
import time
from datetime import date
from types import SimpleNamespace

import pytest

from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.model_versions import _process_setup
from stonks.app.services import Services, default_strategy_sources
from stonks.app.studio import (
    STUDIO_BACKTEST_JOB,
    USER_MODULE_PREFIX,
    CodeStrategiesDisabledError,
    DraftBacktestRequest,
    DraftCreate,
    DraftLabRunRequest,
    DraftUpdate,
    RuleStrategySource,
    StudioService,
    ValidateRequest,
    studio_service,
    user_strategies_dir,
)
from stonks.lab.isolated import run_isolated
from stonks.lab.parallel import ParallelSettings
from stonks.sandbox import SandboxTimeout
from stonks.store.pit import PitSession
from stonks.strategies._wrapping import import_strategy_class
from stonks.strategies.rule_based import RULE_STRATEGY_CLASS_PATH
from stonks.strategies.rules import TEMPLATES, validate_spec

SMA = TEMPLATES["sma_trend_following"].spec

# Fast trend rule that fits the ~6 months of seeded bars.
TREND = {
    "version": 1,
    "name": "trend",
    "indicators": [
        {"id": "fast", "kind": "sma", "period": 5},
        {"id": "slow", "kind": "sma", "period": 20},
    ],
    "entry": {
        "type": "compare",
        "left": {"type": "indicator", "id": "fast"},
        "op": ">",
        "right": {"type": "indicator", "id": "slow"},
    },
    "rank": {"by": "fast"},
}

GOOD_CODE = """
from stonks.core.params import ParameterSpec
from stonks.strategies.base import BaseStrategy


class AlwaysUp(BaseStrategy):
    id = "always_up"
    hypothesis = "Stocks rise over years because holders are paid for the risk"

    @classmethod
    def parameter_spec(cls):
        return [ParameterSpec(name="edge", kind="float", default=0.01, bounds=(0.0, 1.0))]

    def estimate_return(self, ticker, as_of, lake):
        return float(self.params["edge"])

    def decide(self, my_picks, portfolio, prices, as_of):
        from stonks.core.types import Order
        orders = []
        for _, ticker in my_picks[:1]:
            price = prices.get(ticker)
            if price and portfolio.cash > 0 and ticker not in portfolio.positions:
                orders.append(Order(client_id=f"up:{ticker}:{as_of}", ticker=ticker,
                                    side="buy", quantity=portfolio.cash * 0.5 / price))
        return orders
"""


@pytest.fixture(autouse=True)
def _forget_user_modules():
    yield
    for name in [m for m in sys.modules if m.startswith(USER_MODULE_PREFIX)]:
        del sys.modules[name]


@pytest.fixture
def svc(settings, seeded, fake_source):
    ctx = AppContext(settings, source_factory=lambda: fake_source)
    services = Services.create(
        ctx, strategy_sources=[*default_strategy_sources(), RuleStrategySource()]
    )
    services.start()
    yield services
    services.shutdown()


@pytest.fixture
def studio(svc) -> StudioService:
    return studio_service(svc)


@pytest.fixture
def code_on(settings):
    settings.api.allow_code_strategies = True
    return settings


def _bt(**kw) -> DraftBacktestRequest:
    return DraftBacktestRequest(
        **{"universe": ["UP.US", "DOWN.US"], "start": date(2025, 11, 1), "end": date(2026, 4, 1)}
        | kw
    )


def _lab(**kw) -> DraftLabRunRequest:
    base = {
        "universe": ["UP.US", "DOWN.US"],
        "start": date(2025, 10, 1),
        "end": date(2026, 4, 1),
        "budget": 1,
        "survival_tests": ["oos"],
        "hypothesis": "Winners keep winning for months",  # REQ-LAB-RUN-12
        "premortem": "Chop",
    }
    return DraftLabRunRequest(**base | kw)


def test_draft_lab_run_checks_the_embargo_against_its_window():
    assert _lab(embargo_bars=5).embargo_bars == 5
    with pytest.raises(ValueError, match="embargo"):
        _lab(embargo_bars=500)


# ---- catalog-ish reads ------------------------------------------------------


def test_studio_service_is_cached_per_services(svc):
    assert studio_service(svc) is studio_service(svc)


def test_templates_and_schema(studio):
    templates = studio.templates()
    assert {t.id for t in templates} == set(TEMPLATES)
    assert all(t.spec["version"] == 1 for t in templates)
    assert studio.schema()["title"] == "RuleSpec"


def test_validate_spec_without_a_draft(studio):
    ok = studio.validate_spec(SMA)
    assert ok.valid and ok.issues == []
    bad = studio.validate_spec({**SMA, "rank": {"by": "nope"}})
    assert not bad.valid
    assert [i.path for i in bad.issues] == ["rank.by"]


# ---- drafts CRUD ------------------------------------------------------------


def test_draft_crud(studio):
    draft = studio.create_draft(DraftCreate(name="My trend", spec=TREND))
    assert draft.kind == "rule"
    assert draft.status == "draft"
    assert draft.registered_strategy_id is None
    assert draft.source_code is None
    assert studio.get_draft(draft.id) == draft

    updated = studio.update_draft(draft.id, DraftUpdate(name="Renamed", spec=SMA))
    assert updated.name == "Renamed"
    # A draft has one name, its own, whatever the rules sent call it.
    assert updated.spec["name"] == "Renamed"
    assert updated.format == "blocks"
    assert updated.updated_at >= draft.updated_at

    page = studio.list_drafts(limit=10, offset=0)
    assert page.total == 1 and page.items[0].id == draft.id

    removed = studio.delete_draft(draft.id)
    assert removed.id == draft.id
    with pytest.raises(NotFoundError):
        studio.get_draft(draft.id)
    with pytest.raises(NotFoundError):
        studio.update_draft(draft.id, DraftUpdate(name="x"))


def test_drafts_may_hold_work_in_progress_specs(studio):
    draft = studio.create_draft(DraftCreate(name="wip", spec={"version": 1}))
    result = studio.validate_draft(draft.id, ValidateRequest())
    assert not result.valid
    assert result.smoke is None
    assert {i.path for i in result.issues} >= {"indicators", "entry", "rank"}


def test_rule_draft_rejects_source_code():
    with pytest.raises(ValueError):
        DraftCreate(name="x", kind="rule", spec=TREND, source_code="print(1)")
    with pytest.raises(ValueError):
        DraftCreate(name="x", kind="code")


# ---- validation + smoke -----------------------------------------------------


def test_validate_runs_smoke_on_sample_data_by_default(studio):
    draft = studio.create_draft(DraftCreate(name="t", spec=SMA))
    result = studio.validate_draft(draft.id, ValidateRequest())
    assert result.valid, result.issues
    assert result.smoke is not None
    assert result.smoke.ok
    assert result.smoke.data == "sample"
    assert result.smoke.evaluations > 0


def test_validate_runs_smoke_on_the_lake_for_given_tickers(studio):
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    result = studio.validate_draft(
        draft.id, ValidateRequest(tickers=["UP.US", "DOWN.US"], as_of=date(2026, 3, 2), bars=10)
    )
    assert result.valid and result.smoke.ok
    assert result.smoke.data == "lake"
    assert result.smoke.evaluations == 20
    assert result.smoke.signals == 10  # UP.US passes entry on every bar


def test_the_smoke_check_ends_when_the_worker_stops(studio):
    """Every ticker after it would wait for the same time limit."""

    class Stops:
        spec = SimpleNamespace(interval="1d")
        calls = 0

        def data_tickers(self):
            return ()

        def estimate_return(self, ticker, as_of, lake):
            self.calls += 1
            raise SandboxTimeout("the call passed its time limit")

    strategy = Stops()
    request = ValidateRequest(tickers=["UP.US", "FLAT.US"], as_of=date(2026, 3, 2), bars=2)
    check, _ = studio._smoke_lake(lambda: strategy, request)
    assert not check.ok and len(check.errors) == 1
    assert strategy.calls == 1


def test_validate_on_the_lake_lists_only_the_tickers_it_was_given(studio, monkeypatch):
    """The names a strategy that ranks would see (REQ-PORT-TICK-25)."""
    listed = []

    def spy(lake, **kw):
        listed.append(kw["listed"])
        return PitSession(lake, **kw)

    monkeypatch.setattr("stonks.app.studio.PitSession", spy)
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    request = ValidateRequest(tickers=["UP.US"], as_of=date(2026, 3, 2), bars=2)
    assert studio.validate_draft(draft.id, request).valid
    assert listed == [("UP.US", "SPY.US")]


def test_lake_smoke_warns_when_a_ticker_has_too_little_history(studio):
    """REQ-STRAT-CAT-16: the Studio warns before a run, and still passes."""
    long_trend = copy.deepcopy(TREND)
    long_trend["indicators"][1]["period"] = 400
    draft = studio.create_draft(DraftCreate(name="t", spec=long_trend))
    result = studio.validate_draft(
        draft.id, ValidateRequest(tickers=["UP.US"], as_of=date(2026, 3, 2), bars=5)
    )
    assert result.valid and result.smoke.ok
    assert result.smoke.required_history_bars == 401
    assert len(result.smoke.warnings) == 1
    warning = result.smoke.warnings[0]
    assert warning.startswith("UP.US has ")
    assert "401" in warning


def test_sample_smoke_warns_when_the_rules_need_more_than_the_sample(studio):
    """REQ-STRAT-CAT-16: the console's check runs on sample data, so a
    window longer than the sample is named there too, not left as no signals."""
    long_trend = copy.deepcopy(TREND)
    long_trend["indicators"][1]["period"] = 450
    draft = studio.create_draft(DraftCreate(name="t", spec=long_trend))
    result = studio.validate_draft(draft.id, ValidateRequest())
    assert result.valid and result.smoke.ok
    assert result.smoke.data == "sample"
    assert result.smoke.required_history_bars == 451
    assert result.smoke.warnings == [
        "The sample data has 400 bars, and these rules need 451 before they can act, "
        "so this check gives no signals. Check them on tickers with more history."
    ]
    short = studio.validate_draft(
        studio.create_draft(DraftCreate(name="s", spec=TREND)).id, ValidateRequest()
    )
    assert short.smoke.warnings == []


def test_lake_smoke_has_no_warning_with_enough_history(studio):
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    result = studio.validate_draft(
        draft.id, ValidateRequest(tickers=["UP.US"], as_of=date(2026, 3, 2), bars=5)
    )
    assert result.smoke.required_history_bars == 21
    assert result.smoke.warnings == []


# ---- backtest + lab run -----------------------------------------------------


def test_backtest_rule_draft_goes_through_the_lab_job(svc, studio):
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    job = studio.submit_backtest(draft.id, _bt())
    assert job.kind == "backtest"
    assert job.params["strategy"]["class_path"] == RULE_STRATEGY_CLASS_PATH
    done = svc.jobs.wait(job.id, timeout=60)
    assert done.status == "succeeded", done.error
    assert done.result["final_return"] > 0.1


def test_a_backtest_job_names_the_tickers_with_too_little_history(svc, studio, code_on):
    """REQ-STRAT-CAT-16: said from the moment it is queued, not after the run."""
    fits = studio.create_draft(DraftCreate(name="t", spec=TREND))
    job = studio.submit_backtest(fits.id, _bt())
    assert "short_history" not in job.params
    long_trend = copy.deepcopy(TREND)
    long_trend["indicators"][1]["period"] = 400
    draft = studio.create_draft(DraftCreate(name="long", spec=long_trend))
    job = studio.submit_backtest(draft.id, _bt())
    short = job.params["short_history"]
    assert short["required"] == 401 and short["interval"] == "1d"
    assert short["never"] == ["DOWN.US", "UP.US"] and short["n_never"] == 2
    assert short["late"] == [] and short["end"] == "2026-04-01"
    # the run itself, and running it again, are the same as without it
    assert svc.jobs.wait(job.id, timeout=60).status == "succeeded"
    found = studio.latest_jobs(draft.id).backtest
    assert DraftBacktestRequest.model_validate(found.request) == _bt()
    code = studio.create_draft(DraftCreate(name="Up", kind="code", source_code=GOOD_CODE))
    assert "short_history" not in studio.submit_backtest(code.id, _bt()).params


def test_backtest_invalid_draft_is_rejected_before_queueing(svc, studio):
    draft = studio.create_draft(DraftCreate(name="t", spec={**TREND, "rank": {"by": "zz"}}))
    with pytest.raises(ValidationError, match=r"rank\.by"):
        studio.submit_backtest(draft.id, _bt())
    assert svc.jobs.list(limit=10, offset=0).total == 0


def test_a_draft_is_registered_at_most_once(svc, studio):
    draft = studio.create_draft(DraftCreate(name="twice", spec=TREND))
    job = studio.submit_lab_run(draft.id, _lab(register_strategy=True))
    try:
        direct = studio.register_draft(draft.id).registered_strategy_id
    except ConflictError:
        direct = None
    done = svc.jobs.wait(job.id, timeout=120)
    if direct is None:  # the job registered first
        assert done.status == "succeeded"
        winner = done.result["registered_strategy_id"]
    else:
        assert done.status == "failed"
        assert "already registered" in done.error
        winner = direct
    assert studio.get_draft(draft.id).registered_strategy_id == winner
    assert [s.id for s in svc.strategies.list(limit=50, offset=0).items].count(winner) == 1
    assert len([s for s in svc.strategies.list(limit=50, offset=0).items if "twice" in s.id]) == 1


def test_lab_run_uses_the_draft_spec_and_can_register(svc, studio):
    draft = studio.create_draft(DraftCreate(name="Lab trend", spec=TREND))
    job = studio.submit_lab_run(draft.id, _lab(register_strategy=True))
    done = svc.jobs.wait(job.id, timeout=120)
    assert done.status == "succeeded", done.error
    assert done.result["class_path"] == RULE_STRATEGY_CLASS_PATH
    assert done.result["best_params"]["spec"]["name"] == "trend"
    sid = done.result["registered_strategy_id"]
    detail = svc.strategies.get(sid)
    assert detail.status == "shadow"
    assert detail.params["spec"]["name"] == "trend"
    assert [r.test_id for r in detail.survival_reports] == ["oos"]
    refreshed = studio.get_draft(draft.id)
    assert refreshed.status == "registered"
    assert refreshed.registered_strategy_id == sid
    assert refreshed.strategy_status == "shadow"


# ---- the hypothesis before the first lab run (P1) ---------------------------

WHY = "Slow investors chase a trend for weeks and pay the early ones"


def test_a_rule_lab_run_needs_a_hypothesis_first(svc, studio):
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    for sent in (None, "it goes up"):
        with pytest.raises(ValidationError, match="write a hypothesis of at least 20"):
            studio.submit_lab_run(draft.id, _lab(hypothesis=sent))
    assert svc.jobs.list(limit=10, offset=0).total == 0


def test_the_drafts_hypothesis_is_recorded_and_lands_on_the_card(svc, studio):
    draft = studio.create_draft(DraftCreate(name="t", spec={**TREND, "hypothesis": WHY}))
    job = studio.submit_lab_run(draft.id, _lab(hypothesis=None))
    assert job.params["request"]["hypothesis"] == WHY  # the trial ledger's copy
    svc.jobs.wait(job.id, timeout=120)
    sid = studio.register_draft(draft.id).registered_strategy_id
    assert svc.strategies.get(sid).metadata.hypothesis == WHY
    assert svc.strategies.promotion_warnings(sid) == []
    with svc.context.registry() as registry, svc.context.state() as state:
        from stonks.production.golive import load_paper_period

        assert load_paper_period(state, registry, sid).hypothesis == WHY


def test_a_hypothesis_sent_with_the_run_is_kept_on_the_draft(svc, studio):
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    job = studio.submit_lab_run(draft.id, _lab(hypothesis=f"  {WHY} "))
    svc.jobs.wait(job.id, timeout=120)
    # The rules are kept as blocks, so they come back with every setting written out.
    kept = validate_spec(studio.get_draft(draft.id).spec)
    assert (
        kept.model_dump() == validate_spec({**TREND, "name": "t", "hypothesis": WHY}).model_dump()
    )


def test_a_code_lab_run_needs_the_class_to_say_why(svc, studio, code_on):
    silent = "\n".join(line for line in GOOD_CODE.splitlines() if "hypothesis =" not in line)
    draft = studio.create_draft(DraftCreate(name="Up", kind="code", source_code=silent))
    with pytest.raises(ValidationError, match="give the strategy class a hypothesis"):
        studio.submit_lab_run(draft.id, _lab())
    assert svc.jobs.list(limit=10, offset=0).total == 0


# ---- the draft's jobs after a reload (REQ-STRAT-STATE-8) --------------------


def test_latest_jobs_finds_the_drafts_runs_again(svc, studio):
    draft = studio.create_draft(DraftCreate(name="t", spec={**TREND, "hypothesis": WHY}))
    other = studio.create_draft(DraftCreate(name="other", spec=TREND))
    none = studio.latest_jobs(draft.id)
    assert none.backtest is None and none.lab_run is None

    first = studio.submit_backtest(draft.id, _bt())
    second = studio.submit_backtest(draft.id, _bt(initial_cash=5_000))
    lab = studio.submit_lab_run(draft.id, _lab())
    for job in (first, second, lab):
        svc.jobs.wait(job.id, timeout=120)

    found = studio.latest_jobs(draft.id)
    assert found.backtest is not None and found.lab_run is not None
    assert found.backtest.job.id == second.id
    assert found.backtest.job.status == "succeeded"
    assert found.backtest.job.result is None  # read it on the job
    assert found.lab_run.job.id == lab.id
    # the request can be sent again as it is
    again = DraftBacktestRequest.model_validate(found.backtest.request)
    assert again == _bt(initial_cash=5_000)
    assert DraftLabRunRequest.model_validate(found.lab_run.request).budget == 1
    assert studio.latest_jobs(other.id).backtest is None


def test_latest_jobs_finds_a_code_drafts_backtest(svc, studio, code_on):
    draft = studio.create_draft(DraftCreate(name="Up", kind="code", source_code=GOOD_CODE))
    job = studio.submit_backtest(draft.id, _bt())
    svc.jobs.wait(job.id, timeout=120)
    found = studio.latest_jobs(draft.id).backtest
    assert found is not None and found.job.id == job.id
    assert DraftBacktestRequest.model_validate(found.request) == _bt()


# ---- register / enable / disable --------------------------------------------


def test_register_enable_disable(svc, studio):
    draft = studio.create_draft(DraftCreate(name="My Trend!", spec=TREND))
    with pytest.raises(ConflictError):
        studio.enable(draft.id)
    registered = studio.register_draft(draft.id)
    sid = registered.registered_strategy_id
    assert sid and sid.startswith("my_trend_")
    assert registered.status == "registered"
    assert registered.strategy_status == "shadow"
    with svc.context.registry() as registry:
        loaded = registry.load(sid)
    assert loaded.spec.name == "trend"

    with pytest.raises(ConflictError):
        studio.register_draft(draft.id)

    # enabling is a promotion: same go-live rule as StrategyService (BL-24)
    with pytest.raises(ConflictError, match="go-live"):
        studio.enable(draft.id)
    reason = "studio test override: no paper period here"
    assert studio.enable(draft.id, override=True, reason=reason).strategy_status == "active"
    assert svc.strategies.get(sid).status == "active"
    with pytest.raises(ValidationError, match="reason"):
        studio.disable(draft.id)
    assert studio.disable(draft.id, reason="back to paper").strategy_status == "shadow"
    history = svc.strategies.history(sid)
    assert [c.actor for c in history if c.kind == "status"] == ["studio", "studio"]
    # Putting it on trial named its author (Owner S10).
    assert [c.reason for c in history if c.kind == "config"] == ["Put on trial"]

    # editing the draft later never changes the registered snapshot
    studio.update_draft(draft.id, DraftUpdate(spec=SMA))
    assert svc.strategies.get(sid).params["spec"]["name"] == "trend"


def test_register_invalid_spec_is_rejected(studio):
    draft = studio.create_draft(DraftCreate(name="bad", spec={"version": 1}))
    with pytest.raises(ValidationError):
        studio.register_draft(draft.id)
    assert studio.get_draft(draft.id).status == "draft"


# ---- code strategies: disabled (default) -------------------------------------


def test_code_drafts_are_forbidden_by_default(studio, settings):
    assert settings.api.allow_code_strategies is False
    with pytest.raises(CodeStrategiesDisabledError, match="allow_code_strategies"):
        studio.create_draft(DraftCreate(name="c", kind="code", source_code=GOOD_CODE))


def test_every_code_draft_operation_is_forbidden_when_disabled(studio, settings):
    settings.api.allow_code_strategies = True
    draft = studio.create_draft(DraftCreate(name="c", kind="code", source_code=GOOD_CODE))
    settings.api.allow_code_strategies = False
    calls = [
        lambda: studio.get_draft(draft.id),
        lambda: studio.update_draft(draft.id, DraftUpdate(name="x")),
        lambda: studio.delete_draft(draft.id),
        lambda: studio.validate_draft(draft.id, ValidateRequest()),
        lambda: studio.submit_backtest(draft.id, _bt()),
        lambda: studio.submit_lab_run(draft.id, _lab()),
        lambda: studio.register_draft(draft.id),
        lambda: studio.enable(draft.id),
        lambda: studio.disable(draft.id),
    ]
    for call in calls:
        with pytest.raises(CodeStrategiesDisabledError):
            call()
    # nothing was written or imported
    assert not user_strategies_dir(settings).exists()
    assert not [m for m in sys.modules if m.startswith(USER_MODULE_PREFIX)]
    # listing still shows it exists, without its source
    (item,) = studio.list_drafts(limit=10, offset=0).items
    assert item.kind == "code" and item.source_code is None


def test_queued_code_job_fails_if_disabled_before_it_runs(svc, studio, settings):
    job = svc.runner.submit(
        STUDIO_BACKTEST_JOB,
        {"module": f"{USER_MODULE_PREFIX}.x_1", "path": "x_1.py", "params": {}, "request": {}},
    )
    done = svc.jobs.wait(job.id, timeout=30)
    assert done.status == "failed"
    assert "allow_code_strategies" in done.error


# ---- code strategies: enabled -----------------------------------------------


def test_code_draft_validate_backtest_register(svc, studio, code_on):
    draft = studio.create_draft(
        DraftCreate(name="Up", kind="code", source_code=GOOD_CODE, spec={"edge": 0.02})
    )
    assert draft.source_code == GOOD_CODE
    result = studio.validate_draft(draft.id, ValidateRequest())
    assert result.valid, result.issues
    assert result.smoke.ok and result.smoke.signals > 0
    files = list(user_strategies_dir(code_on).glob("*.py"))
    assert len(files) == 1 and files[0].stem.startswith(draft.id)

    job = studio.submit_backtest(draft.id, _bt())
    assert job.kind == STUDIO_BACKTEST_JOB
    done = svc.jobs.wait(job.id, timeout=60)
    assert done.status == "succeeded", done.error
    assert done.result["final_return"] > 0

    registered = studio.register_draft(draft.id)
    sid = registered.registered_strategy_id
    detail = svc.strategies.get(sid)
    assert detail.class_path.startswith(f"{USER_MODULE_PREFIX}.")
    assert detail.class_path.endswith(":AlwaysUp")
    assert detail.params == {"edge": 0.02}
    with svc.context.registry() as registry:
        assert registry.load(sid).estimate_return("UP.US", date(2026, 1, 5), None) == 0.02

    # the loader hook resolves the class from disk in a fresh process
    for name in [m for m in sys.modules if m.startswith(USER_MODULE_PREFIX)]:
        del sys.modules[name]
    assert studio.user_strategy_class(detail.class_path).__name__ == "AlwaysUp"
    with pytest.raises(ValidationError):
        studio.user_strategy_class(f"{USER_MODULE_PREFIX}.nope_1:AlwaysUp")
    with pytest.raises(ValidationError):
        studio.user_strategy_class("json:loads")
    code_on.api.allow_code_strategies = False
    with pytest.raises(CodeStrategiesDisabledError):
        studio.user_strategy_class(detail.class_path)


def test_code_lab_run(svc, studio, code_on):
    draft = studio.create_draft(DraftCreate(name="Up", kind="code", source_code=GOOD_CODE))
    job = studio.submit_lab_run(draft.id, _lab())
    done = svc.jobs.wait(job.id, timeout=120)
    assert done.status == "succeeded", done.error
    assert done.result["class_path"].endswith(":AlwaysUp")


@pytest.mark.parametrize(
    ("source", "needle"),
    [
        ("def broken(:\n", "SyntaxError"),
        ("x = 1\n", "exactly one BaseStrategy subclass"),
        (
            GOOD_CODE + "\n\nclass Other(AlwaysUp):\n    id = 'other'\n",
            "exactly one BaseStrategy subclass",
        ),
        (
            GOOD_CODE.replace('return float(self.params["edge"])', "raise RuntimeError('boom')"),
            "RuntimeError on line",
        ),
        (GOOD_CODE.replace("default=0.01", "default=5.0"), "edge"),
    ],
)
def test_code_smoke_check_failures(studio, code_on, source, needle):
    draft = studio.create_draft(DraftCreate(name="bad", kind="code", source_code=source))
    result = studio.validate_draft(draft.id, ValidateRequest())
    assert not result.valid
    assert any(needle in i.message for i in result.issues), result.issues
    with pytest.raises(ValidationError):
        studio.submit_backtest(draft.id, _bt())
    with pytest.raises(ValidationError):
        studio.register_draft(draft.id)


def test_user_code_runs_only_in_the_sandbox_and_never_at_startup(
    settings, seeded, code_on, tmp_path
):
    """REQ-STRAT-CODE-3, -7: the module runs in the sandbox worker, where a
    write outside its temp directory fails, and nothing loads at start."""
    marker = tmp_path / "imported.txt"
    source = f"open({str(marker)!r}, 'w').write('x')\n" + GOOD_CODE
    ctx = AppContext(settings)
    first = Services.create(ctx)
    first.start()
    try:
        studio = studio_service(first)
        draft = studio.create_draft(DraftCreate(name="side", kind="code", source_code=source))
        result = studio.validate_draft(draft.id, ValidateRequest())
        assert not result.valid
        assert any("PermissionError" in i.message for i in result.issues), result.issues
        assert not marker.exists()
    finally:
        first.shutdown()
    for name in [m for m in sys.modules if m.startswith(USER_MODULE_PREFIX)]:
        del sys.modules[name]
    second = Services.create(AppContext(settings))
    second.start()
    try:
        studio_service(second).list_drafts(limit=10, offset=0)
        assert not [m for m in sys.modules if m.startswith(f"{USER_MODULE_PREFIX}.")]
    finally:
        second.shutdown()


SLOW_CODE = GOOD_CODE.replace(
    '        return float(self.params["edge"])',
    "        import time\n        time.sleep(0.1)\n        return 0.01",
)


def test_a_slow_smoke_run_is_stopped_as_a_whole(studio, code_on):
    """Each call is far under its own limit, the run is not (REQ-STRAT-CODE-6)."""
    code_on.sandbox.smoke_timeout_seconds = 1.5
    draft = studio.create_draft(DraftCreate(name="Slow", kind="code", source_code=SLOW_CODE))
    began = time.monotonic()
    result = studio.validate_draft(draft.id, ValidateRequest())
    assert time.monotonic() - began < 60
    assert not result.valid
    assert result.smoke.errors == ["the smoke run passed its time limit of 1.5 s: stopped"]


@pytest.mark.parametrize("kind", ["backtest", "lab run"])
def test_a_slow_code_run_is_stopped_as_a_whole(svc, studio, code_on, kind):
    draft = studio.create_draft(DraftCreate(name="Slow", kind="code", source_code=SLOW_CODE))
    code_on.sandbox.backtest_timeout_seconds = 2.0
    code_on.sandbox.lab_run_timeout_seconds = 2.0
    code_on.lab.parallel = ParallelSettings(max_workers=1)
    submit = studio.submit_backtest if kind == "backtest" else studio.submit_lab_run
    job = submit(draft.id, _bt() if kind == "backtest" else _lab())
    began = time.monotonic()
    svc.jobs.list(limit=10, offset=0)  # the server still answers while it runs
    done = svc.jobs.wait(job.id, timeout=90)
    assert time.monotonic() - began < 60
    assert done.status == "failed"
    assert f"The {kind} passed its time limit of 2 seconds" in done.error


def test_a_code_strategy_class_is_a_sandbox_proxy(svc, studio, code_on):
    from stonks.sandbox.strategy import SandboxedStrategy

    draft = studio.create_draft(DraftCreate(name="Up", kind="code", source_code=GOOD_CODE))
    assert studio.validate_draft(draft.id, ValidateRequest()).valid
    module = next(m for n, m in sys.modules.items() if n.startswith(f"{USER_MODULE_PREFIX}."))
    cls = module.AlwaysUp
    assert issubclass(cls, SandboxedStrategy)
    assert "estimate_return" not in vars(module)  # no user code in the server


def _run_setup(setup) -> None:
    setup()


def _load_class(_state: None, class_path: str) -> str:
    return import_strategy_class(class_path)({}).id


def test_a_fit_process_can_load_a_persons_code(svc, studio, code_on, settings):
    """A refit runs in its own process, which needs the hook that finds code
    strategies (REQ-STRAT-MODEL-17)."""
    draft = studio.create_draft(DraftCreate(name="Up", kind="code", source_code=GOOD_CODE))
    assert studio.validate_draft(draft.id, ValidateRequest()).valid
    name = next(n for n in sys.modules if n.startswith(f"{USER_MODULE_PREFIX}."))
    assert run_isolated(
        _load_class,
        [f"{name}:AlwaysUp"],
        setup=_run_setup,
        payload=_process_setup(settings),
        timeout=60,
    ) == ["always_up"]


def test_draft_names_are_validated():
    with pytest.raises(ValueError):
        DraftCreate(name="", spec=TREND)
    with pytest.raises(ValueError):
        DraftCreate(name="x" * 101, spec=TREND)


def test_spec_copy_isolated(studio):
    spec = copy.deepcopy(TREND)
    draft = studio.create_draft(DraftCreate(name="t", spec=spec))
    spec["name"] = "mutated"
    assert studio.get_draft(draft.id).spec["name"] == "trend"


def test_the_backtests_of_a_draft_are_listed_with_its_try_count(studio, svc):
    """REQ-STRAT-STUDIO-25: newest first, each with its figures, and how
    often the draft was tried, lab trials included (P2)."""
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    other = studio.create_draft(DraftCreate(name="other", spec=TREND))
    svc.jobs.wait(studio.submit_backtest(other.id, _bt()).id, timeout=120)
    empty = studio.backtests(draft.id, limit=10, offset=0)
    assert (empty.items, empty.total, empty.n_tries) == ([], 0, 0)

    first = svc.jobs.wait(studio.submit_backtest(draft.id, _bt()).id, timeout=120)
    second = svc.jobs.wait(
        studio.submit_backtest(draft.id, _bt(end=date(2026, 3, 2))).id, timeout=120
    )
    lab = svc.jobs.wait(studio.submit_lab_run(draft.id, _lab()).id, timeout=120)
    assert {j.status for j in (first, second, lab)} == {"succeeded"}, lab.error

    page = studio.backtests(draft.id, limit=10, offset=0)
    assert [(r.number, r.job_id) for r in page.items] == [(2, second.id), (1, first.id)]
    row = page.items[0]
    assert (row.end, row.tickers, row.interval) == (date(2026, 3, 2), 2, "1d")
    assert row.sharpe == second.result["sharpe"]
    assert row.final_return == second.result["final_return"]
    assert row.max_drawdown == second.result["max_drawdown"]
    assert (page.total, page.n_backtests, page.n_lab_trials, page.n_tries) == (2, 2, 1, 3)
    assert [r.number for r in studio.backtests(draft.id, limit=1, offset=1).items] == [1]


def test_the_try_count_outlives_the_jobs(studio, svc):
    """Jobs go after the retention time, the count stays (P2)."""
    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    job = svc.jobs.wait(studio.submit_backtest(draft.id, _bt()).id, timeout=120)
    with svc.context.state() as state:
        state.execute("DELETE FROM jobs WHERE id = ?", [job.id])
    page = studio.backtests(draft.id, limit=10, offset=0)
    assert (page.items, page.n_backtests) == ([], 1)
