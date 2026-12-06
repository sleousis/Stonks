"""The status board behind ``GET /api/status/components`` (P49): it answers
within its budget whatever a probe does, serves last readings with their
age, and never says anything a public page must not show."""

from __future__ import annotations

import ast
import inspect
import re
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import stonks.app.status_board.probes as probes_pkg
from stonks.app.status_board import (
    ProbeEnv,
    ProbeResult,
    StatusBoardService,
    StatusComponentView,
    overall_state,
    registered_probes,
    status_probe,
)
from stonks.app.status_board.probes import _common, assistant, data, notifications, trading
from stonks.app.status_board.registry import Probe
from stonks.config import Settings

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)  # a Wednesday


def _settings(**board: Any) -> Settings:
    s = Settings()
    s.status_board = s.status_board.model_copy(update=board)
    return s


def _probe(key: str, fn: Any, *, refresh: str = "refresh_seconds") -> Probe:
    registry: dict[str, Probe] = {}
    status_probe(
        key, name=key.title(), group="platform", order=1, refresh=refresh, registry=registry
    )(fn)
    return registry[key]


def _board(*probes: Probe, **board: Any) -> StatusBoardService:
    settings = _settings(**board)
    return StatusBoardService(SimpleNamespace(), settings=lambda: settings, probes=list(probes))


# ---- the board ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("states", "overall"),
    [
        ([], "up"),
        (["up", "off"], "up"),
        (["up", "degraded"], "degraded"),
        (["up", "unknown"], "degraded"),
        (["degraded", "down", "up"], "down"),
    ],
)
def test_overall_state(states, overall):
    assert overall_state(states) == overall


def test_a_blocked_probe_never_holds_the_answer_and_its_reading_lands_later():
    release = threading.Event()

    def slow(env: ProbeEnv) -> ProbeResult:
        release.wait(10)
        return ProbeResult("up", "Fine.")

    board = _board(
        _probe("slow", slow),
        _probe("quick", lambda env: ProbeResult("up", "Fine.")),
        response_budget_seconds=0.3,
    )
    started = time.monotonic()
    view = board.components()
    assert time.monotonic() - started < 1.0
    assert view.components["quick"].state == "up"
    slow_view = view.components["slow"]
    assert (slow_view.state, slow_view.message, slow_view.refreshing) == (
        "unknown",
        "Checking.",
        True,
    )
    assert view.overall == "degraded"

    # a second poll while it still runs starts no second check
    assert board.components().components["slow"].refreshing
    release.set()
    assert board.wait_idle(5)
    after = board.components().components["slow"]
    assert (after.state, after.refreshing) == ("up", False)
    assert after.age_seconds is not None and after.measured_at is not None


def test_a_slow_refresh_serves_the_last_reading_with_its_age():
    calls = []
    gate = threading.Event()
    gate.set()

    def probe(env: ProbeEnv) -> ProbeResult:
        calls.append(1)
        gate.wait(10)
        return ProbeResult("up", "Fine.")

    board = _board(_probe("p", probe), refresh_seconds=0, response_budget_seconds=0.2)
    assert board.components().components["p"].state == "up"
    gate.clear()
    started = time.monotonic()
    view = board.components().components["p"]
    assert time.monotonic() - started < 1.0
    assert (view.state, view.refreshing) == ("up", True)
    gate.set()
    assert board.wait_idle(5)


def test_a_failing_probe_shows_unknown_with_a_fixed_sentence():
    def broken(env: ProbeEnv) -> ProbeResult:
        raise RuntimeError("C:\\secret\\path host 10.0.0.7 failed")

    board = _board(_probe("broken", broken), _probe("ok", lambda env: ProbeResult("up", "Fine.")))
    view = board.components()
    assert board.wait_idle(5)
    view = board.components()
    assert view.components["broken"].state == "unknown"
    assert view.components["broken"].message == "The check could not run."
    assert view.components["ok"].state == "up"
    assert "secret" not in view.model_dump_json()


def test_a_fresh_reading_is_served_without_a_new_check():
    calls: list[int] = []

    def probe(env: ProbeEnv) -> ProbeResult:
        calls.append(1)
        return ProbeResult("up", "Fine.")

    board = _board(_probe("p", probe), refresh_seconds=60)
    board.components()
    board.wait_idle(5)
    board.components()
    board.components()
    assert len(calls) == 1


