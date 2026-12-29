"""A Kraken key end to end against a fake Kraken (never the real one): what
is refused at connect (REQ-LEAD-COIN-8), what is read again each day
(REQ-LEAD-COIN-9), and what the EU register decides (REQ-LEAD-COIN-7)."""

from __future__ import annotations

from datetime import timedelta
from typing import ClassVar

import pytest

from stonks.accounts import Scope
from stonks.connections.base import (
    CapabilityMissing,
    ConnectionsError,
    KeyReading,
    KeyRefused,
    ProviderAuthError,
)
from stonks.connections.exchange_checks import run_exchange_checks
from stonks.connections.key_checks import last_check
from stonks.connections.registry import provider_classes
from stonks.connections.service import ConnectionService
from stonks.connections.settings import ConnectionsConfig
from stonks.core.clock import FixedClock
from stonks.core.types import Order
from stonks.execution.brokers.base import OrderRejectedError, StageRefusedError
from stonks.execution.brokers.crypto.profiles.base import KeyInfo
from stonks.execution.brokers.crypto.profiles.kraken import KrakenProfile
from tests.fakes.kraken_server import (
    API_KEY,
    PRIVATE_KEY,
    TRADING_KEY,
    FakeKraken,
    register_csv,
)

KEYS = {"api_key": API_KEY, "private_key": PRIVATE_KEY}


def config(**crypto_settings) -> ConnectionsConfig:
    crypto_settings.setdefault("trading", True)
    return ConnectionsConfig(enabled_providers=("kraken",), crypto=crypto_settings)


def service_for(state, box, clock, fake, **crypto_settings) -> ConnectionService:
    return ConnectionService(
        state, config(**crypto_settings), box=box, clock=clock, transports={"kraken": fake}
    )


@pytest.fixture
def live(monkeypatch):
    """The portfolio is at a Real money stage (the stages have their own
    tests, REQ-LEAD-COIN-18 builds the way there)."""
    from stonks.production.live import stage_guard

    monkeypatch.setattr(stage_guard, "guard_live_stage", lambda trader, _lookup: trader)


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    """Kraken's own pace is 15 calls and then one each 4 seconds. The rate
    limiter has its own tests."""
    monkeypatch.setattr("stonks.connections.service.limiter_for", lambda *_: None)


def connected(state, box, clock, alice, fake, **settings):
    svc = service_for(state, box, clock, fake, **settings)
    record = svc.connect_with_keys(alice, "kraken", KEYS)
    (account,) = svc.accounts(alice, record.id)
    return svc, record, account.portfolio_id


def buy(cid="b1", side="buy") -> Order:
    # the smallest size Kraken takes: the first real orders stay there
    return Order(client_id=cid, ticker="BTC-EUR.CC", side=side, quantity=0.0001)


def nothing_stored(state) -> bool:
    return not any(
        state.sql(f"SELECT COUNT(*) FROM {table}")[0][0]
        for table in ("broker_connections", "broker_credentials", "connection_key_checks")
    )


# ---- connect (COIN-8) ------------------------------------------------------------------


def test_connect_and_sync(state, box, clock, alice):
    fake = FakeKraken()
    svc, record, portfolio = connected(state, box, clock, alice, fake)
    (account,) = svc.accounts(alice, record.id)
    assert account.currency == "EUR"
    assert account.institution == "Payward Europe Solutions Limited"
    assert "AA88" not in account.external_account_id  # the reference is hashed
    result = svc.sync(alice, record.id)
    assert result.status == "ok", result.error
    assert result.portfolios[0].portfolio_id == portfolio
    snap = state.sql("SELECT cash, total_value, positions_json FROM portfolio_snapshots")[0]
    assert (snap["cash"], snap["total_value"]) == (10_000.0, 35_000.0)
    assert snap["positions_json"] == '{"BTC-EUR.CC": 0.5}'
    check = last_check(state, record.id)
    assert check is not None
    assert (check.outcome, check.permissions) == ("ok", TRADING_KEY)
    sealed = state.sql("SELECT ciphertext FROM broker_credentials")[0]["ciphertext"]
    assert PRIVATE_KEY not in sealed


