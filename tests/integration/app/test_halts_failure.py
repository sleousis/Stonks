"""The kill switch holds when everything around it fails (P40, Never stall).

- REQ-QUAL-RES-11 and REQ-PORT-HALT-25: engaging writes only the state
  store, so it works within 2 seconds while a writer holds the lake and
  the lab, the data vendor and the model server are down.
- REQ-EXEC-HALT-10: with the broker gateway down the halt is still recorded
  at once and blocks every later order. The cancels that could not be sent
  are reported on the halt and retried when the gateway answers again.
- REQ-PORT-CC-5: every log line of a halt action carries its ``run_id``.
"""

from __future__ import annotations

import json
import socket
import time
from datetime import UTC, datetime

import pytest
import structlog

from stonks.app.halts import HaltService, KillSwitchRequest
from stonks.execution.brokers.base import BrokerUnavailableError
from stonks.production.hooks import GateContext
from stonks.production.hooks.risk_halts import RiskHaltGate
from stonks.store.state import SqliteState
from tests.integration.app.test_api import AUTH
from tests.integration.app.test_halts import (
    _audit,
    _order_status,
    _pending_order,
    make_people,
)
from tests.integration.test_cancel_working_orders import CancellingBroker

ENGAGE_BOUND_SECONDS = 2.0


@pytest.fixture
def people(settings, services):
    return make_people(settings)


@pytest.fixture
def locked_lake(services):
    """A writer holds the lake mid-transaction, as an ingest or a tick
    does. The app already pins the lake file open, so no other process
    can open it either."""
    with services.context.lake() as lake:
        cur = lake._con.cursor()
        cur.execute("CREATE TABLE IF NOT EXISTS lock_probe (x INTEGER)")
        cur.execute("BEGIN TRANSACTION")
        cur.execute("INSERT INTO lock_probe VALUES (1)")
        try:
            yield cur
        finally:
            cur.execute("ROLLBACK")
            cur.close()


def _down(name: str):
    def refuse(*_a, **_k):
        raise RuntimeError(f"{name} is down")

    return refuse


@pytest.fixture
def everything_else_down(monkeypatch, locked_lake):
    """The lake (locked by another writer, and any open refused), the lab,
    the data vendor and the model server (no connection goes out) are all
    down. Only the state store works."""
    import stonks.lab.runner as lab_runner
    import stonks.store.lake as lake_module
    from stonks.app.context import AppContext

    monkeypatch.setattr(lake_module.DuckDBLake, "__init__", _down("the lake"))
    monkeypatch.setattr(lab_runner.LabRunner, "__init__", _down("the lab"))
    monkeypatch.setattr(AppContext, "build_source", _down("the data vendor"))
    monkeypatch.setattr(socket, "create_connection", _down("the model server"))
    return locked_lake


def _gate(settings, portfolio_id: str, owner_id: str | None):
    with SqliteState(settings.state.path) as state:
        return RiskHaltGate().check(
            GateContext(
                state=state,
                as_of=datetime.now(UTC).date(),
                portfolio_id=portfolio_id,
                owner_id=owner_id,
                dry_run=False,
                policy=None,
            )
        )


def test_the_kill_switch_works_with_the_lake_lab_vendor_and_model_down(
    services, people, settings, everything_else_down
):
    """REQ-QUAL-RES-11 and REQ-PORT-HALT-25."""
    halts = HaltService(services.context)
    started = time.monotonic()
    view = halts.engage_kill(people["owner"], KillSwitchRequest(scope="global", reason="all down"))
    elapsed = time.monotonic() - started
    assert view.active and view.halt == "all"
    assert elapsed < ENGAGE_BOUND_SECONDS, f"engage took {elapsed:.2f} s"
    verdict = _gate(settings, people["trader_pf"], people["trader"].user_id)
    assert verdict is not None and verdict.halt == "all"
    assert len(_audit(settings, "kill_switch.engage")) == 1


def test_the_rest_route_engages_within_two_seconds_while_the_lake_is_locked(
    client, settings, everything_else_down
):
    """REQ-PORT-HALT-25 through the API."""
    started = time.monotonic()
    r = client.post("/api/halts/kill", json={"scope": "global", "reason": "locked"}, headers=AUTH)
    elapsed = time.monotonic() - started
    assert r.status_code == 201, r.text
    assert elapsed < ENGAGE_BOUND_SECONDS, f"engage took {elapsed:.2f} s"
    assert r.json()["active"] is True


# ---- the gateway is down (REQ-EXEC-HALT-10) ------------------------------------------