def test_a_probe_with_a_longer_refresh_uses_it():
    calls: list[int] = []

    def probe(env: ProbeEnv) -> ProbeResult:
        calls.append(1)
        return ProbeResult("up", "Fine.")

    board = _board(
        _probe("p", probe, refresh="backups_refresh_seconds"),
        refresh_seconds=0,
        backups_refresh_seconds=600,
    )
    board.components()
    board.wait_idle(5)
    board.components()
    assert len(calls) == 1


def test_a_reading_older_than_stale_after_is_unknown(monkeypatch):
    board = _board(
        _probe("p", lambda env: ProbeResult("up", "Fine.")),
        refresh_seconds=3600,
        stale_after_seconds=0.05,
    )
    board.components()
    board.wait_idle(5)
    time.sleep(0.1)
    view = board.components().components["p"]
    assert view.state == "unknown"
    assert "not known" in view.message


def test_nothing_is_read_before_the_first_request():
    calls: list[int] = []
    _board(_probe("p", lambda env: calls.append(1) or ProbeResult("up", "Fine.")))
    time.sleep(0.05)
    assert calls == []


def test_an_unknown_refresh_setting_is_refused():
    with pytest.raises(ValueError, match="no \\[status_board\\]"):
        status_probe("x", name="X", group="data", order=1, refresh="nope", registry={})


# ---- the registered probes ---------------------------------------------------------


def test_every_component_the_status_page_checks_is_registered():
    keys = [p.key for p in registered_probes()]
    assert keys == [
        "vendor",
        "backfill",
        "freshness",
        "lake",
        "ingest",
        "lab",
        "scheduler",
        "tick",
        "halts",
        "broker",
        "reconcile",
        "push",
        "telegram",
        "email",
        "assistant",
        "state_db",
        "backups",
    ]


def test_the_component_view_carries_only_public_fields():
    assert set(StatusComponentView.model_fields) == {
        "name",
        "group",
        "state",
        "message",
        "measured_at",
        "age_seconds",
        "refreshing",
    }


def _probe_sentences() -> list[tuple[str, ast.AST]]:
    """Every message argument of a ``ProbeResult(...)`` call, or a returned
    ``(state, message)`` tuple, in the probe modules."""
    out = []
    for path in Path(probes_pkg.__file__).parent.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and getattr(node.func, "id", None) == "ProbeResult"
                and len(node.args) == 2
            ):
                out.append((path.name, node.args[1]))
            if (
                isinstance(node, ast.Return)
                and isinstance(node.value, ast.Tuple)
                and len(node.value.elts) == 2
                and isinstance(node.value.elts[1], ast.Constant)
            ):
                out.append((path.name, node.value.elts[1]))
    return out


def test_every_probe_sentence_is_a_fixed_text_with_no_figures():
    """No f-strings or variables (nothing from the stores reaches the page),
    and no digits (no counts, quotas or ages in words)."""
    sentences = _probe_sentences()
    assert len(sentences) > 40
    for module, node in sentences:
        assert isinstance(node, ast.Constant) and isinstance(node.value, str), (
            f"{module}:{getattr(node, 'lineno', '?')} builds its sentence"
        )
        text = node.value
        assert not re.search(r"\d", text), f"{module}: {text!r} has a figure"
        assert text.endswith("."), f"{module}: {text!r}"


def test_the_board_sentences_have_no_figures_either():
    from stonks.app.status_board import service

    for text in (service.FIRST_CHECK, service.CHECK_FAILED, service.TOO_OLD):
        assert not re.search(r"\d", text)


# ---- helpers ------------------------------------------------------------------------


def test_weekday_seconds_leaves_out_the_weekend():
    friday = datetime(2026, 12, 4, 22, 0, tzinfo=UTC)
    monday = datetime(2026, 12, 7, 2, 0, tzinfo=UTC)
    assert _common.weekday_seconds(friday, monday) == 4 * 3600
    assert _common.weekday_seconds(monday, friday) == 0.0


class _State:
    def __init__(self, rows: list[dict[str, Any]] | None = None, **by_sql: list[dict[str, Any]]):
        self.rows = rows or []
        self.queries: list[str] = []

    def sql(self, query: str, params: Any = None) -> list[dict[str, Any]]:
        self.queries.append(query)
        return self.rows

    def __enter__(self) -> _State:
        return self

    def __exit__(self, *exc: Any) -> None:
        return None


def _row(status: str, minutes_ago: float, *, deferred: int = 0) -> dict[str, Any]:
    at = (NOW - timedelta(minutes=minutes_ago)).isoformat()
    return {"status": status, "deferred": deferred, "created_at": at, "updated_at": at}


