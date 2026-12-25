"""Research rows between the server and a remote lab worker (roadmap 14.9)."""

from __future__ import annotations

import base64

import pytest

from stonks.app.errors import ConflictError, ValidationError
from stonks.app.lab_outcome import LabRunOutcome, load_outcome, save_outcome
from stonks.core.protocols import SurvivalReport
from stonks.lab.offload.research_sync import (
    ArtifactFile,
    ResearchRows,
    WorkerUpload,
    apply_rows,
    build_seed,
    collect_delta,
)
from stonks.lab.trials import LabRunSpec, TrialLedger, TrialRecord
from stonks.registry.store import StrategyRegistry
from stonks.store.state import SqliteState
from stonks.strategies.examples.buy_and_hold import BuyAndHold
from tests.fixtures.governance import seed_status

MOMENTUM = "stonks.strategies.examples.momentum:Momentum"
BUY_AND_HOLD = "stonks.strategies.examples.buy_and_hold:BuyAndHold"
RANKER = "stonks.strategies.examples.learning_ranker:LearningRanker"
#: The job the uploads below belong to.
UPLOAD = WorkerUpload(job_id="job_1", started_by="user:u_trader")


def _state(path):
    state = SqliteState(path)
    state.migrate()
    return state


def _spec(cls: str = MOMENTUM) -> LabRunSpec:
    return LabRunSpec(strategy_class=cls, tuner="random", objective="sharpe", budget=2, seed=1)


@pytest.fixture
def server(tmp_path):
    """A server state: one ledgered run, one active and one shadow strategy."""
    state = _state(tmp_path / "server.sqlite")
    artifacts = tmp_path / "server_artifacts"
    ledger = TrialLedger(state, artifacts)
    ledger.record_run(
        _spec(),
        [
            TrialRecord(0, {"a": 1}, 0.5, 100, "ok"),
            TrialRecord(1, {"a": 2}, float("nan"), 100, "failed"),
        ],
        verdict="pass",
    )
    registry = StrategyRegistry(state=state, artifacts_dir=artifacts)
    active = registry.register(BuyAndHold({"ticker": "UP.US"}), [], strategy_id="bah_active")
    seed_status(registry, active, "active")
    registry.register(BuyAndHold({"ticker": "DOWN.US"}), [], strategy_id="bah_shadow")
    yield state, artifacts
    state.close()


def test_the_seed_has_the_ledger_and_the_active_strategies_with_their_files(server):
    state, artifacts = server
    seed = build_seed(state, artifacts)
    assert len(seed.lab_runs) == 1 and len(seed.lab_trials) == 2
    assert [s["id"] for s in seed.strategies] == ["bah_active"]
    assert seed.strategies[0]["artifact_path"] == "bah_active"
    assert seed.files and all(f.path.startswith("bah_active/") for f in seed.files)


