"""Rerun a lab result from its stored manifest (roadmap 23.9, P2 and P12).

``stonks lab verify <run or strategy>`` answers: would the same search give
the same answer on today's data? It takes the stored manifest of a lab run
(or of the lab run behind a registered strategy) and:

1. recomputes the data fingerprint over exactly the tickers, window,
   interval and lake tables the run read, and lists the tickers whose
   bars, corporate actions or point-in-time statement versions changed
   since (a vendor restatement, a new split, a filled gap), with the
   restated statements and the changed tables named apart;
2. compares the config hash and the code identity with today's: the git
   sha, else the source hash when a deploy has no ``.git``. A code change
   is named first, with both identities ("Code changed since this run:
   <sha> to <sha>", REQ-LAB-REPRO-10), and the run is still rescored;
   the stored universe's membership spans in the window are compared too,
   so a refresh that moved a span shows (REQ-UNIV-SET-19);
3. takes the trial the tuner chose (``lab_runs.best_trial_index``, never a
   heatmap cell), rebuilds the run's dataset from the manifest (lots,
   shorting, fills, construction, benchmark, embargo), scores the trial's
   params with the run's objective on the train window with the seed the
   trial ran with (``lab_trials.seed``), and compares with the stored
   score. An options backtest (``manifest["kind"]``) is backtested again
   with the options backtester instead, and its stored option chains are
   compared too (:mod:`stonks.options.reproduce`). A forecast strategy
   reruns with the weights revision of each model the manifest recorded
   (REQ-ADV-FCAST-16); when those weights are not on this server it says so
   and does not score, or rerun its robustness tests, with other weights.

With ``suite`` it also (4.) reruns the whole survival suite from the
manifest's recipe (each test with its options and seed, the re-tuning tests
with the run's tuner, objective and budget) on the chosen settings, and
lists each test whose pass or fail changed against the stored results
(REQ-LAB-REPRO-8, P46).

The result has *moved* when the score changed by more than ``tolerance``,
or when a rerun test flipped between pass and fail.
A changed fingerprint alone is reported, not judged: a restated bar that
does not change the score is harmless. The weekly ``lab_verify`` job runs
this for every active strategy and alerts on the ones that moved.
"""

from __future__ import annotations

import importlib
import json
import math
from collections.abc import Callable, Mapping
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from stonks.features.forecasters.runtime import pin_weights
from stonks.lab.manifest import (
    changed_tables,
    code_change,
    config_hash,
    fingerprint_changes,
    membership_changes,
    refingerprint,
    restated_tickers,
)
from stonks.lab.parallel import run_max_workers
from stonks.lab.trials import TrialLedger
from stonks.logging import get_logger
from stonks.store.restore_marks import restore_of

_log = get_logger("stonks.lab.verify")

__all__ = ["SuiteCheck", "VerifyReport", "VerifyTarget", "resolve_target", "verify"]


@dataclass(frozen=True)
class VerifyTarget:
    """What to rerun: a lab run's chosen trial, or a registered strategy."""

    target: str
    kind: str  # "run" | "strategy"
    class_path: str
    params: dict[str, Any]
    manifest: dict[str, Any]
    run_id: str | None = None
    objective: str | None = None
    stored_score: float | None = None
    seed: int | None = None
    trial_index: int | None = None
    #: The seed the chosen trial's RNGs ran with (``lab_trials.seed``),
    #: ``None`` for a trial stored before seeds were kept.
    trial_seed: int | None = None
    #: ``test id -> passed`` as the run stored its suite, ``None`` when it
    #: kept no results (an older run, or one that did not finish).
    stored_suite: dict[str, bool] | None = None


