"""System settings in the admin console (complexity audit F61): safe,
non-secret keys an admin changes through the API, validated, audited, and in
effect without a restart for the blocks that read settings per run."""

from __future__ import annotations

from stonks.accounts.rules import AccountProfile
from stonks.accounts.rules.profiles import set_profile
from stonks.engine.settings import EngineSettings
from stonks.store.state import SqliteState
from tests.integration.app.stepup import allow_step_up

URL = "/api/settings/system"
CAP = "production.risk.max_weight_per_ticker"


def test_only_admins_read_the_system_settings(client, people):
    assert client.get(URL, headers=people["alice"]["headers"]).status_code == 403
    body = client.get(URL, headers=people["ada"]["headers"])
    assert body.status_code == 200, body.text
    items = {s["key"]: s for s in body.json()["items"]}
    cap = items[CAP]
    assert (cap["group"], cap["applies"], cap["overridden"]) == ("risk", "next_run", False)
    assert cap["value"] == cap["default"]
    assert items["scheduler.jobs.tick.enabled"]["applies"] == "restart"
    assert items["production.model_books"]["choices"] == ["all", "shadow"]
    assert isinstance(items["production.universe"]["choices"], list)  # stored universe ids
    assert cap["choices"] is None
    # assistant.max_tokens counts model text units, it is not a secret
    text = body.text.lower().replace("max_tokens", "")
    for secret in ("api_key", "webhook.url", "secret", "password", "token", "state.path"):
        assert secret not in text, secret


def test_a_change_needs_a_fresh_second_factor(client, people):
    ada = people["ada"]["headers"]
    body = {"value": 0.1, "reason": "tighter for new traders"}
    refused = client.put(f"{URL}/{CAP}", json=body, headers=ada)
    assert refused.status_code == 403 and refused.json()["code"] == "step_up_required"
    trader = client.put(f"{URL}/{CAP}", json=body, headers=people["alice"]["headers"])
    assert trader.status_code == 403


def test_a_change_is_validated_stored_audited_and_used_at_once(app, client, settings, people):
    allow_step_up(app)
    ada = people["ada"]["headers"]
    bad = client.put(f"{URL}/{CAP}", json={"value": 1.5, "reason": "oops"}, headers=ada)
    assert bad.status_code == 422, bad.text
    # REQ-PORT-RULE-22: the sentence names the key and the range
    assert CAP in bad.json()["detail"] and "less than or equal to 1" in bad.json()["detail"]
    ok = client.put(f"{URL}/{CAP}", json={"value": 0.1, "reason": "tighter"}, headers=ada)
    assert ok.status_code == 200, ok.text
    view = ok.json()
    assert (view["value"], view["overridden"], view["reason"]) == (0.1, True, "tighter")
    assert view["default"] == 1.0 and view["updated_by"].startswith("user:")
    # the risk policy the next run reads, with no restart
    assert client.get("/api/risk/policy", headers=ada).json()["max_weight_per_ticker"] == 0.1
    assert app.state.services.context.settings.production.risk.max_weight_per_ticker == 0.1
    with SqliteState(settings.state.path) as state:
        audit = state.sql(
            "SELECT action, target_id FROM audit_log WHERE target_kind = 'setting' ORDER BY id"
        )
    assert [(r["action"], r["target_id"]) for r in audit] == [("settings.override", CAP)]

    reset = client.post(f"{URL}/{CAP}/reset", json={"reason": "back to TOML"}, headers=ada)
    assert reset.status_code == 200, reset.text
    assert (reset.json()["value"], reset.json()["overridden"]) == (1.0, False)
    assert client.get("/api/risk/policy", headers=ada).json()["max_weight_per_ticker"] == 1.0


def test_secrets_and_unknown_keys_are_not_editable(app, client, people):
    allow_step_up(app)
    ada = people["ada"]["headers"]
    for key in ("sources.eodhd.api_key", "notify.webhook.url", "state.path", "nope.nothing"):
        r = client.put(f"{URL}/{key}", json={"value": "x", "reason": "try it"}, headers=ada)
        assert r.status_code == 404, (key, r.status_code)
        assert client.get(f"{URL}/{key}", headers=ada).status_code == 404


def test_a_schedule_switch_and_a_nested_rule(app, client, people):
    allow_step_up(app)
    ada = people["ada"]["headers"]
    off = client.put(
        f"{URL}/scheduler.jobs.tick.enabled",
        json={"value": False, "reason": "holiday"},
        headers=ada,
    )
    assert off.status_code == 200 and off.json()["value"] is False
    breaker = client.put(
        f"{URL}/production.risk.rules.circuit_breaker.max_month_loss",
        json={"value": 0.05, "reason": "tighter breaker"},
        headers=ada,
    )
    assert breaker.status_code == 200, breaker.text
    rules = client.get("/api/risk/policy", headers=ada).json()["rules"]
    assert rules["circuit_breaker"]["max_month_loss"] == 0.05


# ---- the risk layer and the breaker (owner decision ACCT8) --------------------------

MASTER = "production.risk.enabled"
MONTH = "production.risk.rules.circuit_breaker.max_month_loss"


def test_the_risk_layer_is_never_turned_off_from_the_api(app, client, settings, people):
    """REQ-ACCT-SET-6: only TOML or the shell turn it off."""
    allow_step_up(app)
    ada = people["ada"]["headers"]
    off = client.put(f"{URL}/{MASTER}", json={"value": False, "reason": "testing"}, headers=ada)
    assert off.status_code == 403, off.text
    assert "TOML" in off.json()["detail"]
    on = client.put(f"{URL}/{MASTER}", json={"value": True, "reason": "keep it on"}, headers=ada)
    assert on.status_code == 200, on.text
    assert app.state.services.context.settings.production.risk.enabled is True


