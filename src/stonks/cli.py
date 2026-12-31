"""Typer CLI entrypoint — ``stonks`` command. Run ``stonks --help`` for the subcommand surface.

To browse the lake interactively, run ``uv run duckdb -ui data/lake.duckdb``
(requires the standalone DuckDB CLI on PATH: https://install.duckdb.org).
"""

from __future__ import annotations

import errno
import importlib
import os
import sys
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, NamedTuple, cast, get_args

import typer
from rich.table import Table
from rich.text import Text

from stonks import cli_app_writes as app_writes
from stonks import cli_common, cli_progress
from stonks.cli_common import (
    JSON_FLAG,
    ExitCode,
    bar_interval,
    check_tickers,
    console,
    err_console,
    json_object,
    print_json,
    typed_phrase,
)
from stonks.cli_forward import RunningApp, through_app
from stonks.config import Settings, configured_secrets, load_settings
from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.progress import counted
from stonks.core.types import AssetClass
from stonks.ingest.pipeline import IngestRunResult
from stonks.ingest.sources.base import DataSource, DataSourceError
from stonks.ingest.sources.eodhd import (
    EODHD_DEFAULT_MACRO_INDICATOR,
    EODHD_MACRO_INDICATORS,
    EodhdFreeTierError,
    classify_asset_class,
    eodhd_exchange_for_asset_class,
)
from stonks.ingest.sources.registry import (
    DEFAULT_SOURCE_ID,
    SOURCE_IDS,
    SourceConfigError,
    build_source,
)
from stonks.ingest.wiring import build_ingest_pipeline
from stonks.logging import configure_logging, get_logger, logs_to_stderr
from stonks.notify import notifier_from_settings
from stonks.ops.commands import app as ops_app
from stonks.registry.store import StrategyRegistry
from stonks.store.lake import DuckDBLake, LakeLocked
from stonks.store.state import SqliteState
from stonks.universes.commands import app as universe_app

_ASSET_CLASS_CHOICES: tuple[str, ...] = get_args(AssetClass)


def _validate_asset_class(value: str | None) -> str | None:
    if value is None or value in _ASSET_CLASS_CHOICES:
        return value
    raise typer.BadParameter(
        f"--asset-class must be one of {list(_ASSET_CLASS_CHOICES)}, got {value!r}"
    )


def _validate_iso_date(value: str | None) -> str | None:
    """Reject malformed date options at parse time with a usage error
    instead of letting ``date.fromisoformat`` raise a traceback later.
    Typer attaches the context and the option to the error itself."""
    if value is None:
        return value
    try:
        date.fromisoformat(value)
    except ValueError:
        raise typer.BadParameter(f"expected a date in YYYY-MM-DD format, got {value!r}") from None
    return value


def _strategy_applicable_classes(class_path: str) -> tuple[AssetClass, ...]:
    """Read ``applicable_asset_classes`` off a registered strategy's class
    object without instantiating it. Falls back to ``("equity",)`` when
    the import fails (registry has many entries; one broken module
    shouldn't fail the whole flow)."""
    try:
        module_name, cls_name = class_path.split(":", 1)
        module = importlib.import_module(module_name)
        cls = getattr(module, cls_name)
        return tuple(getattr(cls, "applicable_asset_classes", ("equity",)))
    except Exception:
        return ("equity",)


app = typer.Typer(add_completion=False, help="Stonks CLI")


db_app = typer.Typer(help="Database / lake operations")
ingest_app = typer.Typer(help="Update the market data")
registry_app = typer.Typer(help="Strategy registry operations")
app.add_typer(db_app, name="db")
app.add_typer(ingest_app, name="ingest")
app.add_typer(registry_app, name="registry")
app.add_typer(ops_app, name="backup")
app.add_typer(universe_app, name="universe")


#: Commands that run the app for other people: their own rows say how each
#: request came in, and the scheduler's have no credential.
_SERVERS = frozenset({"serve", "mcp", "schedule"})


@app.callback()
def _root(
    ctx: typer.Context,
    as_admin: str | None = typer.Option(
        None,
        "--as",
        metavar="EMAIL",
        help="act as this admin, so audit rows name them (default: the operator, service:cli)",
    ),
) -> None:
    """Stonks CLI. Shell commands act as the operator, the bootstrap admin,
    or with --as as a named admin (REQ-ACCT-ROLE-11)."""
    from stonks.accounts.credential import set_process_credential

    cli_common.set_acting_admin(as_admin)
    if ctx.invoked_subcommand != "serve":
        # A command's stdout is its result, so its log lines go to stderr.
        logs_to_stderr()
        ctx.call_on_close(lambda: logs_to_stderr(False))
    if ctx.invoked_subcommand not in _SERVERS:
        # Every audit row this command writes says it came from the shell.
        set_process_credential("cli")
        ctx.call_on_close(lambda: set_process_credential(None))


@app.command(
    "schedule",
    context_settings={
        "allow_extra_args": True,
        "ignore_unknown_options": True,
        "help_option_names": [],
    },
    add_help_option=False,
)
def schedule(ctx: typer.Context) -> None:
    """Built-in scheduler: run | next | runs | run-now JOB | check | metrics
    (``stonks schedule --help`` for options; ``\\[scheduler]`` in the config)."""
    from stonks.scheduling.__main__ import main as schedule_main

    raise typer.Exit(code=schedule_main(list(ctx.args), prog="stonks schedule"))


# ---- helpers ----------------------------------------------------------------


def _require_config() -> None:
    """serve and tick refuse to run on the looser code defaults: without a
    config file every shipped risk limit is gone."""
    from stonks.config import ConfigFileMissing, resolve_default_config_path

    path = resolve_default_config_path()
    if not path.is_file():
        err_console.print(f"[red]{ConfigFileMissing.__name__}: config file not found: {path}[/red]")
        raise typer.Exit(code=2)


def _settings() -> Settings:
    # CLI is the right place to materialize .env into the process env;
    # load_settings itself stays pure so tests can monkeypatch freely.
    from stonks.env_secrets import load_env

    load_env()
    settings = load_settings()
    configure_logging(level=settings.logging.level, secrets=configured_secrets(settings))
    # the admin's console overrides (stonks.config_overrides) on top of TOML
    from stonks.config_overrides import with_overrides

    return with_overrides(settings)


def _validate_source(value: str) -> str:
    if value in SOURCE_IDS:
        return value
    raise typer.BadParameter(f"--source must be one of {list(SOURCE_IDS)}, got {value!r}")


def _source_option() -> typer.models.OptionInfo:
    # A fresh OptionInfo per command: Typer mutates them during registration.
    return typer.Option(
        DEFAULT_SOURCE_ID,
        "--source",
        help=f"data source ({'|'.join(SOURCE_IDS)})",
        callback=_validate_source,
    )


def _build_source(settings: Settings, source_id: str) -> DataSource:
    try:
        return build_source(source_id, settings.sources)
    except SourceConfigError as exc:
        raise typer.BadParameter(str(exc)) from exc


def _list_tickers_or_usage_error(source: DataSource, exchange: str) -> list[str]:
    try:
        return source.list_tickers(exchange)
    except DataSourceError as exc:
        raise typer.BadParameter(
            f"source {source.source_id!r} cannot list tickers for {exchange!r} ({exc}); "
            "pass --tickers explicitly"
        ) from exc


def _open_lake(path: Path) -> DuckDBLake:
    return DuckDBLake(path)