class GatewayBroker(CancellingBroker):
    """A broker whose gateway can go down: every call then fails."""

    def __init__(self) -> None:
        super().__init__()
        self.down = False

    def cancel_order(self, client_id: str) -> bool:
        if self.down:
            raise BrokerUnavailableError("gateway down")
        return super().cancel_order(client_id)

    def get_order_state(self, client_id: str):
        if self.down:
            raise BrokerUnavailableError("gateway down")
        return super().get_order_state(client_id)


@pytest.fixture
def gateway():
    return GatewayBroker()


def _lookup(gateway):
    return lambda pid: gateway if pid == "pf_default" else None


def test_a_kill_while_the_gateway_is_down_queues_the_cancels_and_retries_them(
    services, people, settings, gateway
):
    from stonks.production.halt_cancels import retry_pending_cancels

    _pending_order(settings, "b1")
    gateway.set("b1", "pending", 0.0, None)
    gateway.down = True
    halts = HaltService(services.context, brokers=_lookup(gateway))
    started = time.monotonic()
    view = halts.engage_kill(people["owner"], KillSwitchRequest(scope="global", reason="gw down"))
    assert time.monotonic() - started < ENGAGE_BOUND_SECONDS
    # recorded at once, and it blocks every later order
    assert view.active
    verdict = _gate(settings, "pf_default", None)
    assert verdict is not None and verdict.halt == "all"
    # the cancel that could not be sent is reported on the halt
    assert view.cancels_pending == ["b1"]
    assert halts.get(people["owner"], view.id).cancels_pending == ["b1"]
    assert _order_status(settings, "b1") == "pending"

    # still down: the retry leaves it queued
    with SqliteState(settings.state.path) as state:
        first = retry_pending_cancels(state, _lookup(gateway))
    assert (first.cancelled, first.pending) == (0, 1)
    assert halts.get(people["owner"], view.id).cancels_pending == ["b1"]

    # the gateway is back: the retry sends it
    gateway.down = False
    with SqliteState(settings.state.path) as state:
        second = retry_pending_cancels(state, _lookup(gateway))
    assert (second.cancelled, second.pending) == (1, 0)
    assert gateway.cancelled == ["b1"]
    assert _order_status(settings, "b1") == "cancelled"
    assert halts.get(people["owner"], view.id).cancels_pending == []
    rows = _audit(settings, "kill_switch.cancel_orders")
    assert json.loads(rows[-1]["details_json"]) == {
        "cancelled": ["b1"],
        "failed": [],
        "retry": True,
    }
    # nothing left: the next retry has nothing to do
    with SqliteState(settings.state.path) as state:
        assert retry_pending_cancels(state, _lookup(gateway)).portfolios == 0


def test_a_broker_that_cannot_be_reached_reports_every_working_order(
    services, people, settings, gateway
):
    _pending_order(settings, "b1")
    _pending_order(settings, "s1", side="sell")

    def unreachable(pid):
        raise BrokerUnavailableError("no route to the gateway")

    halts = HaltService(services.context, brokers=unreachable)
    view = halts.engage_kill(people["owner"], KillSwitchRequest(scope="global", reason="gw"))
    assert view.active
    assert sorted(view.cancels_pending) == ["b1", "s1"]
    [row] = _audit(settings, "kill_switch.cancel_orders")
    assert sorted(json.loads(row["details_json"])["failed"]) == ["b1", "s1"]


# ---- each cancel's result (REQ-PORT-HALT-9) --------------------------------------------


def _by_id(view) -> dict[str, tuple[str, str | None]]:
    return {c.client_id: (c.status, c.next_step) for c in view.cancels}


def test_the_first_cancel_goes_out_within_five_seconds_and_is_timed(
    services, people, settings, gateway
):
    from stonks.production.halt_cancels import FIRST_CANCEL_SECONDS

    assert FIRST_CANCEL_SECONDS == 5.0
    sent: list[float] = []
    cancel = gateway.cancel_order

    def timed(client_id: str) -> bool:
        sent.append(time.monotonic())
        return cancel(client_id)

    gateway.cancel_order = timed
    for i in range(20):
        _pending_order(settings, f"b{i:02}")
        gateway.set(f"b{i:02}", "pending", 0.0, None)
    halts = HaltService(services.context, brokers=_lookup(gateway))
    pressed = time.monotonic()
    view = halts.engage_kill(people["owner"], KillSwitchRequest(scope="global", reason="now"))
    assert sent[0] - pressed < FIRST_CANCEL_SECONDS
    assert set(_by_id(view).values()) == {("confirmed", None)} and len(view.cancels) == 20
    [row] = _audit(settings, "kill_switch.cancel_orders")
    assert 0 <= json.loads(row["details_json"])["first_cancel_seconds"] < FIRST_CANCEL_SECONDS