@dataclass(frozen=True)
class SuiteCheck:
    """One survival test of a suite rerun (REQ-LAB-REPRO-8)."""

    test_id: str
    #: As the run stored it, ``None`` when it stored no result for the test.
    stored_passed: bool | None
    #: On the rerun, ``None`` when the test could not run again.
    current_passed: bool | None
    #: Why it could not be compared, in plain words.
    note: str | None = None

    @property
    def changed(self) -> bool:
        return (
            self.stored_passed is not None
            and self.current_passed is not None
            and self.stored_passed != self.current_passed
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "test_id": self.test_id,
            "stored_passed": self.stored_passed,
            "current_passed": self.current_passed,
            "changed": self.changed,
            "note": self.note,
        }


@dataclass(frozen=True)
class VerifyReport:
    target: str
    kind: str
    class_path: str
    run_id: str | None
    objective: str | None
    tolerance: float
    stored_score: float | None = None
    current_score: float | None = None
    data_changed: bool | None = None
    changed_tickers: list[str] = field(default_factory=list)
    #: Tickers whose statement versions changed (a subset of the above).
    restated_tickers: list[str] = field(default_factory=list)
    #: Declared lake tables (``data_tables``) whose rows changed since.
    changed_tables: list[str] = field(default_factory=list)
    config_changed: bool | None = None
    code_changed: bool | None = None
    #: The code identity the run recorded and today's (a short git sha, else
    #: ``source <hash>``), ``None`` when they cannot be compared.
    code_from: str | None = None
    code_to: str | None = None
    #: The stored universe's membership spans in the run's window changed
    #: since (REQ-UNIV-SET-19); ``None`` for a ticker-list run or an older
    #: manifest that kept no spans.
    universe_changed: bool | None = None
    #: Tickers whose spans were added, removed or moved.
    universe_changed_tickers: list[str] = field(default_factory=list)
    #: The backup the lake was restored from after the run (REQ-DATA-GOV-7):
    #: the bars the run read may have been replaced by older ones.
    restored_since_run: str | None = None
    #: The backup the lake had last been restored from when the run read it.
    run_on_restored_lake: str | None = None
    #: The kept strategy snapshot it was rescored on (REQ-LAB-REPRO-9),
    #: ``None`` for the live lake.
    snapshot: str | None = None
    #: Each test of the suite rerun, empty when the suite was not rerun.
    suite: list[SuiteCheck] = field(default_factory=list)
    #: The suite was asked to rerun (``verify(..., suite=True)``).
    suite_checked: bool = False
    error: str | None = None

    @property
    def suite_changed(self) -> list[str]:
        """The tests whose pass or fail changed on the rerun."""
        return [c.test_id for c in self.suite if c.changed]

    @property
    def score_delta(self) -> float | None:
        if self.stored_score is None or self.current_score is None:
            return None
        if not (math.isfinite(self.stored_score) and math.isfinite(self.current_score)):
            return None
        return self.current_score - self.stored_score

    @property
    def code_note(self) -> str | None:
        """ "Code changed since this run: <then> to <now>", shown before the
        rerun's scores (REQ-LAB-REPRO-10); ``None`` when the code is the
        same or cannot be compared."""
        if not self.code_changed:
            return None
        return f"Code changed since this run: {self.code_from or '?'} to {self.code_to or '?'}"

    @property
    def stale(self) -> bool:
        """The data under the result changed since the run (REQ-LAB-STATE-3):
        the score moved, the bars or statements it read changed, or the
        universe's membership did."""
        return bool(self.moved or self.data_changed or self.universe_changed)

    @property
    def moved(self) -> bool:
        """The score changed beyond the tolerance, it could not be
        reproduced at all while the stored run had one, or a rerun survival
        test flipped between pass and fail."""
        if self.suite_changed:
            return True
        delta = self.score_delta
        if delta is not None:
            return abs(delta) > self.tolerance
        return self.stored_score is not None and self.current_score is None

    def as_dict(self) -> dict[str, Any]:
        return {
            "target": self.target,
            "kind": self.kind,
            "class_path": self.class_path,
            "run_id": self.run_id,
            "objective": self.objective,
            "tolerance": self.tolerance,
            "stored_score": self.stored_score,
            "current_score": self.current_score,
            "score_delta": self.score_delta,
            "moved": self.moved,
            "data_changed": self.data_changed,
            "changed_tickers": list(self.changed_tickers),
            "restated_tickers": list(self.restated_tickers),
            "changed_tables": list(self.changed_tables),
            "config_changed": self.config_changed,
            "code_changed": self.code_changed,
            "code_from": self.code_from,
            "code_to": self.code_to,
            "code_note": self.code_note,
            "universe_changed": self.universe_changed,
            "universe_changed_tickers": list(self.universe_changed_tickers),
            "stale": self.stale,
            "restored_since_run": self.restored_since_run,
            "run_on_restored_lake": self.run_on_restored_lake,
            "snapshot": self.snapshot,
            "suite_checked": self.suite_checked,
            "suite": [c.as_dict() for c in self.suite],
            "suite_changed": self.suite_changed,
            "error": self.error,
        }


