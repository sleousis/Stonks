"""A stop signal drains the app before it exits (plan fix 6, CD-55).

``docker stop`` and a Windows service stop send SIGTERM. The first SIGTERM
starts a drain through the registered :class:`DrainPort`; the app leaves
once it is drained, or at the deadline with today's shutdown. A second
SIGTERM, Ctrl+C, a zero deadline or no port keep today's shutdown.
"""

from __future__ import annotations

import signal
import threading
import time
from dataclasses import dataclass, field

import pytest
import uvicorn

from stonks.api.draining_server import DrainingServer
from stonks.app.errors import ConflictError
from stonks.app.signal_drain import (
    ControllerDrainPort,
    SignalDrain,
    get_drain_port,
    set_drain_port,
)


@dataclass
class FakePort:
    """Answers ``begin`` and ``state`` from scripted lists (last one repeats)."""

    begins: list[str] = field(default_factory=lambda: ["draining"])
    states: list[str] = field(default_factory=lambda: ["drained"])
    exit_error: Exception | None = None
    begin_error: Exception | None = None
    calls: list[tuple] = field(default_factory=list)

    def begin(self, *, deadline_s: float) -> str:
        self.calls.append(("begin", deadline_s))
        if self.begin_error is not None:
            raise self.begin_error
        return self.begins.pop(0) if len(self.begins) > 1 else self.begins[0]

    def state(self) -> str:
        self.calls.append(("state",))
        return self.states.pop(0) if len(self.states) > 1 else self.states[0]

    def exit(self) -> None:
        self.calls.append(("exit",))
        if self.exit_error is not None:
            raise self.exit_error

    def names(self) -> list[str]:
        return [c[0] for c in self.calls]


class Recorder:
    def __init__(self) -> None:
        self.done = threading.Event()

    def __call__(self) -> None:
        self.done.set()


def _run(port: FakePort | None, *, deadline_s: float = 5.0, poll_s: float = 0.001) -> Recorder:
    rec = Recorder()
    SignalDrain(lambda: port, deadline_s=deadline_s, poll_s=poll_s).run(rec)
    return rec


# ---- SignalDrain: the wait itself -------------------------------------------------------


def test_no_port_exits_at_once():
    assert _run(None).done.is_set()


def test_zero_deadline_exits_at_once_without_touching_the_port():
    port = FakePort()
    assert _run(port, deadline_s=0).done.is_set()
    assert port.calls == []


def test_drains_then_leaves_through_the_drain_exit():
    port = FakePort(states=["draining", "draining", "drained"])
    rec = _run(port, deadline_s=30)
    assert rec.done.is_set()
    assert port.calls[0][0] == "begin"
    assert port.calls[0][1] == pytest.approx(30, abs=0.5)
    assert port.names()[-1] == "exit"
    assert port.names().count("state") == 3


def test_a_running_tick_refuses_the_drain_until_it_ends():
    """A hard blocker (a tick running) refuses the drain; the signal keeps
    asking until it begins, so the tick is never cut off."""
    port = FakePort(begins=["refused", "refused", "draining"], states=["drained"])
    rec = _run(port)
    assert rec.done.is_set()
    assert port.names() == ["begin", "begin", "begin", "state", "exit"]


def test_a_lifted_drain_is_asked_again():
    """A tick that comes due cancels the drain; after it the drain starts again."""
    port = FakePort(begins=["draining"], states=["lifted", "drained"])
    _run(port)
    assert port.names() == ["begin", "state", "begin", "state", "exit"]


def test_deadline_falls_back_to_todays_shutdown_without_the_drain_exit():
    port = FakePort(states=["draining"])
    started = time.monotonic()
    rec = _run(port, deadline_s=0.05)
    assert rec.done.is_set()
    assert time.monotonic() - started < 2
    assert "exit" not in port.names()


def test_deadline_also_bounds_a_refused_drain():
    port = FakePort(begins=["refused"])
    rec = _run(port, deadline_s=0.05)
    assert rec.done.is_set()
    assert set(port.names()) == {"begin"}


def test_remaining_time_is_passed_to_each_begin():
    port = FakePort(begins=["refused", "draining"])
    _run(port, deadline_s=30, poll_s=0.01)
    first, second = (c[1] for c in port.calls if c[0] == "begin")
    assert first == pytest.approx(30, abs=0.5)
    assert 0 < second <= 30


def test_unavailable_port_exits_at_once():
    port = FakePort(begins=["unavailable"])
    assert _run(port).done.is_set()
    assert port.names() == ["begin"]


def test_a_failing_begin_exits_at_once():
    port = FakePort(begin_error=RuntimeError("state db locked"))
    assert _run(port).done.is_set()
    assert port.names() == ["begin"]


def test_a_failing_drain_exit_still_exits():
    port = FakePort(exit_error=ConflictError("not drained"))
    assert _run(port).done.is_set()


def test_stop_ends_the_wait():
    port = FakePort(states=["draining"])
    rec = Recorder()
    drain = SignalDrain(lambda: port, deadline_s=60, poll_s=0.01)
    worker = threading.Thread(target=drain.run, args=(rec,))
    worker.start()
    time.sleep(0.05)
    drain.stop()
    worker.join(timeout=2)
    assert rec.done.is_set()
    assert "exit" not in port.names()


# ---- the registry ------------------------------------------------------------------------