def test_a_seeded_worker_sends_back_only_what_its_job_wrote(server, tmp_path):
    state, artifacts = server
    seed = build_seed(state, artifacts)
    scratch = _state(tmp_path / "scratch.sqlite")
    scratch_artifacts = tmp_path / "scratch_artifacts"
    apply_rows(scratch, scratch_artifacts, seed, upload=None)
    # the seed keeps the ledger counts and loads the active strategy
    assert TrialLedger(scratch, scratch_artifacts).n_trials(MOMENTUM) == 2
    registry = StrategyRegistry(state=scratch, artifacts_dir=scratch_artifacts)
    assert [h.id for h in registry.list_active()] == ["bah_active"]
    assert registry.load("bah_active").params["ticker"] == "UP.US"

    # the job: one more run and a registered strategy
    run_id = TrialLedger(scratch, scratch_artifacts).record_run(
        _spec(BUY_AND_HOLD), [TrialRecord(0, {"b": 1}, 0.1, 50, "ok")], verdict="fail"
    )
    save_outcome(scratch, run_id, LabRunOutcome(validation_return=0.1))
    sid = registry.register(
        BuyAndHold({"ticker": "FLAT.US"}),
        [SurvivalReport(test_id="oos", passed=True, metrics={"sharpe_oos": 1.0})],
    )
    delta = collect_delta(scratch, scratch_artifacts, seed=seed)
    assert [r["id"] for r in delta.lab_runs] == [run_id]
    assert [r["run_id"] for r in delta.lab_trials] == [run_id]
    assert [s["id"] for s in delta.strategies] == [sid]
    assert [r["test_id"] for r in delta.survival_reports] == ["oos"]
    assert {f.path.split("/")[0] for f in delta.files} == {sid}

    applied = apply_rows(state, artifacts, delta, upload=UPLOAD)
    assert (applied.lab_runs, applied.lab_trials, applied.strategies) == (1, 1, [sid])
    server_registry = StrategyRegistry(state=state, artifacts_dir=artifacts)
    assert server_registry._get_handle(sid).status == "shadow"
    assert server_registry.load(sid).params["ticker"] == "FLAT.US"
    assert TrialLedger(state, artifacts).n_trials(BUY_AND_HOLD) == 1
    # what the run found comes along (REQ-LAB-UI-7)
    found = load_outcome(state, run_id)
    assert found is not None and found.validation_return == 0.1
    # a retried upload changes nothing
    again = apply_rows(state, artifacts, delta, upload=UPLOAD)
    assert (again.lab_runs, again.lab_trials, again.strategies) == (0, 0, [])
    reports = state.sql("SELECT COUNT(*) FROM survival_reports WHERE strategy_id = ?", [sid])
    assert reports[0][0] == 1
    scratch.close()


def test_an_upload_never_sets_a_status_but_shadow(server):
    state, artifacts = server
    row = {
        "id": "sneaky",
        "class_path": "stonks.strategies.examples.buy_and_hold:BuyAndHold",
        "params_json": "{}",
        "artifact_path": None,
        "status": "active",
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }
    apply_rows(state, artifacts, ResearchRows(strategies=[row]), upload=UPLOAD)
    assert state.sql("SELECT status FROM strategies WHERE id='sneaky'")[0][0] == "shadow"


@pytest.mark.parametrize("bad", ["../evil", "a/b", "nul", "_trials"])
def test_an_uploaded_strategy_id_must_be_a_safe_name(server, bad):
    """REQ-STRAT-SEC-4: the id names a folder here."""
    state, artifacts = server
    row = {
        "id": bad,
        "class_path": "stonks.strategies.examples.buy_and_hold:BuyAndHold",
        "params_json": "{}",
        "artifact_path": bad,
        "status": "shadow",
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }
    with pytest.raises(ValidationError, match="letters"):
        apply_rows(state, artifacts, ResearchRows(strategies=[row]), upload=UPLOAD)


def test_an_id_taken_by_another_class_is_a_conflict(server):
    state, artifacts = server
    row = {
        "id": "bah_shadow",
        "class_path": MOMENTUM,
        "params_json": "{}",
        "status": "shadow",
        "created_at": "x",
        "updated_at": "x",
    }
    with pytest.raises(ConflictError):
        apply_rows(state, artifacts, ResearchRows(strategies=[row]), upload=UPLOAD)


def _file(path: str) -> ArtifactFile:
    return ArtifactFile(path=path, content_b64=base64.b64encode(b"x").decode())


@pytest.mark.parametrize("bad", ["../escape.txt", "/etc/passwd", "a/../../b", "C:/x", "a\\b"])
def test_file_paths_cannot_leave_the_artifacts_folder(server, bad):
    state, artifacts = server
    with pytest.raises(ValidationError):
        apply_rows(state, artifacts, ResearchRows(files=[_file(bad)]), upload=UPLOAD)


def test_files_no_row_claims_are_dropped(server, tmp_path):
    state, artifacts = server
    applied = apply_rows(
        state,
        artifacts,
        ResearchRows(files=[_file("bah_active/meta.json"), _file("x/y.json")]),
        upload=UPLOAD,
    )
    assert applied.files == 0
    assert not (artifacts / "x").exists()


