"""One module per exchange and nothing else (REQ-LEAD-COIN-5), and only
exchanges whose company was checked in the EU register (REQ-LEAD-COIN-7).

The contract tests run over every registered exchange, so a new profile is
held to them without a new test."""

from __future__ import annotations

import subprocess
import sys
import textwrap
from dataclasses import replace
from datetime import date

import pytest

from stonks.connections.base import Capability
from stonks.connections.registry import provider_classes
from stonks.connections.settings import ConnectionsConfig
from stonks.execution.brokers.crypto.profiles.base import ExchangeProfile, valid_lei
from stonks.execution.brokers.crypto.profiles.kraken import KrakenProfile
from stonks.execution.brokers.crypto.profiles.registry import exchange_profiles, register_exchange

EXCHANGES = sorted(exchange_profiles())


def test_kraken_is_the_first_exchange_and_the_only_one():
    # a second exchange waits for REQ-LEAD-COIN-19 (decision LEAD6)
    assert EXCHANGES == ["kraken"]


@pytest.mark.parametrize("name", EXCHANGES)
def test_every_exchange_names_its_company_and_when_it_was_checked(name):
    entity = exchange_profiles()[name].entity
    assert entity.problem() is None
    assert entity.legal_name
    assert valid_lei(entity.lei)
    assert entity.checked_on >= entity.authorised_on


@pytest.mark.parametrize("name", EXCHANGES)
def test_every_exchange_is_a_provider_with_its_own_keys_page(name):
    cls = provider_classes()[name]
    profile = exchange_profiles()[name]
    assert cls.display_name == profile.display_name
    assert cls.credential_fields == tuple(profile.key_fields)
    assert cls.keys_url == profile.keys_url
    assert cls.keys_url.startswith("https://")
    assert not cls.has_paper
    off = cls.capabilities_for(ConnectionsConfig())
    assert Capability.TRADE not in off
    on = cls.capabilities_for(ConnectionsConfig(crypto={"trading": True}))
    assert Capability.TRADE in on
    assert not {Capability.SHORT, Capability.OPTIONS} & on


@pytest.mark.parametrize("name", EXCHANGES)
def test_no_exchange_lists_an_endpoint_that_moves_money_or_borrows(name):
    profile = exchange_profiles()[name]
    for endpoint in profile.endpoints:
        assert not {"withdraw", "transfer", "earn", "stake", "borrow", "futures"} & {
            word for word in ("withdraw", "transfer", "earn", "stake", "borrow", "futures")
            if word in endpoint.lower()
        }  # fmt: skip
    for fields in profile.order_fields.values():
        lowered = {f.lower() for f in fields}
        assert not lowered & {"leverage", "reduce_only", "margin", "broker", "tag", "close"}


def test_an_exchange_without_a_checked_company_cannot_be_registered():
    class Unchecked(KrakenProfile):
        entity = replace(KrakenProfile.entity, lei="254900641D8KNHUZYX25")

    with pytest.raises(ValueError, match="legal entity identifier"):
        register_exchange("unchecked")(Unchecked)

    class Nameless(KrakenProfile):
        entity = replace(KrakenProfile.entity, legal_name=" ")

    with pytest.raises(ValueError, match="names no legal entity"):
        register_exchange("nameless")(Nameless)

    class Early(KrakenProfile):
        entity = replace(KrakenProfile.entity, checked_on=date(2020, 1, 1))

    with pytest.raises(ValueError, match="checked before"):
        register_exchange("early")(Early)
    assert not {"unchecked", "nameless", "early"} & set(exchange_profiles())


def test_lei_check_digits():
    assert valid_lei("254900641D8KNHUZYX24")
    assert valid_lei("9845003D98SCC2851458")
    assert not valid_lei("254900641D8KNHUZYX42")
    assert not valid_lei("")


def test_a_new_exchange_is_one_new_module(tmp_path):
    """Drop a profile module into the package: it becomes a provider with
    no other edit."""
    (tmp_path / "acme.py").write_text(
        textwrap.dedent(
            """
            from stonks.execution.brokers.crypto.profiles.kraken import KrakenProfile
            from stonks.execution.brokers.crypto.profiles.registry import register_exchange

            @register_exchange("acme")
            class AcmeProfile(KrakenProfile):
                display_name = "Acme"
                keys_url = "https://acme.example/keys"
            """
        ),
        encoding="utf-8",
    )
    code = (
        "import sys, stonks.execution.brokers.crypto.profiles as p;"
        " p.__path__.append(sys.argv[1]);"
        " from stonks.connections.registry import provider_classes;"
        " c = provider_classes()['acme'];"
        " print(c.display_name, c.keys_url, c.credential_fields, sorted(provider_classes()))"
    )
    done = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path)], capture_output=True, text=True, check=True
    )
    assert done.stdout.startswith("Acme https://acme.example/keys ('api_key', 'private_key')")
    assert "'kraken'" in done.stdout


def test_the_order_reference_is_fixed_and_one_kraken_accepts():
    import uuid

    profile: ExchangeProfile = KrakenProfile()
    ref = profile.order_ref("tick-1:BTC-EUR.CC")
    assert ref == profile.order_ref("tick-1:BTC-EUR.CC")
    assert ref != profile.order_ref("tick-2:BTC-EUR.CC")
    assert str(uuid.UUID(ref)) == ref  # Kraken's long UUID form