def resolve_target(state: Any, registry: Any, artifacts_dir: Path, target: str) -> VerifyTarget:
    """A lab run id, else a registered strategy id. ``KeyError`` for neither."""
    ledger = TrialLedger(state, artifacts_dir)
    run = ledger.run(target)
    if run is not None:
        return _run_target(ledger, run, target)
    handle = registry._get_handle(target)  # KeyError when unknown
    from stonks.registry.artifact import ArtifactBundle

    meta = ArtifactBundle.load(handle.artifact_path).meta
    run_id = meta.get("lab_run_id") or None
    lab = ledger.run(run_id) if run_id else None
    manifest = dict(meta.get("manifest") or (lab or {}).get("manifest") or {})
    stored = seed = index = trial_seed = None
    if lab is not None:
        trials = ledger.trials(str(run_id))
        match = next((t for t in trials if t.params == handle.params and t.status == "ok"), None)
        match = match or _winner(trials, lab)
        if match is not None:
            stored, index, trial_seed = match.score, match.trial_index, match.seed
        seed = lab.get("seed")
    return VerifyTarget(
        target=target,
        kind="strategy",
        class_path=handle.class_path,
        params=dict(handle.params),
        manifest=manifest,
        run_id=str(run_id) if run_id else None,
        objective=(lab or {}).get("objective"),
        stored_score=stored,
        seed=seed,
        trial_index=index,
        trial_seed=trial_seed,
        stored_suite=_stored_suite(state, str(run_id)) if run_id else None,
    )


def _stored_suite(state: Any, run_id: str) -> dict[str, bool] | None:
    """``test id -> passed`` from the results the run kept
    (``lab_run_results``), ``None`` when it kept none. The first report of
    a test id wins, like the run's own list."""
    try:
        rows = state.sql("SELECT result_json FROM lab_run_results WHERE run_id = ?", [run_id])
        reports = json.loads(rows[0]["result_json"]).get("survival_reports") if rows else None
    except Exception as exc:  # unreadable results are no results, never a crash
        _log.warning("lab.verify.stored_suite_unreadable", run_id=run_id, error=str(exc))
        return None
    if not isinstance(reports, list):
        return None
    out: dict[str, bool] = {}
    for r in reports:
        if isinstance(r, dict) and isinstance(r.get("test_id"), str):
            out.setdefault(r["test_id"], bool(r.get("passed")))
    return out


def _run_target(ledger: TrialLedger, run: Mapping[str, Any], target: str) -> VerifyTarget:
    best = _winner(ledger.trials(target), run)
    params: dict[str, Any] = dict(best.params) if best is not None else {}
    if best is not None and isinstance(run.get("best_params"), dict):
        params = {**params, **run["best_params"]}  # the winner with its pinned params
    return VerifyTarget(
        target=target,
        kind="run",
        class_path=str(run["strategy_class"]),
        params=params,
        manifest=dict(run.get("manifest") or {}),
        run_id=target,
        objective=run.get("objective"),
        stored_score=best.score if best is not None else None,
        seed=run.get("seed"),
        trial_index=best.trial_index if best is not None else None,
        trial_seed=best.seed if best is not None else None,
        stored_suite=_stored_suite(ledger.state, target),
    )