def test_a_new_strategy_cannot_claim_another_strategys_bundle(server):
    """An upload's new strategy row names its own bundle folder: pointing it
    at an existing strategy's folder would let the upload overwrite that
    strategy's files (its fitted model among them)."""
    state, artifacts = server
    before = (artifacts / "bah_active" / "params.json").read_bytes()
    row = {
        "id": "intruder",
        "class_path": "stonks.strategies.examples.buy_and_hold:BuyAndHold",
        "params_json": "{}",
        "artifact_path": "bah_active",
        "status": "shadow",
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }
    with pytest.raises(ValidationError):
        apply_rows(
            state,
            artifacts,
            ResearchRows(strategies=[row], files=[_file("bah_active/params.json")]),
            upload=UPLOAD,
        )
    assert (artifacts / "bah_active" / "params.json").read_bytes() == before
    assert not state.sql("SELECT 1 FROM strategies WHERE id = 'intruder'")


def test_an_upload_cannot_replace_a_known_runs_trial_matrix(server):
    """A run already in the ledger is skipped, and so is its matrix file:
    the deflated Sharpe and PBO of that run must not change under it."""
    state, artifacts = server
    run = dict(state.sql("SELECT * FROM lab_runs")[0])
    matrix = artifacts / "_trials" / f"{run['id']}.npz"
    applied = apply_rows(
        state,
        artifacts,
        ResearchRows(lab_runs=[run], files=[_file(f"_trials/{run['id']}.npz")]),
        upload=UPLOAD,
    )
    assert applied.files == 0
    assert not matrix.exists() or matrix.read_bytes() != b"x"


def test_an_upload_cannot_give_an_existing_run_results(server):
    state, artifacts = server
    run_id = state.sql("SELECT id FROM lab_runs")[0]["id"]
    row = {"run_id": run_id, "result_json": "{}", "recorded_at": "2026-01-01T00:00:00+00:00"}
    apply_rows(state, artifacts, ResearchRows(lab_run_results=[row]), upload=UPLOAD)
    assert load_outcome(state, run_id) is None


# ---- what a worker may send (docs/deploy.md#a-worker-on-another-machine) --------------


def _strategy(sid: str, class_path: str = BUY_AND_HOLD, **over) -> dict:
    return {
        "id": sid,
        "class_path": class_path,
        "params_json": "{}",
        "artifact_path": sid,
        "status": "shadow",
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    } | over


def _run(run_id: str, strategy_class: str = BUY_AND_HOLD, **over) -> dict:
    return {
        "id": run_id,
        "strategy_class": strategy_class,
        "tuner": "random",
        "objective": "sharpe",
        "budget": 1,
        "dataset_json": "{}",
        "manifest_json": "{}",
        "started_at": "2026-01-01T00:00:00+00:00",
        "verdict": "pass",
    } | over


@pytest.mark.parametrize(
    "class_path",
    [
        "json:JSONDecoder",
        "stonks.strategies.rule_based:RuleStrategy",
        "stonks.strategies.examples.momentum:Nope",
        "",
        None,
    ],
)
def test_an_upload_names_only_classes_of_the_catalog(server, class_path):
    state, artifacts = server
    before = state.sql("SELECT COUNT(*) FROM lab_runs")[0][0]
    for rows in (
        ResearchRows(strategies=[_strategy("new", class_path)], lab_runs=[_run("r1")]),
        ResearchRows(lab_runs=[_run("r1", class_path)]),
    ):
        with pytest.raises(ValidationError, match="not a strategy of this server"):
            apply_rows(state, artifacts, rows, upload=UPLOAD)
    assert not state.sql("SELECT 1 FROM strategies WHERE id = 'new'")
    assert state.sql("SELECT COUNT(*) FROM lab_runs")[0][0] == before


def test_uploaded_runs_belong_to_the_job_and_its_owner(server):
    state, artifacts = server
    run = _run("r1", job_id="job_other", started_by="user:u_someone")
    apply_rows(state, artifacts, ResearchRows(lab_runs=[run]), upload=UPLOAD)
    row = state.sql("SELECT job_id, started_by FROM lab_runs WHERE id = 'r1'")[0]
    assert (row["job_id"], row["started_by"]) == ("job_1", "user:u_trader")


