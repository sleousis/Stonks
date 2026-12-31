"""One conformance suite for every broker adapter (REQ-LEAD-BRK-1, -2, -5).

The suite itself lives in ``tests/integration/brokers/test_broker_conformance.py``
and runs in the normal test run. It drives each adapter through the same
cases (:data:`CASES`) against the adapter's fake or official sandbox, and
checks that each case ends in the same ledger state wherever the broker
supports it.

This module is the part the app needs at run time:

- :func:`registered_adapters` names every adapter that can place orders:
  each ``[brokers].kind`` and the trading adapter of each connection
  provider. The suite fails when one of them has no harness.
- :data:`RECORD` (``conformance.json`` next to this file) holds, per
  adapter, a hash of its source files from the last time the suite passed.
  ``uv run python -m tools.broker_conformance`` runs the suite and rewrites
  it only when every case passed.
- :func:`route_gate` says whether a route may take orders: only when its
  adapter is in the record with the hash of the installed source. Any
  other route is offered read only, with the reason (REQ-LEAD-BRK-5).
- :func:`guard_route` puts that answer on a broker object: new orders are
  refused, while reads, reconciliation and cancels still work.

The hash reads text with ``\\n`` line ends, so a Windows checkout and a
Linux install of the same code agree.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Literal, NoReturn, get_args

from stonks.execution.brokers.base import BrokerKind, RouteNotProvenError

#: The cases every adapter goes through, in order.
ConformanceCase = Literal[
    "full_fill",
    "partial_fill",
    "rejection",
    "cancel",
    "cancel_races_fill",
    "login_error",
    "rate_limit",
    "restart_with_open_orders",
]
CASES: tuple[ConformanceCase, ...] = get_args(ConformanceCase)

#: The source files of each adapter, relative to the ``stonks`` package. A
#: folder means every ``.py`` file in it.
ADAPTER_SOURCES: Mapping[str, tuple[str, ...]] = {
    "simulated": ("execution/brokers/simulated.py", "backtest/simulated_broker.py"),
    "alpaca": ("execution/brokers/alpaca.py", "execution/brokers/alpaca_http.py"),
    "ibkr": ("execution/brokers/ibkr",),
    "etoro": ("execution/brokers/etoro",),
    # each crypto exchange is its own route: the shared broker and its profile
    "kraken": (
        "execution/brokers/crypto",
        "execution/brokers/crypto/profiles/base.py",
        "execution/brokers/crypto/profiles/kraken.py",
    ),
}

#: The adapter behind each connection provider that can trade.
PROVIDER_ADAPTERS: Mapping[str, str] = {
    "alpaca": "alpaca",
    "ibkr": "ibkr",
    "etoro": "etoro",
    "kraken": "kraken",
}

#: Providers that only exist for tests and demos. They move no money, so
#: the suite does not cover them and they are never gated.
TEST_DOUBLE_PROVIDERS: frozenset[str] = frozenset({"fake", "fake_portal", "fake_trading"})

RECORD_PATH = Path(__file__).with_name("conformance.json")
_PACKAGE = Path(__file__).resolve().parents[2]

#: Why a route only reads. Plain sentences the console shows as they are.
NOT_IN_SUITE = "Stonks has no broker checks for this route yet, so it only reads."
NOT_PASSED = (
    "This route changed since it last passed the broker checks, "
    "so it only reads until it passes them again."
)


def broker_kinds() -> tuple[str, ...]:
    """Every ``[brokers].kind``."""
    return tuple(get_args(BrokerKind))


def trading_providers() -> tuple[str, ...]:
    """Every registered connection provider that can place orders, test
    doubles left out."""
    from stonks.connections.base import Capability
    from stonks.connections.registry import provider_classes

    return tuple(
        name
        for name, cls in provider_classes().items()
        if Capability.TRADE in cls.capabilities and name not in TEST_DOUBLE_PROVIDERS
    )


def registered_adapters() -> tuple[str, ...]:
    """Every adapter that can place orders, by name. A trading provider
    with no adapter in :data:`PROVIDER_ADAPTERS` is named
    ``provider:<name>`` so the suite reports it as missing."""
    names = set(broker_kinds())
    for provider in trading_providers():
        names.add(PROVIDER_ADAPTERS.get(provider, f"provider:{provider}"))
    return tuple(sorted(names))


def _files(adapter: str) -> list[Path]:
    out: list[Path] = []
    for rel in ADAPTER_SOURCES[adapter]:
        path = _PACKAGE / rel
        out.extend(sorted(path.glob("*.py")) if path.is_dir() else [path])
    return out


def source_hash(adapter: str) -> str:
    """A hash of the adapter's installed source files (``\\n`` line ends)."""
    digest = hashlib.sha256()
    for path in _files(adapter):
        rel = path.relative_to(_PACKAGE).as_posix()
        text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        digest.update(rel.encode())
        digest.update(b"\0")
        digest.update(text.encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


@dataclass(frozen=True)
class AdapterRecord:
    """The last time an adapter passed the suite."""

    source_hash: str
    passed_on: str


@dataclass(frozen=True)
class ConformanceRecord:
    cases: tuple[str, ...]
    adapters: Mapping[str, AdapterRecord]

    def to_json(self) -> str:
        body = {
            "cases": list(self.cases),
            "adapters": {
                name: {"source_hash": a.source_hash, "passed_on": a.passed_on}
                for name, a in sorted(self.adapters.items())
            },
        }
        return json.dumps(body, indent=2) + "\n"


def load_record(path: Path = RECORD_PATH) -> ConformanceRecord:
    """The record on disk. A missing or broken file is an empty record:
    every route then only reads."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        adapters = {
            str(name): AdapterRecord(str(a["source_hash"]), str(a["passed_on"]))
            for name, a in dict(raw.get("adapters") or {}).items()
        }
        return ConformanceRecord(tuple(str(c) for c in raw.get("cases") or ()), adapters)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return ConformanceRecord((), {})


def build_record(adapters: Iterable[str], passed_on: str) -> ConformanceRecord:
    """A record that says ``adapters`` passed every case today."""
    return ConformanceRecord(
        CASES, {name: AdapterRecord(source_hash(name), passed_on) for name in sorted(adapters)}
    )


@dataclass(frozen=True)
class RouteGate:
    """Whether a route may take orders, and if not, why it only reads."""

    adapter: str | None
    may_trade: bool
    reason: str | None = None


def _gate(adapter: str, record: ConformanceRecord) -> RouteGate:
    entry = record.adapters.get(adapter)
    if adapter not in ADAPTER_SOURCES:
        return RouteGate(adapter, False, NOT_IN_SUITE)
    if entry is None or tuple(record.cases) != CASES or entry.source_hash != source_hash(adapter):
        return RouteGate(adapter, False, NOT_PASSED)
    return RouteGate(adapter, True)


@cache
def route_gate(adapter: str) -> RouteGate:
    """The gate of one adapter in this install (the record and the code
    never change while the app runs, so the answer is cached)."""
    return _gate(adapter, load_record())


def guard_route[B](broker: B, gate: RouteGate) -> B:
    """Refuse every new order on ``broker`` while its route has not passed
    the checks. On this very object, as the live stage guard does, so reads,
    reconciliation and cancels still work: a kill switch must reach the
    orders already resting there."""
    if gate.may_trade:
        return broker

    def refuse(*args: Any, **kwargs: Any) -> NoReturn:
        raise RouteNotProvenError(gate.reason or NOT_PASSED)

    # changing money for a buy that may not go out is an order too
    for method in ("place_order", "place_combo", "prefund"):
        if hasattr(broker, method):
            setattr(broker, method, refuse)
    return broker


def provider_gate(provider: str) -> RouteGate:
    """The gate of a connection provider's trading adapter. Test doubles
    always pass."""
    if provider in TEST_DOUBLE_PROVIDERS:
        return RouteGate(None, True)
    adapter = PROVIDER_ADAPTERS.get(provider)
    if adapter is None:
        return RouteGate(None, False, NOT_IN_SUITE)
    return route_gate(adapter)
