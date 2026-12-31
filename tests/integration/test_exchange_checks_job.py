"""The ``exchange_checks`` scheduler action on every backend
(REQ-LEAD-COIN-7, -9): it skips, and calls nobody, while no crypto exchange
is connected."""

from __future__ import annotations

import pytest

from stonks.scheduling.api_backend import API_ACTIONS
from stonks.scheduling.jobs import RunContext
from stonks.scheduling.local import LOCAL_ACTIONS, exchange_checks_outcome
from tests.integration.test_broker_health_jobs import AT, _ctx, _settings


@pytest.mark.parametrize("registry", [LOCAL_ACTIONS, API_ACTIONS])
def test_the_job_skips_without_an_exchange(tmp_path, registry):
    ctx: RunContext = _ctx(_settings(tmp_path), "exchange_checks")
    out = registry.get("exchange_checks")(ctx)
    assert (out.status, out.detail) == ("skipped", {"reason": "no_exchange_connected"})


def test_findings_are_the_outcome_not_a_failure(tmp_path, monkeypatch):
    found = {"register": {"kraken": "left"}, "keys": {"conn_1": "withdraw"}}
    monkeypatch.setattr(
        "stonks.connections.exchange_checks.run_exchange_checks", lambda *_a, **_k: found
    )
    out = exchange_checks_outcome(_settings(tmp_path), AT)
    assert (out.status, out.detail) == ("succeeded", found)
