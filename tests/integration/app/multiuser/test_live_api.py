"""A live portfolio's allocation and account profile over the API (roadmap
19.6, 19.7): your own portfolios only, changes need a fresh second factor
and are audited."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from stonks.accounts import PortfolioRepository, Scope
from stonks.store.state import SqliteState
from tests.integration.app.stepup import allow_step_up
from tests.paper_seed import seed_paper_days


def _portfolio(settings, person: dict, name: str) -> str:
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=person["id"], role=person["role"])
        return PortfolioRepository(state).create(scope, name=name, kind="broker").id


def test_allocation_starts_empty_and_needs_a_step_up(app, client, settings, people):
    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"], "Live")
    url = f"/api/portfolios/{pid}/live/allocation"
    got = client.get(url, headers=alice)
    assert got.status_code == 200 and got.json()["amount"] is None
    body = {"amount": 2500, "currency": "usd", "reason": "first slice"}
    refused = client.put(url, json=body, headers=alice)
    assert refused.status_code == 403 and refused.json()["code"] == "step_up_required"

    allow_step_up(app)
    ok = client.put(url, json=body, headers=alice)
    assert ok.status_code == 200, ok.text
    view = ok.json()
    assert (view["amount"], view["currency"], view["updated_by"]) == (
        2500.0,
        "USD",
        f"user:{people['alice']['id']}",
    )
    assert client.put(url, json={**body, "amount": -1}, headers=alice).status_code == 422
    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT actor FROM audit_log WHERE action = 'live.allocation_set'")
    assert [r["actor"] for r in rows] == [f"user:{people['alice']['id']}"]


def test_another_persons_portfolio_reads_as_missing(app, client, settings, people):
    pid = _portfolio(settings, people["alice"], "Live")
    allow_step_up(app)
    for who in ("bob", "ada"):
        headers = people[who]["headers"]
        assert (
            client.get(f"/api/portfolios/{pid}/live/allocation", headers=headers).status_code == 404
        )
        put = client.put(
            f"/api/portfolios/{pid}/live/allocation",
            json={"amount": 1, "currency": "USD", "reason": "x"},
            headers=headers,
        )
        assert put.status_code == 404
    viewer = client.put(
        f"/api/portfolios/{pid}/live/allocation",
        json={"amount": 1, "currency": "USD", "reason": "x"},
        headers=people["vic"]["headers"],
    )
    assert viewer.status_code == 403


def test_account_profile_round_trip(app, client, settings, people):
    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"], "Live")
    url = f"/api/portfolios/{pid}/live/account-profile"
    # None saved yet is an answer, not a failure; somebody else's portfolio is one.
    unset = client.get(url, headers=alice)
    assert (unset.status_code, unset.json()) == (200, None)
    assert client.get(url, headers=people["bob"]["headers"]).status_code == 404
    allow_step_up(app)
    short_on_cash = {"jurisdiction": "us", "account_type": "cash", "allow_short": True}
    assert client.put(url, json=short_on_cash, headers=alice).status_code == 422
    ok = client.put(url, json={"jurisdiction": "uk", "base_currency": "gbp"}, headers=alice)
    assert ok.status_code == 200, ok.text
    assert ok.json() == {
        "portfolio_id": pid,
        "jurisdiction": "uk",
        "account_type": "cash",
        "client_class": "retail",
        "base_currency": "GBP",
        "fx_policy": "refuse",
        "wash_sale_mode": "warn",
        "allow_short": False,
        # nobody asked the broker which day trading rule it applies yet
        "day_trading_rule": None,
        "day_trading_confirmed_on": None,
    }
    assert client.get(url, headers=alice).json()["jurisdiction"] == "uk"


def _link(settings, pid: str, provider: str) -> None:
    """The portfolio mirrors an account at ``provider``."""
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO broker_connections (id, user_id, provider, status, created_at,"
            " updated_at) SELECT ?, owner_id, ?, 'active', 'x', 'x' FROM portfolios WHERE id = ?",
            [f"con_{pid}", provider, pid],
        )
        state.execute(
            "UPDATE portfolios SET broker_connection_id = ?, external_account_id = 'acc-1'"
            " WHERE id = ?",
            [f"con_{pid}", pid],
        )


def _rules_on(settings) -> None:
    from stonks.production.rules._account_settings import AccountRulesSettings
    from stonks.production.rules._stop_settings import ProtectiveStopSettings
    from stonks.production.rules.capital_ramp import CapitalRampSettings
    from stonks.production.rules.settings import RuleSettings

    rules = RuleSettings(
        capital_ramp=CapitalRampSettings(enabled=True),
        account_rules=AccountRulesSettings(enabled=True),
        protective_stops=ProtectiveStopSettings(enabled=True, atr_multiple=2.5),
    )
    settings.production.risk = settings.production.risk.model_copy(update={"rules": rules})


def test_live_rules_show_what_is_on_and_what_applies(app, client, settings, people):
    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"], "Live")
    _rules_on(settings)
    got = client.get(f"/api/portfolios/{pid}/live/rules", headers=alice)
    assert got.status_code == 200, got.text
    view = got.json()
    on = {r["name"]: r["on"] for r in view["safeguards"]}
    assert on == {
        "capital_ramp": True,
        # REQ-PORT-PRE-4: the live caps ship finite, so they are on.
        "live_notional_caps": True,
        # REQ-EXEC-SAFE-11: the share cap has a default and is always on.
        "live_share_caps": True,
        "price_band": True,
        "account_rules": True,
        # REQ-EXEC-SAFE-13: the opening order cap ships finite too.
        "max_orders_per_run": True,
        "stop_cooldown": False,
        "stop_guard": False,
        "losing_lock": False,
        "protective_stops": True,
    }
    stops = next(r for r in view["safeguards"] if r["name"] == "protective_stops")
    assert stops["settings"]["atr_multiple"] == 2.5
    assert view["account_rules_on"] is True and view["profile_set"] is False
    assert not any(r["applies"] for r in view["account_rules"])

    allow_step_up(app)
    profile = {"jurisdiction": "us", "account_type": "cash"}
    put = client.put(f"/api/portfolios/{pid}/live/account-profile", json=profile, headers=alice)
    assert put.status_code == 200
    view = client.get(f"/api/portfolios/{pid}/live/rules", headers=alice).json()
    applies = {r["name"] for r in view["account_rules"] if r["applies"]}
    assert view["profile_set"] is True
    assert {"settled_cash", "wash_sale", "reg_sho", "restricted"} <= applies
    assert not applies & {"buying_power", "pdt", "priips_kid", "short_disclosure"}


def test_live_rules_of_another_person_read_as_missing(client, settings, people):
    pid = _portfolio(settings, people["alice"], "Live")
    for who in ("bob", "ada"):
        got = client.get(f"/api/portfolios/{pid}/live/rules", headers=people[who]["headers"])
        assert got.status_code == 404


def _gateways(settings, portfolios: list[str]) -> None:
    from stonks.execution.brokers.ibkr.settings import IbkrBrokerConfig

    settings.brokers.ibkr = IbkrBrokerConfig.model_validate(
        {
            "gateways": {
                "live": {
                    "host": "ibkr-live",
                    "port": 4003,
                    "mode": "live",
                    "portfolios": portfolios,
                },
                "paper": {"host": "ibkr-paper", "port": 4004, "mode": "paper"},
            }
        }
    )


def test_gateway_health_shows_your_paused_books_only(client, settings, people):
    mine = _portfolio(settings, people["alice"], "Alice live")
    theirs = _portfolio(settings, people["bob"], "Bob live")
    _gateways(settings, [mine, theirs])
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO broker_gateway_status (gateway, mode, connected, last_check_at,"
            " last_ok_at, down_since, consecutive_failures, detail, paused_at)"
            " VALUES ('live', 'live', 0, '2026-09-27T14:00:00+00:00',"
            " '2026-09-25T14:00:00+00:00', '2026-09-25T14:05:00+00:00', 12,"
            " 'ConnectionRefusedError', '2026-09-27T14:00:00+00:00')"
        )
        for sid, pid in (("sub_a", mine), ("sub_b", theirs)):
            state.execute(
                "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode,"
                " paused_reason, created_at, updated_at)"
                " SELECT ?, owner_id, 'bah_active', id, 'auto', 'broker error: gateway down',"
                " '2026-09-01', '2026-09-01' FROM portfolios WHERE id = ?",
                [sid, pid],
            )
    got = client.get("/api/brokers/gateways", headers=people["alice"]["headers"])
    assert got.status_code == 200, got.text
    view = got.json()
    assert view["configured"] is True
    # a trader sees only their own portfolio's link (REQ-EXEC-OPS-8)
    assert view["gateways"] == []
    [book] = view["portfolios"]
    assert (book["portfolio_id"], book["status"]) == (mine, "unavailable")
    assert book["unavailable_since"] == "2026-09-25T14:05:00+00:00"
    assert [b["subscription_id"] for b in book["paused_books"]] == ["sub_a"]
    assert "ConnectionRefusedError" not in got.text and "Bob live" not in got.text

    ada = client.get("/api/brokers/gateways", headers=people["ada"]["headers"]).json()
    assert ada["portfolios"] == []
    live, paper = ada["gateways"]
    assert (live["gateway"], live["connected"], live["checked"]) == ("live", False, True)
    assert live["last_ok_at"] == "2026-09-25T14:00:00+00:00"
    assert (live["logged_in"], live["account_matches"]) == (None, None)
    reauth = datetime.fromisoformat(live["next_reauth_at"]).astimezone(ZoneInfo("America/New_York"))
    assert (reauth.weekday(), reauth.hour) == (6, 18) and reauth > datetime.now(UTC)
    assert live["your_portfolios"] == [] and live["paused_books"] == []
    assert live["paused_elsewhere"] == 2
    assert (paper["gateway"], paper["checked"], paper["connected"]) == ("paper", False, False)


@pytest.mark.parametrize(
    ("connected", "fault", "logged_in", "matches"),
    [(1, None, True, True), (0, "login_refused", False, None), (0, "wrong_account", True, False)],
)
def test_an_admin_sees_the_login_and_the_account(
    client, settings, people, connected, fault, logged_in, matches
):
    _gateways(settings, [])
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO broker_gateway_status (gateway, mode, connected, last_check_at,"
            " consecutive_failures, fault) VALUES ('live', 'live', ?, '2026-09-27T14:00:00+00:00',"
            " 0, ?)",
            [connected, fault],
        )
    view = client.get("/api/brokers/gateways", headers=people["ada"]["headers"]).json()
    live = view["gateways"][0]
    assert (live["logged_in"], live["account_matches"]) == (logged_in, matches)


def test_gateway_health_is_empty_without_gateways(client, people):
    got = client.get("/api/brokers/gateways", headers=people["vic"]["headers"])
    assert got.status_code == 200
    assert got.json() == {"configured": False, "gateways": [], "portfolios": []}


# ---- stages, gates and the preview (19.9) --------------------------------------------


def _move(settings, pid: str, *stages: str) -> None:
    from stonks.production.live.stages import change_stage

    with SqliteState(settings.state.path) as state:
        for stage in ("gateway_readonly", *stages):
            change_stage(
                state, pid, stage, actor="t", reason="setup",
                gate_report={"target": stage, "passed": True},
            )  # fmt: skip


def _ready_for_broker_paper(settings, pid: str) -> None:
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode,"
            " created_at, updated_at)"
            " SELECT 'sub_live', owner_id, 'bah_active', id, 'paper', 'x', 'x'"
            " FROM portfolios WHERE id = ?",
            [pid],
        )
        seed_paper_days(state, "sub_live", 20, pid)


def test_stage_starts_in_sim_paper_and_promotion_needs_a_step_up(app, client, settings, people):
    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"], "Live")
    got = client.get(f"/api/portfolios/{pid}/live/stage", headers=alice)
    assert got.status_code == 200, got.text
    view = got.json()
    assert (view["stage"], view["next_stage"], view["real_money"]) == (
        "sim_paper",
        "gateway_readonly",
        False,
    )
    assert view["history"] == [] and view["days"] == []
    url = f"/api/portfolios/{pid}/live/stage/promote"
    body = {"to_stage": "gateway_readonly", "reason": "soak", "confirm": "gateway_readonly"}
    refused = client.post(url, json=body, headers=alice)
    assert refused.status_code == 403 and refused.json()["code"] == "step_up_required"

    allow_step_up(app)
    report = client.get(f"/api/portfolios/{pid}/live/gate-report", headers=alice).json()
    assert report["target"] == "gateway_readonly" and report["passed"] is False
    failed = client.post(url, json=body, headers=alice)
    assert failed.status_code == 409 and "paper_days" in failed.json()["detail"]
    wrong = client.post(url, json={**body, "confirm": "yes"}, headers=alice)
    assert wrong.status_code == 422

    _ready_for_broker_paper(settings, pid)
    ok = client.post(url, json=body, headers=alice)
    assert ok.status_code == 200, ok.text
    view = ok.json()
    assert view["stage"] == "gateway_readonly"
    [change] = view["history"]
    assert change["actor"].startswith("user:")
    assert change["actor_name"] and "usr_" not in change["actor_name"]
    assert change["direction"] == "promote" and change["gate_report"]["passed"] is True
    skip = {"to_stage": "live_scale", "reason": "x", "confirm": "live_scale"}
    assert client.post(url, json=skip, headers=alice).status_code == 409


def test_a_promotion_replays_recent_sessions_first(app, client, settings, people):
    """Roadmap 23.15: the gate replays the book's strategies. No decision
    blocks, an unknown universe only shows."""
    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"], "Live")
    _ready_for_broker_paper(settings, pid)
    allow_step_up(app)
    report_url = f"/api/portfolios/{pid}/live/gate-report"

    def replay():
        checks = client.get(report_url, headers=alice).json()["checks"]
        return next(c for c in checks if c["name"] == "recent_replay")

    assert replay()["passed"] is None  # no universe configured
    settings.production.universe = ["UP.US"]
    ok = replay()
    assert ok["passed"] is True and ok["value"]["strategies"][0]["decisions"] > 0
    settings.production.universe = ["DOWN.US"]  # BuyAndHold on UP.US has no view here
    blocked = replay()
    assert blocked["passed"] is False and "no decision" in blocked["detail"]
    body = {"to_stage": "gateway_readonly", "reason": "soak", "confirm": "gateway_readonly"}
    refused = client.post(f"/api/portfolios/{pid}/live/stage/promote", json=body, headers=alice)
    assert refused.status_code == 409 and "recent_replay" in refused.json()["detail"]


def test_the_cards_of_the_page_share_one_replay_and_a_promotion_runs_its_own(
    app, client, settings, people, monkeypatch
):
    from stonks.app import replay as replay_module

    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"], "Live")
    _ready_for_broker_paper(settings, pid)
    allow_step_up(app)
    settings.production.universe = ["UP.US"]
    runs = []
    real = replay_module.replay_check
    monkeypatch.setattr(
        replay_module, "replay_check", lambda *a, **kw: runs.append(1) or real(*a, **kw)
    )
    live = f"/api/portfolios/{pid}/live"
    for url in (f"{live}/gate-report", f"{live}/path", f"{live}/gate-report"):
        assert client.get(url, headers=alice).status_code == 200
    assert len(runs) == 1
    with SqliteState(settings.state.path) as state:  # a retrained model is another strategy
        state.execute("UPDATE strategies SET updated_at = 'later' WHERE id = 'bah_active'")
    client.get(f"{live}/gate-report", headers=alice)
    assert len(runs) == 2
    body = {"to_stage": "gateway_readonly", "reason": "soak", "confirm": "gateway_readonly"}
    client.post(f"{live}/stage/promote", json=body, headers=alice)
    assert len(runs) == 3


def test_demotion_needs_no_step_up_and_only_goes_down(client, settings, people):
    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"], "Live")
    url = f"/api/portfolios/{pid}/live/stage/demote"
    same = client.post(url, json={"to_stage": "sim_paper", "reason": "x"}, headers=alice)
    assert same.status_code == 409
    _move(settings, pid, "broker_paper", "live_small")
    ok = client.post(url, json={"to_stage": "sim_paper", "reason": "bad week"}, headers=alice)
    assert ok.status_code == 200, ok.text
    assert ok.json()["stage"] == "sim_paper"
    assert ok.json()["history"][0]["direction"] == "demote"
    viewer = client.post(
        url, json={"to_stage": "sim_paper", "reason": "x"}, headers=people["vic"]["headers"]
    )
    assert viewer.status_code == 403
    other = client.get(f"/api/portfolios/{pid}/live/stage", headers=people["bob"]["headers"])
    assert other.status_code == 404


def test_the_account_profile_is_locked_while_trading_real_money(app, client, settings, people):
    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"], "Live")
    allow_step_up(app)
    url = f"/api/portfolios/{pid}/live/account-profile"
    assert client.put(url, json={"jurisdiction": "us"}, headers=alice).status_code == 200
    _move(settings, pid, "broker_paper", "live_small")
    locked = client.put(url, json={"jurisdiction": "uk"}, headers=alice)
    assert locked.status_code == 409 and "locked" in locked.json()["detail"]


def test_a_portfolio_without_a_live_book_has_nothing_to_preview(client, settings, people):
    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"], "Live")
    got = client.post(f"/api/portfolios/{pid}/live/preview", headers=alice)
    assert got.status_code == 422 and "no live book" in got.json()["detail"]
    viewer = client.post(f"/api/portfolios/{pid}/live/preview", headers=people["vic"]["headers"])
    assert viewer.status_code == 403


def test_a_silent_broker_ends_the_preview_with_503_naming_it(client, settings, people, monkeypatch):
    """REQ-API-ERR-12: every broker call of the preview runs within the
    request's deadline; a silent broker is 503 naming the provider."""
    import threading

    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"], "Live")
    settings.api.upstream_timeout_seconds = 0.2
    settings.production.universe = ["UP.US"]
    hang = threading.Event()
    seen: dict = {}

    def fake_preview(*args, deadline, **kwargs):
        seen["deadline"] = deadline
        return deadline(lambda: hang.wait(5))

    monkeypatch.setattr("stonks.app.live.live_book", lambda plan, portfolio_id: None)
    monkeypatch.setattr("stonks.app.live.run_preview", fake_preview)
    try:
        got = client.post(f"/api/portfolios/{pid}/live/preview", headers=alice)
    finally:
        hang.set()
    assert got.status_code == 503, got.text
    body = got.json()
    assert body["code"] == "upstream_unavailable"
    assert body["provider"] == settings.brokers.kind
    assert "did not answer in time" in body["detail"]


