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
from stonks.accounts import Role, Scope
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

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)  # a Wednesday, before the New York open
#: Inside the New York session of NOW's day (14:30 to 21:00 UTC in December).
IN_SESSION = datetime(2026, 12, 9, 16, 0, tzinfo=UTC)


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


# ---- outages (REQ-UX-RESIL-8) ---------------------------------------------------


def _outage_board(states: dict[str, str], clock: Any) -> Any:
    """A board whose probes read ``states`` live; ``broker`` is for broker
    books only, ``quiet`` has no audience."""
    registry: dict[str, Probe] = {}
    audiences = {"model": "everyone", "broker": "broker_books", "quiet": None}
    for key, audience in audiences.items():

        def read(env: ProbeEnv, key: str = key) -> ProbeResult:
            return ProbeResult(states[key], "It does not answer.")  # type: ignore[arg-type]

        status_probe(
            key,
            name=key.title(),
            group="platform",
            order=1,
            audience=audience,  # type: ignore[arg-type]
            registry=registry,
        )(read)
    settings = _settings(refresh_seconds=0, response_budget_seconds=5)
    return StatusBoardService(
        SimpleNamespace(), settings=lambda: settings, probes=list(registry.values()), clock=clock
    )


ADMIN_SCOPE = Scope(user_id="usr_a", role=Role.ADMIN)


def test_outages_name_what_is_down_and_keep_the_first_time_it_was_seen():
    states = {"model": "down", "broker": "up", "quiet": "down"}
    now = [NOW]
    board = _outage_board(states, lambda: now[0])
    first = board.outages(ADMIN_SCOPE)
    assert [(o.key, o.name, o.message, o.since) for o in first.outages] == [
        ("model", "Model", "It does not answer.", NOW)
    ]
    now[0] = NOW + timedelta(minutes=9)
    assert board.outages(ADMIN_SCOPE).outages[0].since == NOW

    states["model"] = "up"
    assert board.outages(ADMIN_SCOPE).outages == []
    states["model"] = "down"
    now[0] = NOW + timedelta(minutes=20)
    assert board.outages(ADMIN_SCOPE).outages[0].since == now[0]  # a new outage


def test_a_broker_outage_is_only_for_people_who_use_a_broker(monkeypatch):
    import stonks.app.status_board.service as service_mod

    states = {"model": "up", "broker": "down", "quiet": "up"}
    board = _outage_board(states, lambda: NOW)
    board._services = SimpleNamespace(context=_ctx(_State()))
    trader = Scope(user_id="usr_t", role=Role.TRADER)
    for kinds, seen in (((), []), (("simulated",), []), (("simulated", "broker"), ["broker"])):
        books = [SimpleNamespace(kind=k) for k in kinds]
        monkeypatch.setattr(
            service_mod,
            "PortfolioRepository",
            lambda state, books=books: SimpleNamespace(list=lambda scope: books),
        )
        assert [o.key for o in board.outages(trader).outages] == seen
    assert [o.key for o in board.outages(ADMIN_SCOPE).outages] == ["broker"]
    assert board.outages(None).outages == []


def test_the_parts_the_console_names():
    audiences = {p.key: p.audience for p in registered_probes() if p.audience}
    assert audiences == {
        "vendor": "everyone",
        "lake": "everyone",
        "scheduler": "everyone",
        "broker": "broker_books",
        "assistant": "everyone",
    }


def test_the_broker_outage_says_since_when(monkeypatch):
    import stonks.production.broker_health as bh

    gateways = [
        SimpleNamespace(connected=False, consecutive_failures=9, fault=None, down_since=at)
        for at in ("2026-12-09T15:10:00+00:00", "2026-12-09T14:40:00+00:00")
    ]
    monkeypatch.setattr(bh, "gateway_statuses", lambda s: gateways)
    result = trading.broker(_env(SimpleNamespace(context=_ctx(_State())), now=IN_SESSION))
    assert result.since == datetime(2026, 12, 9, 14, 40, tzinfo=UTC)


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
        response_cache_seconds=0,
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

    board = _board(
        _probe("p", probe),
        refresh_seconds=0,
        response_budget_seconds=0.2,
        response_cache_seconds=0,
    )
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


def test_a_probe_that_fails_after_a_good_reading_never_serves_the_old_state():
    """The last run failed: its older good reading is not served as the
    state, so a broken part never shows up for the stale window."""
    fail = threading.Event()

    def flaky(env: ProbeEnv) -> ProbeResult:
        if fail.is_set():
            raise RuntimeError("lake file locked")
        return ProbeResult("up", "Fine.")

    board = _board(_probe("p", flaky), refresh_seconds=0, response_cache_seconds=0)
    board.components()
    assert board.wait_idle(5)
    assert board.components().components["p"].state == "up"
    assert board.wait_idle(5)
    fail.set()
    board.components()
    assert board.wait_idle(5)
    view = board.components().components["p"]
    assert (view.state, view.message) == ("unknown", "The check could not run.")