def test_port_registry_round_trip():
    port = FakePort()
    try:
        set_drain_port(port)
        assert get_drain_port() is port
    finally:
        set_drain_port(None)
    assert get_drain_port() is None


# ---- DrainingServer: uvicorn's signal handler ------------------------------------------


def _server(port: FakePort | None, *, drain_seconds: float = 5.0) -> DrainingServer:
    config = uvicorn.Config(app=lambda *a: None, log_config=None)
    return DrainingServer(
        config, drain_seconds=drain_seconds, port_lookup=lambda: port, poll_s=0.001
    )


def _wait_exit(server: DrainingServer) -> None:
    deadline = time.monotonic() + 2
    while not server.should_exit and time.monotonic() < deadline:
        time.sleep(0.001)


def test_sigterm_starts_a_drain_instead_of_exiting():
    port = FakePort(states=["draining"])
    server = _server(port, drain_seconds=60)
    server.handle_exit(signal.SIGTERM, None)
    time.sleep(0.05)
    assert server.should_exit is False
    assert "begin" in port.names()
    server.handle_exit(signal.SIGTERM, None)  # a second SIGTERM: today's shutdown
    assert server.should_exit is True


def test_sigterm_exits_once_drained():
    port = FakePort(states=["draining", "drained"])
    server = _server(port)
    server.handle_exit(signal.SIGTERM, None)
    _wait_exit(server)
    assert server.should_exit is True
    assert port.names()[-1] == "exit"


def test_sigterm_is_still_re_raised_after_shutdown():
    """uvicorn re-raises a captured signal after its shutdown, so the
    process still ends as a stopped one."""
    server = _server(FakePort())
    server.handle_exit(signal.SIGTERM, None)
    _wait_exit(server)
    assert server._captured_signals == [signal.SIGTERM]


def test_ctrl_c_keeps_todays_shutdown():
    port = FakePort()
    server = _server(port)
    server.handle_exit(signal.SIGINT, None)
    assert server.should_exit is True
    assert port.calls == []


def test_sigterm_without_a_port_keeps_todays_shutdown():
    server = _server(None)
    server.handle_exit(signal.SIGTERM, None)
    _wait_exit(server)
    assert server.should_exit is True


def test_zero_drain_seconds_keeps_todays_shutdown():
    port = FakePort()
    server = _server(port, drain_seconds=0)
    server.handle_exit(signal.SIGTERM, None)
    assert server.should_exit is True
    assert port.calls == []


# ---- ControllerDrainPort: the binding to the app's drain controller ---------------------


@dataclass
class FakeStatus:
    state: str


@dataclass
class FakeController:
    """The shape of ``stonks.app.drain.DrainController`` (auto-deploy)."""

    states: list[str | None] = field(default_factory=lambda: ["drained"])
    refuse: bool = False
    started: list[tuple] = field(default_factory=list)
    exits: int = 0

    def start(self, request: object, *, actor: str) -> FakeStatus:
        if self.refuse:
            raise ConflictError("cannot prepare for a restart now: a tick is running")
        self.started.append((request, actor))
        return FakeStatus("draining")

    def status(self) -> FakeStatus | None:
        state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        return None if state is None else FakeStatus(state)

    def exit(self) -> FakeStatus:
        self.exits += 1
        return FakeStatus("exiting")


def test_controller_port_starts_a_signal_drain_with_the_deadline():
    ctl = FakeController()
    port = ControllerDrainPort(ctl, lambda seconds: {"origin": "signal", "deadline_s": seconds})
    assert port.begin(deadline_s=539.6) == "draining"
    assert ctl.started == [({"origin": "signal", "deadline_s": 539}, "signal")]


def test_controller_port_reports_a_refusal():
    port = ControllerDrainPort(FakeController(refuse=True), lambda s: s)
    assert port.begin(deadline_s=10) == "refused"


def test_controller_port_never_asks_for_less_than_a_second():
    ctl = FakeController()
    ControllerDrainPort(ctl, lambda s: s).begin(deadline_s=0.2)
    assert ctl.started[0][0] == 1


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("draining", "draining"),
        ("drained", "drained"),
        ("exiting", "drained"),
        ("cancelled", "lifted"),
        ("expired", "lifted"),
        ("refused", "lifted"),
        (None, "lifted"),
    ],
)
def test_controller_port_maps_states(state, expected):
    port = ControllerDrainPort(FakeController(states=[state]), lambda s: s)
    assert port.state() == expected


def test_controller_port_exit_asks_the_controller_once():
    ctl = FakeController(states=["drained"])
    ControllerDrainPort(ctl, lambda s: s).exit()
    assert ctl.exits == 1


def test_controller_port_exit_skips_an_app_already_exiting():
    ctl = FakeController(states=["exiting"])
    ControllerDrainPort(ctl, lambda s: s).exit()
    assert ctl.exits == 0


def test_compose_gives_the_api_more_time_than_the_drain():
    """Docker kills the api when stop_grace_period ends: it must outlast
    the signal drain plus a few minutes for the shutdown itself."""
    from pathlib import Path

    import yaml

    from stonks.config import ApiConfig

    root = Path(__file__).parents[2]
    compose = yaml.safe_load((root / "deploy" / "compose.yaml").read_text(encoding="utf-8"))
    grace = compose["services"]["api"]["stop_grace_period"]
    assert grace.endswith("m")
    assert int(grace[:-1]) * 60 >= ApiConfig().signal_drain_seconds + 120