def test_the_kill_switch_tries_a_dead_gateway_once(services, settings, monkeypatch):
    """No two minutes of reconnects while a person waits for the answer."""
    from stonks.app.halts import settings_brokers

    seen = {}
    monkeypatch.setattr(
        "stonks.execution.brokers.make_broker",
        lambda settings, _pf, **kw: seen.update(settings=settings, **kw),
    )
    settings.brokers.kind = "ibkr"
    kept = settings.brokers.ibkr.reconnect_deadline_seconds
    settings_brokers(services.context)("pf_default")
    assert seen["ibkr_role"] == "api"
    assert seen["settings"].brokers.ibkr.reconnect_deadline_seconds == 0.0
    assert services.context.settings.brokers.ibkr.reconnect_deadline_seconds == kept > 0


def test_each_result_shows_while_the_next_cancel_still_runs(services, people, settings, gateway):
    for cid in ("b1", "b2"):
        _pending_order(settings, cid)
        gateway.set(cid, "pending", 0.0, None)
    halts = HaltService(services.context, brokers=_lookup(gateway))
    cancel = gateway.cancel_order
    midway: list[dict] = []

    def watched(client_id: str) -> bool:
        [view] = halts.list(people["owner"])  # another open console reads now
        midway.append(_by_id(view))
        return cancel(client_id)

    gateway.cancel_order = watched
    halts.engage_kill(people["owner"], KillSwitchRequest(scope="global", reason="x"))
    assert midway == [
        {"b1": ("waiting", None), "b2": ("waiting", None)},
        {"b1": ("confirmed", None), "b2": ("waiting", None)},
    ]


def test_sent_filled_and_failed_cancels_say_so_with_the_next_step(
    services, people, settings, gateway
):
    for cid in ("sent", "filled", "failed", "gone"):
        _pending_order(settings, cid)
    gateway.set("sent", "pending", 0.0, None)
    gateway.set("filled", "filled", 5.0, 10.0)
    gateway.set("failed", "pending", 0.0, None)
    gateway.cancel_errors.add("failed")
    cancel = gateway.cancel_order

    def slow_to_confirm(client_id: str) -> bool:
        if client_id == "sent":
            return True  # taken, and still working at the broker
        return cancel(client_id)

    gateway.cancel_order = slow_to_confirm
    halts = HaltService(services.context, brokers=_lookup(gateway))
    view = halts.engage_kill(people["owner"], KillSwitchRequest(scope="global", reason="x"))
    assert _by_id(view) == {
        "sent": ("sent", None),
        "filled": ("filled", None),
        "failed": ("failed", "again"),
        "gone": ("failed", "again"),  # the broker does not list it yet
    }
    assert view.cancels_pending == ["failed", "gone"]
    one = next(c for c in view.cancels if c.client_id == "sent")
    assert (one.ticker, one.side, one.quantity) == ("UP.US", "buy", 5.0)

    # the broker confirms later: the ledger says so, and so does the halt
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE orders SET status = 'cancelled' WHERE client_id = 'sent'")
    assert _by_id(halts.get(people["owner"], view.id))["sent"] == ("confirmed", None)


def test_a_broker_that_cannot_cancel_sends_the_person_to_it(services, people, settings):
    _pending_order(settings, "b1")
    halts = HaltService(services.context, brokers=lambda p: object() if p == "pf_default" else None)
    view = halts.engage_kill(people["owner"], KillSwitchRequest(scope="global", reason="x"))
    assert _by_id(view) == {"b1": ("failed", "by_hand")}
    assert view.cancels_pending == []  # Stonks does not promise to try again


def test_a_run_that_died_before_its_end_is_tried_again(services, people, settings, gateway):
    from datetime import timedelta

    from stonks.accounts.audit import AuditLog
    from stonks.production.halt_cancels import START_ACTION, retry_pending_cancels
    from stonks.production.halts import trip_halt

    _pending_order(settings, "b1")
    gateway.set("b1", "pending", 0.0, None)
    halts = HaltService(services.context, brokers=_lookup(gateway))
    with SqliteState(settings.state.path) as state:
        halt, _ = trip_halt(state, "kill", reason="x", actor="a", scope="global", halt="all")

        def started(minutes: int) -> None:
            AuditLog(state).record(
                "a", START_ACTION, "risk_halt", str(halt.id), portfolio_id="pf_default",
                details={"orders": ["b1"]}, at=datetime.now(UTC) - timedelta(minutes=minutes),
            )  # fmt: skip

        started(1)  # still running, for all anyone knows
        assert retry_pending_cancels(state, _lookup(gateway)).portfolios == 0
        assert _by_id(halts.get(people["owner"], halt.id)) == {"b1": ("waiting", None)}
        started(6)
        assert _by_id(halts.get(people["owner"], halt.id)) == {"b1": ("failed", "again")}
        assert retry_pending_cancels(state, _lookup(gateway)).cancelled == 1
    assert _by_id(halts.get(people["owner"], halt.id)) == {"b1": ("confirmed", None)}