def test_the_path_to_real_money_lists_every_gate_in_order(client, settings, people):
    """REQ-UX-MONEY-13, REQ-EXEC-STAGE-12: one ordered view, each item with
    its state and the one action that clears it, your portfolios only."""
    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"], "Live")
    got = client.get(f"/api/portfolios/{pid}/live/path", headers=alice)
    assert got.status_code == 200, got.text
    view = got.json()
    keys = [i["key"] for i in view["items"]]
    assert keys[:5] == ["paper_days", "recent_replay", "go_live", "broker", "account_checks"]
    assert keys[-1] == "stage_live_small"
    assert view["stage"] == "sim_paper" and view["ready"] is False
    first = view["items"][0]
    assert first["state"] == "todo" and first["action"] and first["place"] == "strategies"
    assert view["next_key"] == "paper_days"
    broker = next(i for i in view["items"] if i["key"] == "broker")
    assert broker["state"] == "done"  # a broker portfolio
    assert (
        client.get(f"/api/portfolios/{pid}/live/path", headers=people["bob"]["headers"]).status_code
        == 404
    )


def test_broker_paper_warns_about_vwap_and_the_report_lists_paper_limits(client, settings, people):
    """REQ-EXEC-ALGO-9, REQ-EXEC-STAGE-10."""
    from datetime import UTC, datetime

    from stonks.execution.algos.settings import set_setting

    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"], "Live")
    with SqliteState(settings.state.path) as state:
        set_setting(state, pid, "vwap", actor="t", now=datetime(2026, 9, 1, tzinfo=UTC))
    _move(settings, pid, "broker_paper")
    stage = client.get(f"/api/portfolios/{pid}/live/stage", headers=alice).json()
    (warning,) = stage["warnings"]
    assert "VWAP" in warning
    report = client.get(f"/api/portfolios/{pid}/live/gate-report", headers=alice).json()
    assert any("top of book" in n for n in report["notes"])
    algos = next(c for c in report["checks"] if c["name"] == "algos_in_paper")
    assert algos["passed"] is None and "not exercised" in algos["detail"]
    # the stage change keeps the report it passed, for its history link (REQ-EXEC-STAGE-13)
    assert stage["history"][0]["gate_report"] == {"target": "broker_paper", "passed": True}


