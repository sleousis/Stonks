"""Where the keys are kept (REQ-OPS-ABS-4): a place and who else can reach
it, never a value, confirmed again every 12 months on the health report."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.config import HealthConfig, Settings
from stonks.production.health import check_health
from stonks.production.key_locations import (
    KEYS,
    KeyPlace,
    LooksLikeAKey,
    confirm,
    holds_a_key,
    key_locations_check,
    read,
)

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
PLACE = KeyPlace(place="The family password manager", who_else="The deputy")
ALL = dict.fromkeys(KEYS, PLACE)


def _check(state, now=NOW):
    return key_locations_check(state, HealthConfig(), now)


def test_nothing_recorded_is_a_warning_never_a_failure(state):
    check = _check(state)
    assert not check.ok and check.warning
    assert "backup keys" in check.detail and "bucket access" in check.detail


def test_a_confirmation_holds_for_twelve_months_then_asks_again(state):
    confirm(state, ALL, actor="usr_a", now=NOW)
    assert _check(state).ok
    assert _check(state, NOW + timedelta(days=365)).ok
    late = _check(state, NOW + timedelta(days=366))
    assert not late.ok and late.warning
    assert "2026-12-14" in late.detail
    confirm(state, ALL, actor="usr_a", now=NOW + timedelta(days=366))
    assert _check(state, NOW + timedelta(days=367)).ok


def test_the_health_detail_names_no_place_and_no_person(state):
    confirm(state, ALL, actor="usr_a", now=NOW)
    for now in (NOW, NOW + timedelta(days=400)):
        detail = _check(state, now).detail
        assert PLACE.place not in detail and PLACE.who_else not in detail


def test_the_report_carries_the_check(state):
    report = check_health(state, None, [], HealthConfig(), NOW, settings=Settings())
    (found,) = [c for c in report.checks if c.name == "key_locations"]
    assert found.warning and found not in report.failures


def test_a_new_confirmation_replaces_the_old_words(state):
    confirm(state, ALL, actor="usr_a", now=NOW)
    moved = KeyPlace(place="A sealed envelope in the safe", who_else="Nobody")
    confirm(state, {**ALL, "bucket_access": moved}, actor="usr_b", now=NOW)
    rows = {r.key: r for r in read(state)}
    assert rows["bucket_access"].place == moved.place
    assert state.sql("SELECT COUNT(*) AS n FROM key_locations")[0]["n"] == len(KEYS)


@pytest.mark.parametrize(
    "text",
    [
        "b1:3q2+7wAAqlE9c0Zr5xT1uYp8VbNn4MkLjHgFdSaQwEo=",
        "in the app: 0035f1c2ab9d4e70000000001",
        "STONKS_BACKUP_KEYS=abc",
        "gAAAAABl-9xQ2_wE7rTy-uI8oPaS-dF3gHjK",
        "A3-7KQ2MN-84HJXW-5PTRB-9CVFG-2LZ6D-XY47Q",
    ],
)
def test_a_key_value_is_refused_and_nothing_is_stored(state, text):
    with pytest.raises(LooksLikeAKey) as err:
        confirm(state, {**ALL, "secret_keys": KeyPlace(text, "Nobody")}, actor="a", now=NOW)
    assert text not in str(err.value) and err.value.field == "secret_keys.place"
    assert read(state) == []


def test_a_configured_secret_is_refused_however_short(monkeypatch):
    monkeypatch.setenv("STONKS_SECRET_KEYS", "k1:tinyvalue,k2:othervalue")
    assert holds_a_key("it is othervalue")
    monkeypatch.delenv("STONKS_SECRET_KEYS")
    assert not holds_a_key("it is othervalue")


@pytest.mark.parametrize(
    "text",
    [
        "The family password manager, entry Stonks backup",
        "Safe-deposit-box-2024, second shelf",
        "Κάτω συρτάρι του γραφείου, φάκελος Stonks",
        "Documents/Stonks/where-the-keys-are.pdf on the USB stick",
        "Not used on this install",
    ],
)
def test_a_place_in_words_is_accepted(text):
    assert not holds_a_key(text)


def test_every_key_needs_a_place_and_who_else(state):
    with pytest.raises(ValueError):
        confirm(state, {"backup_keys": PLACE}, actor="a", now=NOW)
    with pytest.raises(ValueError):
        confirm(state, {**ALL, "backup_keys": KeyPlace("The safe", "  ")}, actor="a", now=NOW)
