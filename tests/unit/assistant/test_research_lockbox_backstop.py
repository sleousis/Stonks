"""The research executor's lockbox backstop (REQ-LAB-DATA-12).

The research loop rejects a proposal whose window reaches into the lockbox.
The app's executor checks again with the lab's own lockbox before any lab
run starts, so a proposal that slips past the loop is still refused and
never run. A research session never opens the lockbox: it has no reason."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from stonks.app.assistant_research import ServiceLabExecutor
from stonks.app.lab_lockbox import LabLockbox
from stonks.assistant.research import ProposalRefused, TrialProposal
from stonks.lab.survival.registry import preset_options

pytestmark = pytest.mark.lockbox

TODAY = date(2026, 9, 1)
MOMENTUM = "stonks.strategies.examples.momentum:Momentum"


class Ran(Exception):
    """The lab run started."""


def _executor(
    months: int, tests: tuple[str, ...] = ("oos",)
) -> tuple[ServiceLabExecutor, list[str]]:
    settings = SimpleNamespace(
        lab=SimpleNamespace(lockbox=SimpleNamespace(months=months)),
        assistant=SimpleNamespace(research=SimpleNamespace(survival_tests=list(tests))),
    )
    context = SimpleNamespace(settings=settings)
    calls: list[str] = []

    def run_lab_class(*args, **kwargs):
        calls.append("run_lab_class")
        raise Ran

    lab = SimpleNamespace(
        lockbox=LabLockbox(context, today=lambda: TODAY), run_lab_class=run_lab_class
    )

    def strategy_class(ref):
        calls.append("strategy_class")
        return type("Momentum", (), {})

    strategies = SimpleNamespace(strategy_class=strategy_class)
    return ServiceLabExecutor(context, lab, strategies, SimpleNamespace()), calls  # type: ignore[arg-type]


def _proposal(end: str) -> TrialProposal:
    return TrialProposal(
        hypothesis="Winners keep winning for months because investors underreact.",
        premortem="It is only beta.",
        class_path=MOMENTUM,
        start=date(2024, 1, 1),
        end=date.fromisoformat(end),
        budget=3,
        train_ratio=0.5,
    )


SESSION = SimpleNamespace(id="rs_1", owner_id="usr_admin", universe=["AAPL.US"], universe_id=None)


def test_a_window_in_the_lockbox_is_refused_before_the_lab_runs():
    executor, calls = _executor(12)
    with pytest.raises(ProposalRefused, match="lockbox") as refused:
        executor.run(_proposal("2025-09-01"), session=SESSION, checkpoint=lambda: None)  # type: ignore[arg-type]
    assert calls == []
    assert str(refused.value).startswith("Rejected: ")


def test_a_window_before_the_lockbox_reaches_the_lab():
    executor, calls = _executor(12)
    with pytest.raises(Ran):
        executor.run(_proposal("2025-08-31"), session=SESSION, checkpoint=lambda: None)  # type: ignore[arg-type]
    assert calls == ["strategy_class", "run_lab_class"]


def test_with_the_lockbox_off_the_lab_runs():
    executor, calls = _executor(0)
    with pytest.raises(Ran):
        executor.run(_proposal("2026-08-31"), session=SESSION, checkpoint=lambda: None)  # type: ignore[arg-type]
    assert calls == ["strategy_class", "run_lab_class"]


def test_the_research_request_never_carries_a_lockbox_reason():
    executor, _ = _executor(12)
    request = executor.request(_proposal("2025-08-31"), SESSION)  # type: ignore[arg-type]
    assert request.open_lockbox_reason is None


def test_research_samples_the_look_ahead_days_as_the_presets_do():
    """REQ-LAB-SURV-18: a strategy that learns is trained twice per day, so
    the full number of days would eat the session's compute."""
    executor, _ = _executor(12, ("oos", "lookahead"))
    request = executor.request(_proposal("2025-08-31"), SESSION)  # type: ignore[arg-type]
    assert request.test_options == {"lookahead": preset_options("quick")["lookahead"]}

    without, _ = _executor(12)
    assert not without.request(_proposal("2025-08-31"), SESSION).test_options  # type: ignore[arg-type]
