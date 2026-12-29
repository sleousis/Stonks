"""Reading the EU register of crypto firms (REQ-LEAD-COIN-7)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.execution.brokers.crypto.profiles.kraken import KrakenProfile
from stonks.execution.brokers.crypto.register import (
    RegisterUnread,
    buy_stop,
    check_register,
    fetch_register,
    last_reading,
    parse_register,
)
from stonks.execution.brokers.crypto.settings import CryptoConfig
from stonks.store.state import SqliteState
from tests.fakes.kraken_server import KRAKEN_LEI, REGISTER_HEADER, FakeKraken, register_csv

NOW = datetime(2026, 12, 24, 12, tzinfo=UTC)
CONFIG = CryptoConfig()


@pytest.fixture
def state(tmp_path):
    with SqliteState(tmp_path / "state.sqlite") as db:
        db.migrate()
        yield db


def with_rows(*ends: str) -> bytes:
    rows = "\n".join(f"CBI,IE,Payward,{KRAKEN_LEI},25/06/2025,{e}" for e in ends)
    return register_csv(kraken=False) + f"\n{rows}".encode()


def test_a_firm_is_listed_until_its_licence_ends():
    register = parse_register(register_csv(ends="31/12/2026"))
    assert register.lists(KRAKEN_LEI, date(2026, 12, 30))
    assert not register.lists(KRAKEN_LEI, date(2026, 12, 31))
    assert not parse_register(register_csv(kraken=False)).lists(KRAKEN_LEI, NOW.date())


def test_a_firm_with_several_rows_is_listed_while_one_is_open():
    assert parse_register(with_rows("01/01/2026", "")).lists(KRAKEN_LEI, NOW.date())
    assert parse_register(with_rows("", "01/01/2026")).lists(KRAKEN_LEI, NOW.date())
    assert not parse_register(with_rows("01/01/2026", "02/01/2026")).lists(KRAKEN_LEI, NOW.date())


def test_an_end_date_nobody_can_read_counts_as_passed():
    assert not parse_register(register_csv(ends="soon")).lists(KRAKEN_LEI, NOW.date())


@pytest.mark.parametrize(
    "raw", [b"", b"<html>moved</html>", REGISTER_HEADER.encode(), register_csv(firms=10)]
)
def test_a_file_that_is_not_the_register_is_unread_not_a_mass_exit(raw):
    with pytest.raises(RegisterUnread):
        parse_register(raw)


def test_the_request_says_nothing_about_this_install():
    fake = FakeKraken()
    fetch_register(CONFIG, fake)
    (sent,) = fake.requests
    assert sent.url.startswith("https://www.esma.europa.eu/")
    assert "stonks" not in str(sent.headers).lower()


def test_an_unread_register_keeps_the_last_answer(state):
    kraken = KrakenProfile()
    assert check_register(state, [kraken], CONFIG, NOW, transport=FakeKraken()) == {
        "kraken": "listed"
    }
    later = NOW + timedelta(hours=6)
    broken = FakeKraken(register=None)
    assert check_register(state, [kraken], CONFIG, later, transport=broken) == {"kraken": "unread"}
    reading = last_reading(state, "kraken")
    assert reading is not None and (reading.outcome, reading.checked_at) == ("listed", NOW)
    assert buy_stop(state, kraken, CONFIG, later) is None
    assert "could not be read" in (buy_stop(state, kraken, CONFIG, NOW + timedelta(hours=25)) or "")


def test_leaving_the_register_stops_buys_at_once_and_coming_back_lifts_it(state):
    kraken = KrakenProfile()
    gone = FakeKraken(register=register_csv(kraken=False))
    check_register(state, [kraken], CONFIG, NOW, transport=gone)
    assert "no longer in the EU register" in (buy_stop(state, kraken, CONFIG, NOW) or "")
    check_register(state, [kraken], CONFIG, NOW, transport=FakeKraken())
    assert buy_stop(state, kraken, CONFIG, NOW) is None


def test_no_setting_can_stretch_the_day(state):
    for name in ("register_max_age_hours", "key_check_max_age_hours"):
        with pytest.raises(ValueError):
            CryptoConfig(**{name: 25})
