from __future__ import annotations

from fastapi import APIRouter, Response

from stonks.api.deps import OptionalPrincipalDep, PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.routers._jobs_common import JOB_CREATED, accepted
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.forecast_fan import ForecasterInfo, forecaster_catalog
from stonks.app.jobs import Job
from stonks.app.lab import (
    BACKTEST_JOB,
    LAB_ENSURE_JOB,
    LAB_RUN_JOB,
    LAB_SWEEP_JOB,
    BacktestRequest,
    BacktestResult,
    CostModelPreset,
    LabRunRequest,
    LabRunView,
    ObjectiveInfo,
    SurvivalPresetInfo,
    SurvivalTestInfo,
    TunerInfo,
    objective_catalog,
    survival_preset_catalog,
    survival_test_catalog,
    tuner_catalog,
)
from stonks.app.lab_lockbox import LockboxView
from stonks.app.lab_partial import LabRunPartial, lab_run_partial
from stonks.app.lab_trials import LabRunTrials, lab_run_trials
from stonks.app.portfolio_coins import CryptoFeesView, crypto_fee_views
from stonks.app.sweep import SweepRequest, SweepResultView
from stonks.auth import Permission, require
from stonks.ingest.ensure import EnsureReport

router = APIRouter(
    route_class=SafeJSONRoute, prefix="/api/lab", tags=["lab"], responses=PROBLEM_RESPONSES
)


@router.post(
    "/backtests",
    **JOB_CREATED,
    operation_id="startBacktest",
    dependencies=needs(Permission.LAB_RUN),
)
def start_backtest(
    body: BacktestRequest, services: ServicesDep, principal: PrincipalDep, response: Response
) -> Job:
    """Queue a backtest; fetch the typed result from
    ``GET /api/lab/backtests/{job_id}/result`` once it succeeds."""
    return accepted(services.lab.submit_backtest(body, owner_id=principal.user_id), response)


@router.post(
    "/runs", **JOB_CREATED, operation_id="startLabRun", dependencies=needs(Permission.LAB_RUN)
)
def start_lab_run(
    body: LabRunRequest, services: ServicesDep, principal: PrincipalDep, response: Response
) -> Job:
    """Queue tune → fit → survival suite; fetch the typed result from
    ``GET /api/lab/runs/{job_id}/result`` once it succeeds. Registering the
    result (``register_strategy``, ``register_if_passes``) puts it on trial,
    which any trader may do."""
    if body.registers:
        require(principal, Permission.STRATEGY_TRIAL)
    return accepted(services.lab.submit_lab_run(body, owner_id=principal.user_id), response)


@router.get(
    "/backtests/{job_id}/result",
    response_model=BacktestResult,
    operation_id="getBacktestResult",
)
def get_backtest_result(
    job_id: str, services: ServicesDep, principal: OptionalPrincipalDep
) -> BacktestResult:
    """The result of a succeeded backtest job (409 until it has succeeded)."""
    return services.jobs.typed_result(job_id, BACKTEST_JOB, BacktestResult, principal)


@router.get("/runs/{job_id}/result", response_model=LabRunView, operation_id="getLabRunResult")
def get_lab_run_result(
    job_id: str, services: ServicesDep, principal: OptionalPrincipalDep
) -> LabRunView:
    """The result of a succeeded lab-run job (409 until it has succeeded).
    ``registered_strategy_id`` names the strategy it put on trial, at its end
    or later."""
    view = services.jobs.typed_result(job_id, LAB_RUN_JOB, LabRunView, principal)
    return services.lab.lab_run_result(view)


@router.post(
    "/runs/{job_id}/register",
    response_model=LabRunView,
    operation_id="registerLabRun",
    dependencies=needs(Permission.STRATEGY_TRIAL),
)
def register_lab_run(job_id: str, services: ServicesDep, principal: PrincipalDep) -> LabRunView:
    """Put the strategy a finished, passing run fitted on trial, with no new
    run. A 409 for a run that did not pass, or that kept no strategy
    (``fitted_sha256`` is null): it had no hypothesis and premortem before it
    started (P1). Asking again returns the same strategy."""
    view = services.jobs.typed_result(job_id, LAB_RUN_JOB, LabRunView, principal)
    return services.lab.register_run(job_id, services.lab.lab_run_result(view))


@router.get(
    "/runs/{job_id}/partial",
    response_model=LabRunPartial,
    operation_id="getLabRunPartial",
    dependencies=needs(Permission.READ),
)
def get_lab_run_partial(
    job_id: str, services: ServicesDep, principal: PrincipalDep
) -> LabRunPartial:
    """What a cancelled, timed-out or failed lab run had finished: its
    stages, its trials and their counts, never a verdict. A 409 while it
    runs, and once it has a result."""
    return lab_run_partial(services.context, services.jobs.get(job_id, principal))


