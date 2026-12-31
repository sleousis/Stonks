"""Every way to start a test runs the same checks before a job is queued:
the lab's backtest, lab run and sweep, and the Studio's backtest and lab run
of a rule draft and of a code draft (``LabService.admit``)."""

from __future__ import annotations

import sys
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from stonks.app.context import AppContext
from stonks.app.errors import ValidationError
from stonks.app.lab import BacktestRequest, LabRunRequest
from stonks.app.services import Services, default_strategy_sources
from stonks.app.strategies import StrategyRef
from stonks.app.studio import (
    USER_MODULE_PREFIX,
    DraftBacktestRequest,
    DraftCreate,
    DraftLabRunRequest,
    RuleStrategySource,
    studio_service,
)
from stonks.app.sweep import SweepRequest
from stonks.quotas.service import QuotaExceeded

WHY = "Winners keep winning for months"
MOMENTUM = StrategyRef(class_path="stonks.strategies.examples.momentum:Momentum")
#: No name ever rises that much, so it never buys.
QUIET = StrategyRef(
    class_path="stonks.strategies.examples.momentum:Momentum", params={"threshold": 1.0}
)
RULES = {
    "version": 1,
    "name": "trend",
    "hypothesis": WHY,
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
CODE = """
from stonks.strategies.base import BaseStrategy


class OneName(BaseStrategy):
    id = "one_name"
    hypothesis = "Stocks rise over years because holders are paid for the risk"

    def traded_tickers(self):
        return ("UP.US",)

    def estimate_return(self, ticker, as_of, lake):
        return 0.01

    def decide(self, my_picks, portfolio, prices, as_of):
        return []
"""
WINDOW: dict[str, Any] = {
    "universe": ["UP.US", "DOWN.US"],
    "start": date(2025, 10, 1),
    "end": date(2026, 4, 1),
}
LAB: dict[str, Any] = {"hypothesis": WHY, "premortem": "Chop", "budget": 1}


@pytest.fixture(autouse=True)
def _forget_user_modules():
    yield
    for name in [m for m in sys.modules if m.startswith(USER_MODULE_PREFIX)]:
        del sys.modules[name]


@pytest.fixture
def svc(settings, seeded, fake_source):
    settings.api.allow_code_strategies = True
    ctx = AppContext(settings, source_factory=lambda: fake_source)
    services = Services.create(
        ctx, strategy_sources=[*default_strategy_sources(), RuleStrategySource()]
    )
    services.start()
    yield services
    services.shutdown()


def _submit(svc: Services, path: str, window: dict[str, Any]) -> Any:
    studio = studio_service(svc)

    def rule_draft() -> str:
        return studio.create_draft(DraftCreate(name="r", spec=RULES)).id

    def code_draft() -> str:
        return studio.create_draft(DraftCreate(name="c", kind="code", source_code=CODE)).id

    paths: dict[str, Callable[[], Any]] = {
        "backtest": lambda: svc.lab.submit_backtest(BacktestRequest(strategy=MOMENTUM, **window)),
        "quiet backtest": lambda: svc.lab.submit_backtest(
            BacktestRequest(strategy=QUIET, **window)
        ),
        "lab run": lambda: svc.lab.submit_lab_run(
            LabRunRequest(strategy=MOMENTUM, **LAB, **window)
        ),
        "sweep": lambda: svc.lab.submit_sweep(
            SweepRequest(strategies=["momentum"], **LAB, **window)
        ),
        "rule backtest": lambda: studio.submit_backtest(
            rule_draft(), DraftBacktestRequest(**window)
        ),
        "rule lab run": lambda: studio.submit_lab_run(
            rule_draft(), DraftLabRunRequest(**LAB, **window)
        ),
        "code backtest": lambda: studio.submit_backtest(
            code_draft(), DraftBacktestRequest(**window)
        ),
        "code lab run": lambda: studio.submit_lab_run(
            code_draft(), DraftLabRunRequest(**LAB, **window)
        ),
    }
    return paths[path]()


PATHS = (
    "backtest",
    "lab run",
    "sweep",
    "rule backtest",
    "rule lab run",
    "code backtest",
    "code lab run",
)
_TODAY = datetime.now(UTC).date()
BAD: dict[str, tuple[dict[str, Any], str]] = {
    "ends in the future": ({"end": _TODAY + timedelta(days=30)}, "in the future"),
    "no priced bar": ({"start": date(2001, 1, 1), "end": date(2002, 1, 1)}, "no priced"),
    "unknown interval": ({"interval": "7x"}, "interval"),
    "too many names": ({"universe": [f"N{i}.US" for i in range(12)]}, "tickers"),
}


@pytest.mark.parametrize("path", PATHS)
def test_every_path_refuses_the_same_bad_requests(svc, path):
    limits = svc.context.settings.lab.limits
    limits.max_tickers = limits.max_ranking_tickers = limits.max_sweep_tickers = 10
    for name, (change, words) in BAD.items():
        with pytest.raises(ValidationError, match=words):
            _submit(svc, path, WINDOW | change)
            pytest.fail(f"{path} took a request that {name}")
    assert svc.jobs.list(limit=10, offset=0).total == 0


@pytest.mark.parametrize("path", PATHS)
def test_every_path_checks_the_persons_quota(svc, path, monkeypatch):
    def full(owner_id: str | None) -> None:
        raise QuotaExceeded("lab_jobs_per_day", 1, 1, None)

    monkeypatch.setattr(svc.lab, "check_lab_quota", full)
    with pytest.raises(QuotaExceeded):
        _submit(svc, path, WINDOW)
    assert svc.jobs.list(limit=10, offset=0).total == 0


def test_a_code_draft_whose_names_are_outside_the_universe_is_refused(svc):
    with pytest.raises(ValidationError, match=r"UP\.US"):
        _submit(svc, "code backtest", WINDOW | {"universe": ["DOWN.US"]})
    assert svc.jobs.list(limit=10, offset=0).total == 0


@pytest.mark.parametrize("path", ["quiet backtest", "code backtest"])
def test_a_backtest_without_trades_says_so_on_its_job(svc, path):
    job = _submit(svc, path, WINDOW)
    done = svc.jobs.wait(job.id, timeout=120)
    assert done.status == "succeeded", done.error
    assert done.result["no_trades"]["message"] == done.message
