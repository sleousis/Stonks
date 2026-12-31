"""Every refusal by a broker reads as one plain sentence, in English and
Greek (REQ-LEAD-BRK-9)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import get_args

import pytest

from stonks.connections import words
from stonks.connections.base import (
    ConnectionsError,
    KeyCannotTrade,
    ProviderAuthError,
    ProviderError,
    ProviderUnavailable,
    RateLimited,
    UnknownGateway,
)
from stonks.execution.brokers.base import OrderRejectedError, StageRefusedError
from stonks.execution.brokers.ibkr.client import IbApiError
from stonks.execution.brokers.ibkr.errors import (
    ERROR_KINDS,
    REFUSAL_REASONS,
    SAYS_WHY_IN_TEXT,
    to_broker_error,
)
from stonks.execution.refusals import (
    NO_REASON,
    QUOTED_REASON,
    SENTENCES,
    RefusalReason,
    all_sentences,
    refusal_sentence,
    rejection_words,
)

GREEK = Path(__file__).parents[2] / "web/src/app/core/i18n/el.json"
MONEY = SENTENCES["not_enough_money"]


def test_every_reason_has_a_plain_sentence_in_english_and_greek():
    assert set(SENTENCES) == set(get_args(RefusalReason))
    greek = json.loads(GREEK.read_text(encoding="utf-8"))
    for sentence in all_sentences():
        assert sentence.endswith(".") and ";" not in sentence and "—" not in sentence
        assert greek.get(sentence), f"no Greek for: {sentence}"
    assert "{words}" in QUOTED_REASON and "{words}" in greek[QUOTED_REASON]


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        # Interactive Brokers (201 carries the reason in its text)
        (
            "IBKR 201 during submit of c1: Order rejected - reason:The available funds in"
            " DU1234567 are insufficient",
            "not_enough_money",
        ),
        (
            "YOUR ORDER IS NOT ACCEPTED. IN ORDER TO OBTAIN THE DESIRED POSITION YOUR EQUITY WITH"
            " LOAN VALUE [1.00 USD] MUST EXCEED THE INITIAL MARGIN [2.00 USD]",
            "not_enough_money",
        ),
        ("The price does not conform to the minimum price variation", "price_step"),
        ("The price specified would violate the percentage constraint", "price_too_far"),
        ("Order size is smaller than the minimum requirement.", "too_small"),
        ("The security is not available or allowed for this account.", "not_allowed"),
        ("No trading permissions.", "not_allowed"),
        ("Orders cannot be transmitted for a halted security.", "halted"),
        ("The contract is not available for short sale", "no_short"),
        # Alpaca
        ("insufficient buying power", "not_enough_money"),
        ("insufficient qty available for order (requested: 2, available: 0)", "not_enough_shares"),
        ("potential wash trade detected. use complex orders", "crosses_own_order"),
        ("asset AAA is not fractionable", "whole_shares"),
        ("account is not allowed to short", "short_off"),
        ("asset AAA cannot be sold short", "no_short"),
        ("this order type is not allowed for this asset", "order_type"),
        ("insufficient permissions", "not_allowed"),
        # eToro
        ("Insufficient funds", "not_enough_money"),
        ("Market closed", "closed"),
    ],
)
def test_the_brokers_own_words_become_the_sentence(raw, reason):
    assert refusal_sentence(raw) == SENTENCES[reason]


def test_not_every_shortage_is_money():
    assert refusal_sentence("insufficient liquidity").startswith("The reason given was")


def test_words_nobody_knows_are_quoted_without_codes_and_account_numbers():
    text = refusal_sentence("IBKR 201 during submit of c1: Cannot trade DU1234567 on Mars")
    assert text == 'The reason given was: "Cannot trade (account) on Mars".'
    assert refusal_sentence("") == NO_REASON == refusal_sentence(None)
    assert len(refusal_sentence("x " * 400)) < 260


def test_a_sentence_stays_the_same_when_it_is_read_again():
    quoted = refusal_sentence("no such ticker")
    for text in (*SENTENCES.values(), NO_REASON, quoted):
        assert refusal_sentence(text) == text


def test_the_adapters_own_reason_wins_over_the_text():
    exc = OrderRejectedError("the account holds 3, refusing to open a short", reason="no_price")
    assert rejection_words(exc) == SENTENCES["no_price"]
    assert "the account holds 3" in str(exc)
    assert rejection_words(OrderRejectedError("insufficient buying power")) == MONEY
    assert rejection_words(StageRefusedError("x", reason="read_only")) == SENTENCES["read_only"]


def test_every_ibkr_refusal_code_has_a_reason_or_says_why_in_its_text():
    refused = {code for code, kind in ERROR_KINDS.items() if kind in ("rejected", "bad_tick")}
    assert refused <= set(REFUSAL_REASONS) | SAYS_WHY_IN_TEXT
    for code in REFUSAL_REASONS:
        assert code not in SAYS_WHY_IN_TEXT


def test_an_ibkr_code_decides_when_its_text_says_nothing():
    exc = to_broker_error(IbApiError(203, "Not for you."), action="submit of c1")
    assert isinstance(exc, OrderRejectedError)
    assert rejection_words(exc) == SENTENCES["not_allowed"]


# ---- a refused or failed connection ---------------------------------------------------


def test_every_connection_sentence_has_greek():
    greek = json.loads(GREEK.read_text(encoding="utf-8"))
    for sentence in words.SENTENCES:
        assert sentence.endswith(".") and ";" not in sentence and "—" not in sentence
        assert greek.get(sentence), f"no Greek for: {sentence}"


@pytest.mark.parametrize(
    ("error", "sentence"),
    [
        (ProviderAuthError("alpaca get_account failed (HTTP 403)", status=403), "LOGIN_REFUSED"),
        (KeyCannotTrade("this eToro key cannot trade"), "READ_ONLY_KEY"),
        (RateLimited("etoro portfolio failed (HTTP 429)"), "SLOW_DOWN"),
        (ProviderUnavailable("ibkr accounts: IB Gateway not reachable"), "NO_ANSWER"),
        (ProviderError("unknown eToro account '7'", status=404), "ACCOUNT_GONE"),
        (ProviderError("snaptrade accounts failed (HTTP 400): bad", status=400), "REQUEST_REFUSED"),
        (UnknownGateway("no IB Gateway named 'x' in [brokers.ibkr.gateways]"), "NO_GATEWAY"),
        (ProviderError("snaptrade accounts: response is not JSON", status=200), "UNREADABLE"),
        (ProviderError("ibkr accounts: unexpected"), "UNREADABLE"),
    ],
)
def test_a_providers_failure_becomes_one_sentence(error, sentence):
    assert words.connection_words(error) == getattr(words, sentence)


def test_stonks_own_messages_stay_as_they_are():
    own = ConnectionsError("fake needs: token")
    assert words.connection_words(own) == "fake needs: token"