def test_trades_become_activities(state, box, clock, alice):
    fake = FakeKraken()
    svc, record, _ = connected(state, box, clock, alice, fake)
    fake._AddOrder({"cl_ord_id": "x", "pair": "XXBTZEUR", "type": "buy", "ordertype": "market",
                    "volume": "0.02"})  # fmt: skip
    svc.sync(alice, record.id)
    (row,) = state.sql("SELECT * FROM broker_activities")
    assert (row["kind"], row["ticker"], row["quantity"]) == ("trade", "BTC-EUR.CC", 0.02)
    assert (row["amount"], row["fee"], row["currency"]) == (-1000.0, 8.0, "EUR")


@pytest.mark.parametrize(
    ("permission", "words"),
    [
        ("withdraw-funds", "Funds permissions: Withdraw"),
        ("add-withdraw-address", "Add withdrawal addresses"),
        ("withdraw-something-new", "withdraw-something-new"),
    ],
)
def test_a_key_that_can_withdraw_is_refused_and_not_stored(
    state, box, clock, alice, permission, words
):
    svc = service_for(state, box, clock, FakeKraken(permissions=(*TRADING_KEY, permission)))
    with pytest.raises(KeyRefused) as caught:
        svc.connect_with_keys(alice, "kraken", KEYS)
    assert words in str(caught.value)
    assert "https://www.kraken.com/u/security/api" in str(caught.value)
    assert nothing_stored(state)


@pytest.mark.parametrize("answer", ["EGeneral:Internal error", 503, None])
def test_a_key_kraken_says_nothing_about_is_refused(state, box, clock, alice, answer):
    fake = FakeKraken()
    if answer is None:
        fake.permissions = ()
    else:
        fake.script["GetApiKeyInfo"].append(answer)
    svc = service_for(state, box, clock, fake)
    with pytest.raises(KeyRefused, match="did not say"):
        svc.connect_with_keys(alice, "kraken", KEYS)
    assert nothing_stored(state)


def test_a_wrong_key_says_so(state, box, clock, alice):
    svc = service_for(state, box, clock, FakeKraken())
    with pytest.raises(ProviderAuthError, match="refused the key"):
        svc.connect_with_keys(alice, "kraken", {**KEYS, "api_key": "another-key-entirely"})
    assert nothing_stored(state)


# ---- an exchange that documents no way to ask (COIN-8) ----------------------------------


class _Silent(KrakenProfile):
    """Kraken's shape with no way to ask what a key may do."""

    reports_permissions: ClassVar[bool] = False

    def inspect_key(self, client):
        return KeyInfo(KeyReading("undocumented"), "account-1")


def test_where_nobody_can_ask_the_trader_confirms_in_writing(
    state, box, clock, alice, bob, live, monkeypatch
):
    monkeypatch.setattr(provider_classes()["kraken"], "profile", _Silent)
    fake = FakeKraken()
    svc, record, portfolio = connected(state, box, clock, alice, fake)
    for side in ("buy", "sell"):
        with pytest.raises(OrderRejectedError, match="confirm in writing"):
            svc.open_trader(alice, portfolio).place_order(buy(f"x-{side}", side))
    with pytest.raises(ConnectionsError, match="WITHDRAWAL IS OFF"):
        svc.confirm_withdrawal_off(alice, record.id, "yes")
    with pytest.raises(Exception, match="not found"):
        svc.confirm_withdrawal_off(bob, record.id, "WITHDRAWAL IS OFF")
    with pytest.raises(ConnectionsError):
        svc.confirm_withdrawal_off(Scope.service("system"), record.id, "WITHDRAWAL IS OFF")
    assert not fake.called("AddOrder")
    svc.confirm_withdrawal_off(alice, record.id, "withdrawal is off")
    svc.open_trader(alice, portfolio).place_order(buy())
    assert len(fake.called("AddOrder")) == 1
    (row,) = state.sql("SELECT user_id, statement, confirmed_at FROM withdrawal_confirmations")
    assert (row["user_id"], row["statement"]) == (alice.user_id, "WITHDRAWAL IS OFF")
    assert state.sql("SELECT 1 FROM audit_log WHERE action = 'connection.withdrawal_off_confirmed'")