# ---- the preview kept with a promotion (REQ-EXEC-STAGE-9) -----------------------------


def _promote(client, pid: str, headers) -> dict:
    body = {"to_stage": "gateway_readonly", "reason": "soak", "confirm": "gateway_readonly"}
    done = client.post(f"/api/portfolios/{pid}/live/stage/promote", json=body, headers=headers)
    assert done.status_code == 200, done.text
    [change] = done.json()["history"]
    return change


def _preview_view(pid: str):
    from stonks.app.live import LivePreviewView

    return LivePreviewView.model_validate(
        {
            "portfolio_id": pid, "as_of": "2026-09-28", "stage": "sim_paper", "status": "ok",
            "reason": None, "adjustments": [], "account": None, "allocation": 1000.0,
            "what_if_available": False, "transmitted": False, "notes": [],
            "mode": "paper", "live": False, "stamp": "PAPER",
            "orders": [
                {
                    "client_id": "c1", "ticker": "UP.US", "side": "buy", "quantity": 2.0,
                    "order_type": "market", "limit_price": None, "time_in_force": None,
                    "position_effect": "open", "strategy_id": "bah_active", "notional": 300.0,
                    "what_if": None, "what_if_error": None, "adjustments": [],
                }
            ],
        }
    )  # fmt: skip