def _parse_tickers(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [t.strip() for t in raw.split(",") if t.strip()]


def _validate_tickers_match_asset_class(tickers: list[str], asset_class: AssetClass) -> None:
    """Catch the copy-paste where ``--asset-class crypto --tickers
    BTC-USD.CC,AAPL.US`` would otherwise silently land an equity row
    inside a crypto-flagged ingest run.
    """
    mismatches = [
        (t, classify_asset_class(t)) for t in tickers if classify_asset_class(t) != asset_class
    ]
    if not mismatches:
        return
    detail = ", ".join(f"{t} (classified as {cls})" for t, cls in mismatches)
    raise typer.BadParameter(
        f"--asset-class={asset_class} but the following tickers don't match: {detail}"
    )


class PriceTickers(NamedTuple):
    """What a price ingest covers: named tickers, or a whole exchange."""

    tickers: list[str]
    exchange: str | None


def price_tickers(
    tickers: str | None, exchange: str | None, asset_class: str | None
) -> PriceTickers:
    """The tickers or the exchange the options name. With ``--asset-class``
    the named tickers must match the class, and a class other than equity
    names its own exchange."""
    named = _parse_tickers(tickers)
    if asset_class is not None:
        ac = cast(AssetClass, asset_class)
        if named:
            _validate_tickers_match_asset_class(named, ac)
        elif exchange is None:
            exchange = eodhd_exchange_for_asset_class(ac)
            if exchange is None:
                raise typer.BadParameter(
                    f"--asset-class={ac} doesn't map to a single exchange — equities "
                    "live on dozens of real exchanges (US/LSE/XETRA/…). "
                    "Pass --exchange or --tickers explicitly."
                )
    if not named and not exchange:
        raise typer.BadParameter("provide --tickers or --exchange (or --asset-class)")
    return PriceTickers(named, None if named else exchange)


def metadata_tickers(
    tickers: str | None, asset_class: str | None, source: Callable[[], DataSource]
) -> list[str]:
    """The named tickers, checked against ``--asset-class``, or every ticker
    the source lists for that class."""
    named = _parse_tickers(tickers)
    if asset_class is not None:
        ac = cast(AssetClass, asset_class)
        if named:
            _validate_tickers_match_asset_class(named, ac)
        else:
            exchange = eodhd_exchange_for_asset_class(ac)
            if exchange is None:
                raise typer.BadParameter(
                    f"--asset-class={ac} doesn't map to a single exchange — pass "
                    "--tickers explicitly for equity."
                )
            named = _list_tickers_or_usage_error(source(), exchange)
    if not named:
        raise typer.BadParameter("provide --tickers or --asset-class")
    return named


# ---- db ---------------------------------------------------------------------


def _refuse_unusable_data(settings: Settings) -> None:
    """Stop on a data folder that moved to Docker Compose (REQ-OPS-DEP-28)
    or that a restore left half done (REQ-OPS-BAK-7)."""
    from stonks.ops.restore_marker import unfinished_restore
    from stonks.ops.retired import refusal, retired_marker

    marker = retired_marker(settings.state.path)
    if marker is not None:
        reason = refusal(marker)
    else:
        unfinished = unfinished_restore(settings.state.path)
        if unfinished is None:
            return
        reason = unfinished.sentence()
    err_console.print("[red]refusing:[/red]", Text(reason))
    raise typer.Exit(code=2)


@db_app.command("init")
def db_init() -> None:
    """Create the lake + state files and apply pending migrations to each."""
    settings = _settings()
    _refuse_unusable_data(settings)
    with _open_lake(settings.lake.path) as lake:
        lake.migrate()
        lake_versions = lake.applied_migrations()
    with SqliteState(settings.state.path) as state:
        state.migrate()
        state_versions = state.applied_migrations()
    console.print(f"[green]lake ready[/green]  {settings.lake.path} (migrations: {lake_versions})")
    console.print(
        f"[green]state ready[/green] {settings.state.path} (migrations: {state_versions})"
    )


def _option_quote_sizes(lake: DuckDBLake) -> list[Any]:
    """Option quote rows and size per underlying (REQ-ADV-OPTDATA-16), empty
    when no quote is stored. ``[retention] option_quote_days`` bounds them."""
    from stonks.options.store import OptionStore

    if "option_quotes" not in lake.tables():
        return []
    return OptionStore(lake).underlyings()


def _option_quotes_table(summaries: list[Any]) -> Table:
    table = Table(title="option quotes per underlying (size before compression)")
    for col, justify in (("underlying", "left"), ("days", "right"), ("rows", "right")):
        table.add_column(col, justify=justify)  # type: ignore[arg-type]
    table.add_column("size", justify="right")
    for s in summaries:
        table.add_row(s.underlying, str(s.days), str(s.rows), f"{s.bytes / 1e6:.1f} MB")
    return table


@db_app.command("info")
def db_info(as_json: bool = JSON_FLAG) -> None:
    """Print tables and row counts for both the lake and the state DB."""
    settings = _settings()

    with _open_lake(settings.lake.path) as lake:
        lake_rows = {name: lake.count_rows(name) for name in sorted(lake.tables())}
        option_sizes = _option_quote_sizes(lake)
    with SqliteState(settings.state.path) as state:
        state_rows = {name: state.count_rows(name) for name in sorted(state.tables())}
    if as_json:
        print_json(
            {
                "lake": {"path": settings.lake.path, "tables": lake_rows},
                "option_quotes": option_sizes,
                "state": {"path": settings.state.path, "tables": state_rows},
            }
        )
        return
    console.print(_row_counts(f"lake: {settings.lake.path}", lake_rows))
    if option_sizes:
        console.print(_option_quotes_table(option_sizes))
    console.print(_row_counts(f"state: {settings.state.path}", state_rows))


def _row_counts(title: str, rows: dict[str, int]) -> Table:
    table = Table(title=title)
    table.add_column("table")
    table.add_column("rows", justify="right")
    for name, count in rows.items():
        table.add_row(name, str(count))
    return table


# ---- ingest -----------------------------------------------------------------


@ingest_app.callback()
def _ingest(
    reason: str | None = typer.Option(
        None, "--reason", help="why, kept in the audit log: stonks ingest --reason WHY prices ..."
    ),
) -> None:
    cli_common.set_shell_reason(reason)


@ingest_app.command("exchanges")
def ingest_exchanges(source_id: str = _source_option(), as_json: bool = JSON_FLAG) -> None:
    """List the exchanges supported by the configured data source."""
    import requests

    settings = _settings()
    source = _build_source(settings, source_id)
    try:
        rows = sorted(source.list_exchanges(), key=lambda r: r.code)
    except EodhdFreeTierError as exc:
        err_console.print(f"[yellow]exchanges endpoint blocked on free tier:[/yellow] {exc}")
        raise typer.Exit(code=2) from exc
    except requests.RequestException as exc:
        err_console.print(f"[red]exchanges fetch failed:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    if as_json:
        print_json(rows)
        return
    table = Table(title=f"exchanges: {source.source_id}")
    table.add_column("code")
    table.add_column("name")
    table.add_column("country")
    table.add_column("currency")
    table.add_column("MIC")
    for row in rows:
        table.add_row(
            row.code,
            row.name or "",
            row.country or "",
            row.currency or "",
            row.operating_mic or "",
        )
    console.print(table)
    console.print(f"[dim]{len(rows)} exchanges[/dim]")


@ingest_app.command("prices")
@through_app(app_writes.ingest_prices, audit="ingest.start")
def ingest_prices(
    tickers: str | None = typer.Option(
        None,
        "--tickers",
        callback=check_tickers,
        help="comma-separated tickers, e.g. AAPL.US,MSFT.US",
    ),
    exchange: str | None = typer.Option(
        None, "--exchange", help="fetch all tickers on this exchange (e.g. US)"
    ),
    asset_class: str | None = typer.Option(
        None,
        "--asset-class",
        help=(
            f"restrict / discover the universe by asset class ({'|'.join(_ASSET_CLASS_CHOICES)}). "
            "For non-equity classes, omitting --tickers and --exchange auto-resolves to EODHD's "
            "virtual exchange (crypto→CC, commodity→COMM, bond→GBOND). "
            "Equity has many real exchanges and requires --exchange or --tickers."
        ),
        callback=_validate_asset_class,
    ),
    since: str | None = typer.Option(
        None,
        "--since",
        help="earliest date (YYYY-MM-DD); omit to fetch full history",
        callback=_validate_iso_date,
    ),
    until: str | None = typer.Option(
        None, "--until", help="latest date (YYYY-MM-DD)", callback=_validate_iso_date
    ),
    source_id: str = _source_option(),
) -> None:
    settings = _settings()
    source = _build_source(settings, source_id)

    names = price_tickers(tickers, exchange, asset_class)
    with _open_lake(settings.lake.path) as lake:
        lake.migrate()
        ticker_list = names.tickers
        if not ticker_list and names.exchange:
            ticker_list = _list_tickers_or_usage_error(source, names.exchange)
        if not ticker_list:
            raise typer.BadParameter("provide --tickers or --exchange (or --asset-class)")

        since_d = date.fromisoformat(since) if since else None
        until_d = date.fromisoformat(until) if until else None

        pipeline = build_ingest_pipeline(settings, source, lake)
        result = pipeline.run_prices(ticker_list, since=since_d, until=until_d)

    _finish(result)


@ingest_app.command("fundamentals")
@through_app(app_writes.ingest_fundamentals, audit="ingest.start")
def ingest_fundamentals(
    tickers: str = typer.Option(
        ..., "--tickers", callback=check_tickers, help="comma-separated tickers"
    ),
    asset_class: str | None = typer.Option(
        None,
        "--asset-class",
        help=(
            "accepted for symmetry with `ingest prices` / `ingest metadata`, but only "
            f"`equity` is valid: financial statements don't apply to crypto / commodity / bond. "
            f"Allowed: {'|'.join(_ASSET_CLASS_CHOICES)}."
        ),
        callback=_validate_asset_class,
    ),
    source_id: str = _source_option(),
) -> None:
    """Pull income / balance-sheet / cash-flow statements per ticker.

    Deliberately does not auto-discover a universe via `--asset-class`
    (unlike `ingest prices` / `ingest metadata`): financial statements
    are equity-only by construction, so the natural multi-asset workflow
    here is "name the equity tickers explicitly". Non-equity tickers
    are rejected up-front rather than letting the EODHD adapter silently
    no-op the request.
    """
    settings = _settings()
    source = _build_source(settings, source_id)

    if asset_class is not None and asset_class != "equity":
        raise typer.BadParameter(
            f"`ingest fundamentals` is equity-only (income / balance / cashflow "
            f"statements). --asset-class={asset_class} is not supported here; "
            "use `ingest metadata` for crypto / bond / commodity profile data."
        )

    ticker_list = _parse_tickers(tickers)
    non_equity = [t for t in ticker_list if classify_asset_class(t) != "equity"]
    if non_equity:
        joined = ", ".join(non_equity)
        raise typer.BadParameter(
            f"`ingest fundamentals` is equity-only (income / balance / cashflow "
            f"statements). The following tickers are non-equity: {joined}. "
            "Use `ingest metadata` for crypto / bond / commodity profile data."
        )

    with _open_lake(settings.lake.path) as lake:
        lake.migrate()
        pipeline = build_ingest_pipeline(settings, source, lake)
        result = pipeline.run_fundamentals(ticker_list)
        # BL-36: re-check the accounting identities of what just landed.
        report = _audit(settings, lake, ticker_list)

    _print_result(result)
    _print_audit(report)
    _fail_when_nothing_worked([result])


def _audit(settings: Settings, lake: DuckDBLake, tickers: list[str] | None) -> Any:
    """Run the statement audit at the ``[audit]`` tolerances."""
    from stonks.store.audit import audit_statements, build_checks

    return audit_statements(lake, tickers, checks=build_checks(settings.audit.tolerances()))


def _print_audit(report: Any) -> None:
    if not report.counts:
        console.print("statement audit: [green]no flags[/green]")
        return
    table = Table(title=f"statement audit: {counted(report.n_flags, 'flag')}")
    for col in ("check", "flags"):
        table.add_column(col)
    for check_id, n in sorted(report.counts.items()):
        table.add_row(check_id, str(n))
    console.print(table)


@ingest_app.command("metadata")
@through_app(app_writes.ingest_metadata, audit="ingest.start")
def ingest_metadata(
    tickers: str | None = typer.Option(
        None, "--tickers", callback=check_tickers, help="comma-separated tickers"
    ),
    asset_class: str | None = typer.Option(
        None,
        "--asset-class",
        help=(
            f"discover the universe by asset class ({'|'.join(_ASSET_CLASS_CHOICES)}); "
            "for non-equity classes, omitting --tickers auto-resolves to EODHD's virtual exchange. "
            "When --tickers is also given, validates each one's classification matches."
        ),
        callback=_validate_asset_class,
    ),
    source_id: str = _source_option(),
) -> None:
    """Pull the full metadata bundle per ticker.

    For equity tickers, that's profile + dividends + splits + insider
    trades + news + sentiment + analyst estimates + ratings + shares
    outstanding + employee count + market cap history + segmentations.
    For crypto / bond / commodity tickers, the equity-shaped surface is
    skipped and only the asset-class-specific profile (crypto_profile /
    bond_profile / commodity_contract) is populated.
    """
    settings = _settings()
    source = _build_source(settings, source_id)

    with _open_lake(settings.lake.path) as lake:
        lake.migrate()
        ticker_list = metadata_tickers(tickers, asset_class, lambda: source)
        pipeline = build_ingest_pipeline(settings, source, lake)
        result = pipeline.run_metadata(ticker_list)

    _finish(result)


@ingest_app.command("intraday")
@through_app(app_writes.ingest_intraday, audit="ingest.start")
def ingest_intraday(
    tickers: str = typer.Option(
        ..., "--tickers", callback=check_tickers, help="comma-separated tickers"
    ),
    interval: str = typer.Option(
        "5m",
        "--interval",
        help="native intraday: eodhd 1m|5m|1h, yahoo 1m|5m|15m|30m|1h",
        callback=bar_interval,
    ),
    since: str | None = typer.Option(
        None, "--since", help="earliest date (YYYY-MM-DD)", callback=_validate_iso_date
    ),
    until: str | None = typer.Option(
        None, "--until", help="latest date (YYYY-MM-DD)", callback=_validate_iso_date
    ),
    source_id: str = _source_option(),
) -> None:
    """Pull sub-daily OHLCV bars at a native intraday interval (EODHD:
    1m, 5m, 1h; Yahoo: 1m, 5m, 15m, 30m, 1h within Yahoo's lookback
    limits). Coarser sub-daily bars (4h, 6h, 12h) are produced by
    ``stonks ingest aggregate``."""
    from stonks.core.interval import Interval

    settings = _settings()
    source = _build_source(settings, source_id)
    parsed = Interval.parse(interval)

    with _open_lake(settings.lake.path) as lake:
        lake.migrate()
        ticker_list = _parse_tickers(tickers)
        since_d = date.fromisoformat(since) if since else None
        until_d = date.fromisoformat(until) if until else None
        pipeline = build_ingest_pipeline(settings, source, lake)
        result = pipeline.run_intraday_bars(ticker_list, parsed, since=since_d, until=until_d)

    _finish(result)


@ingest_app.command("macro")
@through_app(app_writes.ingest_macro, audit="ingest.start")
def ingest_macro(
    countries: str = typer.Option(
        ...,
        "--countries",
        help="comma-separated ISO 3166-1 alpha-3 country codes, e.g. USA,DEU,GBR",
    ),
    indicators: str | None = typer.Option(
        None,
        "--indicators",
        help=(
            "comma-separated macro indicator keys (snake_case). "
            "Omit to fall back to EODHD's default ('gdp_current_usd'); "
            "pass 'all' to load the full vendor catalog. "
            "Reference list: https://eodhd.com/financial-apis/macroeconomics-data-api/"
        ),
    ),
    source_id: str = _source_option(),
) -> None:
    """Pull macroeconomic time series for one or more countries and indicators.

    Each (country, indicator) pair is one EODHD call; rows are upserted into
    the ``macro_indicators`` lake table keyed by
    ``(country_iso, indicator, observation_date)``. Re-running is idempotent;
    vendor revisions to a previously-published value land in place.
    """
    settings = _settings()
    source = _build_source(settings, source_id)

    country_list = _parse_tickers(countries)
    if not country_list:
        raise typer.BadParameter("--countries requires at least one ISO-3 code")
    # ``isalpha()`` returns True for non-ASCII letters (Greek, Cyrillic,
    # accented Latin); the explicit ``isascii()`` keeps the check aligned
    # with the "three ASCII letters" promise we make to operators.
    bad_countries = [c for c in country_list if len(c) != 3 or not (c.isascii() and c.isalpha())]
    if bad_countries:
        raise typer.BadParameter(
            f"--countries entries must be ISO 3166-1 alpha-3 (e.g. USA); invalid: {bad_countries}"
        )
    country_list = [c.upper() for c in country_list]

    if indicators is None:
        indicator_list: list[str] = [EODHD_DEFAULT_MACRO_INDICATOR]
    elif indicators.strip().lower() == "all":
        indicator_list = list(EODHD_MACRO_INDICATORS)
    else:
        indicator_list = _parse_tickers(indicators)
        if not indicator_list:
            raise typer.BadParameter("--indicators must be non-empty (or omitted, or 'all')")

    with _open_lake(settings.lake.path) as lake:
        lake.migrate()
        pipeline = build_ingest_pipeline(settings, source, lake)
        result = pipeline.run_macro_indicators(
            countries=country_list,
            indicators=indicator_list,
        )

    _finish(result)


@ingest_app.command("tvl")
@through_app(app_writes.ingest_tvl, audit="ingest.start")
def ingest_tvl(
    chains: str = typer.Option(
        ...,
        "--chains",
        help="comma-separated chain names, e.g. ethereum,solana (case-insensitive)",
    ),
    since: str | None = typer.Option(
        None,
        "--since",
        help="earliest observation date (YYYY-MM-DD); omit for the full history",
        callback=_validate_iso_date,
    ),
    source_id: str = typer.Option(
        "defillama",
        "--source",
        help=f"data source ({'|'.join(SOURCE_IDS)}); TVL is served by defillama",
        callback=_validate_source,
    ),
) -> None:
    """Pull daily DeFi total value locked per chain into ``defi_tvl``.

    Each chain is one unit in the ``ingest_runs`` row (an unknown chain
    soft-fails without blocking the rest). Re-running is idempotent.
    """
    from stonks.ingest.sources.defillama import normalize_chain

    chain_list = [normalize_chain(c) for c in _parse_tickers(chains)]
    if not chain_list:
        raise typer.BadParameter("--chains requires at least one chain name")
    settings = _settings()
    source = _build_source(settings, source_id)
    since_d = date.fromisoformat(since) if since else None

    with _open_lake(settings.lake.path) as lake:
        lake.migrate()
        pipeline = build_ingest_pipeline(settings, source, lake)
        result = pipeline.run_defi_tvl(chain_list, since=since_d)

    _finish(result)


@ingest_app.command("fx")
@through_app(app_writes.ingest_fx, audit="ingest.start")
def ingest_fx(
    pairs: str | None = typer.Option(
        None,
        "--pairs",
        help="comma-separated currency pairs, e.g. EURUSD,GBPUSD (base then quote); "
        "default: every pair the portfolios need",
    ),
    since: str | None = typer.Option(
        None, "--since", help="earliest day (YYYY-MM-DD)", callback=_validate_iso_date
    ),
    source_id: str = typer.Option(
        DEFAULT_SOURCE_ID,
        "--source",
        help=f"data source ({'|'.join(SOURCE_IDS)}); FX rates are served by eodhd",
        callback=_validate_source,
    ),
) -> None:
    """Pull daily FX rates into ``fx_rates``: the pairs you name, or with
    none the ones the portfolios need (what the daily ``ingest_fx`` job does).
    Each pair is one unit of the ``ingest_runs`` row, so a bad pair never blocks the rest."""
    from stonks.ingest.fx import parse_pairs

    try:
        pair_list = parse_pairs(pairs) if pairs is not None else []
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--pairs") from None
    if pairs is not None and not pair_list:
        raise typer.BadParameter("--pairs requires at least one pair", param_hint="--pairs")
    settings = _settings()
    source = _build_source(settings, source_id)
    since_d = date.fromisoformat(since) if since else None
    with _open_lake(settings.lake.path) as lake:
        lake.migrate()
        pipeline = build_ingest_pipeline(settings, source, lake)
        starts = None
        if pairs is None:
            from stonks.fx.needs import needed_conversions, pairs_to_load

            with SqliteState(settings.state.path) as state:
                today = SYSTEM_CLOCK.now().date()
                starts = pairs_to_load(lake, needed_conversions(state, lake, today=today))
            pair_list = list(starts)
            if not pair_list:
                typer.echo("no exchange rate needed: every holding is in its base currency")
                return
        # a first day you give wins over each pair's own
        result = pipeline.run_fx_rates(pair_list, since=since_d, starts=None if since_d else starts)
    _finish(result)


@ingest_app.command("borrow")
@through_app(app_writes.ingest_borrow, audit="ingest.start")
def ingest_borrow(
    markets: str | None = typer.Option(
        None,
        "--markets",
        help="comma-separated IBKR short stock markets, e.g. usa,uk "
        "(default: \\[sources.ibkr_borrow] markets)",
    ),
) -> None:
    """Pull today's stock borrow rates from IBKR's public short stock files
    into ``borrow_rates``. Each market is one unit of the
    ``ingest_runs`` row. Re-running the same day is idempotent."""
    from stonks.ingest.sources.ibkr_borrow import SHORT_STOCK_MARKETS, IbkrBorrowDataSource

    settings = _settings()
    cfg = settings.sources.ibkr_borrow
    chosen = [m.lower() for m in _parse_tickers(markets)] if markets else list(cfg.markets)
    unknown = [m for m in chosen if m not in SHORT_STOCK_MARKETS]
    if unknown or not chosen:
        raise typer.BadParameter(
            f"--markets must be some of {sorted(SHORT_STOCK_MARKETS)}", param_hint="--markets"
        )
    source = IbkrBorrowDataSource.from_config(cfg)
    with _open_lake(settings.lake.path) as lake:
        lake.migrate()
        pipeline = build_ingest_pipeline(settings, source, lake)
        result = pipeline.run_borrow_rates(chosen)
    _finish(result)


@ingest_app.command("funds")
@through_app(app_writes.ingest_funds, audit="ingest.start")
def ingest_funds(
    tickers: str = typer.Option(
        ..., "--tickers", callback=check_tickers, help="comma-separated funds, e.g. SPY.US,QQQ.US"
    ),
    source_id: str = typer.Option(
        DEFAULT_SOURCE_ID,
        "--source",
        help=f"data source ({'|'.join(SOURCE_IDS)})",
        callback=_validate_source,
    ),
) -> None:
    """Pull each fund's latest holdings (an ETF's stocks and their weights)
    into ``fund_holdings``. Insights then show your real
    weight in a name across the funds you hold. Each fund is one unit of
    the ``ingest_runs`` row, and a re-run is idempotent."""
    settings = _settings()
    source = _build_source(settings, source_id)
    with _open_lake(settings.lake.path) as lake:
        lake.migrate()
        pipeline = build_ingest_pipeline(settings, source, lake)
        result = pipeline.run_fund_holdings(_parse_tickers(tickers))
    _finish(result)


@ingest_app.command("edgar")
@through_app(app_writes.ingest_edgar, audit="ingest.start")
def ingest_edgar(
    tickers: str | None = typer.Option(
        None,
        "--tickers",
        callback=check_tickers,
        help="US tickers for filings and insider trades, e.g. AAPL.US",
    ),
    filers: str | None = typer.Option(
        None, "--filers", help="manager CIKs for 13F holdings, e.g. 1067983"
    ),
    kinds: str = typer.Option(
        "filings,insiders",
        "--kinds",
        help="comma-separated: filings, insiders, holdings, facts (statement figures as filed)",
    ),
    since: str | None = typer.Option(
        None, "--since", help="earliest acceptance day (YYYY-MM-DD)", callback=_validate_iso_date
    ),
    until: str | None = typer.Option(
        None, "--until", help="latest acceptance day (YYYY-MM-DD)", callback=_validate_iso_date
    ),
) -> None:
    """Pull SEC EDGAR filings into the lake: filings with
    their acceptance time and 8-K items, Form 4 insider trades, 13F
    holdings and statement figures as filed, each correction a new version.
    Needs \\[sources.edgar] user_agent (a name and an email)."""
    from stonks.ingest.sources.base import DataSourceError
    from stonks.ingest.sources.edgar import EdgarDataSource

    chosen = {k.strip() for k in kinds.split(",") if k.strip()}
    unknown = chosen - {"filings", "insiders", "holdings", "facts"}
    if unknown or not chosen:
        raise typer.BadParameter(
            "--kinds takes filings, insiders, holdings and facts", param_hint="--kinds"
        )
    names = _parse_tickers(tickers) if tickers else []
    ciks = [c.strip() for c in (filers or "").split(",") if c.strip()]
    if chosen & {"filings", "insiders", "facts"} and not names:
        raise typer.BadParameter(
            "name --tickers for filings, insiders or facts", param_hint="--tickers"
        )
    if "holdings" in chosen and not ciks:
        raise typer.BadParameter("name --filers for holdings", param_hint="--filers")
    if not all(c.isdigit() for c in ciks):
        raise typer.BadParameter("a filer is a numeric CIK", param_hint="--filers")
    settings = _settings()
    try:
        source = EdgarDataSource.from_config(settings.sources.edgar)
    except DataSourceError as exc:
        raise typer.BadParameter(str(exc)) from None
    since_d = date.fromisoformat(since) if since else None
    until_d = date.fromisoformat(until) if until else None
    with _open_lake(settings.lake.path) as lake:
        lake.migrate()
        from stonks.ingest.sec_match import delisted_us_ciks

        source.use_ciks(delisted_us_ciks(lake))  # delisted names (REQ-LEAD-HIST-11)
        pipeline = build_ingest_pipeline(settings, source, lake)
        results: list[IngestRunResult] = []
        if "filings" in chosen:
            forms = list(settings.sources.edgar.forms) or None
            results.append(pipeline.run_filings(names, since=since_d, until=until_d, forms=forms))
            _print_result(results[-1])
        if "insiders" in chosen:
            results.append(pipeline.run_insider_filings(names, since=since_d, until=until_d))
            _print_result(results[-1])
        if "holdings" in chosen:
            results.append(pipeline.run_institutional_holdings(ciks, since=since_d, until=until_d))
            _print_result(results[-1])
        if "facts" in chosen:
            results.append(pipeline.run_filed_facts(names))
            _print_result(results[-1])
    _fail_when_nothing_worked(results)


@ingest_app.command("europe")
@through_app(app_writes.ingest_europe, audit="ingest.start")
def ingest_europe(
    tickers: str | None = typer.Option(
        None,
        "--tickers",
        callback=check_tickers,
        help="EU and UK tickers, e.g. DBG.PA (default: every one whose LEI the lake knows)",
    ),
    since: str | None = typer.Option(
        None, "--since", help="first year to read, by any day in it", callback=_validate_iso_date
    ),
) -> None:
    """Pull the yearly figures of EU and UK companies from the free European
    filings index. Each figure counts only from the day after the index added
    its report. The index is not complete, and Germany and Ireland are
    missing."""
    from stonks.app.ingest_kinds import run_europe

    settings = _settings()
    since_d = date.fromisoformat(since) if since else None
    names = _parse_tickers(tickers) if tickers else None
    with _open_lake(settings.lake.path) as lake:
        lake.migrate()
        try:
            _print_result(run_europe(settings, lake, names, since=since_d))
        except ValueError as exc:
            raise typer.BadParameter(str(exc)) from None


@ingest_app.command("aggregate")
@through_app(app_writes.ingest_aggregate, audit="ingest.start")
def ingest_aggregate(
    tickers: str = typer.Option(
        ..., "--tickers", callback=check_tickers, help="comma-separated tickers"
    ),
    source_interval: str = typer.Option(
        ..., "--from", help="source interval (e.g. 1h, 1d, 1mo)", callback=bar_interval
    ),
    target_interval: str = typer.Option(
        ...,
        "--to",
        help="target interval (must be coarser, e.g. 4h, 3d, 6mo)",
        callback=bar_interval,
    ),
) -> None:
    """Derive coarser-interval bars by time-bucketing stored source bars.
    Source bars must already be in the lake (from ``ingest prices`` or
    ``ingest intraday``)."""
    from stonks.core.interval import Interval

    settings = _settings()
    src_iv = Interval.parse(source_interval)
    tgt_iv = Interval.parse(target_interval)
    if tgt_iv.seconds <= src_iv.seconds:
        raise typer.BadParameter(
            f"{tgt_iv.code} must be coarser than {src_iv.code}", param_hint="--to"
        )

    with _open_lake(settings.lake.path) as lake:
        lake.migrate()
        ticker_list = _parse_tickers(tickers)
        for ticker in ticker_list:
            delta = lake.aggregate_bars(ticker, src_iv, tgt_iv)
            console.print(f"[green]{ticker}[/green] {src_iv.code} → {tgt_iv.code}  +{delta} rows")


@ingest_app.command("all-intervals")
@through_app(app_writes.ingest_all_intervals, audit="ingest.start")
def ingest_all_intervals(
    tickers: str = typer.Option(
        ..., "--tickers", callback=check_tickers, help="comma-separated tickers"
    ),
    since: str | None = typer.Option(
        None,
        "--since",
        help="earliest date (YYYY-MM-DD); applies to daily + intraday fetches",
        callback=_validate_iso_date,
    ),
    until: str | None = typer.Option(
        None, "--until", help="latest date (YYYY-MM-DD)", callback=_validate_iso_date
    ),
    intraday_since: str | None = typer.Option(
        None,
        "--intraday-since",
        help="separate start date for intraday pulls (1m/5m/1h); defaults to --since if omitted, "
        "but EODHD caps 1m history at ~120 days so setting this explicitly avoids long failing fetches",
        callback=_validate_iso_date,
    ),
    source_id: str = _source_option(),
) -> None:
    """Populate every canonical interval for each ticker: native 1m / 5m /
    1h / 1d from the source, plus derived 4h / 6h / 12h / 3d / 5d / 1w /
    1mo / 6mo / 1y / 5y via aggregation."""
    from stonks.ingest.derive import ingest_all_intervals as ingest_every_interval

    settings = _settings()
    source = _build_source(settings, source_id)

    since_d = date.fromisoformat(since) if since else None
    until_d = date.fromisoformat(until) if until else None
    intraday_since_d = date.fromisoformat(intraday_since) if intraday_since else since_d

    with _open_lake(settings.lake.path) as lake:
        lake.migrate()
        ticker_list = _parse_tickers(tickers)
        pipeline = build_ingest_pipeline(settings, source, lake)

        results = ingest_every_interval(
            pipeline,
            lake,
            ticker_list,
            since=since_d,
            until=until_d,
            intraday_since=intraday_since_d,
            on_step=lambda line: err_console.print(f"[bold]→ {line}[/bold]"),
            on_result=_print_result,
            on_failure=lambda line: err_console.print(line, style="red", markup=False),
        )
    _fail_when_nothing_worked(results)


def _finish(result: IngestRunResult) -> None:
    """Print the run and end the command."""
    _print_result(result)
    _fail_when_nothing_worked([result])


def _fail_when_nothing_worked(results: Sequence[IngestRunResult]) -> None:
    """Exit 1 when every ticker of every run failed (REQ-API-CLI-3), the
    rule that also fails the app's ingest job. A partly failed update exits 0
    and its line has the counts."""
    if any(r.tickers_failed for r in results) and not any(r.tickers_ok for r in results):
        raise typer.Exit(ExitCode.FAILED)


def _print_result(result: IngestRunResult) -> None:
    color = {"ok": "green", "partial": "yellow", "error": "red"}.get(result.status, "white")
    console.print(
        f"[{color}]run #{result.run_id} — kind={result.kind} status={result.status} "
        f"ok={result.tickers_ok} failed={result.tickers_failed}[/{color}]"
    )


def _open_registry(settings: Settings) -> tuple[SqliteState, StrategyRegistry]:
    state = SqliteState(settings.state.path)
    return state, StrategyRegistry(state=state, artifacts_dir=settings.registry.artifacts_dir)


def _status_words(status: str | None) -> str:
    """``On trial (shadow)``: the console's word with the code the options
    take (REQ-STRAT-UI-9)."""
    from stonks.app.strategy_names import status_label

    word = status_label(status)
    return f"{word} ({status})" if word else str(status)


@registry_app.command("list")
def registry_list(
    status: str | None = typer.Option(
        None,
        "--status",
        help="filter by status (active|shadow|retired)",
        callback=lambda value: _choice("--status", ("active", "shadow", "retired"))(value),
    ),
    asset_class: str | None = typer.Option(
        None,
        "--asset-class",
        help="filter to strategies whose applicable_asset_classes include this class "
        f"({'|'.join(_ASSET_CLASS_CHOICES)})",
        callback=_validate_asset_class,
    ),
    as_json: bool = JSON_FLAG,
) -> None:
    """List registered strategies with their status."""
    settings = _settings()
    state, registry = _open_registry(settings)
    try:
        handles = registry.list_all(status=status)
        if asset_class is not None:
            # Read the class attribute via importlib so we don't run any
            # strategy constructor just to introspect a ClassVar.
            handles = [
                h for h in handles if asset_class in _strategy_applicable_classes(h.class_path)
            ]
        if as_json:
            print_json(handles)
            return
        title = f"strategies ({status or 'all'}"
        if asset_class is not None:
            title += f", asset_class={asset_class}"
        title += ")"
        table = Table(title=title)
        table.add_column("id", no_wrap=True, overflow="fold")
        for col in ("status", "class_path", "params", "created_at"):
            table.add_column(col)
        for h in handles:
            table.add_row(
                h.id,
                _status_words(h.status),
                h.class_path,
                ",".join(f"{k}={v}" for k, v in sorted(h.params.items())),
                h.created_at,
            )
        console.print(table)
    finally:
        state.close()


@registry_app.command("show")
def registry_show(strategy_id: str, as_json: bool = JSON_FLAG) -> None:
    """Show one strategy: status, class, artifact folder and params."""
    settings = _settings()
    state, registry = _open_registry(settings)
    try:
        handles = registry.list_all()
        match = next((h for h in handles if h.id == strategy_id), None)
        if match is None:
            err_console.print(f"[red]no strategy with id {strategy_id!r}[/red]")
            raise typer.Exit(code=1)
        if as_json:
            print_json({"strategy": match, "survival_reports": registry.get_reports(strategy_id)})
            return
        console.print(f"[bold]{match.id}[/bold]  status=[cyan]{match.status}[/cyan]")
        console.print(f"class_path: {match.class_path}")
        console.print(f"artifact_path: {match.artifact_path}")
        console.print(f"params: {match.params}")
        reports = registry.get_reports(strategy_id)
        rtable = Table(title="survival reports")
        for col in ("test_id", "passed", "metrics"):
            rtable.add_column(col)
        for r in reports:
            rtable.add_row(r.test_id, _passed_word(r), str(dict(r.metrics)))
        console.print(rtable)
    finally:
        state.close()


def _cli_actor() -> str:
    """``cli:<os user>``: who this command is audited under, or
    ``user:<id>`` of the admin named by ``--as``."""
    return cli_common.shell_actor_name()


def _reason_option() -> typer.models.OptionInfo:
    return typer.Option(None, "--reason", help="why (logged; required for demotions and overrides)")


def _change_status_or_exit(
    settings: Settings,
    strategy_id: str,
    status: str,
    *,
    reason: str | None,
    override: bool = False,
) -> None:
    """Change a strategy's status through the governed service
    (``app.strategies.change_status``: go-live gate for promotions, audit
    row for every change). Refusals print a friendly message and exit 1."""
    from stonks.app.context import AppContext
    from stonks.app.errors import AppError, NotFoundError
    from stonks.app.strategies import PromotionRefusedError, change_status

    with SqliteState(settings.state.path) as state:
        state.migrate()
    try:
        change = change_status(
            AppContext(settings),
            strategy_id,
            status,
            actor=_cli_actor(),
            reason=reason,
            override=override,
        )
    except NotFoundError:
        err_console.print(f"[red]no strategy with id {strategy_id!r}[/red]")
        raise typer.Exit(code=1) from None
    except PromotionRefusedError as exc:
        err_console.print(f"[red]promotion refused: {exc}[/red]")
        if exc.failures:
            err_console.print("failing approval checks:")
            for line in exc.failures:
                err_console.print(f"  - {line}")
        err_console.print(
            "See `stonks golive check <id>`, or pass --override with a --reason "
            "of at least 20 characters."
        )
        raise typer.Exit(code=1) from None
    except AppError as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from None
    colour = {"active": "green", "shadow": "cyan", "retired": "yellow"}[status]
    if change is None:
        console.print(f"[{colour}]{strategy_id} is already {status}[/{colour}]")
    else:
        console.print(f"[{colour}]{strategy_id} → {status}[/{colour}]")


@registry_app.command("promote")
def registry_promote(
    strategy_id: str,
    reason: str | None = _reason_option(),
    override: bool = typer.Option(
        False,
        "--override",
        help="approve without a passing approval check (needs --reason, >= 20 chars)",
    ),
) -> None:
    """Approve a strategy. Needs a passing approval check, or
    --override with a reason; every change is audited."""
    _change_status_or_exit(_settings(), strategy_id, "active", reason=reason, override=override)


@registry_app.command("shadow")
def registry_shadow(strategy_id: str, reason: str | None = _reason_option()) -> None:
    """Put a strategy back on trial (it runs on its own test book)."""
    _change_status_or_exit(_settings(), strategy_id, "shadow", reason=reason)


@registry_app.command("retire")
def registry_retire(strategy_id: str, reason: str | None = _reason_option()) -> None:
    """Retire a strategy: it is no longer ranked or evaluated."""
    _change_status_or_exit(_settings(), strategy_id, "retired", reason=reason)


@registry_app.command("history")
def registry_history(strategy_id: str, as_json: bool = JSON_FLAG) -> None:
    """The strategy's audited status changes and interventions, oldest first."""
    settings = _settings()
    state, registry = _open_registry(settings)
    try:
        state.migrate()
        if not any(h.id == strategy_id for h in registry.list_all()):
            err_console.print(f"[red]no strategy with id {strategy_id!r}[/red]")
            raise typer.Exit(code=1)
        if as_json:
            print_json(registry.status_history(strategy_id))
            return
        table = Table(title=f"status history: {strategy_id}")
        for col in ("when", "kind", "change", "actor", "override", "go-live", "reason"):
            table.add_column(col)
        for c in registry.status_history(strategy_id):
            golive = "-" if c.golive_passed is None else ("pass" if c.golive_passed else "fail")
            table.add_row(
                c.created_at,
                c.kind,
                f"{_status_words(c.from_status)} → {_status_words(c.to_status)}"
                if c.to_status
                else "-",
                c.actor,
                "override" if c.override else "",
                golive,
                c.reason,
            )
        console.print(table)
    finally:
        state.close()


# ---- production tick --------------------------------------------------------


def _production_universe(
    lake: Any,
    settings: Any,
    as_of: date | None,
    tickers: str | None,
    *,
    required: bool = True,
) -> list[str]:
    """``--tickers``, else ``[production].universe`` (a list, or a universe
    id resolved on ``as_of``, default today in UTC). ``required=False``
    gives ``[]`` instead of an error."""
    from stonks.production.universe import EmptyUniverseError, production_tickers

    day = as_of or datetime.now(UTC).date()
    try:
        return production_tickers(
            lake, settings.production.universe, day, tickers=_parse_tickers(tickers)
        )
    except EmptyUniverseError as exc:
        if not required:
            return []
        raise typer.BadParameter(str(exc), param_hint="--tickers") from None


@app.command("tick")
def tick(
    dry_run: bool = typer.Option(False, "--dry-run", help="rank + log, place no orders"),
    as_of: str | None = typer.Option(
        None,
        "--as-of",
        help="override date (YYYY-MM-DD); default is today in UTC",
        callback=_validate_iso_date,
    ),
    tickers: str | None = typer.Option(
        None,
        "--tickers",
        callback=check_tickers,
        help="comma-separated universe; overrides config.production.universe",
    ),
    asset_class: str | None = typer.Option(
        None,
        "--asset-class",
        help="restrict universe to instruments of this class "
        f"({'|'.join(_ASSET_CLASS_CHOICES)}); requires the instruments table "
        "to have asset_class populated for the relevant tickers",
        callback=_validate_asset_class,
    ),
    scoped: bool | None = typer.Option(
        None,
        "--scoped/--full",
        help="trade only the run's tickers and leave other holdings alone (--scoped), or "
        "trade the whole book (--full); default: scoped when --tickers or --asset-class "
        "narrow the universe",
    ),
    reason: str | None = typer.Option(
        None,
        "--reason",
        help="why you start it by hand; kept in the audit log with who started it",
    ),
) -> None:
    """One trading run. Score every active strategy on the
    universe, build each portfolio's orders with its constructor (the
    default single_winner lets the top strategy decide), execute them
    idempotently through the broker, and record everything in state.
    Designed to be invoked by cron or systemd. Runs the same code path as
    the API's job."""
    from stonks.app.errors import ConflictError, ValidationError
    from stonks.app.ticks import TickRequest, execute_tick, start_details

    _require_config()
    settings = _settings()
    configured = settings.production.universe
    if not _parse_tickers(tickers) and not configured:
        raise typer.BadParameter(
            "production universe is empty: provide --tickers or set "
            "[production].universe in config/default.toml"
        )
    request = TickRequest(
        dry_run=dry_run,
        # None: run_tick uses the UTC date (stored timestamps are UTC).
        as_of=date.fromisoformat(as_of) if as_of else None,
        tickers=_parse_tickers(tickers) or None,
        asset_class=asset_class,  # type: ignore[arg-type]
        scoped=scoped,
    )
    cli_common.set_shell_reason(reason)
    if cli_common.said_reason() or not dry_run:
        # a script never stops on a missing reason: the row says nobody gave one
        request = request.model_copy(update={"reason": cli_common.shell_reason()})
    try:
        lake_cm = _open_lake(settings.lake.path)
    except LakeLocked:
        # The app holds the lake: it runs the tick as its own job (REQ-API-CLI-10).
        body = request.model_dump(mode="json", exclude_none=True)
        with RunningApp(settings) as running:
            running.job("/api/ticks", body, what="trading run")
        return
    state, registry = _open_registry(settings)
    try:
        with lake_cm as lake:
            try:
                # before it trades, as the app writes it when it queues the run
                cli_common.audit_shell(
                    settings.state.path, "tick.start", "tick", None, start_details(request)
                )
                result = execute_tick(settings, state, lake, registry, request)
            except ValidationError as exc:
                hint = "--asset-class" if asset_class is not None else "--tickers"
                raise typer.BadParameter(str(exc), param_hint=hint) from None
            except ConflictError as exc:
                err_console.print(f"[red]{exc}[/red]")
                raise typer.Exit(code=1) from None
    finally:
        state.close()

    color = {"ok": "green", "partial": "yellow", "error": "red", "noop": "cyan"}.get(
        result.status, "white"
    )
    console.print(
        f"[{color}]{result.tick_id}[/{color}]  status={result.status}  "
        f"winner={result.winner_strategy_id or '-'}  "
        f"orders={result.orders_placed}  fills={result.fills}  "
        f"broker={result.broker_mode}" + ("  [dim](dry-run)[/dim]" if result.dry_run else "")
    )


# ---- operations: health + pnl ----------------------------------------------


@app.command("health")
@through_app(app_writes.health)
def health(
    tickers: str | None = typer.Option(
        None,
        "--tickers",
        callback=check_tickers,
        help="comma-separated tickers to check for fresh bars; overrides config.production.universe",
    ),
    notify: bool = typer.Option(
        False,
        "--notify/--no-notify",
        help="send an alert through \\[notify] when the failing checks change",
    ),
    as_json: bool = JSON_FLAG,
) -> None:
    """Check data freshness, stuck/failed runs and open risk halts. Stale data
    or a stuck run opens the global operational halt (cleared by the next
    healthy check). Exit code 1 when unhealthy, so a scheduler can alert."""
    from contextlib import nullcontext

    from stonks.production.halts import run_health
    from stonks.production.health import notify_health_change
    from stonks.store.lake_open import open_or_problem

    settings = _settings()
    state = SqliteState(settings.state.path)
    try:
        lake, problem = open_or_problem(settings.lake.path)
        with lake or nullcontext():
            universe = (
                _production_universe(lake, settings, None, tickers, required=False)
                if lake is not None
                else []
            )
            report = run_health(
                state,
                lake,
                universe,
                settings.production.health,
                settings=settings,
                lake_problem=problem,
            )
        report = _with_deploy_check(report, settings)
        report = _with_assistant_check(report, settings)
        report = _with_signup_check(report, settings)
        if notify:
            # Alerts only on a change, a daily reminder or the recovery.
            notify_health_change(report, notifier_from_settings(settings), state)
    finally:
        state.close()

    if as_json:
        print_json({"healthy": report.healthy, "checks": report.checks})
        if not report.healthy:
            raise typer.Exit(code=1)
        return
    table = Table(title="health")
    for col in ("check", "status", "detail"):
        table.add_column(col)
    for c in report.checks:
        status = (
            "[green]ok[/green]"
            if c.ok
            else "[yellow]warn[/yellow]"
            if c.warning
            else "[red]FAIL[/red]"
        )
        detail = f"{c.detail} ({c.error_detail})" if c.error_detail else c.detail
        table.add_row(c.name, status, detail)
    console.print(table)

    if report.healthy:
        console.print("[green]healthy[/green]")
        return
    console.print(f"[red]UNHEALTHY[/red]: {counted(len(report.failures), 'check')} failed")
    raise typer.Exit(code=1)


def _with_signup_check(report: Any, settings: Settings) -> Any:
    """The report plus the sign-up mail checks the Health page shows. Open
    sign-up that cannot send verification mail fails it (REQ-OPS-DEP-24).
    Added after the operational halt was decided, so it never opens one."""
    from stonks.app.operations import OperationsService
    from stonks.cli_common import shell_context
    from stonks.production.health import HealthCheck, HealthReport

    try:
        service = OperationsService(shell_context(migrate_state=False, settings=settings))
        views = service.signup_checks()
    except Exception as exc:  # P49: the health command never crashes on this check
        extra = [
            HealthCheck(
                name="signup_email",
                ok=False,
                detail="the sign-up email check could not run",
                warning=True,
                error_detail=str(exc),
            )
        ]
    else:
        extra = [
            HealthCheck(name=c.name, ok=c.ok, detail=c.detail, warning=c.warning) for c in views
        ]
    return HealthReport(checks=[*report.checks, *extra], checked_at=report.checked_at)


def _with_deploy_check(report: Any, settings: Settings) -> Any:
    """The report plus the ``deploys`` warning the Health page shows
    (REQ-OPS-CD-39). Unchanged while automatic deploys are off."""
    from stonks.app.deploys import DeployService
    from stonks.cli_common import shell_context
    from stonks.production.health import HealthReport

    check = DeployService(shell_context(migrate_state=False, settings=settings)).health_check()
    if check is None:
        return report
    return HealthReport(checks=[*report.checks, check], checked_at=report.checked_at)


def _with_assistant_check(report: Any, settings: Settings) -> Any:
    """The report plus the assistant's model line (CHAT-OBS-12): reachable,
    loaded, GPU share and effective context. Unchanged with no model set."""
    import anyio

    from stonks.assistant.health import probe_check
    from stonks.production.health import HealthReport

    try:
        check = anyio.run(probe_check, settings.assistant)
    except Exception as exc:  # the assistant is optional: never break health
        log.warning("health.assistant_check_failed", error_type=type(exc).__name__)
        return report
    if check is None:
        return report
    return HealthReport(checks=[*report.checks, check], checked_at=report.checked_at)


@app.command("pnl")
def pnl(
    since: str | None = typer.Option(
        None,
        "--since",
        help="first day to show (YYYY-MM-DD); returns are still measured from inception",
        callback=_validate_iso_date,
    ),
    strategy: str | None = typer.Option(
        None, "--strategy", help="show the test book of a strategy on trial instead of the real one"
    ),
    portfolio: str = typer.Option(
        "pf_default", "--portfolio", help="which portfolio (any, the shell is admin)"
    ),
    as_json: bool = JSON_FLAG,
) -> None:
    """Daily P&L from portfolio snapshots, one row per trading day: value,
    change since the previous row (blank when more than 4 days apart, see
    ``days``), cumulative return and drawdown from the running peak."""
    from stonks.insights.flows import flows_or_missing, lake_fx_loader
    from stonks.insights.labels import return_figures
    from stonks.insights.returns import net_flows, unconfirmed
    from stonks.production.pnl import load_pnl

    settings = _settings()
    since_d = date.fromisoformat(since) if since else None
    state = SqliteState(settings.state.path)
    try:
        rows = load_pnl(state, since=since_d, strategy_id=strategy, portfolio_id=portfolio)
        flow_missing = None
        flows = []
        if not strategy:
            loader = lake_fx_loader(lambda: _open_lake(settings.lake.path))
            found, flow_missing = flows_or_missing(state, portfolio, fx_loader=loader)
            flows = found or []
    finally:
        state.close()

    points = [(r.day, r.total_value) for r in rows]
    figures = return_figures(points, flows) if rows and not flow_missing else []
    deposits = net_flows(points, flows) if rows and not flow_missing else None
    if as_json:
        print_json(
            {
                "portfolio_id": None if strategy else portfolio,
                "strategy_id": strategy,
                "days": rows,
                "returns": figures,
                "net_deposits": deposits,
                "unconfirmed_inflows": [
                    {"day": f.day, "amount": f.amount} for f in unconfirmed(points, flows)
                ],
                "fx_missing": flow_missing,
            }
        )
        return
    if not rows:
        console.print("[yellow]no portfolio snapshots yet[/yellow]")
        return

    def pct(x: float | None) -> str:
        return "-" if x is None else f"{x:+.2%}"

    title = f"P&L ({'paper test book of ' + strategy if strategy else 'portfolio ' + portfolio})"
    table = Table(title=title)
    for col in ("date", "days", "value", "change", "daily", "cumulative", "drawdown"):
        table.add_column(col, justify="right")
    for r in rows:
        table.add_row(
            r.day.isoformat(),
            "-" if r.days_elapsed is None else str(r.days_elapsed),
            f"{r.total_value:,.2f}",
            "-" if r.daily_change is None else f"{r.daily_change:+,.2f}",
            pct(r.daily_return),
            pct(r.cumulative_return),
            pct(r.drawdown),
        )
    console.print(table)
    if flow_missing:
        console.print(
            f"[yellow]no FX rate for a {flow_missing} deposit or withdrawal:"
            " TWR and MWR are left out[/yellow]"
        )
        return
    for figure in figures:
        console.print(f"{figure.label}: {pct(figure.value)}", soft_wrap=True)
    console.print(f"net deposits {deposits:+,.2f}")
    for flow in unconfirmed(points, flows):
        console.print(
            f"[yellow]cash went up {flow.amount:,.2f} on {flow.day.isoformat()}, not confirmed as"
            " a deposit: left out of the returns, which are not final[/yellow]"
        )


# Re-export bound logger so tests / users can discover it easily
log = get_logger("stonks.cli")


# ---- REST API server --------------------------------------------------------


def _is_loopback_bind(host: str) -> bool:
    """True when ``host`` binds a loopback address only."""
    import ipaddress

    if host.strip().lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


@app.command("serve")
def serve(
    host: str | None = typer.Option(None, "--host", help="bind address; default \\[api].host"),
    port: int | None = typer.Option(None, "--port", help="bind port; default \\[api].port"),
    reload: bool = typer.Option(False, "--reload", help="auto-reload on code changes (dev)"),
) -> None:
    """Run the REST API (and the built UI from web/dist, if present) with uvicorn.

    Binds 127.0.0.1 by default. Every call needs a sign-in or an API token
    (docs/security.md). X-Forwarded-For is trusted only from
    \\[api].trusted_proxies (env STONKS_API_TRUSTED_PROXIES).
    """
    import uvicorn

    _require_config()
    settings = _settings()
    _refuse_unusable_data(settings)
    bind_host = host or settings.api.host
    bind_port = port or settings.api.port
    loopback = _is_loopback_bind(bind_host)
    if settings.api.open_reads_on_loopback:
        if not loopback:
            # A proxy or tunnel on this host would hand every stranger the
            # open reads (REQ-ACCT-SEC-6).
            err_console.print(
                f"[red]refusing to serve on {bind_host}: \\[api].open_reads_on_loopback is on. "
                "Turn it off (unset STONKS_PROFILE=dev or set "
                "open_reads_on_loopback = false) or bind 127.0.0.1.[/red]"
            )
            raise typer.Exit(code=2)
        err_console.print("[yellow]dev profile: reads from 127.0.0.1 need no credential[/yellow]")
    if not loopback:
        log.warning("serve.non_loopback_bind", host=bind_host)
    options: dict[str, Any] = {
        "factory": True,
        "host": bind_host,
        "port": bind_port,
        "log_config": None,
        # The client IP feeds the login limit and the audit log: believe a
        # forwarded header only from the reverse proxy.
        "proxy_headers": True,
        "forwarded_allow_ips": ",".join(settings.api.trusted_proxies),
    }
    if reload:
        uvicorn.run("stonks.api.server:app_factory", reload=True, **options)
        return
    from stonks.api.draining_server import DrainingServer
    from stonks.app.drain import set_exit_hook
    from stonks.autodeploy.contract import RESTART_EXIT_CODE
    from stonks.slo.probe import set_local_port

    set_local_port(bind_port)  # where the availability probe asks

    # SIGTERM (docker stop, a service stop) drains first
    # ([api].signal_drain_seconds). Open event streams (the console's job
    # streams) get 30 s to close after a drained exit was asked; the chat
    # streams paused before.
    server = DrainingServer(
        uvicorn.Config("stonks.api.server:app_factory", timeout_graceful_shutdown=30, **options),
        drain_seconds=settings.api.signal_drain_seconds,
    )
    restart = threading.Event()

    def request_exit() -> None:
        # Prepare for restart finished: leave through the normal shutdown.
        restart.set()
        server.should_exit = True

    set_exit_hook(request_exit)
    try:
        server.run()
    finally:
        set_exit_hook(None)
        set_local_port(None)
    if not server.started:
        # As uvicorn.run does: a server that never started is a failed start.
        raise typer.Exit(ExitCode.BUSY)
    if restart.is_set() and not server.signal_drained:
        # "Restart requested": the launcher starts the app again. A drain a
        # stop signal began leaves as a stopped process, never as a restart.
        raise typer.Exit(RESTART_EXIT_CODE)


def _choice(flag: str, choices: tuple[str, ...]):
    def check(value: str | None) -> str | None:
        if value is not None and value not in choices:
            raise typer.BadParameter(f"{flag} must be one of {list(choices)}, got {value!r}")
        return value

    return check


# ---- users ------------------------------------------------------------------

users_app = typer.Typer(
    help="People who can sign in. Shell access to the server implies admin. "
    "Passwords come from STONKS_AUTH_PASSWORD or a no-echo prompt, never an option."
)
app.add_typer(users_app, name="users")


def _auth_service(settings: Settings) -> Any:
    from contextlib import contextmanager

    from stonks.auth.service import AuthService

    @contextmanager
    def state_factory():
        with SqliteState(settings.state.path) as state:
            yield state

    from stonks.auth.notices import configured_notifier

    # Shell resets (reset-password, reset-2fa) tell the person too.
    return AuthService(state_factory, settings=settings.auth, notifier=configured_notifier())


def _users_call(fn: Any) -> Any:
    """Run ``fn`` and turn an app error into a red line and exit code 1. A
    password prompt with nobody at a terminal is a usage error (exit 2)."""
    from stonks.app.errors import AppError
    from stonks.auth.prompt import NoTerminalError

    try:
        return fn()
    except NoTerminalError as exc:
        raise typer.BadParameter(str(exc)) from None
    except AppError as exc:
        err_console.print(f"[red]error:[/red] {exc}")
        raise typer.Exit(1) from None


@users_app.command("bootstrap")
def users_bootstrap(
    email: str = typer.Option(..., "--email", help="the first admin's sign-in email"),
    starter: bool = typer.Option(
        True, "--starter/--no-starter", help="install the starter strategies (On trial)"
    ),
    starter_set: str = typer.Option(
        "us",
        "--starter-set",
        help="us (US funds) or eu (European funds an EU retail client may buy)",
    ),
) -> None:
    """Give the bootstrap admin an email and a password so the first sign-in
    works. The second factor is set up at that sign-in. Also installs the
    starter set (three simple strategies On trial and a small trading
    universe) unless ``--no-starter``."""
    from stonks.auth.prompt import read_new_password

    settings = _settings()
    svc = _auth_service(settings)
    user = _users_call(lambda: svc.bootstrap_admin(email, read_new_password()))
    console.print(f"bootstrap admin {user.id} can now sign in as {user.email}")
    if starter:
        from stonks.cli_starter import install_and_print

        install_and_print(settings, starter_set)


@users_app.command("reset-password")
def users_reset_password(
    email: str = typer.Option(..., "--email", help="the person's sign-in email"),
) -> None:
    """Set a new password for a person, sign them out everywhere and revoke
    their API tokens."""
    from stonks.auth.prompt import read_new_password

    svc = _auth_service(_settings())
    user = _users_call(lambda: svc.set_password_by_email(email, read_new_password()))
    console.print(f"password reset for {user.id}; sessions signed out, API tokens revoked")


_ROLES = ("viewer", "trader", "admin", "deputy")


@users_app.command("create")
def users_create(
    email: str = typer.Option(..., "--email", help="their sign-in email"),
    name: str = typer.Option(..., "--name", help="the name the console shows"),
    role: str = typer.Option(
        "trader",
        "--role",
        callback=_choice("--role", _ROLES),
        help="viewer | trader | admin | deputy",
    ),
) -> None:
    """Add a person with a first password. At the first sign-in they set up
    their second factor and choose their own password."""
    from stonks.accounts import Role
    from stonks.auth.prompt import read_new_password

    svc = _auth_service(_settings())
    info = _users_call(
        lambda: svc.create_user_from_shell(
            email=email,
            display_name=name,
            role=Role(role),
            password=read_new_password(),
            actor=cli_common.shell_actor(),
        )
    )
    console.print(f"created {info.user.id} ({info.user.email}, {info.user.role.value})")


@users_app.command("set-role")
def users_set_role(
    email: str = typer.Option(..., "--email", help="the person's sign-in email"),
    role: str = typer.Option(
        ..., "--role", callback=_choice("--role", _ROLES), help="viewer | trader | admin | deputy"
    ),
) -> None:
    """Change a person's role. The last active admin keeps theirs."""
    from stonks.accounts import Role

    svc = _auth_service(_settings())
    info = _users_call(
        lambda: svc.update_user_from_shell(email, role=Role(role), actor=cli_common.shell_actor())
    )
    console.print(f"{info.user.id} is now {info.user.role.value}")


@users_app.command("disable")
def users_disable(
    email: str = typer.Option(..., "--email", help="the person's sign-in email"),
) -> None:
    """Stop a person signing in: their sessions and API tokens are revoked
    and their auto subscriptions pause."""
    svc = _auth_service(_settings())
    info = _users_call(
        lambda: svc.update_user_from_shell(email, status="disabled", actor=cli_common.shell_actor())
    )
    console.print(f"{info.user.id} is disabled")


@users_app.command("enable")
def users_enable(
    email: str = typer.Option(..., "--email", help="the person's sign-in email"),
) -> None:
    """Let a disabled person sign in again."""
    svc = _auth_service(_settings())
    info = _users_call(
        lambda: svc.update_user_from_shell(email, status="active", actor=cli_common.shell_actor())
    )
    console.print(f"{info.user.id} is active")


#: Typed before ``users sign-out --all`` ends every session.
SIGN_OUT_ALL_PHRASE = "SIGN EVERYONE OUT"


@users_app.command("sign-out")
def users_sign_out(
    email: str | None = typer.Option(None, "--email", help="the person's sign-in email"),
    everyone: bool = typer.Option(False, "--all", help="everyone (asks for typed words)"),
) -> None:
    """End every browser session of a person, or of everyone with --all
    (REQ-ACCT-SESS-9). They sign in again with the password and a code.
    Their API tokens go on. Nobody is disabled."""
    if (email is None) == (not everyone):
        raise typer.BadParameter("give --email or --all, not both", param_hint="--email")
    svc = _auth_service(_settings())
    actor = cli_common.shell_actor()
    if email is not None:
        count = _users_call(lambda: svc.sign_out_from_shell(email, actor=actor))
        console.print(f"signed out of {counted(count, 'session')}")
        return
    typed = typed_phrase(
        f"This ends every browser session of everyone. Type {SIGN_OUT_ALL_PHRASE}",
        unchanged="nobody was signed out",
    )
    if typed.strip() != SIGN_OUT_ALL_PHRASE:
        err_console.print("[red]the words did not match[/red]: nobody was signed out")
        raise typer.Exit(1)
    people, sessions = _users_call(lambda: svc.sign_out_everyone_from_shell(actor=actor))
    console.print(f"ended {counted(sessions, 'session')}, people signed out: {people}")


#: Typed before ``users reset-2fa --all`` clears every second factor.
RESET_ALL_PHRASE = "RESET EVERY SECOND FACTOR"


@users_app.command("reset-2fa")
def users_reset_2fa(
    email: str | None = typer.Option(None, "--email", help="the person's sign-in email"),
    everyone: bool = typer.Option(
        False, "--all", help="every person, when the master key is lost (asks for typed words)"
    ),
) -> None:
    """Clear a person's second factor and recovery codes, and sign them out
    everywhere. They set up a new one at the next sign-in. This is how a
    sole admin who lost the authenticator gets back in. With --all, every
    person's (REQ-ACCT-OPS-7): the way back when the master key is lost."""
    if (email is None) == (not everyone):
        raise typer.BadParameter("give --email or --all, not both", param_hint="--email")
    svc = _auth_service(_settings())
    actor = cli_common.shell_actor()
    if email is not None:
        user_id = _users_call(lambda: svc.reset_mfa_from_shell(email, actor=actor))
        console.print(f"second factor cleared for {user_id}, they enrol again at the next sign-in")
        return
    typed = typed_phrase(
        f"This signs everyone out and clears every second factor. Type {RESET_ALL_PHRASE}",
        unchanged="nothing was reset",
    )
    if typed.strip() != RESET_ALL_PHRASE:
        err_console.print("[red]the words did not match[/red]: nothing was reset")
        raise typer.Exit(1)
    done = _users_call(lambda: svc.reset_all_mfa_from_shell(actor=actor))
    console.print(
        f"second factor cleared for {len(done)} people, each enrols again at the next sign-in"
    )


@users_app.command("list")
def users_list(as_json: bool = JSON_FLAG) -> None:
    """Everyone with an account: email, role, status, second factor. No holdings."""
    svc = _auth_service(_settings())
    cli = cli_common.shell_principal()
    people = _users_call(lambda: svc.list_users(cli))
    if as_json:
        print_json(people)
        return
    table = Table(title="Users")
    for col in ("id", "email", "name", "role", "status", "2FA"):
        table.add_column(col)
    for info in people:
        u = info.user
        table.add_row(
            u.id,
            u.email or "-",
            u.display_name,
            u.role.value,
            u.status,
            "locked" if info.mfa_locked else "yes" if info.mfa_enrolled else "no",
        )
    console.print(table)
    for info in people:
        if info.stale_tokens:
            console.print(
                f"{info.user.email or info.user.id}: {counted(info.stale_tokens, 'API token')}"
                " not used for 90 days"
            )


@users_app.command("deploy-token")
def users_deploy_token(
    email: str = typer.Option(..., "--email", help="the admin the token belongs to"),
    out_file: str = typer.Option(
        ..., "--out", help="new file to write the token to (never printed)"
    ),
    days: int = typer.Option(365, "--days", help="expire after this many days (1 to 365)"),
) -> None:
    """Make the home PC deployer's token (permission Deployer only) without a
    console session, and write it to a new file for ``install.ps1 -TokenFile``
    (REQ-OPS-CD). The token is never printed; delete the file once installed."""
    out = Path(out_file)
    if out.exists():
        err_console.print(f"[red]error:[/red] {out} exists; pick a new file")
        raise typer.Exit(1)
    settings = _settings()
    svc = _auth_service(settings)
    info, token = _users_call(
        lambda: svc.issue_deploy_token(email, expires_in_days=days, actor=cli_common.shell_actor())
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(token + "\n", encoding="utf-8")
    del token
    console.print(f"deploy token {info.id} for {email} written to {out}")


def _signup_service(settings: Settings) -> Any:
    from contextlib import contextmanager
    from pathlib import Path

    from stonks.signup.mailer import mailer_from_env
    from stonks.signup.service import SignupService

    @contextmanager
    def state_factory():
        with SqliteState(settings.state.path) as state:
            yield state

    return SignupService(
        state_factory,
        auth=_auth_service(settings),
        settings=lambda: settings.accounts.signup,
        mailer=mailer_from_env(),
        data_dir=lambda: Path(settings.state.path).parent,
    )


@users_app.command("signups")
def users_signups(
    pending: bool = typer.Option(False, "--pending", help="only accounts waiting for approval"),
    as_json: bool = JSON_FLAG,
) -> None:
    """Accounts made by sign-up, waiting ones first, then newest."""
    svc = _signup_service(_settings())
    cli = cli_common.shell_principal()
    rows = _users_call(lambda: svc.list_signups(cli, pending_only=pending))
    if as_json:
        print_json(rows)
        return
    if not rows:
        console.print("No new sign-ups. New accounts show here.")
        return
    table = Table(title="New sign-ups")
    for col in ("id", "email", "name", "role", "created", "email confirmed", "approval", "status"):
        table.add_column(col)
    for row in rows:
        u = row.user
        table.add_row(
            u.id,
            u.email or "-",
            u.display_name,
            u.role.value,
            u.created_at,
            u.email_verified_at or "no",
            u.approval or "-",
            "deleted" if u.deleted else u.status,
        )
    console.print(table)


@users_app.command("approve")
def users_approve(
    email: str = typer.Option(..., "--email", help="the person's sign-in email"),
) -> None:
    """Approve an account that waits for an admin. They get an email when
    this server can send one."""
    svc = _signup_service(_settings())
    user = _users_call(lambda: svc.approve_from_shell(email, actor=cli_common.shell_actor()))
    console.print(f"{user.id} is approved and can sign in")


@users_app.command("delete")
def users_delete(
    email: str = typer.Option(..., "--email", help="the person's sign-in email"),
    reason: str = typer.Option(..., "--reason", help="why, kept in the audit log"),
    yes: bool = typer.Option(False, "--yes", help="confirm: this can't be undone"),
) -> None:
    """Delete an account. One that never signed in and still waits is
    removed; any other is disabled first (``stonks users disable``) and then
    has its personal data erased (the row stays without it; orders, fills,
    the feed and the audit log stay without a name). Refused for the last
    admin and for live portfolios."""
    if not yes:
        raise typer.BadParameter("deleting an account can't be undone; add --yes")
    svc = _signup_service(_settings())
    result = _users_call(
        lambda: svc.delete_from_shell(email, reason=reason, actor=cli_common.shell_actor())
    )
    console.print(f"account {result}")


_EXPORT_OUT = typer.Option(..., "--out", help="the zip file to write")


@users_app.command("export")
def users_export(
    email: str = typer.Option(..., "--email", help="the person's sign-in email"),
    out: Path = _EXPORT_OUT,
) -> None:
    """Export one person's data (REQ-ACCT-ID-11): the same zip they get from
    Download my data in their profile, with an audit row naming the shell.
    Their universe definitions come from the lake when it can be read."""
    from contextlib import contextmanager

    from stonks.accounts.data_export import DataExportService
    from stonks.accounts.users import UserRepository, normalize_email
    from stonks.store.lake import DuckDBLake

    settings = _settings()

    @contextmanager
    def state_factory():
        with SqliteState(settings.state.path) as state:
            yield state

    @contextmanager
    def lake_factory():
        lake = DuckDBLake(settings.lake.path, read_only=True)
        try:
            yield lake
        finally:
            lake.close()

    def find() -> str:
        from stonks.accounts.models import NotFound
        from stonks.app.errors import NotFoundError

        with state_factory() as state:
            try:
                return UserRepository(state).get_by_email(normalize_email(email)).id
            except NotFound:
                raise NotFoundError("no user with that email") from None

    svc = DataExportService(
        state_factory, data_dir=lambda: Path(settings.state.path).parent, lake=lake_factory
    )
    user_id = _users_call(find)
    data = _users_call(lambda: svc.export_for_admin(user_id, actor=cli_common.shell_actor()))
    out.write_bytes(data)
    console.print(f"wrote {out} ({len(data)} bytes)")


# ---- lab --------------------------------------------------------------------

audit_app = typer.Typer(help="Data audits over the lake", no_args_is_help=True)
app.add_typer(audit_app, name="audit")


@audit_app.command("statements")
@through_app(app_writes.audit_statements)
def audit_statements_cmd(
    tickers: str | None = typer.Option(
        None,
        "--tickers",
        callback=check_tickers,
        help="comma-separated tickers; default every ticker with statements",
    ),
) -> None:
    """Check the three statements against each other (BL-36) and replace
    the audited tickers' rows in statement_flags. Tolerances: \\[audit]."""
    settings = _settings()
    with _open_lake(settings.lake.path) as lake:
        lake.migrate()
        report = _audit(settings, lake, _parse_tickers(tickers) or None)
    _print_audit(report)


_DATA_SET_OPT = typer.Option(
    ...,
    "--data-set",
    exists=True,
    help="an SEC financial statement data set: its zip or a folder with sub.txt and num.txt",
)
_LAKE_COPY_OPT = typer.Option(
    None,
    "--lake",
    help="the lake file to read (default the \\[lake] path, a backup copy works too)",
)
_MISSES_CSV_OPT = typer.Option(None, "--misses-csv", help="write every miss here")


@audit_app.command("filed-facts")
def audit_filed_facts_cmd(
    data_set: Path = _DATA_SET_OPT,
    tickers: str | None = typer.Option(
        None, "--tickers", callback=check_tickers, help="comma-separated tickers, default all"
    ),
    lake_path: Path | None = _LAKE_COPY_OPT,
    tolerance: float = typer.Option(0.005, "--tolerance", min=0.0, help="0.005 is 0.5%"),
    min_match_rate: float = typer.Option(0.99, "--min-match-rate", min=0.0, max=1.0),
    misses_csv: Path | None = _MISSES_CSV_OPT,
    sample: bool = typer.Option(
        False,
        "--sample",
        help="the fixed sample: 200 US companies, 50 of them delisted, five line items",
    ),
) -> None:
    """Check the statement figures stored as filed against the SEC's own
    data set for the same filings (REQ-LEAD-HIST-10). Reads the lake only.
    Exits 1 when fewer than --min-match-rate are within --tolerance."""
    from stonks.ingest.sources.sec_data_sets import read_financial_statement_data_set
    from stonks.store.filed_facts_check import check_filed_facts
    from stonks.store.lake import DuckDBLake

    reference = read_financial_statement_data_set(data_set)
    lake = DuckDBLake(lake_path or _settings().lake.path, read_only=True)
    try:
        if sample:
            from stonks.store.filed_facts_sample import SAMPLE_LINE_ITEMS, choose_sample

            chosen = choose_sample(lake)
            console.print(
                f"sample: {len(chosen.active)} active and {len(chosen.delisted)} delisted"
                + (f" ({chosen.delisted_short} delisted short)" if chosen.delisted_short else "")
            )
            stored = lake.get_filed_facts(chosen.tickers, line_items=SAMPLE_LINE_ITEMS)
        else:
            stored = lake.get_filed_facts(_parse_tickers(tickers) if tickers else None)
    finally:
        lake.close()
    result = check_filed_facts(
        stored, reference, tolerance=tolerance, min_match_rate=min_match_rate
    )
    if misses_csv is not None:
        result.misses.to_csv(misses_csv, index=False)
    status, colour = ("passed", "green") if result.passed else ("failed", "red")
    console.print(
        f"filed figures: [{colour}]{status}[/{colour}], {result.matched} of {result.compared}"
        f" within {tolerance:.1%} ({result.match_rate:.2%}, needs {min_match_rate:.0%})"
    )
    for miss in result.misses.head(20).to_dict("records"):
        console.print(
            f"  {miss['reason']}: {miss['ticker']} {miss['concept']} {miss['period_end']}"
            f" {miss['accession_number']} stored {miss['value']} SEC {miss['reference_value']}"
        )
    if not result.passed:
        raise typer.Exit(code=1)


_SAMPLE_JSON_OPT = typer.Option(None, "--json", help="write the result as JSON")

_CANDIDATE_ARG = typer.Argument(..., help="the source's sample export (CSV)")
_REVIEW_OUT_OPT = typer.Option(..., "--out", help="the review sheet to write (CSV)")
_REVIEW_SHEET_ARG = typer.Argument(..., help="the filled review sheet (CSV)")
filing_review_app = typer.Typer(
    help="A person checks stored as-filed figures against the filings (REQ-LEAD-HIST-16)",
    no_args_is_help=True,
)
audit_app.add_typer(filing_review_app, name="filing-review")


@filing_review_app.command("draw")
def audit_filing_review_draw_cmd(
    out: Path = _REVIEW_OUT_OPT,
    filings: int = typer.Option(30, "--filings", min=1, help="filings drawn"),
    corrected: int = typer.Option(10, "--corrected", min=0, help="of them later corrected"),
    figures: int = typer.Option(5, "--figures", min=1, help="figures per filing"),
    seed: int | None = typer.Option(None, "--seed", help="repeat a draw"),
    lake_path: Path | None = _LAKE_COPY_OPT,
) -> None:
    """Draw filings at random from the stored as-filed figures, some of them
    later corrected, with a few figures each and a link to the filing. A
    person reads each figure from the filing into document_value, then runs
    `stonks audit filing-review score`. Reads the lake only."""
    import random

    from stonks.production.filing_review import draw_filings
    from stonks.store.lake import DuckDBLake

    settings = _settings()
    lake = DuckDBLake(lake_path or settings.lake.path, read_only=True)
    try:
        versions = lake.get_filed_facts()
    finally:
        lake.close()
    try:
        sheet = draw_filings(
            versions, filings=filings, corrected=corrected, figures=figures, rng=random.Random(seed)
        )
    except ValueError as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    sheet.to_csv(out, index=False)
    console.print(
        f"wrote {len(sheet)} figures of {sheet['accession_number'].nunique()} filings to {out}."
        " Fill in document_value from each filing, then score the sheet."
    )


@filing_review_app.command("score")
def audit_filing_review_score_cmd(
    sheet_path: Path = _REVIEW_SHEET_ARG,
    required: int = typer.Option(150, "--required", min=1, help="figures that must be read"),
    allowed_misses: int = typer.Option(2, "--allowed-misses", min=0, help="misses allowed"),
    tickers: str | None = typer.Option(
        None, "--tickers", help="companies for the vendor share, default the fixed 200"
    ),
    lake_path: Path | None = _LAKE_COPY_OPT,
    json_path: Path | None = _SAMPLE_JSON_OPT,
) -> None:
    """Tally a filled review sheet against the filings (148 of 150 must
    match by default) and report what share of as-filed values the data
    vendor now reports otherwise. Exits 1 while the review fails or is not
    finished. Reads the lake only."""
    import json

    import pandas as pd

    from stonks.production.filing_review import (
        sample_vendor_difference,
        score_review,
    )
    from stonks.store.filed_facts_sample import choose_sample
    from stonks.store.lake import DuckDBLake

    names = _parse_tickers(tickers) if tickers is not None else None
    if tickers is not None and not names:
        raise typer.BadParameter("give at least one ticker", param_hint="--tickers")
    try:
        score = score_review(
            pd.read_csv(sheet_path), required=required, allowed_misses=allowed_misses
        )
    except (ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc), param_hint="SHEET_PATH") from exc
    settings = _settings()
    lake = DuckDBLake(lake_path or settings.lake.path, read_only=True)
    try:
        chosen = names or choose_sample(lake).tickers
        vendor = sample_vendor_difference(lake, lake.get_filed_facts(chosen))
    finally:
        lake.close()
    if json_path is not None:
        payload = {"review": score.to_dict(), "vendor": vendor.to_dict()}
        json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    colour = "green" if score.passed else "red"
    status = "passes" if score.passed else ("fails" if score.complete else "is not finished")
    console.print(
        f"review [{colour}]{status}[/{colour}]: {score.matched} of {score.checked} read figures"
        f" match, {required} must be read and at most {allowed_misses} may differ"
    )
    for miss in score.misses[:20]:
        console.print(
            f"  {miss['ticker']} {miss['line_item']} {miss['period_end']}"
            f" ({miss['accession_number']}): stored {miss['stored']:.6g},"
            f" filing {miss['document']:.6g}"
        )
    if vendor.share is None:
        console.print("vendor: no as-filed value is also in the vendor's statements")
    else:
        console.print(
            f"vendor: {vendor.differ} of {vendor.compared} as-filed values"
            f" ({vendor.share:.1%}, {vendor.companies} companies) differ from the vendor's"
            " current figures. That share is what storing figures as filed adds."
        )
        if vendor.share < 0.01:
            console.print("vendor: the share is small, so figures as filed change little here")
    if not score.passed:
        raise typer.Exit(code=1)


@audit_app.command("source-compare")
def audit_source_compare_cmd(
    candidate: Path = _CANDIDATE_ARG,
    source_id: str = typer.Option(..., "--source-id", help="a short id for it, e.g. acme"),
    price: float = typer.Option(..., "--price", min=0.0, help="what it costs"),
    currency: str = typer.Option(..., "--currency", help="of the price, e.g. EUR"),
    per: str = typer.Option("year", "--per", help="month, year or once"),
    family_install: str = typer.Option(
        ..., "--family-install", help="what the licence says: allowed, not_allowed or unclear"
    ),
    licence: str = typer.Option(..., "--licence", help="the licence in one or two sentences"),
    read_in: str = typer.Option(..., "--read-in", help="the page or letter you read it in"),
    years: int = typer.Option(10, "--years", min=1, help="years up to the last full one"),
    lake_path: Path | None = _LAKE_COPY_OPT,
    json_path: Path | None = _SAMPLE_JSON_OPT,
) -> None:
    """Compare a paid statement source's sample export with what is stored,
    before anyone buys it (REQ-LEAD-HIST-15). The export is a CSV with
    ticker, frequency (Q or A), period_end, line_item, value and known_on.
    Prints the gain, the price and what the licence allows, and exits 1 when
    the record is not enough to add the source. Reads the lake only."""
    from pydantic import ValidationError

    from stonks.core.clock import SYSTEM_CLOCK
    from stonks.production import source_comparison as sc
    from stonks.production.filing_review import vendor_statement_values
    from stonks.store.lake import DuckDBLake

    today = SYSTEM_CLOCK.now().date()
    try:
        terms = sc.SourceTerms.model_validate(
            {
                "price": price,
                "currency": currency.upper(),
                "per": per,
                "family_install": family_install,
                "licence": licence,
                "read_in": read_in,
                "read_on": today,
            }
        )
        frame = sc.candidate_frame(candidate)
        names = sorted(set(frame["ticker"].dropna())) if "ticker" in frame else []
        lake = DuckDBLake(lake_path or _settings().lake.path, read_only=True)
        try:
            counts = sc.compare_candidate(
                frame,
                vendor_statement_values(lake, names),
                lake.get_filed_facts(names),
                tickers=names,
                first_year=today.year - years,
                last_year=today.year - 1,
            )
        finally:
            lake.close()
        record = sc.SourceComparison(
            source_id=source_id, compared_on=today, counts=counts, terms=terms
        )
    except ValidationError as exc:
        first = exc.errors()[0]
        raise typer.BadParameter(f"{first['loc'][0]}: {first['msg']}") from None
    except (ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from None
    if json_path is not None:
        json_path.write_text(record.model_dump_json(indent=2) + "\n", encoding="utf-8")
    console.print(sc.render_comparison(record))
    if sc.comparison_gaps(record):
        raise typer.Exit(code=1)


@audit_app.command("sample-check")
def audit_sample_check_cmd(
    prices: int = typer.Option(300, "--prices", min=0, help="price, split and dividend points"),
    statements: int = typer.Option(300, "--statements", min=0, help="statement values"),
    source: str | None = typer.Option(
        None, "--source", help="the second price source, default \\[production.price_check] source"
    ),
    seed: int | None = typer.Option(None, "--seed", help="repeat a draw"),
    lake_path: Path | None = _LAKE_COPY_OPT,
    json_path: Path | None = _SAMPLE_JSON_OPT,
) -> None:
    """Compare a random sample of stored history with a second source
    (REQ-LEAD-HIST-13): price, split and dividend points with a second
    price source (99% must match) and statement values with the SEC's
    figures as filed (97%). Reads the lake only. Exits 1 when a half is
    under its rate."""
    import json

    from stonks.ingest.sources.registry import build_source
    from stonks.production.price_check import DataSourceCloses
    from stonks.production.sample_check import run_sample_check
    from stonks.store.lake import DuckDBLake

    settings = _settings()
    second = DataSourceCloses(
        build_source(source or settings.production.price_check.source, settings.sources)
    )
    lake = DuckDBLake(lake_path or settings.lake.path, read_only=True)
    try:
        check = run_sample_check(lake, second, n_prices=prices, n_statements=statements, seed=seed)
    finally:
        lake.close()
    if json_path is not None:
        json_path.write_text(json.dumps(check.to_dict(), indent=2), encoding="utf-8")
    for half, label in ((check.prices, "prices"), (check.statements, "statements")):
        rate = half.match_rate
        status, colour = ("too few match", "red") if half.alert else ("ok", "green")
        figure = "nothing to compare" if rate is None else f"{rate:.2%}"
        console.print(
            f"{label} vs {check.source if half is check.prices else 'SEC'}: "
            f"{half.matched} of {half.compared} match ({figure},"
            f" needs {half.min_match_rate:.0%}): [{colour}]{status}[/{colour}],"
            f" {half.unknown} of {half.sampled} not checkable"
        )
        for miss in half.misses[:10]:
            where = miss.get("day") or miss.get("period_end")
            item = miss.get("kind") or miss.get("line_item")
            console.print(
                f"  {miss['ticker']} {item} {where}: stored {miss['value']:.6g},"
                f" second source {miss['reference']:.6g}"
            )
    if check.alert:
        raise typer.Exit(code=1)


lab_app = typer.Typer(help="Strategy lab: tune, fit and run survival tests")
app.add_typer(lab_app, name="lab")


@lab_app.command(
    "ic",
    context_settings={
        "allow_extra_args": True,
        "ignore_unknown_options": True,
        "help_option_names": [],
    },
    add_help_option=False,
)
def lab_ic(ctx: typer.Context) -> None:
    """Signal IC (and with --events an event study) of a strategy (BL-33/34):
    --strategy ID --tickers A,B [--params JSON --start --end --horizons 1,5,20
    --events --json F --html F]; ``stonks lab ic --help`` for all options."""
    from stonks.lab import signal_eval

    args = [_own_params_text(a) if a.lstrip().startswith("{") else a for a in ctx.args]
    raise typer.Exit(code=signal_eval.main(args, prog="stonks lab ic"))


def _own_params_text(raw: str) -> str:
    """``--params`` JSON with the owner's ranking systems written out whole."""
    import json

    from stonks.cli_calendars import call, own_params

    try:
        params = json.loads(raw)
    except json.JSONDecodeError:
        return raw  # the command says what is wrong with it
    return json.dumps(call(lambda: own_params(params))) if isinstance(params, dict) else raw


@lab_app.command(
    "importance",
    context_settings={
        "allow_extra_args": True,
        "ignore_unknown_options": True,
        "help_option_names": [],
    },
    add_help_option=False,
)
def lab_importance(ctx: typer.Context) -> None:
    """Feature importance of a model strategy under purged CV (MDA, SFI,
    clustered MDA): --strategy ID --tickers A --start --end
    [--train-end --params JSON --folds 5 --json F --html F];
    ``stonks lab importance --help`` for all options."""
    from stonks.lab import importance

    raise typer.Exit(code=importance.main(list(ctx.args), prog="stonks lab importance"))


def _tuner_choice(value: str | None) -> str | None:
    """``--tuner``: a name from the tuner registry (``stonks lab tuners``)."""
    from stonks.lab.tuning.registry import tuner_names

    return _choice("--tuner", tuple(tuner_names()))(value)


def _objective_choice(value: str | None) -> str | None:
    """``--objective``: a name from the objective registry (``stonks lab
    objectives``)."""
    from stonks.lab.objectives import objective_names

    return _choice("--objective", tuple(objective_names()))(value)


def _tuner_options(raw: str | None) -> dict[str, Any] | None:
    """``--tuner-options`` as a JSON object, or ``None``."""
    if raw is None:
        return None
    import json

    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise typer.BadParameter(f"not valid JSON ({exc})", param_hint="--tuner-options") from None
    if not isinstance(value, dict):
        raise typer.BadParameter("must be a JSON object", param_hint="--tuner-options")
    return value


_TUNER_OPTIONS = typer.Option(
    None,
    "--tuner-options",
    help="the tuner's settings as JSON, e.g. '{\"grid_size\": 7}' (stonks lab tuners)",
)


@lab_app.command("objectives")
def lab_objectives_cmd(as_json: bool = JSON_FLAG) -> None:
    """List the objectives a lab run can score trials with."""
    from stonks.app.lab import objective_catalog

    if as_json:
        print_json(objective_catalog())
        return
    for info in objective_catalog():
        typer.echo(f"{info.name:<18} {info.label}")


@lab_app.command("tuners")
def lab_tuners_cmd(as_json: bool = JSON_FLAG) -> None:
    """List the tuners a lab run can search with, and their options."""
    from stonks.app.lab import tuner_catalog

    if as_json:
        print_json(tuner_catalog())
        return
    for info in tuner_catalog():
        options = ", ".join(info.options_schema.get("properties", {})) or "none"
        typer.echo(f"{info.name:<12} {info.label}  (options: {options})")


@lab_app.command("forecasters")
def lab_forecasters_cmd(as_json: bool = JSON_FLAG) -> None:
    """List the forecasting models: licence, cutoff, inputs and whether each
    can run on this server (REQ-ADV-FCAST-12)."""
    from stonks.app.forecast_fan import forecaster_catalog

    if as_json:
        print_json(forecaster_catalog())
        return
    for info in forecaster_catalog():
        if not info.installed:
            state = "not installed"
        elif info.weights_cached is False:
            state = "weights not downloaded"
        else:
            state = "ready"
        cutoff = info.cutoff.isoformat() if info.cutoff else "-"
        typer.echo(
            f"{info.name:<14} {info.inputs:<7} {info.licence or '-':<11} {cutoff:<11} {state}"
        )


_LAB_COST_MODELS = ("config", "zero", "realistic", "ibkr_tiered", "ibkr_fixed")


def _heatmap_option(spec: str | None, grid: int, full: bool) -> Any:
    """``--heatmap auto`` or ``--heatmap x,y`` as ``HeatmapOptions``."""
    if spec is None:
        return None
    from stonks.lab.heatmap import HeatmapOptions

    if spec.strip().lower() == "auto":
        return HeatmapOptions(grid_size=grid, fast=not full)
    names = [n.strip() for n in spec.split(",") if n.strip()]
    if len(names) != 2:
        raise typer.BadParameter("give 'auto' or two names: x,y", param_hint="--heatmap")
    return HeatmapOptions(x=names[0], y=names[1], grid_size=grid, fast=not full)


def _preset_choices() -> tuple[str, ...]:
    from stonks.lab.survival.registry import preset_names

    return tuple(preset_names())


def _lab_suite(
    tests: str | None,
    preset: str | None,
    *,
    mcpt: bool,
    walk_forward: bool,
    registers: bool = False,
) -> list[str]:
    """Survival test ids for ``stonks lab run``: ``--tests``, else
    ``--preset``, else ``promotion`` when registering and ``quick``
    otherwise (the registry's ``resolve_suite``), plus ``mcpt`` /
    ``walk_forward`` when their flags are set."""
    from stonks.lab.survival.registry import resolve_suite, survival_test_names

    explicit = _parse_tickers(tests)
    known = survival_test_names()
    unknown = [t for t in explicit if t not in known]
    if unknown:
        raise typer.BadParameter(f"unknown tests {unknown}; choose from {known}")
    default = "promotion" if registers else "quick"
    suite = resolve_suite(explicit, preset=preset, default=default)
    for flag, test_id in ((mcpt, "mcpt"), (walk_forward, "walk_forward")):
        if flag and test_id not in suite:
            suite.append(test_id)
    return suite


def _parse_test_options(values: list[str] | None) -> dict[str, dict[str, Any]] | None:
    """``--test-option TEST.OPTION=VALUE`` (repeatable) as
    ``{test: {option: value}}``. VALUE is JSON when it parses (numbers,
    booleans, lists, null), else a plain string. The lab request validates
    names and values against each test's options."""
    import json

    out: dict[str, dict[str, Any]] = {}
    for raw in values or []:
        key, sep, text = raw.partition("=")
        test, dot, option = key.strip().partition(".")
        if not (sep and dot and test and option):
            raise typer.BadParameter(
                f"expected TEST.OPTION=VALUE (e.g. oos.min_trades=0), got {raw!r}",
                param_hint="--test-option",
            )
        try:
            value: Any = json.loads(text)
        except json.JSONDecodeError:
            value = text
        out.setdefault(test, {})[option.strip()] = value
    return out or None


_TEST_OPTION = typer.Option(
    None,
    "--test-option",
    help="survival-test option TEST.OPTION=VALUE, repeatable "
    "(e.g. oos.mode=sharpe, pbo.max_pbo=0.3, mc_trades.n_paths=2000); "
    "VALUE is JSON or a string",
)
_BENCHMARK = typer.Option(
    None,
    "--benchmark",
    help="auto|EW|<ticker>|none; default \\[lab] benchmark",
)


_ACCOUNT_CURRENCY = typer.Option(
    None,
    "--currency",
    help="the one currency the run keeps its money in, e.g. EUR; "
    "default: the one most of the tickers trade in",
)


def _passed_word(report: Any) -> str:
    """The "passed" cell of a survival report."""
    return "not needed" if report.not_needed else "yes" if report.passed else "no"


def _print_check(check: Any) -> None:
    """Say where a rule strategy's window was cut and how often it was
    checked (REQ-FLOW-HONEST-7, -14)."""
    if check is None:
        return
    if check.asked_end is not None:
        console.print(
            f"[yellow]The window ends on {check.practice_end}, not {check.asked_end}: "
            "later months are kept back for the final check.[/yellow]"
        )
    if check.data_changed:
        console.print("Data changed since you last saw this test.")
    console.print(f"checks of this strategy so far: {check.n_checks}")


def _validated_strategy(strategy: str, params: str, user: str | None = None) -> tuple[type, dict]:
    import json

    from stonks.cli_calendars import call, own_params
    from stonks.lab.catalog import resolve_strategy

    try:
        strategy_cls = resolve_strategy(strategy)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="STRATEGY") from None
    try:
        pinned = json.loads(params)
    except json.JSONDecodeError as exc:
        raise typer.BadParameter(f"not valid JSON ({exc})", param_hint="--params") from None
    if not isinstance(pinned, dict):
        raise typer.BadParameter("must be a JSON object", param_hint="--params")
    pinned = call(lambda: own_params(pinned, user))
    try:
        strategy_cls(pinned)  # validates names, types and bounds
    except (ValueError, TypeError) as exc:
        raise typer.BadParameter(str(exc), param_hint="--params") from None
    return strategy_cls, pinned


def _cost_model_option(name: str) -> str | None:
    """``config`` means ``[backtest.costs]`` (no override)."""
    return None if name == "config" else name


def _parallel_settings(settings: Settings, workers: int | None):
    return (
        settings.lab.parallel
        if workers is None
        else settings.lab.parallel.model_copy(update={"max_workers": workers})
    )


class _CliLockboxContext:
    """What :class:`~stonks.app.lab_lockbox.LabLockbox` reads, for the CLI."""

    def __init__(self, settings: Any) -> None:
        self.settings = settings

    @contextmanager
    def state(self) -> Iterator[Any]:
        from stonks.store.state import SqliteState

        state = SqliteState(self.settings.state.path)
        try:
            state.migrate()
            yield state
        finally:
            state.close()


def _cli_lockbox(settings: Any, end: date, reason: str | None) -> Any:
    """REQ-LAB-DATA-12 for the admin's shell: a window into the lockbox
    needs ``--open-lockbox REASON``. The opening to record, or None."""
    from stonks.app.errors import ValidationError
    from stonks.app.lab_lockbox import LabLockbox

    try:
        return LabLockbox(_CliLockboxContext(settings)).check(end=end, reason=reason, owner_id=None)
    except ValidationError as exc:
        raise typer.BadParameter(
            str(exc).replace("ask an admin to open the lockbox", "pass --open-lockbox REASON"),
            param_hint="--end",
        ) from None


def _record_cli_lockbox(
    settings: Any, opening: Any, classes: list[str], start: date, end: date
) -> None:
    if opening is None:
        return
    from stonks.app.lab_lockbox import LabLockbox

    LabLockbox(_CliLockboxContext(settings)).record(
        opening, strategy_classes=classes, start=start, end=end, job_id=None
    )


def _lab_default(field: str) -> str:
    """The end of a help text: what the lab takes when the option is left
    out. The API's request model owns the value, so a run started here and
    the same run started in the app try the same settings."""
    return f"; default {_LAB_DEFAULTS[field]}"


#: For ``--help`` only: reading the model would load the lab for every
#: command. A unit test holds these to ``LabRunOptions``.
_LAB_DEFAULTS: dict[str, Any] = {
    "train_ratio": 0.7,
    "tuner": "random",
    "budget": 20,
    "seed": 0,
    "objective": "sharpe",
}

_TRAIN_RATIO = typer.Option(
    None,
    "--train-ratio",
    min=0.05,
    max=0.95,
    help="share of the window the search tunes on" + _lab_default("train_ratio"),
)
_TUNER = typer.Option(
    None,
    "--tuner",
    callback=_tuner_choice,
    help="grid|random|optuna|prescreen or a plugin (stonks lab tuners)" + _lab_default("tuner"),
)
_BUDGET = typer.Option(
    None, "--budget", min=1, help="tuning trials per strategy" + _lab_default("budget")
)
_SEED = typer.Option(None, "--seed", help="tuner seed" + _lab_default("seed"))
_OBJECTIVE = typer.Option(
    None,
    "--objective",
    callback=_objective_choice,
    help="sharpe|cagr|final_return|sortino|calmar|sharpe_dd|multi, or cv_ plus "
    "sharpe, cagr or final_return to score on purged folds (stonks lab objectives)"
    + _lab_default("objective"),
)


def _typed(**options: Any) -> dict[str, Any]:
    """The options that were given, so the request model owns the rest."""
    return {name: value for name, value in options.items() if value is not None}


def _tuner_for(tuner: str | None, grid_size: int | None) -> str | None:
    """``--grid-size`` alone asks for the grid. Without this the lab's
    default tuner would ignore it."""
    return tuner or ("grid" if grid_size is not None else None)


def _refuse_lab_run(
    settings: Any, state: Any, lake: Any, cls: type, pinned: dict[str, Any], request: Any
) -> None:
    """What the app refuses before it queues a run, on the window the run
    will read: a rule strategy's stops at its practice end."""
    from contextlib import nullcontext

    from stonks.app.fair_tests import FairTests, Sender
    from stonks.app.lab_checks import refuse_run
    from stonks.app.lab_lockbox import LabLockbox
    from stonks.lab.governance import ranks_universe

    fair, sender = FairTests(settings, state), Sender()
    request, _ = fair.cut(fair.flow(cls, pinned, sender=sender), request, sender)
    refuse_run(
        settings,
        request,
        lambda: nullcontext(lake),
        ranking=ranks_universe(cls),
        today=LabLockbox(_CliLockboxContext(settings)).today(),
    )


@lab_app.command("run")
def lab_run(
    strategy: str = typer.Argument(
        ..., help="strategy id, class name or module:Class (see stonks.lab.catalog)"
    ),
    params: str = typer.Option(
        "{}",
        "--params",
        help="JSON object of params to pin; tunable params left out are tuned",
    ),
    tickers: str | None = typer.Option(
        None,
        "--tickers",
        callback=check_tickers,
        help="comma-separated universe; default \\[production].universe",
    ),
    universe_id: str | None = typer.Option(
        None,
        "--universe-id",
        help="stored universe: every member during the window, delisted names included",
    ),
    ensure_data: bool = typer.Option(
        False, "--ensure-data", help="fetch missing bars first (\\[ensure] settings, --source)"
    ),
    source_id: str = typer.Option(
        DEFAULT_SOURCE_ID,
        "--source",
        help=f"source for --ensure-data ({'|'.join(SOURCE_IDS)})",
        callback=_validate_source,
    ),
    start: str = typer.Option(..., "--start", callback=_validate_iso_date, help="YYYY-MM-DD"),
    end: str = typer.Option(..., "--end", callback=_validate_iso_date, help="YYYY-MM-DD"),
    interval: str = typer.Option("1d", "--interval", help="bar interval (1d, 1h, 5m, ...)"),
    train_ratio: float | None = _TRAIN_RATIO,
    tuner: str | None = _TUNER,
    tuner_options: str | None = _TUNER_OPTIONS,
    grid_size: int | None = typer.Option(
        None,
        "--grid-size",
        min=1,
        help="points per numeric axis (grid, prescreen); alone it picks grid",
    ),
    budget: int | None = _BUDGET,
    seed: int | None = _SEED,
    sampler: str | None = typer.Option(
        None,
        "--sampler",
        help="optuna sampler: tpe (default)|nsga2 (Pareto over the multi objective)|random",
    ),
    prune: bool | None = typer.Option(
        None, "--prune", help="optuna: stop trials whose fast score trails (they still count)"
    ),
    heatmap: str | None = typer.Option(
        None,
        "--heatmap",
        help="sweep two params around the tuned set: 'auto' or 'x,y' (every cell is a trial)",
    ),
    heatmap_grid: int = typer.Option(7, "--heatmap-grid", min=2, max=15, help="points per axis"),
    heatmap_full: bool = typer.Option(
        False, "--heatmap-full", help="score heatmap cells with full backtests, not the fast path"
    ),
    objective: str | None = _OBJECTIVE,
    tests: str | None = typer.Option(
        None,
        "--tests",
        help="comma-separated survival test ids (see stonks.lab.survival.registry); "
        "default: --preset",
    ),
    preset: str | None = typer.Option(
        None,
        "--preset",
        callback=_choice("--preset", _preset_choices()),
        help="named suite when --tests is not given: quick (default)|standard|promotion",
    ),
    mcpt: bool = typer.Option(False, "--mcpt", help="out-of-sample permutation test"),
    mcpt_retune: bool = typer.Option(
        False, "--mcpt-retune", help="permutation test re-tuning on each permuted train window"
    ),
    mcpt_permutations: int | None = typer.Option(
        None, "--mcpt-permutations", min=1, help="default 200"
    ),
    mcpt_max_p: float | None = typer.Option(
        None, "--mcpt-max-p", min=0.0001, max=1.0, help="default 0.05"
    ),
    mcpt_seed: int | None = typer.Option(None, "--mcpt-seed", help="default 17"),
    walk_forward: bool = typer.Option(False, "--walk-forward", help="add walk-forward test"),
    wf_splits: int | None = typer.Option(
        None, "--wf-splits", min=1, help="default \\[lab.walk_forward].n_splits"
    ),
    wf_test_days: int | None = typer.Option(
        None, "--wf-test-days", min=1, help="default \\[lab.walk_forward].test_days"
    ),
    wf_anchored: bool | None = typer.Option(
        None, "--wf-anchored/--wf-rolling", help="default \\[lab.walk_forward].anchored"
    ),
    wf_min_wfe: float | None = typer.Option(
        None,
        "--wf-min-wfe",
        min=0.0,
        max=1.0,
        help="walk-forward efficiency gate; default \\[lab.walk_forward].min_wfe",
    ),
    wf_matrix: bool | None = typer.Option(
        None,
        "--wf-matrix/--no-wf-matrix",
        help="also run the train x test matrix; default \\[lab.walk_forward].matrix",
    ),
    embargo_bars: int | None = typer.Option(
        None,
        "--embargo-bars",
        min=0,
        help="bars between train and validation windows; default \\[lab] embargo_bars",
    ),
    cost_model: str = typer.Option(
        "config",
        "--cost-model",
        callback=_choice("--cost-model", _LAB_COST_MODELS),
        help="config (\\[backtest.costs], default)|zero|realistic",
    ),
    workers: int | None = typer.Option(
        None, "--workers", min=0, help="tuning processes; default \\[lab.parallel] (0 = all cores)"
    ),
    hypothesis: str | None = typer.Option(
        None, "--hypothesis", help="the edge and who pays for it (recorded before tuning, P1)"
    ),
    premortem: str | None = typer.Option(
        None, "--premortem", help="how this strategy is expected to fail (recorded)"
    ),
    open_lockbox: str | None = typer.Option(
        None,
        "--open-lockbox",
        help=r"read the lockbox (the last \[lab.lockbox] months), with this reason; recorded",
    ),
    register_if_passes: bool = typer.Option(
        False,
        "--register-if-passes",
        "--register",
        help="put the strategy on trial only if every survival test passes "
        "(default suite: `promotion`)",
    ),
    test_option: list[str] | None = _TEST_OPTION,
    benchmark: str | None = _BENCHMARK,
    currency: str | None = _ACCOUNT_CURRENCY,
    strict: bool = typer.Option(
        False, "--strict", help="treat data preflight warnings as errors (\\[lab] strict_preflight)"
    ),
    no_preflight: bool = typer.Option(
        False, "--no-preflight", help="skip the data preflight (\\[lab] preflight)"
    ),
    user: str | None = typer.Option(
        None,
        "--user",
        help="whose ranking system --params names (email or id); default: the owner",
    ),
    json_out: str | None = typer.Option(None, "--json-out", help="write the result as JSON"),
) -> None:
    """Tune a strategy on the train window, then run the survival suite.

    Every run is pre-registered in the trial ledger (with --hypothesis /
    --premortem). Transaction costs come from \\[backtest.costs] unless
    --cost-model says otherwise; walk-forward defaults from
    \\[lab.walk_forward]; tuning workers from \\[lab.parallel]; the benchmark
    from \\[lab] benchmark. --test-option tunes any survival test.
    """
    import json

    from stonks.app.errors import ValidationError as AppValidationError
    from stonks.app.lab import (
        LabRunRequest,
        McptOptions,
        build_data_ensurer,
        execute_lab_run,
    )
    from stonks.app.serialize import to_jsonable
    from stonks.app.strategies import StrategyRef
    from stonks.core.interval import Interval
    from stonks.lab.trials import starter
    from stonks.strategies.rules.meaning import rule_inside

    # -- validate everything before touching the lake ------------------------
    strategy_cls, pinned = _validated_strategy(strategy, params, user)
    start_d, end_d = date.fromisoformat(start), date.fromisoformat(end)
    if start_d >= end_d:
        raise typer.BadParameter("--start must be before --end")
    try:
        bar_interval = Interval.parse(interval)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--interval") from None
    if mcpt and mcpt_retune:
        raise typer.BadParameter("pass one of --mcpt / --mcpt-retune, not both")
    suite = _lab_suite(
        tests,
        preset,
        mcpt=mcpt or mcpt_retune,
        walk_forward=walk_forward,
        registers=register_if_passes,
    )
    test_options = _parse_test_options(test_option)
    # only what was passed: the rest comes from the preset or the test
    mcpt_set: dict[str, Any] = {
        k: v
        for k, v in {
            "n_permutations": mcpt_permutations,
            "max_p_value": mcpt_max_p,
            "seed": mcpt_seed,
            "retune": True if mcpt_retune else False if mcpt else None,
        }.items()
        if v is not None
    }

    settings = _settings()
    universe = _parse_tickers(tickers)
    if not universe and not universe_id:
        configured = settings.production.universe
        if isinstance(configured, str):
            universe_id = configured
        else:
            universe = list(configured)
    if not universe and not universe_id:
        raise typer.BadParameter("pass --tickers or --universe-id, or set [production].universe")

    wf_overrides = {
        k: v
        for k, v in {
            "n_splits": wf_splits,
            "test_days": wf_test_days,
            "anchored": wf_anchored,
            "min_wfe": wf_min_wfe,
            "matrix": wf_matrix,
        }.items()
        if v is not None
    }
    class_path = f"{strategy_cls.__module__}:{strategy_cls.__name__}"
    try:
        request = LabRunRequest(
            strategy=StrategyRef(class_path=class_path),
            universe=universe,
            universe_id=universe_id,
            ensure_data=ensure_data,
            start=start_d,
            end=end_d,
            interval=bar_interval.code,
            tuner_options=_tuner_options(tuner_options),
            grid_size=grid_size,
            sampler=sampler,
            prune=prune,
            heatmap=_heatmap_option(heatmap, heatmap_grid, heatmap_full),
            **_typed(
                train_ratio=train_ratio,
                tuner=_tuner_for(tuner, grid_size),
                budget=budget,
                seed=seed,
                objective=objective,
            ),
            survival_tests=suite,
            walk_forward=(
                settings.lab.walk_forward.model_copy(update=wf_overrides)
                if "walk_forward" in suite
                else None
            ),
            # the preset's test options apply unless --tests replaced its suite
            preset=None if tests else preset or ("promotion" if register_if_passes else "quick"),
            mcpt=McptOptions(**mcpt_set) if "mcpt" in suite and mcpt_set else None,
            register_if_passes=register_if_passes,
            cost_model=_cost_model_option(cost_model),  # type: ignore[arg-type]
            hypothesis=hypothesis,
            premortem=premortem,
            test_options=test_options,
            benchmark=benchmark,
            account_currency=currency,
            embargo_bars=embargo_bars,
            preflight=False if no_preflight else None,
            strict_preflight=True if strict else None,
        )
    except ValueError as exc:  # pydantic ValidationError is a ValueError
        raise typer.BadParameter(str(exc)) from None

    if open_lockbox is not None:
        request = request.model_copy(update={"open_lockbox_reason": open_lockbox})
    # A rule strategy's window is cut at its practice end, not refused
    # (REQ-FLOW-HONEST-7).
    cuts = open_lockbox is None and rule_inside(strategy_cls, pinned) is not None
    opening = None if cuts else _cli_lockbox(settings, end_d, open_lockbox)
    ensure_source = None
    if ensure_data:
        from stonks.universes import commands as universe_commands

        ensure_source = universe_commands.ensure_source(settings, source_id)
    try:
        lake = _open_lake(settings.lake.path)
    except LakeLocked:
        # The app holds the lake: it runs the lab as its own job (REQ-API-CLI-10).
        with RunningApp(settings) as running:
            if workers is not None or json_out is not None:
                running.refuse("its lab jobs take no --workers or --json-out: leave them out")
            if ensure_data and source_id != DEFAULT_SOURCE_ID:
                running.refuse(f"it fetches missing bars from {DEFAULT_SOURCE_ID}: omit --source")
            body = request.model_dump(mode="json", exclude_none=True)
            body["strategy"]["params"] = pinned
            running.job("/api/lab/runs", body, what="lab run")
        return
    state = SqliteState(settings.state.path)
    try:
        state.migrate()
        if universe_id is not None and universe_id not in lake.universe_ids():
            raise typer.BadParameter(
                f"universe {universe_id!r} has no members: create and refresh it first "
                f"(stonks universe refresh {universe_id})",
                param_hint="--universe-id",
            )
        _refuse_lab_run(settings, state, lake, strategy_cls, pinned, request)
        _record_cli_lockbox(settings, opening, [class_path], start_d, end_d)
        execution = execute_lab_run(
            settings,
            strategy_cls,
            request,
            lake=lake,
            state=state,
            fixed_params=pinned,
            started_by=starter("cli"),
            parallel=_parallel_settings(settings, workers),
            data_ensurer=(
                build_data_ensurer(settings, lake, ensure_source)
                if ensure_source is not None
                else None
            ),
        )
    except AppValidationError as exc:  # e.g. [lab] embargo_bars vs the window
        raise typer.BadParameter(str(exc)) from None
    finally:
        lake.close()
        state.close()
    result, registered_id = execution.result, execution.registered_id
    _print_check(execution.check)
    preflight = execution.view().preflight
    for issue in preflight.issues if preflight else []:
        err_console.print(
            f"[yellow]preflight {issue.severity} [{issue.code}][/yellow] {issue.message}"
        )

    table = Table(title=f"lab run: {strategy_cls.__name__}  verdict={result.verdict}")
    for col in ("test", "passed", "metrics"):
        table.add_column(col)
    for rep in result.survival_reports:
        metrics = ", ".join(f"{k}={v:.4g}" for k, v in sorted(rep.metrics.items()))
        table.add_row(rep.test_id, _passed_word(rep), metrics)
    console.print(f"run: {result.run_id}")
    console.print(f"best params: {dict(result.best_params)}")
    if result.search_note:
        console.print(f"[yellow]search[/yellow] {result.search_note}")
    if result.timing is not None:
        console.print(f"time: {result.timing.sentence()}", markup=False, highlight=False)
    console.print(
        f"best {request.objective} (train): {result.best_score:.4g}  "
        f"[{result.n_trials_run} trials, {result.n_trials_class} for this class]"
    )
    console.print(table)
    if execution.summary is not None:
        console.print(execution.summary.verdict.message, markup=False, highlight=False)
    if execution.benchmark is not None and (execution.summary is None or execution.summary.judged):
        s = execution.benchmark.stats
        console.print(
            f"vs {execution.benchmark.curve.name} (validation): "
            f"excess CAGR {s.excess_cagr:+.2%}, IR {s.information_ratio:.2f}, "
            f"beta {s.beta:.2f}, alpha t {s.alpha_tstat:.2f}"
        )
    if result.heatmap is not None:
        from stonks.reporting.heatmap import heatmap_text

        console.print(heatmap_text(result.heatmap), markup=False, highlight=False)
    colour = "green" if result.verdict == "pass" else "red"
    console.print(f"[{colour}]verdict: {result.verdict}[/{colour}]")
    if register_if_passes:
        if registered_id is not None:
            console.print(f"[green]registered {registered_id} (shadow)[/green]")
        else:
            console.print("[yellow]not registered: verdict is fail[/yellow]")

    if json_out is not None:
        doc = {
            "strategy": class_path,
            "universe": universe,
            "universe_id": universe_id,
            "window": [start, end],
            "interval": bar_interval.code,
            "run_id": result.run_id,
            "n_trials_run": result.n_trials_run,
            "n_trials_class": result.n_trials_class,
            "hypothesis": hypothesis,
            "best_params": dict(result.best_params),
            "best_score": result.best_score,
            "timing": result.timing.to_dict() if result.timing is not None else None,
            "verdict": result.verdict,
            "survival_reports": [
                {
                    "test_id": rep.test_id,
                    "passed": rep.passed,
                    "not_needed": rep.not_needed,
                    "metrics": dict(rep.metrics),
                    "notes": rep.notes,
                }
                for rep in result.survival_reports
            ],
            "registered_id": registered_id,
            "benchmark": execution.view().benchmark,
            "preflight": preflight,
            "heatmap": result.heatmap.to_dict() if result.heatmap is not None else None,
        }
        Path(json_out).write_text(json.dumps(to_jsonable(doc), indent=2, sort_keys=True))


@lab_app.command("sweep")
def lab_sweep(
    tickers: str | None = typer.Option(
        None,
        "--tickers",
        callback=check_tickers,
        help="comma-separated basket; default \\[production].universe",
    ),
    start: str = typer.Option(..., "--start", callback=_validate_iso_date, help="YYYY-MM-DD"),
    end: str = typer.Option(..., "--end", callback=_validate_iso_date, help="YYYY-MM-DD"),
    strategies: str | None = typer.Option(
        None,
        "--strategies",
        help="comma-separated strategy ids (default: every catalogued non-wrapper strategy)",
    ),
    exclude: str | None = typer.Option(None, "--exclude", help="comma-separated ids to skip"),
    interval: str = typer.Option("1d", "--interval", help="bar interval (1d, 1h, 5m, ...)"),
    train_ratio: float | None = _TRAIN_RATIO,
    tuner: str | None = _TUNER,
    tuner_options: str | None = _TUNER_OPTIONS,
    grid_size: int | None = typer.Option(
        None,
        "--grid-size",
        min=1,
        help="points per numeric axis (grid, prescreen); alone it picks grid",
    ),
    budget: int | None = _BUDGET,
    seed: int | None = _SEED,
    objective: str | None = _OBJECTIVE,
    tests: str | None = typer.Option(
        None, "--tests", help="comma-separated survival test ids; default: --preset"
    ),
    preset: str | None = typer.Option(
        None,
        "--preset",
        callback=_choice("--preset", _preset_choices()),
        help="named suite when --tests is not given: quick (default)|standard|promotion",
    ),
    cost_model: str = typer.Option(
        "config",
        "--cost-model",
        callback=_choice("--cost-model", _LAB_COST_MODELS),
        help="config (\\[backtest.costs], default)|zero|realistic",
    ),
    workers: int | None = typer.Option(
        None, "--workers", min=0, help="processes; default \\[lab.parallel] (0 = all cores)"
    ),
    test_option: list[str] | None = _TEST_OPTION,
    benchmark: str | None = _BENCHMARK,
    currency: str | None = _ACCOUNT_CURRENCY,
    csv_out: str | None = typer.Option(None, "--csv-out", help="write the summary as CSV"),
    json_out: str | None = typer.Option(None, "--json-out", help="write the summary as JSON"),
    hypothesis: str | None = typer.Option(
        None,
        "--hypothesis",
        help="what the sweep looks for and who pays for it, at least 20 characters (P1)",
    ),
    premortem: str | None = typer.Option(
        None, "--premortem", help="how the strategies are expected to fail (P1)"
    ),
    open_lockbox: str | None = typer.Option(
        None,
        "--open-lockbox",
        help=r"read the lockbox (the last \[lab.lockbox] months), with this reason; recorded",
    ),
) -> None:
    """Run every catalogued strategy (or --strategies) through the lab on a
    ticker basket, in parallel, and summarise the verdicts.

    Single-ticker strategies get one run per basket ticker, universe-aware
    ones one run over the basket. Every run is recorded in the trial
    ledger; nothing is registered.
    """
    from contextlib import nullcontext

    from stonks.app.errors import ValidationError as AppValidationError
    from stonks.app.lab_checks import refuse_big_sweep, refuse_over_limits
    from stonks.app.sweep import (
        SweepRequest,
        class_trial_counts,
        objective_direction,
        plan_sweep,
        rank_rows,
        run_request,
        run_sweep,
        with_class_counts,
        write_csv,
        write_json,
    )
    from stonks.core.interval import Interval
    from stonks.lab.governance import hypothesis_problem
    from stonks.lab.trials import starter
    from stonks.production.universe import EmptyUniverseError, window_tickers

    # -- validate everything before touching the lake ------------------------
    start_d, end_d = date.fromisoformat(start), date.fromisoformat(end)
    if start_d >= end_d:
        raise typer.BadParameter("--start must be before --end")
    try:
        bar_interval = Interval.parse(interval)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--interval") from None
    suite = _lab_suite(tests, preset, mcpt=False, walk_forward=False)

    settings = _settings()
    typed = _parse_tickers(tickers)
    configured = settings.production.universe
    universe_id = configured if not typed and isinstance(configured, str) else None
    if not typed and not configured:
        raise typer.BadParameter(
            "pass --tickers or set [production].universe", param_hint="--tickers"
        )
    chosen, skipped = _parse_tickers(strategies), _parse_tickers(exclude)
    try:
        planned = plan_sweep(["X"], chosen, skipped)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--strategies") from None
    if not planned:
        raise typer.BadParameter("no strategies left to sweep", param_hint="--strategies")
    problem = hypothesis_problem(hypothesis, premortem)
    if problem:
        raise typer.BadParameter(problem, param_hint="--hypothesis")
    try:
        request = SweepRequest(
            universe=[] if universe_id else typed or list(configured),
            universe_id=universe_id,
            strategies=chosen or None,
            exclude=skipped,
            start=start_d,
            end=end_d,
            interval=bar_interval.code,
            tuner_options=_tuner_options(tuner_options),
            grid_size=grid_size,
            survival_tests=suite,
            # the preset's test options apply unless --tests replaced its suite
            preset=None if tests else preset or "quick",
            walk_forward=settings.lab.walk_forward if "walk_forward" in suite else None,
            cost_model=_cost_model_option(cost_model),  # type: ignore[arg-type]
            test_options=_parse_test_options(test_option),
            benchmark=benchmark,
            account_currency=currency,
            hypothesis=hypothesis,
            premortem=premortem,
            open_lockbox_reason=open_lockbox or None,
            **_typed(
                train_ratio=train_ratio,
                tuner=_tuner_for(tuner, grid_size),
                budget=budget,
                seed=seed,
                objective=objective,
            ),
        )
    except ValueError as exc:  # pydantic ValidationError is a ValueError
        raise typer.BadParameter(str(exc)) from None
    opening = _cli_lockbox(settings, end_d, open_lockbox)
    parallel = _parallel_settings(settings, workers)
    try:
        lake = _open_lake(settings.lake.path)
    except LakeLocked:
        # The app holds the lake: it runs the sweep as its own job (REQ-API-CLI-10).
        with RunningApp(settings) as running:
            if workers is not None or csv_out is not None or json_out is not None:
                running.refuse(
                    "its sweep jobs take no --workers, --csv-out or --json-out: leave them out"
                )
            body = request.model_dump(mode="json", exclude_none=True)
            running.job("/api/lab/sweeps", body, what="lab sweep")
        return
    try:
        try:
            basket = typed or window_tickers(lake, configured, start_d, end_d)
        except EmptyUniverseError as exc:
            raise typer.BadParameter(str(exc), param_hint="--tickers") from None
        try:
            refuse_over_limits(settings, request, lambda: nullcontext(lake))
            classes = refuse_big_sweep(settings, request, lambda: nullcontext(lake))
        except AppValidationError as exc:
            raise typer.BadParameter(str(exc)) from None
        tasks = plan_sweep(basket, chosen, skipped)
        err_console.print(
            f"sweeping {len(tasks)} lab runs ({len({t.strategy_id for t in tasks})} strategies, "
            f"{len(basket)} tickers) on {counted(parallel.resolved_workers(), 'worker')}"
        )
        _record_cli_lockbox(settings, opening, classes, start_d, end_d)
        rows = run_sweep(
            settings,
            tasks,
            run_request(request, basket, tasks),
            lake=lake,
            parallel=parallel,
            started_by=starter("cli"),
        )
        rows = with_class_counts(rows, class_trial_counts(settings, tasks))
        rows = rank_rows(rows, objective_direction(request.objective))
    finally:
        lake.close()

    table = Table(title=f"lab sweep: {len(rows)} runs, best deflated Sharpe first")
    columns = ("rank", "strategy", "ticker", "verdict", "deflated", "raw rank", "score")
    for col in (*columns, "tried", "failed tests", "best params"):
        table.add_column(col)
    for row in sorted(rows, key=lambda r: (r.rank is None, r.rank or 0)):
        colour = {"pass": "green", "fail": "red"}.get(row.verdict, "yellow")
        failed = [t for t, rep in row.survival.items() if not rep["passed"]]
        table.add_row(
            "-" if row.rank is None else str(row.rank),
            row.strategy,
            row.ticker or "*",
            f"[{colour}]{row.verdict}[/{colour}]",
            "-" if row.adjusted_score is None else f"{row.adjusted_score:.2f}",
            "-" if row.raw_rank is None else str(row.raw_rank),
            "-" if row.best_score is None else f"{row.best_score:.3g}",
            f"{row.n_trials} of {row.n_trials_class}",
            ",".join(failed) if row.verdict != "error" else (row.error or "")[:60],
            ",".join(f"{k}={v}" for k, v in sorted(row.best_params.items()) if k != "ticker"),
        )
    console.print(table)
    passed = sum(r.verdict == "pass" for r in rows)
    errors = sum(r.verdict == "error" for r in rows)
    console.print(f"{passed} pass, {len(rows) - passed - errors} fail, {errors} error")
    if csv_out is not None:
        write_csv(rows, Path(csv_out))
        console.print(f"wrote {csv_out}")
    if json_out is not None:
        write_json(rows, Path(json_out))
        console.print(f"wrote {json_out}")


# ---- go-live gate (4.3) -----------------------------------------------------

# ---- risk halts and the kill switch ------------------------------------------

halts_app = typer.Typer(help="Stop trading and risk halts", no_args_is_help=True)
app.add_typer(halts_app, name="halts")

_HALT_USER = typer.Option(
    None,
    "--user",
    help="act as this user (email or id); default: the operator (service:cli)",
)


def _halt_scope(context: Any, user: str | None) -> Any:
    """``service:cli`` (admin rights over every book), or the named user."""
    from stonks.accounts import NotFound, Scope, UserRepository

    if user is None:
        return cli_common.shell_scope()
    with context.state() as state:
        users = UserRepository(state)
        try:
            found = users.get_by_email(user) if "@" in user else users.get(user)
        except NotFound:
            raise typer.BadParameter(f"no user {user!r}", param_hint="--user") from None
    return Scope.for_user(found)


def _halt_call(fn: Any) -> Any:
    """Run a HaltService call, turning its errors into a usage error."""
    from stonks.app.errors import AppError

    try:
        return fn()
    except AppError as exc:
        raise typer.BadParameter(str(exc)) from None
    except ValueError as exc:  # request model validation
        raise typer.BadParameter(str(exc)) from None


def _halt_service() -> tuple[Any, Any]:
    from stonks.app.context import AppContext
    from stonks.app.halts import HaltService

    context = AppContext(_settings())
    with context.state() as state:
        state.migrate()
    return context, HaltService(context)


def _print_halts(views: list[Any]) -> None:
    table = Table(title="risk halts")
    for col in ("id", "kind", "target", "halt", "reason", "tripped", "expires", "state"):
        table.add_column(col)
    for h in views:
        target = (
            "global"
            if h.scope == "global"
            else f"user {h.user_id}"
            if h.scope == "user"
            else f"portfolio {h.portfolio_id}"
        )
        state = "active" if h.active else "expired"
        if h.cleared_at:
            state = f"cleared {h.cleared_at} by {h.cleared_by}: {h.clear_reason or '-'}"
        table.add_row(
            str(h.id),
            h.kind,
            target,
            h.halt,
            h.reason,
            f"{h.tripped_at} by {h.tripped_by}",
            h.expires_on.isoformat() if h.expires_on else "-",
            state,
        )
    console.print(table)


@halts_app.command("list")
def halts_list(
    include_cleared: bool = typer.Option(False, "--all", help="also cleared and expired halts"),
    user: str | None = _HALT_USER,
    as_json: bool = JSON_FLAG,
) -> None:
    """Halts in force today (with --all, every halt), newest first."""
    context, service = _halt_service()
    views = _halt_call(
        lambda: service.list(_halt_scope(context, user), include_cleared=include_cleared)
    )
    if as_json:
        print_json(views)
        return
    if not views:
        console.print("no halt in force" if not include_cleared else "no halts")
        return
    _print_halts(views)


@halts_app.command("kill")
def halts_kill(
    scope: str = typer.Option(
        ...,
        "--scope",
        callback=_choice("--scope", ("global", "user", "portfolio")),
        help="global (every portfolio) | user (every portfolio of --user) | portfolio",
    ),
    portfolio: str | None = typer.Option(
        None, "--portfolio", help="portfolio id (--scope portfolio)"
    ),
    buys_only: bool = typer.Option(
        False,
        "--buys-only",
        help="only stops buys: sells and exits still go through, and no position is closed",
    ),
    flatten: bool = typer.Option(
        False, "--flatten", hidden=True, help="deprecated name of --buys-only"
    ),
    reason: str = typer.Option(..., "--reason", help="why (audited)"),
    user: str | None = _HALT_USER,
) -> None:
    """Stop trading: no new orders. With --buys-only it only stops
    buys and leaves open positions as they are."""
    from stonks.app.halts import KillSwitchRequest

    context, service = _halt_service()
    who = _halt_scope(context, user)
    view = _halt_call(
        lambda: service.engage_kill(
            who,
            KillSwitchRequest(
                scope=scope,  # type: ignore[arg-type]
                portfolio_id=portfolio,
                buys_only=buys_only or flatten,
                reason=reason,
            ),
        )
    )
    console.print(f"[red]trading stopped[/red]: halt #{view.id} ({view.scope}, {view.halt})")
    if left := view.not_cancelled():
        console.print(f"[yellow]{left}[/yellow]")


@halts_app.command("resume")
def halts_resume(
    halt_id: int = typer.Argument(..., help="the Stop trading halt id"),
    reason: str = typer.Option(..., "--reason", help="why trading may resume (audited)"),
    user: str | None = _HALT_USER,
    override_checks: bool = typer.Option(
        False, "--override-checks", help="resume although a resume check failed (audited)"
    ),
) -> None:
    """Turn Stop trading off. Shows the resume checks; when the halt covers
    a book that trades real money, asks you to type RESUME TRADING."""
    from stonks.app.halts import RESUME_PHRASE, ResumeRequest

    context, service = _halt_service()
    who = _halt_scope(context, user)
    checks = _halt_call(lambda: service.resume_checks(who, halt_id))
    for c in checks.checks:
        mark = {
            True: "[green]ok[/green]",
            False: "[red]FAIL[/red]",
            None: "[yellow]unknown[/yellow]",
        }
        where = f" {c.portfolio_id}" if c.portfolio_id else ""
        console.print(f"{mark[c.passed]} {c.name}{where}: {c.detail}")
    if not checks.passed and not override_checks:
        err_console.print("[red]resume checks failed[/red]: fix them or pass --override-checks")
        raise typer.Exit(code=1)
    # PORT3: only a switch over a book that trades real money asks the typed
    # words; a paper-only resume needs the reason alone.
    typed = ""
    if _halt_call(lambda: service.get(who, halt_id)).real_money:
        typed = typed_phrase(
            f"Type {RESUME_PHRASE} to resume real-money trading", unchanged="trading stays stopped"
        )
    body = ResumeRequest(confirmation=typed, reason=reason, override_checks=override_checks)
    view = _halt_call(lambda: service.resume_kill(who, halt_id, body))
    console.print(f"[green]trading resumed[/green]: halt #{view.id} cleared")


@halts_app.command("clear")
def halts_clear(
    halt_id: int = typer.Argument(..., help="a circuit-breaker or operational halt id"),
    reason: str = typer.Option(..., "--reason", help="why it may be cleared (audited)"),
    user: str | None = _HALT_USER,
) -> None:
    """The logged reset of a circuit-breaker or operational halt."""
    from stonks.app.halts import ClearHaltRequest

    context, service = _halt_service()
    who = _halt_scope(context, user)
    view = _halt_call(lambda: service.clear(who, halt_id, ClearHaltRequest(reason=reason)))
    console.print(f"[green]cleared[/green]: halt #{view.id} ({view.kind})")


# ---- reconciliation and drift (roadmap 19.5) ---------------------------------

from stonks.cli_reconcile import app as reconcile_app  # noqa: E402

app.add_typer(reconcile_app, name="reconcile")

# ---- transaction cost analysis and the journal (BL-32) ----------------------

from stonks.cli_tca import app as tca_app  # noqa: E402

app.add_typer(tca_app, name="tca")

# ---- the round-trip journal (roadmap 23.3) --------------------------------------

from stonks.cli_journal import app as journal_app  # noqa: E402

app.add_typer(journal_app, name="journal")

# ---- options research (Phase 17) -----------------------------------------------

from stonks.cli_options import app as options_app  # noqa: E402

app.add_typer(options_app, name="options")

# ---- factors (roadmap 22.2, 22.3, 22.8) --------------------------------------

from stonks.cli_factors import app as factors_app  # noqa: E402

app.add_typer(factors_app, name="factors")

# ---- the resumable vendor backfill (docs/backfill.md) ------------------------

from stonks.cli_backfill import app as backfill_app  # noqa: E402

ingest_app.add_typer(backfill_app, name="backfill")

# ---- event calendars and news (roadmap 20.7) --------------------------------

from stonks.cli_calendars import app as calendars_app  # noqa: E402

app.add_typer(calendars_app, name="calendars")

# ---- the screener (roadmap 20.8) ---------------------------------------------

from stonks.cli_screener import app as screener_app  # noqa: E402

app.add_typer(screener_app, name="screener")

golive_app = typer.Typer(help="The approval check for strategies on trial")
app.add_typer(golive_app, name="golive")


@golive_app.command("check")
def golive_check(
    strategy_id: str,
    since: str | None = typer.Option(
        None,
        "--since",
        help="start the paper period on this day (YYYY-MM-DD); default: all of it",
        callback=_validate_iso_date,
    ),
    as_json: bool = JSON_FLAG,
) -> None:
    """Evaluate a strategy's paper period against \\[golive]. Exit code 1 when
    any check fails. Never changes the strategy's status."""
    from stonks.production.golive import evaluate_golive

    settings = _settings()
    since_d = date.fromisoformat(since) if since else None
    state, registry = _open_registry(settings)
    try:
        report = evaluate_golive(
            state,
            registry,
            strategy_id,
            settings.golive,
            since=since_d,
            production_universe=settings.production.universe,
        )
    except KeyError:
        err_console.print(f"[red]no strategy with id {strategy_id!r}[/red]")
        raise typer.Exit(code=1) from None
    finally:
        state.close()

    if as_json:
        from stonks.app.serialize import to_jsonable

        print_json({**to_jsonable(report), "passed": report.passed})
        if not report.passed:
            raise typer.Exit(code=1)
        return
    table = Table(title=f"approval check: {strategy_id} ({report.status}, {report.source} P&L)")
    for col in ("check", "status", "detail"):
        table.add_column(col)
    for c in report.checks:
        table.add_row(c.name, "[green]PASS[/green]" if c.passed else "[red]FAIL[/red]", c.detail)
    console.print(table)
    console.print("promotion checklist (context, not checks):")
    for key, value in report.checklist.items():
        shown = "-" if value is None else f"{value:.4g}" if isinstance(value, float) else value
        console.print(f"  {key}: {shown}", markup=False)
    if report.costs:
        c = report.costs
        console.print(
            f"live costs (TCA): {counted(c['orders'], 'order')}, shortfall "
            + " vs model ".join(
                "-" if v is None else f"{v:.1f} bps" for v in (c["live_is_bps"], c["modelled_bps"])
            ),
            markup=False,
        )
    if report.passed:
        console.print("[green]PASS[/green]: ready for a human to promote")
        return
    console.print(f"[red]FAIL[/red]: {counted(len(report.failures), 'check')} failed")
    raise typer.Exit(code=1)


# ---- static HTML report (4.1) -----------------------------------------------


_REPORT_OUT = typer.Option(
    Path("data/reports/report.html"), "--out", help="where to write the HTML file"
)
_REPORT_STRATEGIES = typer.Option(
    None, "--strategy", help="only these strategy ids (repeatable); default: all"
)


def _write_tear_sheet(
    out: Path,
    target: str,
    start: str | None,
    end: str | None,
    tickers: str | None,
    params: str,
    benchmark: str | None,
) -> None:
    import json

    from stonks.app.catalog import CatalogService
    from stonks.app.context import AppContext
    from stonks.app.errors import AppError
    from stonks.app.services import default_strategy_sources
    from stonks.app.tearsheets import (
        TearSheetWindow,
        render_backtest_tear_sheet,
        tear_sheet_request,
        tear_sheet_sender,
    )

    try:
        pinned = json.loads(params)
    except json.JSONDecodeError as exc:
        raise typer.BadParameter(f"not valid JSON ({exc})", param_hint="--params") from None
    if not isinstance(pinned, dict):
        raise typer.BadParameter("must be a JSON object", param_hint="--params")
    context = AppContext(_settings())
    window = TearSheetWindow(
        start=date.fromisoformat(start) if start else None,
        end=date.fromisoformat(end) if end else None,
        universe=tuple(_parse_tickers(tickers)),
        params=pinned,
        benchmark=benchmark,
    )
    try:
        request = tear_sheet_request(context, target, window)
        html = render_backtest_tear_sheet(
            context,
            request,
            CatalogService(default_strategy_sources()),
            sender=tear_sheet_sender(context, target),
        )
    except AppError as exc:
        raise typer.BadParameter(str(exc), param_hint="--backtest") from None
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    console.print(f"[green]wrote[/green] {out}")


@app.command("report")
def report(
    out: Path = _REPORT_OUT,
    strategies: list[str] | None = _REPORT_STRATEGIES,
    since: str | None = typer.Option(
        None,
        "--since",
        help="first day to show (YYYY-MM-DD); returns are still measured from inception",
        callback=_validate_iso_date,
    ),
    backtest: str | None = typer.Option(
        None,
        "--backtest",
        help="write a backtest tear sheet instead: a backtest job id, or a strategy id / "
        "catalog name (with --start/--end)",
    ),
    start: str | None = typer.Option(
        None, "--start", callback=_validate_iso_date, help="tear sheet start (YYYY-MM-DD)"
    ),
    end: str | None = typer.Option(
        None, "--end", callback=_validate_iso_date, help="tear sheet end (YYYY-MM-DD)"
    ),
    tickers: str | None = typer.Option(
        None,
        "--tickers",
        callback=check_tickers,
        help="tear sheet universe; default \\[production].universe",
    ),
    params: str = typer.Option(
        "{}",
        "--params",
        help="JSON params for a catalog strategy's tear sheet",
        callback=json_object,
    ),
    benchmark: str | None = _BENCHMARK,
) -> None:
    """Write a self-contained static HTML report: equity curve, drawdown,
    positions, orders/fills, and per-strategy verdicts, test book P&L and drift.

    With --backtest, write a backtest tear sheet (strategy vs benchmark,
    drawdowns, rolling Sharpe, monthly returns, trade and benchmark stats)."""
    from stonks.reporting import build_report, render_html

    if backtest is not None:
        _write_tear_sheet(out, backtest, start, end, tickers, params, benchmark)
        return
    settings = _settings()
    since_d = date.fromisoformat(since) if since else None
    state, registry = _open_registry(settings)
    try:
        data = build_report(
            state,
            registry,
            settings.golive,
            strategy_ids=strategies or None,
            since=since_d,
            production_universe=settings.production.universe,
        )
    finally:
        state.close()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_html(data), encoding="utf-8")
    console.print(f"[green]wrote[/green] {out}")


# ---- MCP server -------------------------------------------------------------


@app.command("mcp")
def mcp_server(
    remote: bool = typer.Option(
        False,
        "--remote",
        help="Serve over Streamable HTTP with OAuth on loopback or the tailnet "
        "(\\[mcp.remote]) instead of stdio.",
    ),
) -> None:
    """Run the MCP server over stdio for Claude Code / Claude Desktop.

    A client of the running REST API (\\[mcp].api_url, start it with
    `stonks serve`); it never opens the lake. Write and job tools send
    STONKS_API_TOKEN. With --remote, people sign in with their own personal
    API token instead (docs/mcp.md).
    """
    from stonks.mcp.entry import McpConfigError, run, run_remote

    try:
        (run_remote if remote else run)(_settings())
    except McpConfigError as exc:
        # stdout belongs to the MCP protocol; report on stderr.
        typer.echo(f"stonks mcp: {exc}", err=True)
        raise typer.Exit(code=2) from None


# ---- manual orders ------------------------------------------------------------

from stonks.cli_orders import app as orders_app  # noqa: E402

app.add_typer(orders_app, name="orders")

# ---- order tickets (roadmap 19.8) ----------------------------------------------

from stonks.cli_tickets import app as tickets_app  # noqa: E402

app.add_typer(tickets_app, name="tickets")

# ---- execution algos and the rebalancing planner (roadmap 23.16) ---------------

from stonks.cli_execution import algos_app, plan_app  # noqa: E402

app.add_typer(algos_app, name="algos")
app.add_typer(plan_app, name="plan")

# ---- price alerts -------------------------------------------------------------

from stonks.cli_price_alerts import app as price_alerts_app  # noqa: E402

app.add_typer(price_alerts_app, name="price-alerts")

# ---- Telegram bot (roadmap 20.3) --------------------------------------------

from stonks.cli_telegram import app as telegram_app  # noqa: E402

app.add_typer(telegram_app, name="telegram")

# ---- tax exports (roadmap 20.5) ---------------------------------------------

from stonks.cli_tax import app as tax_app  # noqa: E402

app.add_typer(tax_app, name="tax")

# ---- cash flows ---------------------------------------------------------------

from stonks.cli_cash_flows import app as cash_flows_app  # noqa: E402

app.add_typer(cash_flows_app, name="cash-flows")

# ---- regular investing plans (docs/requirements/lead.md, Gap 2) -----------------

from stonks.cli_plans import app as plans_app  # noqa: E402

app.add_typer(plans_app, name="plans")

# ---- CSV statement imports (roadmap 23.17) --------------------------------------

from stonks.cli_statement_imports import app as statement_imports_app  # noqa: E402

app.add_typer(statement_imports_app, name="imports")

# ---- model versions (roadmap 22.6) ---------------------------------------------

from stonks.cli_model_versions import register as _register_model_versions  # noqa: E402

_register_model_versions(registry_app)

# ---- lab verify (roadmap 23.9) --------------------------------------------------

from stonks.cli_lab_verify import register as _register_lab_verify  # noqa: E402

_register_lab_verify(lab_app)

# ---- going live: stages, preview, soak report and kill switch drill ----------

from stonks.cli_live import app as live_app  # noqa: E402
from stonks.cli_live import register as _register_drill  # noqa: E402

app.add_typer(live_app, name="live")
_register_drill(halts_app)

# ---- the assistant ------------------------------------------------------------

from stonks.cli_assistant import app as assistant_app  # noqa: E402

app.add_typer(assistant_app, name="assistant")

# ---- talk to the assistant in the terminal (REQ-API-CLI-19) -------------------

from stonks.cli_chat import register as _register_chat  # noqa: E402

_register_chat(app)

# ---- system settings the console edits (complexity audit F61) ---------------

from stonks.cli_settings import app as settings_app  # noqa: E402

app.add_typer(settings_app, name="settings")

# ---- the starter set (complexity audit F19) ----------------------------------

from stonks.cli_starter import app as starter_app  # noqa: E402

app.add_typer(starter_app, name="starter")

# ---- built-in ideas and their stored results (REQ-LEAD-IDEA-1, -2) -------------

from stonks.cli_ideas import app as ideas_app  # noqa: E402

app.add_typer(ideas_app, name="ideas")

# ---- strategies made in the Studio (REQ-FLOW-SHARE-4) --------------------------

from stonks.cli_studio import app as studio_app  # noqa: E402

app.add_typer(studio_app, name="studio")

# ---- restart the running app without losing work (REQ-OPS-CD-55) ---------------

from stonks.cli_ops import app as ops_app  # noqa: E402

app.add_typer(ops_app, name="ops")

# ---- retention and quarantined bars (docs/retention.md) ----------------------

from stonks.cli_data_rules import data_app, retention_app  # noqa: E402

app.add_typer(retention_app, name="retention")
app.add_typer(data_app, name="data")

# ---- master key rotation (REQ-ACCT-SEC-2) ------------------------------------

from stonks.cli_security import app as security_app  # noqa: E402

app.add_typer(security_app, name="security")

# ---- declared and sealed records (REQ-LEAD-SEAL-1 to -5) ---------------------

from stonks.cli_records import app as records_app  # noqa: E402

app.add_typer(records_app, name="record")

# ---- raw trades and quotes (REQ-LEAD-TICK-1 to -3) ---------------------------

from stonks.cli_raw_trades import app as raw_trades_app  # noqa: E402

app.add_typer(raw_trades_app, name="raw-trades")


def _named_on_the_command_line(filename: Any) -> bool:
    """True when ``filename`` is a path the person typed as an argument or
    an option value (``--out F`` or ``--out=F``)."""
    if not isinstance(filename, str | Path) or not str(filename):
        return False
    typed = [part for arg in sys.argv[1:] for part in (arg, arg.partition("=")[2]) if part]
    return any(Path(part) == Path(filename) for part in typed)


def _reader_gone(exc: OSError) -> bool:
    """True when stdout is a pipe whose reader left. Windows reports it as
    an invalid argument."""
    if exc.filename is not None or exc.errno not in (errno.EPIPE, errno.EINVAL):
        return False
    try:
        sys.stdout.flush()
    except (OSError, ValueError):
        return True
    return isinstance(exc, BrokenPipeError)


def _say_stopped() -> None:
    try:
        name = cli_progress.command_name(sys.argv[1:])
    except Exception:  # an unknown name still gets the general line
        name = ""
    err_console.print(cli_progress.stopped_note(name))


def main() -> None:
    """The ``stonks`` entry point. Exit codes follow :class:`ExitCode`
    (REQ-API-CLI-18). A lake held by the running app is one plain sentence
    and exit code 3, never a DuckDB traceback (REQ-API-CLI-10). Ctrl+C is
    exit code 130, also at a prompt, with one line on what is kept. Errors and
    the progress lines of a long command go to stderr (REQ-API-CLI-5,
    REQ-API-CLI-13)."""
    import duckdb

    from stonks.store.lake import is_lock_conflict

    try:
        with cli_progress.watching(sys.argv[1:]):
            app()
    except LakeLocked as exc:
        err_console.print(str(exc), style="red", markup=False)
        raise SystemExit(ExitCode.BUSY) from None
    except duckdb.IOException as exc:
        if not is_lock_conflict(exc):
            raise
        err_console.print(
            "the lake is open in another Stonks process (the running app); send this "
            "through the app instead: the console, the API, or the command's --server option",
            style="red",
            markup=False,
        )
        raise SystemExit(ExitCode.BUSY) from None
    except OSError as exc:
        if _reader_gone(exc):  # `stonks ... | head`: no one reads the rest
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
            raise SystemExit(ExitCode.FAILED) from None
        # A file the command line names that cannot be read or written is a
        # bad option value. Any other file error is a bug and keeps its
        # traceback.
        if not _named_on_the_command_line(exc.filename):
            raise
        err_console.print(f"{exc.filename}: {exc.strerror}", style="red", markup=False)
        raise SystemExit(ExitCode.USAGE) from None
    except KeyboardInterrupt:
        _say_stopped()
        raise SystemExit(ExitCode.INTERRUPTED) from None
    except SystemExit as exc:
        if exc.code == ExitCode.INTERRUPTED:  # Ctrl+C inside a command
            _say_stopped()
        # Ctrl+C at a prompt ends as an abort with exit 1.
        abort = exc.__context__
        if (
            exc.code == ExitCode.FAILED
            and isinstance(abort, typer.Abort)
            and isinstance(abort.__cause__ or abort.__context__, KeyboardInterrupt)
        ):
            raise SystemExit(ExitCode.INTERRUPTED) from None
        raise


if __name__ == "__main__":
    main()