def test_at_kraken_a_written_word_does_not_replace_the_question(state, box, clock, alice):
    svc, record, _ = connected(state, box, clock, alice, FakeKraken())
    with pytest.raises(ConnectionsError, match="checked at the exchange"):
        svc.confirm_withdrawal_off(alice, record.id, "WITHDRAWAL IS OFF")


# ---- trading and its stops --------------------------------------------------------------


def test_trading_is_off_by_default(state, box, clock, alice):
    svc, _, portfolio = connected(state, box, clock, alice, FakeKraken(), trading=False)
    with pytest.raises(CapabilityMissing, match="trading = true"):
        svc.open_trader(alice, portfolio)


def test_buys_need_a_real_money_stage_and_sells_do_not(state, box, clock, alice):
    fake = FakeKraken()
    svc, _, portfolio = connected(state, box, clock, alice, fake)
    trader = svc.open_trader(alice, portfolio)
    with pytest.raises(StageRefusedError):
        trader.place_order(buy())
    trader.place_order(
        Order(client_id="s", ticker="BTC-EUR.CC", side="sell", quantity=0.01,
              position_effect="close")
    )  # fmt: skip
    assert [o["type"] for o in fake.called("AddOrder")] == ["sell"]


def test_a_key_that_gained_withdrawal_stops_every_new_order(state, box, clock, alice, live):
    fake = FakeKraken()
    svc, record, portfolio = connected(state, box, clock, alice, fake)
    svc.open_trader(alice, portfolio).place_order(buy("ok"))
    fake.permissions = (*TRADING_KEY, "withdraw-funds")
    trader = svc.open_trader(alice, portfolio)
    for side in ("buy", "sell"):
        with pytest.raises(OrderRejectedError, match="can move money out"):
            trader.place_order(buy(f"x-{side}", side))
    assert len(fake.called("AddOrder")) == 1
    # no answer afterwards does not clear the stop
    fake.script["GetApiKeyInfo"].append("EGeneral:Internal error")
    with pytest.raises(OrderRejectedError, match="can move money out"):
        svc.open_trader(alice, portfolio).place_order(buy("y"))
    # taking the permission off does
    fake.permissions = TRADING_KEY
    assert svc.check_key(alice, record.id).outcome == "ok"
    svc.open_trader(alice, portfolio).place_order(buy("z"))
    assert len(fake.called("AddOrder")) == 2


def test_a_key_nobody_could_check_for_a_day_stops_buys_only(state, box, clock, alice, live):
    fake = FakeKraken()
    svc, _, portfolio = connected(state, box, clock, alice, fake)
    clock.now += timedelta(hours=23)
    fake.script["GetApiKeyInfo"].append("EGeneral:Internal error")
    svc.open_trader(alice, portfolio).place_order(buy("b1"))
    clock.now += timedelta(hours=2)
    fake.script["GetApiKeyInfo"].append("EGeneral:Internal error")
    trader = svc.open_trader(alice, portfolio)
    with pytest.raises(OrderRejectedError, match="what your key may do"):
        trader.place_order(buy("b2"))
    trader.place_order(buy("s1", "sell"))
    assert [o["type"] for o in fake.called("AddOrder")] == ["buy", "sell"]


def test_an_exchange_that_left_the_register_takes_no_buys(state, box, clock, alice, live):
    fake = FakeKraken()
    svc, _, portfolio = connected(state, box, clock, alice, fake)
    svc.open_trader(alice, portfolio).place_order(buy("b1"))
    fake.register = register_csv(kraken=False)
    clock.now += timedelta(hours=25)  # the reading is older than a day: read again
    trader = svc.open_trader(alice, portfolio)
    with pytest.raises(OrderRejectedError, match="no longer in the EU register"):
        trader.place_order(buy("b2"))
    trader.place_order(buy("s1", "sell"))
    assert [o["type"] for o in fake.called("AddOrder")] == ["buy", "sell"]