def test_recent_deliveries_counts_the_last_window_and_late_pending():
    state = _State(
        [
            _row("sent", 5),
            _row("failed", 10),
            _row("dead", 20),
            _row("sent", 120),  # outside the hour
            _row("pending", 30),  # late
            _row("pending", 30, deferred=1),  # quiet hours
            _row("pending", 1),
        ]
    )
    found = _common.recent_deliveries(state, "email", now=NOW, window_hours=1, pending_minutes=10)
    assert (found.sent, found.failed, found.late) == (1, 2, 1)
    assert "LIMIT" in state.queries[0]


@pytest.mark.parametrize(
    ("sent", "failed", "late", "state"),
    [
        (0, 0, 0, "up"),
        (9, 1, 0, "up"),
        (5, 5, 0, "degraded"),
        (5, 0, 2, "degraded"),
        (0, 3, 0, "down"),
    ],
)
def test_delivery_result(sent, failed, late, state):
    got, _ = _common.delivery_result(
        _common.Deliveries(sent=sent, failed=failed, late=late), degraded_at=0.2
    )
    assert got == state


# ---- probes over fakes ---------------------------------------------------------------


def _env(services: Any, settings: Settings | None = None) -> ProbeEnv:
    return ProbeEnv(services=services, settings=settings or Settings(), now=NOW, memory={})


def _ctx(state: _State) -> SimpleNamespace:
    return SimpleNamespace(state=lambda: state)


@pytest.mark.parametrize(
    ("status", "hours_ago", "state"),
    [
        ("ok", 2, "up"),
        ("partial", 2, "degraded"),
        ("error", 2, "degraded"),
        ("ok", 30, "degraded"),
        ("ok", 60, "down"),
        ("running", 0.5, "up"),
        ("running", 3, "down"),
    ],
)
def test_tick_probe(status, hours_ago, state):
    started = (NOW - timedelta(hours=hours_ago)).isoformat()
    services = SimpleNamespace(context=_ctx(_State([{"status": status, "started_at": started}])))
    assert trading.tick(_env(services)).state == state


def test_tick_probe_before_any_tick():
    services = SimpleNamespace(context=_ctx(_State([])))
    assert trading.tick(_env(services)).state == "unknown"


def test_halts_are_degraded_never_down(monkeypatch):
    import stonks.production.halts as halts_mod

    monkeypatch.setattr(halts_mod, "halts_enabled", lambda state: True)
    monkeypatch.setattr(halts_mod, "list_halts", lambda state, on: [object()])
    services = SimpleNamespace(context=_ctx(_State()))
    result = trading.halts(_env(services))
    assert result.state == "degraded"
    monkeypatch.setattr(halts_mod, "list_halts", lambda state, on: [])
    assert trading.halts(_env(services)).state == "up"


def test_broker_is_off_with_the_simulated_broker_and_no_gateway(monkeypatch):
    import stonks.production.broker_health as bh

    monkeypatch.setattr(bh, "gateway_statuses", lambda state: [])
    services = SimpleNamespace(context=_ctx(_State()))
    assert trading.broker(_env(services)).state == "off"


@pytest.mark.parametrize(
    ("connected", "failures", "fault", "state"),
    [
        (True, 0, None, "up"),
        (False, 1, None, "degraded"),
        (False, 2, None, "down"),
        (True, 0, "x", "down"),
    ],
)
def test_broker_gateways(monkeypatch, connected, failures, fault, state):
    import stonks.production.broker_health as bh

    gw = SimpleNamespace(connected=connected, consecutive_failures=failures, fault=fault)
    monkeypatch.setattr(bh, "gateway_statuses", lambda s: [gw])
    services = SimpleNamespace(context=_ctx(_State()))
    assert trading.broker(_env(services)).state == state


@pytest.mark.parametrize(
    ("statuses", "state"),
    [([], "off"), (["clean"], "up"), (["clean", "warn"], "degraded"), (["drift"], "down")],
)
def test_reconcile(statuses, state):
    at = (NOW - timedelta(hours=1)).isoformat()
    rows = [{"portfolio_id": f"p{i}", "status": s, "taken_at": at} for i, s in enumerate(statuses)]
    services = SimpleNamespace(context=_ctx(_State(rows)))
    assert trading.reconcile(_env(services)).state == state