def test_a_global_stop_shows_a_trader_no_orders_of_others(services, people, settings, gateway):
    _pending_order(settings, "b1")
    gateway.set("b1", "pending", 0.0, None)
    gateway.down = True
    halts = HaltService(services.context, brokers=_lookup(gateway))
    view = halts.engage_kill(people["owner"], KillSwitchRequest(scope="global", reason="x"))
    assert view.cancels_pending == ["b1"] and len(view.cancels) == 1
    for who in ("trader", "viewer"):
        seen = halts.get(people[who], view.id)
        assert seen.active and seen.cancels == [] and seen.cancels_pending == []


def test_resuming_drops_the_queued_cancels(services, people, settings, gateway):
    from stonks.app.halts import ResumeRequest
    from stonks.production.halt_cancels import retry_pending_cancels

    _pending_order(settings, "b1")
    gateway.set("b1", "pending", 0.0, None)
    gateway.down = True
    halts = HaltService(services.context, brokers=_lookup(gateway))
    view = halts.engage_kill(people["owner"], KillSwitchRequest(scope="global", reason="gw"))
    halts.resume_kill(people["owner"], view.id, ResumeRequest(reason="back", override_checks=True))
    gateway.down = False
    with SqliteState(settings.state.path) as state:
        assert retry_pending_cancels(state, _lookup(gateway)).portfolios == 0
    assert gateway.cancelled == []


def test_the_retry_job_is_scheduled_on_every_backend():
    from stonks.scheduling.api_backend import API_ACTIONS
    from stonks.scheduling.config import default_jobs
    from stonks.scheduling.in_process import IN_PROCESS_ACTIONS
    from stonks.scheduling.local import LOCAL_ACTIONS

    [job] = [j for j in default_jobs() if j.name == "halt_cancels"]
    assert job.action == "halt_cancels"
    for actions in (API_ACTIONS, IN_PROCESS_ACTIONS, LOCAL_ACTIONS):
        assert "halt_cancels" in actions.names()


# ---- every log line carries the run id (REQ-PORT-CC-5) -----------------------------


class _Recorder:
    """Stands in for a module logger and keeps each line with the context
    variables the configured ``merge_contextvars`` processor would add."""

    def __init__(self, lines: list[dict]) -> None:
        self._lines = lines
        self._bound: dict = {}

    def bind(self, **kw):
        out = _Recorder(self._lines)
        out._bound = {**self._bound, **kw}
        return out

    def _line(self, event: str, **kw) -> None:
        self._lines.append(
            {**structlog.contextvars.get_contextvars(), **self._bound, **kw, "event": event}
        )

    debug = info = warning = error = exception = _line


def test_every_halt_log_line_carries_the_run_id(services, people, settings, gateway, monkeypatch):
    import stonks.app.halts as app_halts
    import stonks.execution.cancel as cancel
    import stonks.production.halts as prod_halts

    lines: list[dict] = []
    for module in (app_halts, prod_halts, cancel):
        monkeypatch.setattr(module, "_log", _Recorder(lines))
    _pending_order(settings, "b1")
    gateway.set("b1", "pending", 0.0, None)
    halts = HaltService(services.context, brokers=_lookup(gateway))
    view = halts.engage_kill(people["owner"], KillSwitchRequest(scope="global", reason="x"))
    from stonks.app.halts import ResumeRequest

    halts.resume_kill(people["owner"], view.id, ResumeRequest(reason="ok"))
    events = {line["event"] for line in lines}
    assert {"halt.tripped", "kill_switch.engaged", "cancel.done", "halt.cleared"} <= events
    assert all(line.get("run_id") for line in lines), [
        line["event"] for line in lines if not line.get("run_id")
    ]
    # one run id per action, none left behind
    runs = {line["event"]: line["run_id"] for line in lines}
    assert runs["halt.tripped"] == runs["kill_switch.engaged"] != runs["halt.cleared"]
    assert "run_id" not in structlog.contextvars.get_contextvars()