def test_a_probe_can_say_its_failure_means_down():
    def broken(env: ProbeEnv) -> ProbeResult:
        raise RuntimeError("cannot open")

    registry: dict[str, Probe] = {}
    status_probe(
        "store", name="Store", group="platform", order=1, on_error="down", registry=registry
    )(broken)
    board = _board(registry["store"])
    board.components()
    assert board.wait_idle(5)
    view = board.components()
    assert view.components["store"].state == "down"
    assert view.components["store"].message == "The check could not run."
    assert view.overall == "down"


def test_the_stores_are_down_when_their_check_fails():
    by_key = {p.key: p for p in registered_probes()}
    assert by_key["lake"].on_error == "down"
    assert by_key["state_db"].on_error == "down"
    assert by_key["vendor"].on_error == "unknown"


def test_the_answer_is_cached_briefly_so_many_monitors_cost_one_read():
    calls: list[int] = []

    def probe(env: ProbeEnv) -> ProbeResult:
        calls.append(1)
        return ProbeResult("up", "Fine.")

    board = _board(_probe("p", probe), refresh_seconds=0, response_cache_seconds=60)
    first = board.components()
    board.wait_idle(5)
    for _ in range(5):
        assert board.components().checked_at == first.checked_at
    assert len(calls) == 1


def test_an_answer_with_a_check_still_running_is_not_reused():
    release = threading.Event()

    def slow(env: ProbeEnv) -> ProbeResult:
        release.wait(10)
        return ProbeResult("up", "Fine.")

    board = _board(_probe("slow", slow), response_budget_seconds=0.1, response_cache_seconds=60)
    assert board.components().components["slow"].message == "Checking."
    release.set()
    assert board.wait_idle(5)
    assert board.components().components["slow"].state == "up"


def test_stale_after_must_outlast_every_refresh():
    from stonks.status_board.settings import StatusBoardConfig

    assert StatusBoardConfig().stale_after_seconds >= 1800
    with pytest.raises(ValueError, match="stale_after_seconds"):
        StatusBoardConfig(backups_refresh_seconds=900, stale_after_seconds=900)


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
        response_cache_seconds=0,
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
        "offsite_backups",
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


def test_trading_seconds_leaves_out_the_weekend():
    friday = datetime(2026, 12, 4, 22, 0, tzinfo=UTC)
    monday = datetime(2026, 12, 7, 2, 0, tzinfo=UTC)
    assert _common.trading_seconds(friday, monday, "XNYS") == 4 * 3600
    assert _common.trading_seconds(monday, friday, "XNYS") == 0.0


def test_trading_seconds_leaves_out_exchange_holidays():
    """Christmas 2026 is a Friday: Thursday's data is not late on Monday."""
    thursday = datetime(2026, 12, 24, 22, 0, tzinfo=UTC)
    monday = datetime(2026, 12, 28, 2, 0, tzinfo=UTC)
    assert _common.trading_seconds(thursday, monday, "XNYS") == 4 * 3600


def test_trading_seconds_falls_back_to_weekdays_for_an_unknown_calendar():
    friday = datetime(2026, 12, 4, 22, 0, tzinfo=UTC)
    monday = datetime(2026, 12, 7, 2, 0, tzinfo=UTC)
    assert _common.trading_seconds(friday, monday, "NOPE") == 4 * 3600


def test_late_seconds_builds_no_calendar_while_not_late(monkeypatch):
    def boom(*args: Any) -> float:
        raise AssertionError("calendar read")

    monkeypatch.setattr(_common, "trading_seconds", boom)
    start = NOW - timedelta(hours=2)
    assert _common.late_seconds(start, NOW, "XNYS", over=26 * 3600) == 2 * 3600
    monkeypatch.undo()
    thursday = datetime(2026, 12, 24, 22, 0, tzinfo=UTC)
    monday = datetime(2026, 12, 28, 2, 0, tzinfo=UTC)
    assert _common.late_seconds(thursday, monday, "XNYS", over=3600) == 4 * 3600


def test_in_session_follows_the_exchange_calendar():
    assert _common.in_session(IN_SESSION, "XNYS")
    assert not _common.in_session(NOW, "XNYS")
    assert not _common.in_session(datetime(2026, 12, 25, 16, 0, tzinfo=UTC), "XNYS")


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


