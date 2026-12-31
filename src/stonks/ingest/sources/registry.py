"""Source selection: map a source id (``--source eodhd``) to a configured
:class:`DataSource`.

Adding a source is one entry in :data:`_FACTORIES` plus its config
sub-model under ``[sources.<id>]``. Vendor modules are imported lazily so
picking one source never pays the import cost of another.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from stonks.config import SourcesConfig, secret_value
from stonks.ingest.sources.base import DataSource
from stonks.production.source_comparison import require_comparison


class SourceConfigError(ValueError):
    """The requested source is unknown or missing required configuration."""


def _build_eodhd(cfg: SourcesConfig) -> DataSource:
    return build_eodhd(cfg)


def build_eodhd(cfg: SourcesConfig, **options: Any) -> DataSource:
    """The EODHD source with extra keyword ``options`` (``metadata_workers``,
    ``news_limit``), for callers that tune it (the backfill)."""
    from stonks.ingest.sources.eodhd import EodhdDataSource

    eodhd = cfg.eodhd
    api_key = secret_value(eodhd.api_key)
    if not api_key:
        raise SourceConfigError(
            "EODHD_API_KEY is not set (add it to .env or your shell environment)"
        )
    source = EodhdDataSource(
        api_key=api_key,
        base_url=eodhd.base_url,
        timeout_seconds=eodhd.timeout_seconds,
        max_retries=eodhd.max_retries,
        retry_backoff_seconds=eodhd.retry_backoff_seconds,
        call_costs=eodhd.call_costs,
        **options,
    )
    source.set_answer_guard(cfg.guard)
    return source


def _build_yahoo(cfg: SourcesConfig) -> DataSource:
    from stonks.ingest.sources.yahoo import YahooDataSource

    yahoo = cfg.yahoo
    return YahooDataSource(
        timeout_seconds=yahoo.timeout_seconds,
        max_retries=yahoo.max_retries,
        retry_backoff_seconds=yahoo.retry_backoff_seconds,
        min_request_interval_seconds=yahoo.min_request_interval_seconds,
    )


def _build_defillama(cfg: SourcesConfig) -> DataSource:
    from stonks.ingest.sources.defillama import DefiLlamaDataSource

    llama = cfg.defillama
    return DefiLlamaDataSource(
        base_url=llama.base_url,
        timeout_seconds=llama.timeout_seconds,
        max_retries=llama.max_retries,
        retry_backoff_seconds=llama.retry_backoff_seconds,
        min_request_interval_seconds=llama.min_request_interval_seconds,
    )


_FACTORIES: dict[str, Callable[[SourcesConfig], DataSource]] = {
    "eodhd": _build_eodhd,
    "yahoo": _build_yahoo,
    "defillama": _build_defillama,
}

SOURCE_IDS: tuple[str, ...] = tuple(_FACTORIES)
DEFAULT_SOURCE_ID = "eodhd"


def build_source(source_id: str, cfg: SourcesConfig) -> DataSource:
    factory = _FACTORIES.get(source_id)
    if factory is None:
        raise SourceConfigError(f"unknown source {source_id!r}; choose one of {list(SOURCE_IDS)}")
    source = factory(cfg)
    try:  # a paid statement source needs its written comparison (REQ-LEAD-HIST-15)
        require_comparison(source_id, source.statement_terms)
    except ValueError as exc:
        raise SourceConfigError(str(exc)) from None
    source.set_answer_guard(cfg.guard)
    return source


#: Needs no key: what a scheduled price update reads while the default has none.
KEYLESS_SOURCE_ID = "yahoo"


def scheduled_source_id(cfg: SourcesConfig) -> str:
    """The source a scheduled price update reads when its job names none:
    the default once it is set up (EODHD with its key), else Yahoo. So an
    install with no key keeps its daily bars fresh instead of failing every
    day. Building a source makes no network call."""
    return DEFAULT_SOURCE_ID if source_ready(DEFAULT_SOURCE_ID, cfg) else KEYLESS_SOURCE_ID


def source_ready(source_id: str, cfg: SourcesConfig) -> bool:
    """Whether ``source_id`` is set up (EODHD with its key), so a scheduled
    job can skip instead of failing every day. Makes no network call."""
    try:
        build_source(source_id, cfg)
    except SourceConfigError:
        return False
    return True
