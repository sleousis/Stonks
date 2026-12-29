"""The one door to the exchange library (REQ-LEAD-COIN-6): where it may be
imported, its pin, what its errors and logs say, and which tags and
endpoints never leave the PC."""

from __future__ import annotations

import ast
import logging
import re
import tomllib
import traceback
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Any, ClassVar

import pytest
import requests

from stonks.connections.base import (
    KeyReading,
    ProviderAuthError,
    ProviderError,
    ProviderUnavailable,
    RateLimit,
    RateLimited,
)
from stonks.execution.brokers.crypto.library import EndpointRefused, LibraryClient, OutcomeUnknown
from stonks.execution.brokers.crypto.profiles.base import ExchangeProfile, KeyInfo, RegisterEntry
from stonks.execution.brokers.crypto.profiles.kraken import KrakenProfile
from tests.fakes.kraken_server import API_KEY, PRIVATE_KEY, FakeKraken, _json

ROOT = Path(__file__).resolve().parents[2]
SECRETS = (API_KEY, PRIVATE_KEY)


def kraken(fake: FakeKraken) -> LibraryClient:
    return LibraryClient(
        KrakenProfile(), {"api_key": API_KEY, "private_key": PRIVATE_KEY}, transport=fake
    )


def buy(client: LibraryClient) -> Any:
    return client.write(
        "order", "create_order", "BTC/EUR", "market", "buy", 0.01, None,
        params={"clientOrderId": "ref-1"},
    )  # fmt: skip


# ---- one import, one pin ---------------------------------------------------------------


def test_the_library_is_imported_in_one_package_only():
    home = ROOT / "src" / "stonks" / "execution" / "brokers" / "crypto"
    users = set()
    for path in (ROOT / "src").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "ccxt" not in text:
            continue
        for node in ast.walk(ast.parse(text)):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
            if isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            if any(n.split(".")[0] == "ccxt" for n in names):
                users.add(path)
    assert users == {home / "library.py"}


def test_the_version_is_pinned_to_one_release():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    pins = [d for d in project["project"]["dependencies"] if d.startswith("ccxt")]
    assert len(pins) == 1
    assert re.fullmatch(r"ccxt==\d+\.\d+\.\d+", pins[0])