def _env(services: Any, settings: Settings | None = None, *, now: datetime = NOW) -> ProbeEnv:
    return ProbeEnv(services=services, settings=settings or Settings(), now=now, memory={})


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


def test_tick_probe_before_any_tick_is_off_not_a_warning():
    services = SimpleNamespace(context=_ctx(_State([])))
    assert trading.tick(_env(services)).state == "off"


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


def test_broker_before_its_first_check_is_off_not_a_warning(monkeypatch):
    import stonks.production.broker_health as bh

    monkeypatch.setattr(bh, "gateway_statuses", lambda state: [])
    settings = Settings()
    settings.brokers = settings.brokers.model_copy(update={"kind": "ibkr"})
    services = SimpleNamespace(context=_ctx(_State()))
    assert trading.broker(_env(services, settings)).state == "off"


@pytest.mark.parametrize(
    ("connected", "failures", "fault", "in_session", "out_of_session"),
    [
        (True, 0, None, "up", "up"),
        (False, 1, None, "degraded", "degraded"),
        # the broker's nightly and weekend resets are not an outage
        (False, 2, None, "down", "degraded"),
        (True, 0, "x", "down", "degraded"),
    ],
)
def test_broker_gateways(monkeypatch, connected, failures, fault, in_session, out_of_session):
    import stonks.production.broker_health as bh

    gw = SimpleNamespace(
        connected=connected, consecutive_failures=failures, fault=fault, down_since=None
    )
    monkeypatch.setattr(bh, "gateway_statuses", lambda s: [gw])
    services = SimpleNamespace(context=_ctx(_State()))
    assert trading.broker(_env(services, now=IN_SESSION)).state == in_session
    assert trading.broker(_env(services, now=NOW)).state == out_of_session


@pytest.mark.parametrize(
    ("statuses", "in_session", "out_of_session"),
    [
        ([], "off", "off"),
        (["clean"], "up", "up"),
        (["clean", "warn"], "degraded", "degraded"),
        (["drift"], "down", "down"),
        (["fault"], "down", "degraded"),
    ],
)
def test_reconcile(statuses, in_session, out_of_session):
    at = (IN_SESSION - timedelta(hours=1)).isoformat()
    rows = [{"portfolio_id": f"p{i}", "status": s, "taken_at": at} for i, s in enumerate(statuses)]
    services = SimpleNamespace(context=_ctx(_State(rows)))
    assert trading.reconcile(_env(services, now=IN_SESSION)).state == in_session
    assert trading.reconcile(_env(services, now=NOW)).state == out_of_session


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
        # pausing and waiting for tomorrow's allowance are normal
        ("paused", {}, "up"),
        ("pausing", {}, "up"),
        ("stopped", {"last_stop": "budget"}, "up"),
        ("stopped", {"last_stop": "cap"}, "up"),
        ("stopped", {"last_stop": "stopped"}, "up"),
        ("running", {"summary_age_seconds": 900.0}, "degraded"),
        ("running", {"note": "refreshing"}, "degraded"),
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


OUTAGE = "ConnectionError: HTTPSConnectionPool: Max retries exceeded"
NO_SYMBOL = "EodhdUnknownSymbolError: 404 no such ticker"
QUOTA = "EodhdQuotaExceededError: HTTP 402 daily limit"


def _vendor_services(
    runs: list[tuple[str, str | None]], used: int | None, limit: int | None
) -> SimpleNamespace:
    at = (NOW - timedelta(minutes=5)).isoformat()
    lake = _Lake([{"status": s, "started_at": at, "error": e} for s, e in runs])
    view = _backfill_view("running", today=SimpleNamespace(vendor_used=used, vendor_limit=limit))
    return SimpleNamespace(
        context=SimpleNamespace(lake=lambda: lake),
        backfill=SimpleNamespace(status=lambda: view),
        lake=lake,
    )


@pytest.mark.parametrize(
    ("runs", "used", "limit", "state"),
    [
        ([("ok", None)], 10, 100, "up"),
        ([], None, None, "up"),
        ([("ok", None)], 100, 100, "degraded"),
        # the backfill spends the allowance on purpose every day
        ([("ok", None)], 95, 100, "up"),
        ([("error", OUTAGE), ("ok", None), ("ok", None)], 1, 100, "degraded"),
        ([("error", OUTAGE)] * 3, 1, 100, "down"),
        # a delisted ticker or a used-up allowance is not the vendor failing
        ([("error", NO_SYMBOL)] * 3, 1, 100, "up"),
        ([("error", QUOTA)] * 3, 1, 100, "up"),
        # once the allowance is used up, that is the state, not an outage
        ([("error", OUTAGE)] * 3, 100, 100, "degraded"),
    ],
)
def test_vendor_probe(runs, used, limit, state):
    result = data.vendor(_env(_vendor_services(runs, used, limit)))
    assert result.state == state
    assert not re.search(r"\d", result.message)


