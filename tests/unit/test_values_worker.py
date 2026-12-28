"""The preview worker's queue and stops (REQ-FLOW-LIVE-6, -7, -10, FLOW12)."""

from __future__ import annotations

import queue
import threading
import time
from typing import Any

from stonks.values import ValuesSettings, ValuesWorker
from stonks.values.worker import ProcessChild


class FakeChild:
    """Runs each request in a thread: ``request`` is ``(seconds, value)``.
    A stop flag ends it early unless ``stubborn``."""

    def __init__(
        self,
        settings: ValuesSettings,
        log: list[Any],
        stubborn: bool = False,
        starts_in: float = 0.0,
    ) -> None:
        self._ready_at = time.monotonic() + starts_in
        self._out: queue.Queue[tuple[str, int, Any]] = queue.Queue()
        self._stop = 0
        self._alive = True
        self._log = log
        self._stubborn = stubborn

    def ready(self, timeout: float) -> bool:
        time.sleep(max(0.0, min(timeout, self._ready_at - time.monotonic())))
        return time.monotonic() >= self._ready_at

    def send(self, ticket_id: int, request: Any) -> None:
        self._stop = 0
        self._log.append(request[1])

        def work() -> None:
            seconds, value = request
            ends = time.monotonic() + seconds
            while time.monotonic() < ends:
                if self._stop == ticket_id and not self._stubborn:
                    self._out.put(("cancelled", ticket_id, None))
                    return
                if not self._alive:
                    return
                time.sleep(0.005)
            self._out.put(("ok", ticket_id, {"value": value}))

        threading.Thread(target=work, daemon=True).start()

    def poll(self, timeout: float) -> tuple[str, int, Any] | None:
        try:
            return self._out.get(timeout=timeout)
        except queue.Empty:
            return None

    def stop_ticket(self, ticket_id: int) -> None:
        self._stop = ticket_id

    def kill(self) -> None:
        self._alive = False

    def alive(self) -> bool:
        return self._alive


def _worker(
    log: list[Any],
    *,
    stubborn: bool = False,
    starts_in: float = 0.0,
    paused: Any = None,
    **settings: Any,
) -> ValuesWorker:
    return ValuesWorker(
        ValuesSettings(**settings),
        paused=paused or (lambda: None),
        child=lambda s: FakeChild(s, log, stubborn, starts_in),
    )


def test_an_answer_comes_back() -> None:
    worker = _worker([])
    try:
        ticket = worker.submit("ann", "d1", "a", (0.0, 1))
        assert ticket.wait(5)
        assert ticket.state == "done" and ticket.result == {"value": 1}
    finally:
        worker.close()


def test_asking_again_joins_the_same_work() -> None:
    log: list[Any] = []
    worker = _worker(log)
    try:
        first = worker.submit("ann", "d1", "a", (0.2, 1))
        again = worker.submit("ann", "d1", "a", (0.2, 1))
        assert again is first
        assert first.wait(5)
        assert worker.submit("ann", "d1", "a", (0.2, 1)) is first  # kept a while
        assert log == [1]
    finally:
        worker.close()


def test_a_newer_edit_replaces_a_queued_one_at_once() -> None:
    log: list[Any] = []
    worker = _worker(log)
    try:
        worker.submit("bob", "d9", "x", (0.3, "bob"))  # keeps the worker busy
        old = worker.submit("ann", "d1", "a", (0.0, "old"))
        new = worker.submit("ann", "d1", "b", (0.0, "new"))
        assert old.wait(0.01) and old.state == "replaced" and old.result is None
        assert new.wait(5) and new.result == {"value": "new"}
        assert "old" not in log
    finally:
        worker.close()


def test_a_newer_edit_stops_the_running_one_within_a_second() -> None:
    worker = _worker([])
    try:
        old = worker.submit("ann", "d1", "a", (5.0, "old"))
        time.sleep(0.1)
        asked = time.monotonic()
        new = worker.submit("ann", "d1", "b", (0.0, "new"))
        assert old.wait(1.0)
        assert time.monotonic() - asked < 1.0
        assert old.state == "replaced" and old.result is None
        assert new.wait(5) and new.result == {"value": "new"}
    finally:
        worker.close()


def test_a_preview_that_ignores_the_stop_loses_its_worker() -> None:
    worker = _worker([], stubborn=True, cancel_seconds=0.2)
    try:
        old = worker.submit("ann", "d1", "a", (5.0, "old"))
        time.sleep(0.1)
        new = worker.submit("ann", "d1", "b", (0.0, "new"))
        assert old.wait(1.0) and old.state == "replaced"
        assert new.wait(5) and new.state == "done"
        assert worker.restarts >= 1
    finally:
        worker.close()