def _winner(trials: list[Any], run: Mapping[str, Any]) -> Any:
    """The trial the tuner chose (``lab_runs.best_trial_index``, migration
    061), never a heatmap cell that happened to score higher. A run stored
    before the winner was kept falls back to the best tuner trial."""
    index = run.get("best_trial_index")
    if index is not None:
        chosen = next((t for t in trials if t.trial_index == int(index)), None)
        if chosen is not None:
            return chosen
    return _best(trials, _direction(run.get("objective")))


def verify(
    target: VerifyTarget,
    *,
    lake: Any,
    settings: Any,
    tolerance: float,
    objectives: Mapping[str, Callable[[], Any]] | None = None,
    suite: bool = False,
    ledger: TrialLedger | None = None,
) -> VerifyReport:
    """Rerun ``target`` on ``lake`` and compare. With ``suite`` also rerun
    its survival suite (the run's trials come from ``ledger``, for the tests
    that judge the search). Never raises: a step that fails leaves its
    fields ``None`` and writes ``error``."""
    manifest = target.manifest
    errors: list[str] = []
    data_changed: bool | None = None
    changed: list[str] = []
    restated: list[str] = []
    tables: list[str] = []
    stored_fp = manifest.get("data_fingerprint")
    if isinstance(stored_fp, dict) and stored_fp.get("window"):
        try:
            current = refingerprint(lake, stored_fp)
            data_changed = current["hash"] != stored_fp.get("hash")
            if data_changed:
                changed = fingerprint_changes(stored_fp, current)
                restated = restated_tickers(stored_fp, current)
                tables = changed_tables(stored_fp, current)
        except Exception as exc:
            _log.warning("lab.verify.fingerprint_failed", target=target.target, error=str(exc))
            errors.append("the data it read could not be compared")
    chains = manifest.get("chain_fingerprint")
    if isinstance(chains, dict) and chains.get("window"):  # an options backtest
        try:
            from stonks.options.reproduce import chain_changes

            moved_chains = chain_changes(lake, chains)
            if moved_chains:
                data_changed = True
                changed = sorted({*changed, *moved_chains})
                tables = sorted({*tables, "option_quotes"})
            elif data_changed is None:
                data_changed = False
        except Exception as exc:
            _log.warning("lab.verify.chains_failed", target=target.target, error=str(exc))
            errors.append("the option chains it read could not be compared")
    stored_config = manifest.get("config_hash")
    config_changed = (
        None
        if stored_config is None or settings is None
        else config_hash(settings) != stored_config
    )
    code_changed, code_from, code_to = code_change(manifest)
    if code_changed:  # said first, then still rescored (REQ-LAB-REPRO-10)
        _log.info("lab.verify.code_changed", target=target.target, then=code_from, now=code_to)
    universe_changed: bool | None = None
    universe_tickers: list[str] = []
    spans = manifest.get("universe_membership")
    if isinstance(spans, dict) and spans.get("window"):
        try:
            universe_changed, universe_tickers = membership_changes(lake, spans)
        except Exception as exc:
            _log.warning("lab.verify.membership_failed", target=target.target, error=str(exc))
            errors.append("the universe it read could not be compared")
    ran_on = manifest.get("lake_restore")

    current_score: float | None = None
    pins, missing = weights_pins(manifest)
    if missing:
        errors.append(
            "the model weights it ran with are not on this server (" + ", ".join(missing) + ")"
        )
    if target.stored_score is not None and target.objective and not missing:
        try:
            with pin_weights(pins):
                current_score = _rescore(target, lake, settings, objectives)
        except Exception as exc:
            _log.warning("lab.verify.rescore_failed", target=target.target, error=str(exc))
            errors.append("it could not be scored again")
    checks: list[SuiteCheck] = []
    if suite and not missing:
        try:
            # Worker processes do not see pinned weights, so with a pin the
            # tests stay in this process.
            with pin_weights(pins), run_max_workers(1) if pins else nullcontext():
                checks = rerun_suite(
                    target, lake=lake, settings=settings, objectives=objectives, ledger=ledger
                )
        except Exception as exc:
            _log.warning("lab.verify.suite_failed", target=target.target, error=str(exc))
            errors.append("its robustness tests could not run again")
    report = VerifyReport(
        target=target.target,
        kind=target.kind,
        class_path=target.class_path,
        run_id=target.run_id,
        objective=target.objective,
        tolerance=tolerance,
        stored_score=target.stored_score,
        current_score=current_score,
        data_changed=data_changed,
        changed_tickers=changed,
        restated_tickers=restated,
        changed_tables=tables,
        config_changed=config_changed,
        code_changed=code_changed,
        code_from=code_from,
        code_to=code_to,
        universe_changed=universe_changed,
        universe_changed_tickers=universe_tickers,
        restored_since_run=_restored_since(manifest, lake),
        run_on_restored_lake=ran_on.get("backup_id") if isinstance(ran_on, dict) else None,
        suite=checks,
        suite_checked=suite,
        error="; ".join(errors) or None,
    )
    _log.info(
        "lab.verify.done",
        target=target.target,
        moved=report.moved,
        delta=report.score_delta,
        data_changed=data_changed,
        changed_tickers=len(changed),
        restated_tickers=len(restated),
        suite_changed=report.suite_changed,
    )
    return report