def test_vendor_probe_reads_only_the_vendor_runs():
    services = _vendor_services([], None, None)
    data.vendor(_env(services))
    assert "source = ?" in services.lake.queries[0]


@pytest.mark.parametrize(
    ("checks", "state"),
    [
        ([], "off"),
        ([("freshness:A", True), ("freshness:B", True)], "up"),
        ([("freshness:A", True), ("freshness:B", False)], "degraded"),
        ([("freshness:A", False)], "down"),
        # the freshness check itself crashed: not "no universe"
        ([("freshness", False)], "unknown"),
    ],
)
def test_freshness_probe(checks, state):
    report = SimpleNamespace(
        checks=[SimpleNamespace(name=n, ok=ok) for n, ok in checks]
        + [SimpleNamespace(name="disk", ok=True)]
    )
    services = SimpleNamespace(operations=SimpleNamespace(health_report=lambda: report))
    assert data.freshness(_env(services)).state == state


def _schedule(*actions: str) -> SimpleNamespace:
    def overview(limit: int = 50) -> SimpleNamespace:
        # The full schedule works out every next fire time (exchange
        # calendars): the ingest and backups probes only ask whether a job
        # runs here, so a status poll never pays for the whole page.
        raise AssertionError("the probe built the whole schedule")

    return SimpleNamespace(overview=overview, runs_here=lambda action: action in actions)


def _ingest_services(runs: list[tuple[str, float]], *, scheduled: bool = True) -> SimpleNamespace:
    rows = [{"status": st, "started_at": (NOW - timedelta(hours=h)).isoformat()} for st, h in runs]
    state = _State(rows)
    return SimpleNamespace(
        context=_ctx(state),
        schedule=_schedule("ingest_prices") if scheduled else _schedule(),
        state=state,
    )


@pytest.mark.parametrize(
    ("runs", "state"),
    [
        ([("succeeded", 2)], "up"),
        ([("running", 0.1), ("succeeded", 20)], "up"),
        ([("failed", 1), ("succeeded", 20)], "degraded"),
        ([("succeeded", 30)], "degraded"),
        ([("succeeded", 60)], "down"),
        ([("failed", 1)], "down"),
        ([], "off"),
    ],
)
def test_ingest_probe_reads_the_scheduled_daily_job(runs, state):
    services = _ingest_services(runs)
    assert data.ingest(_env(services)).state == state
    assert "scheduled_runs" in services.state.queries[0]
    assert "ingest_prices" in services.state.queries[0]


def test_ingest_probe_is_off_when_the_daily_job_is_not_scheduled():
    assert data.ingest(_env(_ingest_services([], scheduled=False))).state == "off"


def test_backups_before_the_first_one_are_degraded_not_down(monkeypatch):
    import stonks.ops.backup as backup_mod
    from stonks.app.status_board.probes import platform

    target = SimpleNamespace(list=list)
    monkeypatch.setattr(backup_mod, "configured_target", lambda settings: target)
    services = SimpleNamespace(schedule=_schedule("backup"))
    assert platform.backups(_env(services)).state == "degraded"
    old = SimpleNamespace(created_at=(NOW - timedelta(days=5)).isoformat())
    target.list = lambda: [old]
    assert platform.backups(_env(services)).state == "down"


@pytest.mark.parametrize(
    ("hours_ago", "error", "state"),
    [
        (None, None, "degraded"),
        (3, None, "up"),
        (3, "bucket down", "degraded"),
        (30, None, "degraded"),
        (50, None, "down"),
    ],
)
def test_offsite_backups_probe(monkeypatch, hours_ago, error, state):
    import stonks.ops.offsite.service as offsite
    from stonks.app.status_board.probes import platform
    from stonks.ops.config import OffsiteConfig

    newest = None if hours_ago is None else (NOW - timedelta(hours=hours_ago)).isoformat()
    status = offsite.OffsiteStatus(newest_created_at=newest, last_error=error)
    monkeypatch.setattr(offsite, "read_status", lambda settings: status)
    settings = Settings()
    settings.backup = settings.backup.model_copy(
        update={"offsite": OffsiteConfig(enabled=True, store="folder", path=Path("b"))}
    )
    assert platform.offsite_backups(_env(SimpleNamespace(), settings)).state == state


def test_offsite_backups_probe_is_off_until_set_up():
    from stonks.app.status_board.probes import platform

    assert platform.offsite_backups(_env(SimpleNamespace())).state == "off"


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