def _backfill_view(state: str, **extra: Any) -> SimpleNamespace:
    base = {
        "state": state,
        "summary_age_seconds": 10.0,
        "note": None,
        "last_stop": None,
        "today": SimpleNamespace(vendor_used=None, vendor_limit=None),
    }
    base.update(extra)
    return SimpleNamespace(**base)


@pytest.mark.parametrize(
    ("state", "extra", "expected"),
    [
        ("off", {}, "off"),
        ("running", {}, "up"),
        ("finished", {}, "up"),
        ("paused", {}, "degraded"),
        ("running", {"summary_age_seconds": 900.0}, "degraded"),
        ("running", {"note": "refreshing"}, "degraded"),
        ("stopped", {"last_stop": "budget"}, "degraded"),
        ("failed", {}, "down"),
    ],
)
def test_backfill_probe(state, extra, expected):
    view = _backfill_view(state, **extra)
    services = SimpleNamespace(backfill=SimpleNamespace(status=lambda: view))
    assert data.backfill(_env(services)).state == expected


class _Frame:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    def to_dict(self, orient: str) -> list[dict[str, Any]]:
        return self.rows


class _Lake(_State):
    def sql(self, query: str, params: Any = None) -> Any:  # type: ignore[override]
        self.queries.append(query)
        return _Frame(self.rows)


def _vendor_services(runs: list[str], used: int | None, limit: int | None) -> SimpleNamespace:
    at = (NOW - timedelta(minutes=5)).isoformat()
    lake = _Lake([{"status": s, "started_at": at} for s in runs])
    view = _backfill_view("running", today=SimpleNamespace(vendor_used=used, vendor_limit=limit))
    return SimpleNamespace(
        context=SimpleNamespace(lake=lambda: lake),
        backfill=SimpleNamespace(status=lambda: view),
    )


@pytest.mark.parametrize(
    ("runs", "used", "limit", "state"),
    [
        (["ok"], 10, 100, "up"),
        ([], None, None, "up"),
        (["ok"], 100, 100, "degraded"),
        (["ok"], 95, 100, "degraded"),
        (["error", "ok", "ok"], 1, 100, "degraded"),
        (["error", "error", "error"], 1, 100, "down"),
    ],
)
def test_vendor_probe(runs, used, limit, state):
    result = data.vendor(_env(_vendor_services(runs, used, limit)))
    assert result.state == state
    assert not re.search(r"\d", result.message)


@pytest.mark.parametrize(
    ("enabled", "polling", "minutes_ago", "state"),
    [
        (False, False, None, "off"),
        (True, False, None, "down"),
        (True, True, None, "unknown"),
        (True, True, 1, "up"),
        (True, True, 5, "degraded"),
        (True, True, 30, "down"),
    ],
)
def test_telegram_probe(monkeypatch, enabled, polling, minutes_ago, state):
    monkeypatch.setenv("STONKS_TELEGRAM_BOT_TOKEN", "123:abc")
    polled = None if minutes_ago is None else NOW - timedelta(minutes=minutes_ago)
    services = SimpleNamespace(
        telegram=SimpleNamespace(
            config=SimpleNamespace(enabled=enabled), polling=polling, last_poll_at=polled
        ),
        context=_ctx(_State([])),
    )
    assert notifications.telegram(_env(services)).state == state


def test_push_and_email_are_off_until_set_up():
    services = SimpleNamespace(
        notifications=SimpleNamespace(
            settings=SimpleNamespace(
                webpush=SimpleNamespace(configured=False), smtp=SimpleNamespace(configured=False)
            )
        )
    )
    assert notifications.push(_env(services)).state == "off"
    assert notifications.email(_env(services)).state == "off"


@pytest.mark.parametrize(
    ("enabled", "reachable", "state"),
    [(False, None, "off"), (True, None, "unknown"), (True, True, "up"), (True, False, "down")],
)
def test_assistant_probe(enabled, reachable, state):
    services = SimpleNamespace(
        assistant=SimpleNamespace(config=SimpleNamespace(enabled=enabled)),
        degraded=SimpleNamespace(assistant_reachable=lambda: reachable),
    )
    assert assistant.assistant(_env(services)).state == state


def test_probe_modules_read_no_lake_scan():
    """Hot reads are bounded: every probe SQL has a LIMIT or reads one row."""
    for module in (data, trading):
        for match in re.finditer(r'"(SELECT[^"]*(?:"\s*"[^"]*)*)"', inspect.getsource(module)):
            text = match.group(1)
            if "FROM" in text and "COUNT" not in text:
                assert "LIMIT" in text, text