def weights_pins(manifest: Mapping[str, Any]) -> tuple[dict[str, str], list[str]]:
    """``(model -> revision to load, models whose recorded weights are not
    here)`` from the manifest's ``forecasters`` block. A local weights
    folder and a model's extra weights (Kronos's tokenizer) cannot be
    pinned: they must still be what the run recorded."""
    from stonks.features.forecasters._weights import cached_revision

    pins: dict[str, str] = {}
    missing: list[str] = []
    models = manifest.get("forecasters")
    if not isinstance(models, Mapping):
        return pins, missing
    for name, identity in models.items():
        if not isinstance(identity, Mapping):
            continue
        model_id, revision = identity.get("model_id"), identity.get("revision")
        if not model_id or not revision:
            continue  # a baseline, or weights the run could not describe
        model_id, revision = str(model_id), str(revision)
        extra = identity.get("extra_weights")
        moved = [
            f"{name} {weight_id}@{str(ran)[:12]}"
            for weight_id, ran in (extra.items() if isinstance(extra, Mapping) else ())
            if ran and cached_revision(str(weight_id)) != ran
        ]
        if moved:
            missing.extend(moved)
            continue
        if revision.startswith("local-"):
            if cached_revision(model_id) != revision:
                missing.append(f"{name} {model_id}")
            continue
        if cached_revision(model_id, revision) is None:
            missing.append(f"{name} {model_id}@{revision[:12]}")
            continue
        pins[str(name)] = revision
    return pins, missing


