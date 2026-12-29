"""DefiLlama on its recorded chain series."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Any, cast

from stonks.ingest.sources.base import DataSource
from stonks.ingest.sources.defillama import DefiLlamaDataSource
from tests.contract.sources.kit import Mode, Web, load

ARGS = {"fetch_chain_tvl": {"since": date(2026, 9, 20)}}


def _recorded(url: str, params: Mapping[str, str]) -> Any:
    if url.endswith("/v2/chains"):
        return [{"name": "Ethereum", "tvl": 7.0e10}, {"name": "Solana", "tvl": 1.0e10}]
    if url.endswith("/historicalChainTvl/ethereum"):
        return load("defillama", "ethereum_historical_chain_tvl.json")
    return None


def make(mode: Mode) -> DataSource:
    web = Web(mode, _recorded, lambda url, params: [])
    return DefiLlamaDataSource(session=cast(Any, web), max_retries=1, retry_backoff_seconds=0.0)
