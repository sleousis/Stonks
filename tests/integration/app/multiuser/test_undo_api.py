"""Undo after a delete through the real app (REQ-UX-SAFE-9): each restore
route puts the caller's own item back, and nobody else's."""

from __future__ import annotations

import pytest


def _watchlist(client, headers) -> str:
    made = client.post(
        "/api/watchlists", json={"name": "Tech", "tickers": ["UP.US"]}, headers=headers
    )
    assert made.status_code == 201, made.text
    return f"/api/watchlists/{made.json()['id']}"


def _screen(client, headers) -> str:
    metrics = client.get("/api/screener/metrics", headers=headers).json()
    items = metrics["items"] if isinstance(metrics, dict) else metrics
    spec = {"filters": [{"metric": items[0]["id"], "min": 0}]}
    made = client.post(
        "/api/screener/screens", json={"name": "Cheap", "spec": spec}, headers=headers
    )
    assert made.status_code == 201, made.text
    return f"/api/screener/screens/{made.json()['id']}"


def _screen_alert(client, headers) -> str:
    url = f"{_screen(client, headers)}/alert"
    made = client.put(url, json={"enabled": True, "cadence": "daily"}, headers=headers)
    assert made.status_code == 200, made.text
    return url


def _price_alert(client, headers) -> str:
    body = {"ticker": "UP.US", "condition": "crosses_above", "level": 500}
    made = client.post("/api/price-alerts", json=body, headers=headers)
    assert made.status_code == 201, made.text
    return f"/api/price-alerts/{made.json()['id']}"


@pytest.mark.parametrize("make", [_watchlist, _screen, _screen_alert, _price_alert])
def test_a_delete_can_be_undone_once_by_its_owner(client, people, make):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    url = make(client, alice)
    before = client.get(url, headers=alice)
    if before.status_code == 405:  # the alert is read with its screen
        before = client.get("/api/screener/alerts", headers=alice)
    assert client.delete(url, headers=alice).status_code == 204
    assert client.post(f"{url}/restore", headers=bob).status_code == 404
    back = client.post(f"{url}/restore", headers=alice)
    assert back.status_code == 200, back.text
    again = client.get(url, headers=alice)
    if again.status_code == 405:
        again = client.get("/api/screener/alerts", headers=alice)
    assert again.json() == before.json()
    gone = client.post(f"{url}/restore", headers=alice)
    assert gone.status_code == 404
    assert "nothing to undo" in gone.json()["detail"]


def test_a_watchlist_brings_the_alerts_on_it_back(client, people):
    alice = people["alice"]["headers"]
    url = _watchlist(client, alice)
    body = {
        "watchlist_id": url.rsplit("/", 1)[-1],
        "condition": "crosses_above",
        "level": 500,
    }
    made = client.post("/api/price-alerts", json=body, headers=alice)
    assert made.status_code == 201, made.text
    client.delete(url, headers=alice)
    assert client.get("/api/price-alerts", headers=alice).json()["items"] == []
    client.post(f"{url}/restore", headers=alice)
    kept = client.get("/api/price-alerts", headers=alice).json()["items"]
    assert [a["id"] for a in kept] == [made.json()["id"]]


def test_a_new_list_with_the_same_name_is_said_in_plain_words(client, people):
    alice = people["alice"]["headers"]
    url = _watchlist(client, alice)
    client.delete(url, headers=alice)
    _watchlist(client, alice)
    refused = client.post(f"{url}/restore", headers=alice)
    assert refused.status_code == 409
    assert "Rename it, then undo again" in refused.json()["detail"]