def test_the_shell_may_turn_the_risk_layer_off(services, people):
    from stonks.accounts import Scope
    from stonks.app.system_settings import SystemSettingChange, SystemSettingsService

    view = SystemSettingsService(services.context).change(
        Scope.service("cli"), MASTER, SystemSettingChange(value=False, reason="maintenance")
    )
    assert view.value is False


def test_a_reset_to_the_toml_value_is_fine_while_toml_keeps_it_on(app, client, services, people):
    from stonks.accounts import Scope
    from stonks.app.system_settings import SystemSettingChange, SystemSettingsService

    svc = SystemSettingsService(services.context)
    svc.change(Scope.service("cli"), MASTER, SystemSettingChange(value=False, reason="off for now"))
    svc.change(Scope.service("cli"), MASTER, SystemSettingChange(value=True, reason="on again"))
    allow_step_up(app)
    ada = people["ada"]["headers"]
    # TOML says on, so a reset is fine here
    ok = client.post(f"{URL}/{MASTER}/reset", json={"reason": "back to TOML"}, headers=ada)
    assert ok.status_code == 200, ok.text


def test_loosening_the_breaker_needs_the_typed_words_and_alerts_every_admin(
    app, client, settings, people
):
    """REQ-ACCT-SET-6: the server checks the words, and admins hear of it."""
    allow_step_up(app)
    ada = people["ada"]["headers"]
    tight = client.put(f"{URL}/{MONTH}", json={"value": 0.05, "reason": "tight"}, headers=ada)
    assert tight.status_code == 200, tight.text
    looser = {"value": 0.2, "reason": "too many trips"}
    refused = client.put(f"{URL}/{MONTH}", json=looser, headers=ada)
    assert refused.status_code == 422 and "LOOSEN THE BREAKER" in refused.json()["detail"]
    ok = client.put(
        f"{URL}/{MONTH}", json={**looser, "confirmation": "LOOSEN THE BREAKER"}, headers=ada
    )
    assert ok.status_code == 200, ok.text
    off = client.post(f"{URL}/{MONTH}/reset", json={"reason": "off"}, headers=ada)
    assert off.status_code == 422  # back to TOML turns it off: also a loosening
    with SqliteState(settings.state.path) as state:
        rows = state.sql(
            "SELECT o.level, o.urgency FROM notification_outbox o"
            " JOIN users u ON u.id = o.user_id WHERE u.role = 'admin' AND o.title = ?",
            ["Circuit breaker loosened"],
        )
    assert rows and all(r["urgency"] == "high" for r in rows)


def test_the_engine_stays_off_for_a_day_trading_margin_book(app, client, settings, people):
    """REQ-ADV-ENGINE-12: refused when it is turned on, not at the open."""
    allow_step_up(app)
    ada = people["ada"]["headers"]
    book = {
        "id": "orb",
        "portfolio_id": "pf_default",
        "strategies": ["x"],
        "initial_cash": 10_000,
        "tickers": ["AAPL.US"],
    }
    settings.engine = EngineSettings.model_validate({"books": [book]})
    with SqliteState(settings.state.path) as state:
        set_profile(state, AccountProfile("pf_default", "us", "margin"), actor="u")
    url, body = f"{URL}/engine.enabled", {"value": True, "reason": "try intraday"}
    refused = client.put(url, json=body, headers=ada)
    assert refused.status_code == 422, refused.text
    assert "pattern day trader" in refused.json()["detail"]
    assert client.get("/api/stream/status", headers=ada).json()["engine_state"] == "off"

    settings.engine.books[0].initial_cash = 30_000
    allowed = client.put(url, json=body, headers=ada)
    assert allowed.status_code == 200, allowed.text
    assert client.get("/api/stream/status", headers=ada).json()["engine_state"] == "not_started"


def test_settings_warn_on_open_signup_with_a_personal_data_plan(app, client, settings, people):
    """REQ-DATA-GOV-4: a personal plan covers one person (LEAD25)."""
    from datetime import UTC, datetime, timedelta

    allow_step_up(app)
    ada = people["ada"]["headers"]
    # four people have an account, though nobody comes from outside
    assert client.get(URL, headers=ada).json()["licence_warning"] == ["EODHD"]
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE users SET status = 'disabled' WHERE id != ?", [people["ada"]["id"]])
    assert client.get(URL, headers=ada).json()["licence_warning"] == []  # one person only
    now = datetime.now(UTC)
    with SqliteState(settings.state.path) as state:
        user = state.sql("SELECT id FROM users WHERE role = 'admin' LIMIT 1")[0]["id"]
        state.execute(
            "INSERT INTO sessions (id_hash, user_id, csrf_hash, created_at, last_seen_at,"
            " expires_at, ip) VALUES ('h-out', ?, 'c', ?, ?, ?, '9.9.9.9')",
            [user, now.isoformat(), now.isoformat(), (now + timedelta(days=1)).isoformat()],
        )
    body = {"value": "open", "reason": "let friends in"}
    assert client.put(f"{URL}/accounts.signup.mode", json=body, headers=ada).status_code == 200
    assert client.get(URL, headers=ada).json()["licence_warning"] == ["EODHD"]
    items = {s["key"]: s for s in client.get(URL, headers=ada).json()["items"]}
    assert items["sources.eodhd.licence"]["choices"] == ["personal", "commercial"]
    body = {"value": "commercial", "reason": "bought the commercial plan"}
    assert client.put(f"{URL}/sources.eodhd.licence", json=body, headers=ada).status_code == 200
    assert client.get(URL, headers=ada).json()["licence_warning"] == []
    # one record: the data sources list says the same
    sources = {s["id"]: s for s in client.get("/api/sources", headers=ada).json()}
    assert sources["eodhd"]["licence"] == "commercial"