def test_a_promotion_keeps_the_order_preview_of_that_moment(
    app, client, settings, people, monkeypatch
):
    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"], "Live")
    _ready_for_broker_paper(settings, pid)
    allow_step_up(app)
    monkeypatch.setattr(
        "stonks.app.live.LiveService.preview", lambda self, principal, p: _preview_view(p)
    )
    change = _promote(client, pid, alice)
    kept = change["preview"]
    assert kept["available"] is True and kept["taken_at"]
    assert [o["ticker"] for o in kept["preview"]["orders"]] == ["UP.US"]
    # the stored, append-only gate report embeds it
    with SqliteState(settings.state.path) as state:
        [row] = state.sql("SELECT gate_report_json FROM live_stage_changes")
    stored = json.loads(row["gate_report_json"])
    assert stored["passed"] is True and stored["preview"]["preview"]["portfolio_id"] == pid


def test_a_preview_that_cannot_run_never_blocks_a_promotion(
    app, client, settings, people, monkeypatch
):
    alice = people["alice"]["headers"]
    allow_step_up(app)
    pid = _portfolio(settings, people["alice"], "Live")
    _ready_for_broker_paper(settings, pid)
    change = _promote(client, pid, alice)  # a paper follow: no live book yet
    assert change["preview"]["available"] is False
    assert "no live book" in change["preview"]["reason"]

    def down(self, principal, portfolio_id):
        raise ConnectionError("10.0.0.7 refused")

    client.post(
        f"/api/portfolios/{pid}/live/stage/demote",
        json={"to_stage": "sim_paper", "reason": "again"},
        headers=alice,
    )
    monkeypatch.setattr("stonks.app.live.LiveService.preview", down)
    body = {"to_stage": "gateway_readonly", "reason": "soak", "confirm": "gateway_readonly"}
    done = client.post(f"/api/portfolios/{pid}/live/stage/promote", json=body, headers=alice)
    assert done.status_code == 200, done.text
    newest, demoted, _ = done.json()["history"]
    assert newest["preview"]["reason"] == "the order preview could not run"
    assert demoted["preview"] is None


