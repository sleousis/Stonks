"""Windows ends the session: a fast drain, not a crash (REQ-OPS-CD-61).
No test touches the real console control handler."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from stonks.app.session_end import (
    CTRL_C_EVENT,
    CTRL_CLOSE_EVENT,
    CTRL_LOGOFF_EVENT,
    CTRL_SHUTDOWN_EVENT,
    INTERRUPTED_BY_PC,
    SessionEnd,
    install_session_end,
)


class _Controller:
    def __init__(self, *, drains_after: int = 1, refuse: bool = False) -> None:
        self.requests: list[Any] = []
        self.ended: list[str] = []
        self.polls = 0
        self.drains_after = drains_after
        self.refuse = refuse

    def start(self, request: Any, *, actor: str) -> Any:
        if self.refuse:
            from stonks.app.errors import ConflictError

            raise ConflictError("a tick runs")
        self.requests.append((request, actor))
        return SimpleNamespace(state="draining")

    def status(self) -> Any:
        self.polls += 1
        return SimpleNamespace(state="drained" if self.polls >= self.drains_after else "draining")

    def end_session(self, reason: str) -> None:
        self.ended.append(reason)


def _settings() -> Any:
    from stonks.config import Settings

    return Settings()


class _Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds


def _session_end(controller: _Controller, clock: _Clock, **extra: Any) -> SessionEnd:
    return SessionEnd(
        controller, _settings(), budget_s=5.0, poll_s=0.5, clock=clock, sleep=clock.sleep, **extra
    )


def test_shutdown_starts_a_fast_drain_that_parks_long_jobs():
    controller, clock = _Controller(drains_after=3), _Clock()
    handled = _session_end(controller, clock).handle(CTRL_SHUTDOWN_EVENT)
    assert handled is True
    [(request, actor)] = controller.requests
    assert request.origin == "windows" and actor == "windows"
    assert request.reason == INTERRUPTED_BY_PC
    assert request.long_jobs == "checkpoint"
    # never lifted by its own deadline before the session ends
    assert request.deadline_s > 5
    assert controller.ended == [INTERRUPTED_BY_PC]
    assert clock.t <= 5.0


def test_the_wait_never_passes_the_budget_windows_gives():
    controller, clock = _Controller(drains_after=10_000), _Clock()
    _session_end(controller, clock).handle(CTRL_LOGOFF_EVENT)
    assert clock.t <= 5.0
    assert controller.ended == [INTERRUPTED_BY_PC]


def test_a_refused_drain_still_records_the_stop_as_the_pc():
    """A running tick refuses a drain; Windows stops the app anyway, so the
    stop is still recorded as the PC's, never as a crash."""
    controller, clock = _Controller(refuse=True), _Clock()
    _session_end(controller, clock).handle(CTRL_CLOSE_EVENT)
    assert controller.ended == [INTERRUPTED_BY_PC]


def test_ctrl_c_is_left_to_the_normal_shutdown():
    controller, clock = _Controller(), _Clock()
    assert _session_end(controller, clock).handle(CTRL_C_EVENT) is False
    assert controller.requests == [] and controller.ended == []


def test_a_second_event_does_not_drain_twice():
    controller, clock = _Controller(), _Clock()
    end = _session_end(controller, clock)
    end.handle(CTRL_SHUTDOWN_EVENT)
    end.handle(CTRL_LOGOFF_EVENT)
    assert len(controller.requests) == 1 and controller.ended == [INTERRUPTED_BY_PC]


def test_the_exit_hook_runs_after_the_stop_was_recorded():
    controller, clock = _Controller(), _Clock()
    order: list[str] = []
    controller.end_session = lambda reason: order.append("recorded")  # type: ignore[method-assign]
    _session_end(controller, clock, request_exit=lambda: order.append("exit")).handle(
        CTRL_SHUTDOWN_EVENT
    )
    assert order == ["recorded", "exit"]


def test_install_uses_the_console_control_seam_and_is_off_elsewhere():
    installed: list[Any] = []

    class _Control:
        def install(self, handler: Any) -> bool:
            installed.append(handler)
            return True

    class _NoConsole:
        def install(self, handler: Any) -> bool:
            return False  # not Windows, or no console to listen on

    end = install_session_end(_Controller(), _settings(), control=_Control())
    assert end is not None and installed == [end.handle]
    assert install_session_end(_Controller(), _settings(), control=_NoConsole()) is None


def test_the_installed_handler_outlives_the_caller():
    """Windows keeps calling the handler, so the control that holds it must
    stay alive after ``stonks serve`` drops what install returned."""
    import gc
    import weakref

    from stonks.app import session_end

    class _Control:
        def install(self, handler: Any) -> bool:
            return True

    control = _Control()
    ref = weakref.ref(control)
    install_session_end(_Controller(), _settings(), control=control)
    del control
    gc.collect()
    assert ref() is not None
    session_end.uninstall_all()
    gc.collect()
    assert ref() is None