def rerun_suite(
    target: VerifyTarget,
    *,
    lake: Any,
    settings: Any,
    objectives: Mapping[str, Callable[[], Any]] | None = None,
    ledger: TrialLedger | None = None,
) -> list[SuiteCheck]:
    """Rerun the run's survival suite from its manifest on the chosen
    settings and compare each test's pass or fail with the stored one
    (REQ-LAB-REPRO-8). Each test is rebuilt from the recipe with its options
    and seed. A test that re-tunes gets the run's tuner, objective, budget
    and pinned params, and a test that judges the search gets the run's
    trials with the class's trial count as it stood then. A test that
    cannot be rebuilt is listed with a note, never dropped. Raises
    ``ValueError`` when the manifest has no suite to rerun."""
    from stonks.lab.objectives import objective_factories
    from stonks.lab.runner import suite_dataset, with_strategy_references
    from stonks.lab.survival.base import SurvivalSuite
    from stonks.lab.survival.registry import build_survival_test
    from stonks.lab.tuning.base import fitted_strategy
    from stonks.lab.universe_data import prepare_dataset

    manifest = target.manifest
    recipe = manifest.get("recipe") or {}
    specs = [s for s in recipe.get("suite") or [] if isinstance(s, dict) and s.get("id")]
    if not specs:
        raise ValueError("the manifest names no robustness tests to rerun")
    catalog = dict(objectives or objective_factories())
    make = catalog.get(str(target.objective or (recipe.get("objective") or {}).get("name")))
    objective = make() if make is not None else None
    module_name, cls_name = target.class_path.split(":", 1)
    cls = getattr(importlib.import_module(module_name), cls_name)
    fixed = dict(recipe.get("fixed_params") or {})
    dataset = _dataset(manifest, lake, settings)
    dataset = with_strategy_references(prepare_dataset(dataset)[0], cls, fixed)
    strategy = fitted_strategy(cls, dict(target.params), dataset)
    setup = _tuning_setup(recipe, objective, fixed)
    seeds = (manifest.get("seeds") or {}).get("tests") or {}

    built: list[Any] = []
    notes: dict[int, str] = {}
    for i, spec in enumerate(specs):
        test_id = str(spec["id"])
        try:
            test: Any = build_survival_test(
                test_id, _with_seed(test_id, spec.get("options"), seeds)
            )
        except ValueError as exc:
            _log.warning("lab.verify.test_not_rebuilt", test=test_id, error=str(exc))
            notes[i] = "it could not be rebuilt from the stored recipe"
            continue
        if callable(getattr(test, "bind_tuning", None)):
            if setup is None:
                notes[i] = "the run's search could not be rebuilt to re-tune it"
                continue
            test.bind_tuning(setup)
        if callable(getattr(test, "bind_run", None)):
            if setup is None:
                notes[i] = "the run's search could not be rebuilt to judge it"
                continue
            context = _run_context(target, ledger, setup)
            if context is None:
                notes[i] = "the run's trials are not in the ledger"
                continue
            test.bind_run(context)
        built.append((i, test))
    reports = SurvivalSuite([t for _, t in built]).run(strategy, suite_dataset(dataset, strategy))
    current = {i: r.passed for (i, _), r in zip(built, reports, strict=True)}
    stored = target.stored_suite or {}
    checks = []
    for i, spec in enumerate(specs):
        test_id = str(spec["id"])
        before = stored.get(test_id)
        note = notes.get(i)
        if note is None and target.stored_suite is None:
            note = "the run kept no test results to compare with"
        elif note is None and before is None:
            note = "the run kept no result for this test"
        checks.append(SuiteCheck(test_id, before, current.get(i), note))
    return checks


def _with_seed(test_id: str, options: Any, seeds: Mapping[str, Any]) -> dict[str, Any]:
    """The test's stored options its options model accepts (the recipe
    also keeps a test's own state, such as a bound run), with the seed it
    ran with when it takes one (the recipe keeps seeds apart)."""
    import inspect

    from stonks.lab.survival.registry import options_model, survival_test_classes

    out = dict(options) if isinstance(options, dict) else {}
    try:
        fields = options_model(test_id).model_fields
        cls = survival_test_classes()[test_id]
    except Exception:  # an unknown test: the build reports it
        return out
    seed = seeds.get(test_id)
    seeded = {"seed": seed} if seed is not None and "seed" in fields else {}
    if out and not set(out) & set(fields) and "config" in inspect.signature(cls).parameters:
        # the recipe kept the test's config model (walk-forward's folds)
        return {"config": out, **seeded}
    return {**{k: v for k, v in out.items() if k in fields}, **seeded}


