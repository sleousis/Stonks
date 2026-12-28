"""Broker capabilities on the portfolio page (REQ-EXEC-BRK-18): each one
the portfolio needs is listed, and one the broker lacks reads "not
available at this broker" with what happens to opening orders."""

from __future__ import annotations

import pytest

from stonks.app.live import LiveService
from tests.integration.app.multiuser.test_live_margin_api import _Broker, _portfolio, account


class _NoWhatIf(_Broker):
    """Reports its account, has no what-if, quotes, executions or locate."""


@pytest.fixture
def brokers() -> dict[str, _Broker]:
    return {}


@pytest.fixture(autouse=True)
def _brokers(app, brokers):
    services = app.state.services
    services.live = LiveService(services.context, brokers=lambda p: brokers.get(p.id))


def _get(client, pid, headers):
    return client.get(f"/api/portfolios/{pid}/live/capabilities", headers=headers)


def test_missing_capabilities_read_not_available_at_this_broker(client, settings, people, brokers):
    pid = _portfolio(settings, people["alice"])
    broker = _NoWhatIf(account())
    brokers[pid] = broker
    got = _get(client, pid, people["alice"]["headers"])
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["has_broker"] is True and body["read_error"] is None
    by_name = {c["name"]: c for c in body["capabilities"]}
    assert list(by_name) == ["account", "quotes", "stops", "executions"]
    assert by_name["account"]["available"] is True
    assert by_name["account"]["status"] == "available"
    assert by_name["quotes"]["status"] == "not available at this broker"
    assert "held" in by_name["quotes"]["when_missing"]
    assert "accept that in writing" in by_name["stops"]["when_missing"]
    assert broker.closed == 1


def test_a_paper_portfolio_has_no_broker_to_check(client, settings, people):
    pid = _portfolio(settings, people["alice"])
    body = _get(client, pid, people["alice"]["headers"]).json()
    assert body["has_broker"] is False and body["capabilities"] == []


def test_capabilities_of_another_persons_portfolio_read_as_missing(client, settings, people):
    pid = _portfolio(settings, people["alice"])
    assert _get(client, pid, people["bob"]["headers"]).status_code == 404