def test_an_end_date_in_the_register_counts_as_leaving(state, box, clock, alice, live):
    fake = FakeKraken(register=register_csv(ends="02/03/2026"))
    svc, _, portfolio = connected(state, box, clock, alice, fake)
    with pytest.raises(OrderRejectedError, match="no longer in the EU register"):
        svc.open_trader(alice, portfolio).place_order(buy())


@pytest.mark.parametrize("broken", [None, b"<html>moved</html>", register_csv(firms=3)])
def test_a_register_nobody_could_read_for_a_day_stops_buys(state, box, clock, alice, live, broken):
    fake = FakeKraken()
    svc, _, portfolio = connected(state, box, clock, alice, fake)
    svc.open_trader(alice, portfolio)
    fake.register = broken
    clock.now += timedelta(hours=20)
    svc.open_trader(alice, portfolio).place_order(buy("b1"))  # still read within a day
    clock.now += timedelta(hours=5)
    trader = svc.open_trader(alice, portfolio)
    with pytest.raises(OrderRejectedError, match="could not be read for a day"):
        trader.place_order(buy("b2"))
    trader.place_order(buy("s1", "sell"))


# ---- the daily job ----------------------------------------------------------------------


def run_job(state, box, clock, fake, sent):
    return run_exchange_checks(
        state, config(), clock=FixedClock(clock.now), box=box, transports={"kraken": fake},
        register_transport=fake, publish=sent.append,
    )  # fmt: skip


def test_the_job_skips_with_no_exchange_connected(state, box, clock):
    out = run_job(state, box, clock, FakeKraken(), [])
    assert out == {"skipped": True, "reason": "no_exchange_connected"}


def test_a_quiet_day_sends_nothing(state, box, clock, alice):
    fake = FakeKraken()
    _, record, _ = connected(state, box, clock, alice, fake)
    sent = []
    out = run_job(state, box, clock, fake, sent)
    assert out == {"register": {"kraken": "listed"}, "keys": {record.id: "ok"}}
    assert sent == []


def test_a_gained_withdrawal_right_sends_a_high_urgency_alert(state, box, clock, alice, bob):
    fake = FakeKraken()
    _, record, _ = connected(state, box, clock, alice, fake)
    fake.permissions = (*TRADING_KEY, "withdraw-funds")
    sent = []
    assert run_job(state, box, clock, fake, sent)["keys"] == {record.id: "withdraw"}
    (event,) = sent
    assert event.urgency == "high"
    assert event.audience.user_ids == (alice.user_id,)
    assert event.deep_link == f"/connections/{record.id}"
    assert API_KEY not in event.body + event.title
    # still true at the next pass, even when the exchange does not answer
    fake.script["GetApiKeyInfo"].append(503)
    run_job(state, box, clock, fake, sent)
    assert sent[1].dedupe_key == event.dedupe_key  # one alert a day


def test_leaving_the_register_tells_everyone_connected(state, box, clock, alice, bob):
    fake = FakeKraken()
    connected(state, box, clock, alice, fake)
    service_for(state, box, clock, fake).connect_with_keys(bob, "kraken", KEYS)
    fake.register = register_csv(kraken=False)
    sent = []
    run_job(state, box, clock, fake, sent)
    (event,) = sent
    assert event.urgency == "high"
    assert set(event.audience.user_ids) == {alice.user_id, bob.user_id}
    assert "Sells still go out" in event.body


def test_the_checks_are_kept_and_go_with_the_connection(state, box, clock, alice):
    svc, record, _ = connected(state, box, clock, alice, FakeKraken())
    with pytest.raises(Exception, match="append-only"):
        state.execute("UPDATE connection_key_checks SET outcome = 'ok'")
    svc.disconnect(alice, record.id)
    assert state.sql("SELECT COUNT(*) FROM connection_key_checks")[0][0] == 0