def test_a_kept_preview_of_another_shape_reads_as_none():
    from stonks.app.live import _kept_preview

    assert _kept_preview(None) is None
    assert _kept_preview({"passed": True}) is None
    assert _kept_preview({"preview": {"orders": 3}}) is None


def test_the_owner_chooses_stops_or_accepts_the_risk(app, client, settings, people):
    """REQ-EXEC-DOWN-2 (owner decision EXEC12)."""
    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"], "Live")
    _link(settings, pid, "ibkr")  # a broker that holds stops
    _move(settings, pid, "broker_paper")
    url = f"/api/portfolios/{pid}/live/stops"

    def gate():
        report = client.get(f"/api/portfolios/{pid}/live/gate-report", headers=alice).json()
        return next(c for c in report["checks"] if c["name"] == "protective_stops")

    view = client.get(url, headers=alice).json()
    assert (view["stops_on"], view["accepted_at"], view["unprotected"]) == (False, None, [])
    assert gate()["passed"] is False
    accept = {"choice": "accept_risk", "confirm": view["accept_phrase"]}
    refused = client.put(url, json=accept, headers=alice)
    assert refused.status_code == 403 and refused.json()["code"] == "step_up_required"
    assert client.get(url, headers=people["bob"]["headers"]).status_code == 404

    allow_step_up(app)
    assert client.put(url, json={**accept, "confirm": "ok"}, headers=alice).status_code == 422
    assert client.put(url, json=accept, headers=people["bob"]["headers"]).status_code == 404
    ok = client.put(url, json=accept, headers=alice)
    assert ok.status_code == 200, ok.text
    assert ok.json()["accepted_at"] and gate()["value"] == "risk_accepted"
    on = client.put(url, json={"choice": "stops_on"}, headers=alice).json()
    assert on["stops_on"] is True and on["accepted_at"] is None
    assert gate()["value"] == "on"


