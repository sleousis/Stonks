"""The strategy inventory and one strategy's history as files
(REQ-STRAT-INV-6, REQ-STRAT-AUD-5), and the fields of the strategy card that
come with them (REQ-STRAT-INV-7, REQ-STRAT-WRAP-6)."""

from __future__ import annotations

import csv
import io

import pytest

from stonks.accounts import Role
from stonks.registry.reviews import record_review
from stonks.registry.store import StrategyRegistry
from stonks.registry.versions import ModelVersionRegistry
from stonks.store.state import SqliteState
from stonks.strategies.examples.momentum import Momentum
from stonks.strategies.regime import RegimeFilter
from tests.integration.app.test_api import AUTH
from tests.integration.auth.helpers import add_user, session_principal

OVERRIDE = "approved by hand for this test of the export"


@pytest.fixture
def governed(settings, seeded) -> str:
    """``gov``: approved by Ada, reviewed, with a first model version."""
    admin = add_user(settings.state.path, "ada@example.com", role=Role.ADMIN)
    actor = session_principal(admin, Role.ADMIN).actor
    with SqliteState(settings.state.path) as state:
        registry = StrategyRegistry(state, settings.registry.artifacts_dir)
        wrapped = RegimeFilter(
            {
                "inner_class_path": "stonks.strategies.examples.momentum:Momentum",
                "mode": "exit_all",
            }
        )
        registry.register(wrapped, reports=[], strategy_id="gov")
        # register refuses such an id now, but an older row may still hold one
        registry.register(Momentum({}), reports=[], strategy_id="evil")
        state.execute("UPDATE strategies SET id = '=evil' WHERE id = 'evil'")
        registry.set_status("gov", "active", actor=actor, override=True, reason=OVERRIDE)
        registry.record_intervention(
            "config", actor=actor, reason="=HYPERLINK(1)", strategy_id="gov"
        )
        record_review(state, "gov", actor=actor, notes="still fine")
        ModelVersionRegistry.on(registry).ensure_baseline("gov")
    return "gov"


def _rows(text: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(text)))


def test_the_inventory_has_one_row_per_strategy(client, governed):
    resp = client.get("/api/strategies/inventory/export", headers=AUTH)
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/csv")
    assert "stonks-strategy-inventory-" in resp.headers["content-disposition"]
    rows = {r["id"]: r for r in _rows(resp.text)}
    assert len(rows) == client.get("/api/strategies", headers=AUTH).json()["total"]
    gov = rows["gov"]
    assert gov["name"] == "Gov"
    assert gov["class"].endswith(":RegimeFilter")
    assert (gov["status"], gov["tier"], gov["model_version"]) == ("active", "research", "1")
    assert gov["creator"] == gov["approved_by"] == gov["last_reviewed_by"] == "ada"
    assert gov["approved_on"] == gov["last_reviewed_on"]
    assert gov["next_review_on"] > gov["last_reviewed_on"]
    evil = rows["'=evil"]  # a spreadsheet never runs it
    assert (evil["approved_by"], evil["next_review_on"]) == ("", "")


def test_the_history_holds_every_log_oldest_first(client, governed):
    url = f"/api/strategies/{governed}/history/export"
    resp = client.get(url, headers=AUTH)
    assert resp.status_code == 200, resp.text
    rows = _rows(resp.text)
    assert {r["record"] for r in rows} == {"status", "config", "review", "version_baseline"}
    assert [r["at"] for r in rows] == sorted(r["at"] for r in rows)
    status = next(r for r in rows if r["record"] == "status")
    assert (status["from_status"], status["to_status"]) == ("shadow", "active")
    assert (status["actor_name"], status["reason"], status["override"]) == ("ada", OVERRIDE, "true")
    assert next(r for r in rows if r["record"] == "config")["reason"] == "'=HYPERLINK(1)"

    as_json = client.get(url, params={"format": "json"}, headers=AUTH)
    assert as_json.headers["content-type"].startswith("application/json")
    assert 'filename="stonks-strategy-history-gov-' in as_json.headers["content-disposition"]
    body = as_json.json()
    assert body["strategy_id"] == governed
    assert len(body["events"]) == len(rows)
    config = next(e for e in body["events"] if e["record"] == "config")
    assert config["reason"] == "=HYPERLINK(1)"  # JSON is data, not a sheet
    assert "check_report" in body["events"][0]

    assert client.get(url, params={"format": "xml"}, headers=AUTH).status_code == 422
    missing = client.get("/api/strategies/nope/history/export", headers=AUTH)
    assert missing.status_code == 404


@pytest.mark.parametrize("role", [Role.VIEWER, Role.TRADER])
def test_only_an_admin_may_export(app, governed, settings, role):
    from stonks.app.strategy_exports import StrategyExportService
    from stonks.auth.policy import PermissionDenied

    uid = add_user(settings.state.path, f"{role.value}@example.com", role=role)
    service = StrategyExportService(app.state.services.context)
    principal = session_principal(uid, role)
    with pytest.raises(PermissionDenied):
        service.inventory(principal)
    with pytest.raises(PermissionDenied):
        service.history(principal, governed, "csv")


def test_the_card_says_the_chain_the_tier_and_the_review_days(client, governed):
    card = client.get(f"/api/strategies/{governed}", headers=AUTH).json()
    assert card["in_words"] == "Momentum, only when the market is above its 200-day average"
    assert (card["review"]["tier"], card["review"]["every_days"]) == ("research", 365)
    listed = client.get("/api/strategies", headers=AUTH).json()["items"]
    assert {s["in_words"] for s in listed if s["id"] != governed} == {""}