def _tuning_setup(recipe: Mapping[str, Any], objective: Any, fixed: Mapping[str, Any]) -> Any:
    """The run's :class:`TuningSetup` from the recipe: its tuner (by class,
    with the options its model accepts and its seed), objective, budget and
    pinned params. ``None`` when any of them cannot be rebuilt."""
    from stonks.lab.survival.base import TuningSetup
    from stonks.lab.tuning.registry import build_tuner, options_model, tuner_classes

    spec = recipe.get("tuner") or {}
    budget = recipe.get("budget")
    if objective is None or not isinstance(budget, int) or budget < 1:
        return None
    name = next(
        (
            n
            for n, c in tuner_classes().items()
            if f"{c.__module__}:{c.__name__}" == spec.get("class")
        ),
        None,
    )
    if name is None:
        return None
    try:
        fields = options_model(name).model_fields
        options = {k: v for k, v in dict(spec.get("options") or {}).items() if k in fields}
        seed = spec.get("seed")
        tuner = build_tuner(name, options, seed=int(seed) if isinstance(seed, int) else 0)
    except Exception as exc:
        _log.warning("lab.verify.tuner_not_rebuilt", tuner=name, error=str(exc))
        return None
    return TuningSetup(tuner=tuner, objective=objective, budget=budget, fixed_params=dict(fixed))


def _run_context(target: VerifyTarget, ledger: TrialLedger | None, setup: Any) -> Any:
    """The :class:`LabRunContext` the run's suite saw: its trials and
    matrix from the ledger, and the trials of the class (and family) of
    every run started up to it, its own included, so later runs do not count
    against it. ``None`` without the run in the ledger."""
    from stonks.lab.trials import LabRunContext

    if ledger is None or not target.run_id:
        return None
    run = ledger.run(target.run_id)
    if run is None:
        return None
    trials = ledger.trials(target.run_id)
    family = run.get("family")
    until = str(run.get("started_at"))
    n_class = ledger.n_trials_until(target.class_path, until)
    n_family = ledger.n_trials_family_until(str(family), until) if family else 0
    return LabRunContext(
        setup=setup,
        run_id=target.run_id,
        ledger=ledger,
        trials=trials,
        trial_matrix=ledger.trial_matrix(target.run_id),
        n_trials_run=len(trials),
        n_trials_class=n_class,
        n_trials_family=n_family,
        n_trials_searched=max(n_class, n_family),
        family=family,
    )


def _restored_since(manifest: Mapping[str, Any], lake: Any) -> str | None:
    """The backup ``lake`` was last restored from, when that was after the
    run ``manifest`` describes."""
    try:
        mark = restore_of(lake)
        ran = datetime.fromisoformat(str(manifest.get("created_at")))
    except Exception:  # no such time, or a lake that cannot say
        return None
    if mark is None:
        return None
    ran = ran if ran.tzinfo else ran.replace(tzinfo=UTC)
    return str(mark["backup_id"]) if datetime.fromisoformat(mark["restored_at"]) > ran else None


def _rescore(
    target: VerifyTarget,
    lake: Any,
    settings: Any,
    objectives: Mapping[str, Callable[[], Any]] | None,
) -> float:
    from stonks.lab.objectives import objective_factories
    from stonks.lab.parallel import _call_seeded, task_seeds
    from stonks.lab.tuning.base import _run_trial, _TrialState
    from stonks.options.reproduce import OPTIONS_RUN_KIND, rescore

    if target.manifest.get("kind") == OPTIONS_RUN_KIND:  # the options backtester
        return rescore(target.manifest, target.params, lake)
    catalog = dict(objectives or objective_factories())
    make = catalog.get(str(target.objective))
    if make is None:
        raise ValueError(f"unknown objective {target.objective!r}")
    dataset = _dataset(target.manifest, lake, settings)
    module_name, cls_name = target.class_path.split(":", 1)
    cls = getattr(importlib.import_module(module_name), cls_name)
    index = int(target.trial_index or 0)
    if target.trial_seed is not None:  # the seed the trial ran with
        seed: int | None = int(target.trial_seed)
    elif target.seed is not None:  # an older trial: derive it from the run seed
        seed = task_seeds(int(target.seed), index + 1)[index]
    else:
        seed = None
    state = _TrialState(cls, make(), dataset, "lab.verify")
    outcome = _call_seeded(_run_trial, state, (index, dict(target.params)), seed)
    return float(outcome.score)