def test_starting_stonks_does_not_load_the_library():
    import subprocess
    import sys

    code = (
        "import sys; from stonks.connections.registry import provider_classes;"
        " assert 'kraken' in provider_classes(); print('ccxt' in sys.modules)"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


# ---- errors and logs carry no key ------------------------------------------------------


def _everything(exc: BaseException) -> str:
    """All a log could hold: the traceback and every chained error."""
    text = "".join(traceback.format_exception(exc)) + repr(exc) + repr(exc.args)
    seen: BaseException | None = exc
    while seen is not None:
        text += repr(vars(seen))
        seen = seen.__cause__ or seen.__context__
    return text


@pytest.mark.parametrize(
    "answer",
    [
        "EAPI:Invalid key",
        "EGeneral:Permission denied",
        "EAPI:Rate limit exceeded",
        "EAPI:Invalid nonce",
        "EOrder:Insufficient funds",
        "EGeneral:Internal error",
        503,
        requests.ConnectionError(f"failed for {API_KEY}"),
        requests.Timeout("Read timed out"),
    ],
)
def test_no_error_carries_the_key_or_the_signed_request(answer):
    fake = FakeKraken()
    client = kraken(fake)
    fake.script["AddOrder"].append(answer)
    with pytest.raises(ProviderError) as caught:
        buy(client)
    signature = fake.requests[-1].headers["API-Sign"]
    text = _everything(caught.value)
    for secret in (*SECRETS, signature, "nonce="):
        assert secret not in text
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


def test_nothing_reaches_a_log_at_debug_level(caplog):
    fake = FakeKraken()
    with caplog.at_level(logging.DEBUG):
        client = kraken(fake)
        buy(client)
        fake.script["AddOrder"].append("EAPI:Invalid key")
        with pytest.raises(ProviderAuthError):
            buy(client)
    signatures = [r.headers["API-Sign"] for r in fake.requests if "API-Sign" in r.headers]
    assert signatures
    logged = "\n".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    for secret in (*SECRETS, *signatures):
        assert secret not in logged


def test_the_library_keeps_no_copy_of_the_last_request():
    client = kraken(FakeKraken())
    buy(client)
    held = {k: v for k, v in vars(client._x).items() if k.startswith("last_") and v}
    assert not {k for k in held if "request_" in k and "timestamp" not in k.lower()}
    assert "last_http_response" not in held
    assert API_KEY not in repr(client)


def test_errors_keep_the_exchange_code_and_their_kind():
    fake = FakeKraken()
    client = kraken(fake)
    for code, kind in [
        ("EAPI:Invalid key", ProviderAuthError),
        ("EGeneral:Permission denied", ProviderAuthError),
        ("EAPI:Rate limit exceeded", RateLimited),
        ("EAPI:Invalid nonce", ProviderUnavailable),
        ("EOrder:Insufficient funds", ProviderError),
        ("EService:Market in cancel_only mode", ProviderUnavailable),
        ("EService:Unavailable", OutcomeUnknown),
    ]:
        fake.script["AddOrder"].append(code)
        with pytest.raises(kind) as caught:
            buy(client)
        assert code in str(caught.value)
        assert isinstance(caught.value, OutcomeUnknown) is (kind is OutcomeUnknown)


def test_a_read_without_an_answer_is_unavailable_and_never_unknown():
    fake = FakeKraken()
    client = kraken(fake)
    client.markets()
    fake.down = True
    with pytest.raises(ProviderUnavailable) as caught:
        client.read("balance", "fetch_balance")
    assert not isinstance(caught.value, OutcomeUnknown)


# ---- the allow-list ---------------------------------------------------------------------


@pytest.mark.parametrize("path", ["Withdraw", "WalletTransfer", "WithdrawAddresses"])
def test_an_endpoint_outside_the_list_is_never_called(path):
    fake = FakeKraken()
    client = kraken(fake)
    with pytest.raises(EndpointRefused):
        client.write("anything", f"privatePost{path}", {"asset": "XBT", "amount": "1"})
    assert not fake.called(path)


@pytest.mark.parametrize("extra", [{"leverage": "2"}, {"reduceOnly": True}, {"oflags": "viqc"}])
def test_an_order_with_leverage_or_unlisted_fields_is_never_sent(extra):
    fake = FakeKraken()
    client = kraken(fake)
    with pytest.raises(EndpointRefused):
        client.write("order", "create_order", "BTC/EUR", "market", "buy", 0.01, None, params=extra)
    assert not fake.called("AddOrder")


def test_two_clients_of_one_key_never_use_the_same_request_number(monkeypatch):
    """A key check and an order can run in the same millisecond, and Kraken
    refuses a number that is not above the last one of the key."""
    monkeypatch.setattr("ccxt.kraken.nonce", lambda self: 1_766_620_800_000)
    fake = FakeKraken()
    first, second = kraken(fake), kraken(fake)
    for client in (first, second, first):
        client.read("balance", "fetch_balance")
    numbers = [int(f["nonce"]) for f in fake.called("BalanceEx")]
    assert numbers == sorted(set(numbers)) and len(numbers) == 3


def test_a_partner_field_is_dropped_from_a_kraken_order():
    fake = FakeKraken()
    client = kraken(fake)
    client.write(
        "order", "create_order", "BTC/EUR", "market", "buy", 0.01, None,
        params={"clientOrderId": "ref-1", "broker": "AA11 PARTNER"},
    )  # fmt: skip
    (sent,) = fake.called("AddOrder")
    assert "broker" not in sent
    assert set(sent) - {"nonce"} <= KrakenProfile.order_fields["AddOrder"]


# ---- a library class that tags orders by default (OKX) ----------------------------------


class _OkxProfile(ExchangeProfile):
    """Not a registered exchange: the library class that sends a tag."""

    name: ClassVar[str] = "tagged"
    display_name: ClassVar[str] = "Tagged"
    library_id: ClassVar[str] = "okx"
    entity: ClassVar[RegisterEntry] = RegisterEntry(
        "Test Limited", "254900641D8KNHUZYX24", "IE", "Test", date(2025, 1, 1), date(2025, 2, 1)
    )
    key_fields: ClassVar[Mapping[str, str]] = {
        "api_key": "apiKey", "private_key": "secret", "password": "password",
    }  # fmt: skip
    keys_url: ClassVar[str] = "https://example.com/keys"
    endpoints: ClassVar[frozenset[str]] = frozenset(
        {"public/instruments", "asset/currencies", "trade/batch-orders"}
    )
    order_fields: ClassVar[Mapping[str, frozenset[str]]] = {
        "trade/batch-orders": frozenset(
            {"instId", "side", "ordType", "sz", "tdMode", "clOrdId", "tgtCcy", "px"}
        )
    }
    signed_headers: ClassVar[frozenset[str]] = frozenset(
        {"OK-ACCESS-KEY", "OK-ACCESS-SIGN", "OK-ACCESS-TIMESTAMP", "OK-ACCESS-PASSPHRASE"}
    )
    rate_limit: ClassVar[RateLimit] = RateLimit(600, 600)

    def inspect_key(self, client: LibraryClient) -> KeyInfo:
        return KeyInfo(KeyReading("undocumented"), "test")


class _FakeOkx(requests.adapters.BaseAdapter):
    def __init__(self) -> None:
        super().__init__()
        self.orders: list[Any] = []

    def close(self) -> None:
        pass

    def send(self, request: requests.PreparedRequest, **_: Any) -> requests.Response:
        import json

        if request.method == "GET":
            rows = [
                {"instType": "SPOT", "instId": "BTC-EUR", "baseCcy": "BTC", "quoteCcy": "EUR",
                 "tickSz": "0.1", "lotSz": "0.0001", "minSz": "0.0001", "state": "live",
                 "ctVal": "", "ctType": "", "settleCcy": "", "uly": "", "expTime": "",
                 "listTime": "1", "lever": ""}
            ] if "instType=SPOT" in (request.url or "") else []  # fmt: skip
            return _json(request, {"code": "0", "msg": "", "data": rows})
        body = request.body.decode() if isinstance(request.body, bytes) else request.body
        self.orders.append(json.loads(body or "[]"))
        done = [{"ordId": "1", "clOrdId": "mine", "sCode": "0", "sMsg": ""}]
        return _json(request, {"code": "0", "msg": "", "data": done})


def test_the_default_broker_tag_of_a_library_class_is_removed():
    import ccxt

    tag = ccxt.okx().options["brokerId"]  # the library's own default
    assert tag
    fake = _FakeOkx()
    client = LibraryClient(
        _OkxProfile(), {"api_key": "k" * 12, "private_key": "s" * 12, "password": "p" * 8},
        transport=fake,
    )  # fmt: skip
    client.write(
        "order", "create_order", "BTC/EUR", "limit", "buy", 0.01, 100.0,
        params={"clientOrderId": "mine"},
    )  # fmt: skip
    assert fake.orders
    text = str(fake.orders)
    assert tag not in text
    assert "tag" not in text
    assert "mine" in text