@router.get(
    "/runs/{job_id}/trials",
    response_model=LabRunTrials,
    operation_id="getLabRunTrials",
    dependencies=needs(Permission.READ),
)
def get_lab_run_trials(job_id: str, services: ServicesDep, principal: PrincipalDep) -> LabRunTrials:
    """The trials a lab-run job recorded so far, by trial index, while it
    runs and after: ``run_id`` is null and the list empty until the run is
    pre-registered. Another user's job is a 404, like its result."""
    job = services.jobs.get(job_id, principal)
    return lab_run_trials(services.context, job)


@router.post(
    "/sweeps", **JOB_CREATED, operation_id="startSweep", dependencies=needs(Permission.LAB_RUN)
)
def start_sweep(
    body: SweepRequest, services: ServicesDep, principal: PrincipalDep, response: Response
) -> Job:
    """Queue a sweep: every catalogued strategy (or ``strategies``) through
    the lab on one basket. Nothing is registered; every run lands in the
    trial ledger. Fetch the rows from ``GET /api/lab/sweeps/{job_id}/result``."""
    return accepted(services.lab.submit_sweep(body, owner_id=principal.user_id), response)


@router.get(
    "/sweeps/{job_id}/result", response_model=SweepResultView, operation_id="getSweepResult"
)
def get_sweep_result(
    job_id: str, services: ServicesDep, principal: OptionalPrincipalDep
) -> SweepResultView:
    """The rows of a finished sweep job (409 until it has ended). A sweep
    that was cancelled or stopped part way keeps the rows that finished, with
    ``stopped`` set and the rest marked ``cancelled``."""
    return services.jobs.typed_result(
        job_id, LAB_SWEEP_JOB, SweepResultView, principal, partial=True
    )


@router.get(
    "/survival-tests", response_model=list[SurvivalTestInfo], operation_id="listSurvivalTests"
)
def list_survival_tests() -> list[SurvivalTestInfo]:
    """Every survival test with the JSON Schema of its options (what
    ``test_options[id]`` on a lab run may set) and the presets that run it."""
    return survival_test_catalog()


@router.get(
    "/survival-presets",
    response_model=list[SurvivalPresetInfo],
    operation_id="listSurvivalPresets",
)
def list_survival_presets() -> list[SurvivalPresetInfo]:
    """The named suites, their tests and the options they give them."""
    return survival_preset_catalog()


@router.get("/objectives", response_model=list[ObjectiveInfo], operation_id="listLabObjectives")
def list_lab_objectives() -> list[ObjectiveInfo]:
    """Every objective a lab run can name in ``objective``, with a label and
    a description from the objective's docstring (plugins included)."""
    return objective_catalog()


@router.get("/tuners", response_model=list[TunerInfo], operation_id="listLabTuners")
def list_lab_tuners() -> list[TunerInfo]:
    """Every tuner a lab run can name in ``tuner``, with a label and the JSON
    Schema of what ``tuner_options`` may set for it (plugins included)."""
    return tuner_catalog()


@router.get("/forecasters", response_model=list[ForecasterInfo], operation_id="listLabForecasters")
def list_lab_forecasters() -> list[ForecasterInfo]:
    """Every forecasting model a lab run can name in ``model``: licence,
    cutoff, inputs (closes or OHLCV), whether it is installed on this
    server and whether its weights are in the local cache."""
    return forecaster_catalog()


@router.get(
    "/ensure/{job_id}/result", response_model=EnsureReport, operation_id="getLabEnsureResult"
)
def get_lab_ensure_result(
    job_id: str, services: ServicesDep, principal: OptionalPrincipalDep
) -> EnsureReport:
    """The report of a lab run's chained data job (``ensure_data``; the
    run's ``ensure_job_id``), 409 until it has succeeded."""
    return services.jobs.typed_result(job_id, LAB_ENSURE_JOB, EnsureReport, principal)


@router.get("/cost-models", response_model=list[CostModelPreset], operation_id="listCostModels")
def list_cost_models(services: ServicesDep) -> list[CostModelPreset]:
    """Transaction-cost presets a backtest request can name in ``cost_model``."""
    return services.lab.cost_models()


@router.get(
    "/crypto-exchanges",
    response_model=list[CryptoFeesView],
    operation_id="listCryptoExchangeFees",
)
def list_crypto_exchanges() -> list[CryptoFeesView]:
    """The exchanges a request can name in ``crypto_exchange``, with the
    first-tier fees its coins then pay."""
    return crypto_fee_views()


@router.get(
    "/lockbox",
    response_model=LockboxView,
    operation_id="getLabLockbox",
    dependencies=needs(Permission.READ),
)
def get_lockbox(services: ServicesDep) -> LockboxView:
    """The lockbox (REQ-LAB-DATA-12): the last ``[lab.lockbox] months``
    before today, which lab runs and sweeps never read, and every time an
    admin opened it, newest first. ``start`` is null when it is off."""
    lockbox = services.lab.lockbox
    return LockboxView(
        months=services.context.settings.lab.lockbox.months,
        start=lockbox.start(),
        openings=lockbox.openings(),
    )


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
