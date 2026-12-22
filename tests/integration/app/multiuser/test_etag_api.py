"""Entity tags through the real app.

- REQ-API-WRITE-3: a change to a shared record (watchlist, playbook, system
  setting, tax settings) sent with a stale ``If-Match`` answers 412 and
  writes nothing. The current tag goes through and returns the new one.
- REQ-API-MOB-3: a console read sent with its own ``If-None-Match`` answers
  304 with no body.
"""

from __future__ import annotations

from stonks.accounts import PortfolioRepository, Role, Scope
from stonks.store.state import SqliteState
from tests.integration.app.stepup import allow_step_up


def _stale_then_current(client, url, read_url, first, second, headers, method="patch", **kw):
    """Read the tag, change the record without it, then try ``second`` with
    the old tag (412) and with the fresh one (200)."""
    send = getattr(client, method)
    old = client.get(read_url, headers=headers, **kw)
    assert old.status_code == 200, old.text
    tag = old.headers["ETag"]
    moved = send(url, json=first, headers=headers, **kw)
    assert moved.status_code == 200, moved.text
    assert moved.headers["ETag"] != tag
    stale = send(url, json=second, headers={**headers, "If-Match": tag}, **kw)
    assert stale.status_code == 412, stale.text
    assert stale.json()["code"] == "precondition_failed"
    assert client.get(read_url, headers=headers, **kw).json() == moved.json()
    fresh = send(url, json=second, headers={**headers, "If-Match": moved.headers["ETag"]}, **kw)
    assert fresh.status_code == 200, fresh.text
    return fresh.json()


def test_a_watchlist_change_on_an_old_version_is_refused(client, people):
    alice = people["alice"]["headers"]
    made = client.post(
        "/api/watchlists", json={"name": "Tech", "tickers": ["UP.US"]}, headers=alice
    )
    url = f"/api/watchlists/{made.json()['id']}"
    view = _stale_then_current(client, url, url, {"name": "Mine"}, {"name": "Theirs"}, alice)
    assert view["name"] == "Theirs"


def test_a_playbook_change_on_an_old_version_is_refused(client, people):
    alice = people["alice"]["headers"]
    made = client.post("/api/journal/playbooks", json={"name": "Breakout"}, headers=alice)
    assert made.status_code == 201, made.text
    url = f"/api/journal/playbooks/{made.json()['id']}"
    view = _stale_then_current(client, url, url, {"name": "Gap"}, {"name": "Trend"}, alice)
    assert view["name"] == "Trend"
    # another person's playbook stays hidden
    assert client.get(url, headers=people["bob"]["headers"]).status_code == 404


def test_a_system_setting_change_on_an_old_version_is_refused(app, client, people):
    allow_step_up(app)
    ada = people["ada"]["headers"]
    url = "/api/settings/system/production.risk.max_weight_per_ticker"
    view = _stale_then_current(
        client,
        url,
        url,
        {"value": 0.2, "reason": "first"},
        {"value": 0.3, "reason": "second"},
        ada,
        method="put",
    )
    assert view["value"] == 0.3


def test_tax_settings_changed_on_an_old_version_are_refused(client, people, settings):
    alice = people["alice"]
    with SqliteState(settings.state.path) as state:
        pid = (
            PortfolioRepository(state)
            .create(Scope(user_id=alice["id"], role=Role.TRADER), name="Tags")
            .id
        )
    view = _stale_then_current(
        client,
        "/api/tax/settings",
        "/api/tax/settings",
        {"base_currency": "EUR"},
        {"base_currency": "GBP"},
        alice["headers"],
        method="put",
        params={"portfolio_id": pid},
    )
    assert view["base_currency"] == "GBP"


def test_an_unchanged_read_answers_304_with_no_body(client, people):
    alice = people["alice"]["headers"]
    client.post("/api/watchlists", json={"name": "Tech", "tickers": ["UP.US"]}, headers=alice)
    first = client.get("/api/watchlists", headers=alice)
    assert first.status_code == 200
    tag = first.headers["ETag"]
    again = client.get("/api/watchlists", headers={**alice, "If-None-Match": tag})
    assert again.status_code == 304
    assert again.content == b""
    client.post("/api/watchlists", json={"name": "More", "tickers": ["UP.US"]}, headers=alice)
    changed = client.get("/api/watchlists", headers={**alice, "If-None-Match": tag})
    assert changed.status_code == 200 and changed.json()["total"] == 2