@pytest.mark.parametrize("claimed", ["u_somebody_else", "starter", None])
def test_an_upload_never_says_who_made_a_strategy(server, claimed):
    """A maker, once a person or the starter set, never changes again, so a
    worker's word would stay (REQ-STRAT-REG-16)."""
    state, artifacts = server
    rows = ResearchRows(strategies=[_strategy("mine", created_by=claimed)])
    apply_rows(state, artifacts, rows, upload=UPLOAD)
    [row] = state.sql("SELECT created_by FROM strategies WHERE id = 'mine'")
    assert row["created_by"] == "lab"


def test_trials_join_only_the_runs_of_the_upload(server):
    state, artifacts = server
    known = state.sql("SELECT id FROM lab_runs")[0]["id"]
    trial = dict(state.sql("SELECT * FROM lab_trials WHERE trial_index = 0")[0])
    rows = ResearchRows(
        lab_runs=[_run("r1")],
        lab_trials=[trial | {"trial_index": 9}, trial | {"run_id": "r1"}],
    )
    assert apply_rows(state, artifacts, rows, upload=UPLOAD).lab_trials == 1
    counts = {
        r["run_id"]: r["n"]
        for r in state.sql("SELECT run_id, COUNT(*) AS n FROM lab_trials GROUP BY run_id")
    }
    assert counts == {known: 2, "r1": 1}


@pytest.mark.parametrize("model", ["model/model.joblib", "MODEL.PKL", "x.bin", "params.json.pt"])
def test_a_strategy_with_a_model_file_stays_on_the_worker(server, model):
    state, artifacts = server
    rows = ResearchRows(
        lab_runs=[_run("r1"), _run("r2", RANKER)],
        strategies=[_strategy("plain"), _strategy("fitted", RANKER)],
        survival_reports=[
            {
                "strategy_id": "fitted",
                "test_id": "oos",
                "passed": 1,
                "metrics_json": "{}",
                "created_at": "2026-01-01T00:00:00+00:00",
            }
        ],
        files=[
            _file("plain/params.json"),
            _file("fitted/params.json"),
            _file(f"fitted/{model}"),
            _file("_fitted/r1/params.json"),
            _file("_fitted/r2/params.json"),
            _file(f"_fitted/r2/{model}"),
            _file("_trials/r2.npz"),
        ],
    )
    applied = apply_rows(state, artifacts, rows, upload=UPLOAD)
    assert applied.strategies == ["plain"] and applied.left_out == {"fitted", "r2"}
    # the runs and what they counted stay
    assert applied.lab_runs == 2 and (artifacts / "_trials" / "r2.npz").is_file()
    assert (artifacts / "_fitted" / "r1").is_dir()
    assert not (artifacts / "fitted").exists() and not (artifacts / "_fitted" / "r2").exists()
    assert not state.sql("SELECT 1 FROM survival_reports WHERE strategy_id = 'fitted'")


def test_the_seed_of_a_server_brings_its_models(server, tmp_path):
    """The other way round is fine: a worker trusts the server it runs for."""
    state, artifacts = server
    (artifacts / "bah_active" / "model.joblib").write_bytes(b"x")
    scratch = _state(tmp_path / "scratch.sqlite")
    applied = apply_rows(scratch, tmp_path / "s", build_seed(state, artifacts), upload=None)
    assert applied.strategies == ["bah_active"] and not applied.left_out
    assert (tmp_path / "s" / "bah_active" / "model.joblib").is_file()
    scratch.close()


def test_every_strategy_that_saves_a_model_file_says_so():
    """``saves_model_file`` sends its lab runs to a worker on the server."""
    import inspect
    import re

    from stonks.lab.catalog import strategy_catalog

    for cls in strategy_catalog().values():
        source = inspect.getsource(inspect.getmodule(cls))
        fits = re.search(r"self\._(model|classifier)\.save\(", source) is not None
        assert cls.saves_model_file == fits, cls.__name__