def test_every_preview_has_a_hard_limit() -> None:
    worker = _worker([], hard_limit_seconds=0.3)
    try:
        ticket = worker.submit("ann", "d1", "a", (5.0, 1))
        assert ticket.wait(2.0)
        assert ticket.state == "failed"
        assert ticket.error and "time limit" in ticket.error
    finally:
        worker.close()


def test_a_worker_that_starts_slowly_is_no_preview_over_its_limit() -> None:
    """On a busy PC the first start takes longer than a preview may: it was
    stopped in the middle of its start, and every Retry started it again."""
    worker = _worker([], starts_in=0.6, hard_limit_seconds=0.3)
    try:
        ticket = worker.submit("ann", "d1", "a", (0.0, 1))
        assert ticket.wait(5)
        assert ticket.state == "done", ticket.error
        assert worker.restarts == 0
    finally:
        worker.close()


def test_an_edit_while_the_worker_starts_keeps_the_worker() -> None:
    worker = _worker([], starts_in=0.8, cancel_seconds=0.1)
    try:
        old = worker.submit("ann", "d1", "a", (0.0, "old"))
        time.sleep(0.1)
        new = worker.submit("ann", "d1", "b", (0.0, "new"))
        assert old.wait(0.5) and old.state == "replaced"
        assert new.wait(5) and new.result == {"value": "new"}
        assert worker.restarts == 0
    finally:
        worker.close()


def test_a_worker_that_never_starts_is_given_up() -> None:
    worker = _worker([], starts_in=60.0, start_seconds=0.3)
    try:
        ticket = worker.submit("ann", "d1", "a", (0.0, 1))
        assert ticket.wait(5)
        assert ticket.state == "failed" and ticket.error
        assert worker.restarts == 1
    finally:
        worker.close()


def test_the_queue_is_shared_fairly_between_people() -> None:
    log: list[Any] = []
    gate = threading.Event()
    worker = _worker(log, paused=lambda: None if gate.is_set() else "a trading run")
    try:
        tickets = [worker.submit("ann", f"a{i}", "x", (0.0, f"ann{i}")) for i in range(4)]
        tickets.append(worker.submit("bob", "b0", "x", (0.0, "bob0")))
        gate.set()
        for t in tickets:
            assert t.wait(5)
        assert log.index("bob0") <= 1
    finally:
        worker.close()


def test_previews_wait_while_a_trading_run_works_and_say_why() -> None:
    log: list[Any] = []
    gate = threading.Event()
    worker = _worker(log, paused=lambda: None if gate.is_set() else "a trading run")
    try:
        ticket = worker.submit("ann", "d1", "a", (0.0, 1))
        assert not ticket.wait(0.4)
        assert ticket.paused == "a trading run" and log == []
        gate.set()
        assert ticket.wait(5) and ticket.state == "done"
    finally:
        worker.close()


def test_the_real_worker_works_values_out_in_its_own_process() -> None:
    from stonks.strategies.flow.values import ValuesRequest
    from stonks.strategies.rules.sample import synthetic_bars
    from stonks.strategies.rules.series import NameBars
    from tests.unit.flow.kit import dip

    names = [NameBars.of(f"N{i}.US", synthetic_bars(300, seed=i)) for i in range(3)]
    worker = ValuesWorker(ValuesSettings(hard_limit_seconds=60), child=ProcessChild)
    try:
        ticket = worker.submit("ann", "d1", "a", ValuesRequest(dip(), names, "N0.US"))
        assert ticket.wait(90), ticket.state
        assert ticket.state == "done", ticket.error
        assert ticket.result is not None
        rsi = next(b for b in ticket.result["blocks"] if b["id"] == "rsi")
        assert rsi["value"] is not None
    finally:
        worker.close()


def test_the_worker_process_runs_below_normal_priority() -> None:
    """Previews never take a core from a trading run or a health check
    (REQ-FLOW-LIVE-7): the OS runs the worker after them."""
    import psutil

    from stonks.strategies.flow.values import ValuesRequest
    from stonks.strategies.rules.sample import synthetic_bars
    from stonks.strategies.rules.series import NameBars
    from tests.unit.flow.kit import dip

    child = ProcessChild(ValuesSettings())
    try:
        names = [NameBars.of("N0.US", synthetic_bars(100, seed=1))]
        child.send(1, ValuesRequest(dip(), names, "N0.US"))
        deadline = time.monotonic() + 90
        answer = None
        while answer is None and time.monotonic() < deadline:
            answer = child.poll(0.5)
        assert answer is not None and answer[0] == "ok"
        nice = psutil.Process(child.pid).nice()
        if psutil.WINDOWS:
            assert nice == psutil.BELOW_NORMAL_PRIORITY_CLASS
        else:
            assert nice > psutil.Process().nice()
    finally:
        child.kill()