def test_no_risk_to_accept_where_stops_are_on_for_everyone(app, client, settings, people):
    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"], "Live")
    _rules_on(settings)
    allow_step_up(app)
    url = f"/api/portfolios/{pid}/live/stops"
    view = client.get(url, headers=alice).json()
    assert view["stops_on"] is True and view["stops_required"] is True
    body = {"choice": "accept_risk", "confirm": view["accept_phrase"]}
    assert client.put(url, json=body, headers=alice).status_code == 409


def test_real_money_positions_without_a_stop_show_their_share(client, settings, people):
    """REQ-EXEC-DOWN-3: each position, its share of equity and the reason."""
    alice = people["alice"]["headers"]
    pid = _portfolio(settings, people["alice"], "Live")
    at = "2026-03-17T14:30:00+00:00"
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, state,"
            " portfolio_id, created_at, updated_at) VALUES ('e1', 'UP.US', 'buy', 10, 'market',"
            " 'filled', 'filled', ?, ?, ?)",
            [pid, at, at],
        )
        state.execute(
            "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
            " portfolio_id) VALUES ('e1', 'UP.US', 10, 100, 0, ?, ?)",
            [at, pid],
        )
        state.execute(
            "INSERT INTO portfolio_snapshots (taken_at, cash, positions_json, total_value, as_of,"
            " portfolio_id) VALUES ('2026-03-17T21:00:00+00:00', 1000, ?, 5000, '2026-03-17', ?)",
            [json.dumps({"UP.US": 10, "DOWN.US": 5}), pid],
        )
    url = f"/api/portfolios/{pid}/live/stops"
    assert client.get(url, headers=alice).json()["unprotected"] == []  # paper: nothing to list
    _move(settings, pid, "broker_paper", "live_small")
    view = client.get(url, headers=alice).json()
    assert view["real_money"] is True
    rows = {r["ticker"]: r for r in view["unprotected"]}
    assert (rows["UP.US"]["holder"], rows["UP.US"]["reason"]) == ("strategy", "stops_off")
    assert (rows["DOWN.US"]["holder"], rows["DOWN.US"]["reason"]) == ("outside", "outside")
    assert all(0 < r["share_of_portfolio"] < 1 for r in rows.values())


