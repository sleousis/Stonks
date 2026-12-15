"""Live options contract test against an IB Gateway on a PAPER account
(REQ-ADV-OPTLIVE-13, ``docs/design/options.md`` section 11).

Runs only once the IBKR options data add-on (OPRA) is bought. Gated behind
``STONKS_RUN_LIVE_TESTS=1``, ``STONKS_IBKR_HOST``, ``STONKS_IBKR_PORT``, a
paper ``STONKS_IBKR_ACCOUNT`` (``DU...``) and ``STONKS_IBKR_OPTIONS_DATA=1``,
which says the add-on is active. No credential is read: the gateway holds
the login. Run it in US market hours:

    STONKS_RUN_LIVE_TESTS=1 STONKS_IBKR_OPTIONS_DATA=1 uv run pytest -m live \
        tests/integration/live/test_ibkr_options_live.py

It reads a chain, quotes and Greeks, and IBKR's what-if of one call spread.
It never sends an order. The checks are shared with the hermetic test
``tests/unit/test_ibkr_options_contract_checks.py``.
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime

import pytest

from stonks.execution.brokers.ibkr.broker import IbkrBroker
from stonks.execution.brokers.ibkr.client import IbEndpoint
from tests.integration.live.ibkr_options_checks import (
    check_chain,
    check_quotes,
    check_what_if,
    vertical_spread,
)

ACCOUNT = os.environ.get("STONKS_IBKR_ACCOUNT", "")
UNDERLYING = os.environ.get("STONKS_IBKR_OPTIONS_UNDERLYING", "AAPL.US")

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.environ.get("STONKS_RUN_LIVE_TESTS") != "1",
        reason="set STONKS_RUN_LIVE_TESTS=1 to enable live API tests",
    ),
    pytest.mark.skipif(
        os.environ.get("STONKS_IBKR_OPTIONS_DATA") != "1",
        reason="set STONKS_IBKR_OPTIONS_DATA=1 once the IBKR options data add-on is bought",
    ),
    pytest.mark.skipif(
        not (os.environ.get("STONKS_IBKR_HOST") and os.environ.get("STONKS_IBKR_PORT")),
        reason="STONKS_IBKR_HOST / STONKS_IBKR_PORT not set",
    ),
    pytest.mark.skipif(
        not ACCOUNT.upper().startswith("DU"),
        reason="STONKS_IBKR_ACCOUNT must be a paper (DU) account",
    ),
]


@pytest.fixture(scope="module")
def broker():
    from stonks.execution.brokers.ibkr.ib_async_client import IbAsyncClient

    endpoint = IbEndpoint(
        host=os.environ["STONKS_IBKR_HOST"],
        port=int(os.environ["STONKS_IBKR_PORT"]),
        client_id=int(os.environ.get("STONKS_IBKR_CLIENT_ID", "92")),
        request_timeout=20.0,
    )
    client = IbAsyncClient(endpoint)
    client.connect()
    accounts = [a for a in client.managed_accounts() if a]
    if not accounts or not all(a.upper().startswith("DU") for a in accounts):
        client.close()
        pytest.exit("the gateway is not logged in to a paper (DU) account only", returncode=2)
    # no options gate: the test only reads and previews, it never opens
    b = IbkrBroker(client, mode="paper", account_id=ACCOUNT)
    b.ensure_ready()
    yield b
    client.close()


def test_live_option_chain_quotes_and_combo_what_if(broker):
    today = datetime.now(UTC).date()
    rows = check_chain(broker, UNDERLYING, today)
    quoted = [r.contract_id for r in rows if r.bid is not None and r.ask is not None][:10]
    check_quotes(broker, quoted, today)
    combo = vertical_spread(rows, client_id=f"live-check-{uuid.uuid4().hex[:8]}")
    check_what_if(broker, combo)
    # the what-if left nothing working at IBKR
    assert all(o.client_id != combo.client_id for o in broker.open_orders())