def _dataset(manifest: Mapping[str, Any], lake: Any, settings: Any) -> Any:
    """The run's :class:`LabDataset`, rebuilt from the manifest: universe,
    windows and interval, costs, lots, shorting, the fill model and
    settlement, construction, benchmark and embargo, so the rescore runs the
    backtests the run ran. A manifest written before the ``backtest`` block
    takes what it lacks from today's ``settings``."""
    from stonks.backtest.costs import CostModelSettings
    from stonks.backtest.fills import ExecutionSettings
    from stonks.backtest.shorting import ShortingSettings
    from stonks.core.interval import Interval
    from stonks.lab.dataset import LabDataset
    from stonks.portfolio.lots import LotSettings
    from stonks.portfolio.settings import ConstructionSettings

    summary = manifest.get("dataset") or {}
    if not summary.get("full_window") or not summary.get("train_window"):
        raise ValueError("the manifest has no dataset windows")
    start, end = (date.fromisoformat(str(d)[:10]) for d in summary["full_window"])
    train_end = date.fromisoformat(str(summary["train_window"][1])[:10])
    costs = manifest.get("costs")
    stored = manifest.get("backtest")
    backtest = getattr(settings, "backtest", None)
    lab = getattr(settings, "lab", None)
    if isinstance(stored, dict):  # recorded with the run
        execution = _model(ExecutionSettings, stored.get("execution"))
        construction = _model(ConstructionSettings, stored.get("construction"))
        benchmark = str(stored.get("benchmark") or "auto")
        embargo = int(stored.get("embargo_bars") or 0)
        lots = _model(LotSettings, manifest.get("lots"))
    else:  # an older manifest: today's settings fill the gaps
        execution = getattr(backtest, "execution", None)
        construction = getattr(backtest, "construction", None)
        benchmark = str(getattr(lab, "benchmark", None) or "auto")
        embargo = int(getattr(lab, "embargo_bars", 0) or 0)
        lots = _model(LotSettings, manifest.get("lots")) or getattr(backtest, "lots", None)
    dataset = LabDataset(
        lake=lake,
        universe=list(summary.get("universe") or []),
        start=start,
        end=end,
        train_end=train_end,
        interval=Interval.parse(str(summary.get("interval") or "1d")),
        costs=_model(CostModelSettings, costs),
        embargo_bars=embargo,
        benchmark=benchmark,
        execution=execution,
        construction=construction,
        universe_id=summary.get("universe_id"),
        shorting=_model(ShortingSettings, manifest.get("shorting")),
        lots=lots,
        account_currency=(stored or {}).get("account_currency"),
    )
    if summary.get("sessions"):  # windows split by session (roadmap 21.3.1)
        dataset = dataset.with_sessions()
    return dataset


def _model(cls: Any, value: Any) -> Any:
    """``value`` (a stored JSON object) as the settings model ``cls``, or
    ``None`` when nothing was stored."""
    return cls.model_validate(value) if isinstance(value, dict) else None


def _direction(objective: Any) -> str:
    from stonks.lab.objectives import objective_factories

    make = objective_factories().get(str(objective))
    return str(getattr(make(), "direction", "maximize")) if make else "maximize"


def _best(trials: list[Any], direction: str) -> Any:
    sign = -1.0 if direction == "minimize" else 1.0
    ok = [t for t in trials if t.status == "ok" and math.isfinite(t.score)]
    return max(ok, key=lambda t: sign * t.score) if ok else None