# ---- an exchange with no test account (REQ-LEAD-COIN-18) -----------------------------


class _Venue:
    """The exchange behind a practice portfolio."""

    currency = "EUR"

    def __init__(self) -> None:
        self.checked: list[str] = []

    def market_terms(self, ticker):
        from stonks.execution.brokers.practice import MarketTerms

        return MarketTerms(0.0001, 0.00000001, 0.5, 0.1, 0.004, 0.008)

    def quotes(self, tickers):
        from stonks.execution.brokers.base import Quote

        return {
            t: Quote(t, 50_000.0, 49_999.0, 50_001.0, datetime.now(UTC), False) for t in tickers
        }

    def check_rules(self, order):
        return None

    def check_order(self, order):
        self.checked.append(order.order_type)

    def close(self):
        return None


def _practice_portfolio(settings, person) -> str:
    from stonks.production.live.stages import change_stage

    pid = _portfolio(settings, person, "Coins")
    _link(settings, pid, "kraken")
    with SqliteState(settings.state.path) as state:
        for stage in ("gateway_readonly", "exchange_practice"):
            change_stage(state, pid, stage, actor="u", reason="r", test_account=False,
                         gate_report={"target": stage, "passed": True})  # fmt: skip
    return pid


def test_order_types_are_checked_at_the_practice_stage_only(
    app, client, settings, people, monkeypatch
):
    from stonks.core.clock import SYSTEM_CLOCK
    from stonks.execution.brokers.practice import PracticeBroker, open_practice_book

    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    pid = _practice_portfolio(settings, people["alice"])
    url = f"/api/portfolios/{pid}/live"
    view = client.get(f"{url}/stage", headers=alice).json()
    assert view["path"] == [
        "sim_paper", "gateway_readonly", "exchange_practice", "live_small", "live_scale",
    ]  # fmt: skip
    assert view["next_stage"] == "live_small" and view["real_money"] is False
    assert view["order_checks"] == {
        "broker": "Kraken", "order_types": ["market", "limit"], "checks": [],
    }  # fmt: skip
    assert client.post(f"{url}/order-checks", json={}, headers=bob).status_code == 404
    assert client.post(f"{url}/order-checks", json={}, headers=alice).status_code == 422

    venue = _Venue()

    def broker(_ctx, portfolio):
        with SqliteState(settings.state.path) as state:
            book = open_practice_book(
                state, portfolio.id, cash=100.0, currency="EUR", clock=SYSTEM_CLOCK
            )
        opened = SqliteState(settings.state.path)
        return PracticeBroker(venue, opened, portfolio_id=portfolio.id, book_id=book)

    monkeypatch.setattr("stonks.app.live.api_broker", broker)
    done = client.post(f"{url}/order-checks", json={"ticker": "btc-eur.cc"}, headers=alice)
    assert done.status_code == 200, done.text
    checks = done.json()["order_checks"]["checks"]
    assert [(c["order_type"], c["passed"], c["ticker"]) for c in checks] == [
        ("market", True, "BTC-EUR.CC"), ("limit", True, "BTC-EUR.CC"),
    ]  # fmt: skip
    assert venue.checked == ["market", "limit"]

    down = client.post(
        f"{url}/stage/demote", json={"to_stage": "gateway_readonly", "reason": "r"}, headers=alice
    )
    assert down.status_code == 200 and down.json()["order_checks"] is None
    refused = client.post(f"{url}/order-checks", json={}, headers=alice)
    assert refused.status_code == 409


def test_a_broker_with_a_test_account_never_offers_practice(app, client, settings, people):
    pid = _portfolio(settings, people["alice"], "Live")
    _link(settings, pid, "ibkr")
    view = client.get(f"/api/portfolios/{pid}/live/stage", headers=people["alice"]["headers"])
    assert "exchange_practice" not in view.json()["path"]
    assert view.json()["first_orders_left"] is None
