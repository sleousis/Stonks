"""Settings loader: merges TOML config + environment variables.

Precedence (low → high): defaults → TOML file → environment variables.
Only a handful of well-known env vars are mapped explicitly (API keys, paths),
so the config surface stays small and discoverable.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any, Literal, get_origin

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

from stonks.access_alerts.settings import AccessAlertsSettings
from stonks.app.deploy_settings import DeploySettings
from stonks.assistant.settings import AssistantConfig
from stonks.backtest.costs import CostModelSettings
from stonks.backtest.delisting import DelistingSettings
from stonks.backtest.fill_settings import ExecutionSettings
from stonks.breadth.settings import BreadthSettings
from stonks.calendars.push.settings import CalendarPushSettings
from stonks.core.types import AssetClass
from stonks.engine.settings import EngineSettings
from stonks.execution.brokers.ibkr.settings import IbkrBrokerConfig
from stonks.factors.settings import FactorSettings
from stonks.features.forecast_settings import ForecastRuntimeSettings
from stonks.ingest.backfill.settings import BackfillSettings
from stonks.ingest.data_dependencies import DataAgeSettings
from stonks.ingest.ensure_settings import EnsureSettings, EodhdCallCosts
from stonks.ingest.estimates_settings import EstimatesRefreshSettings
from stonks.ingest.quality_config import (
    AnswerGuardConfig,
    DataQualityConfig,
    FallbackConfig,
    IngestRequestLimits,
)
from stonks.lab.governance import LabFairnessSettings, LabLimitSettings, LockboxSettings
from stonks.lab.offload.settings import LabOffloadSettings
from stonks.lab.parallel_settings import ParallelSettings
from stonks.lab.verify_settings import LabVerifySettings
from stonks.lab.walk_forward_settings import WalkForwardConfig
from stonks.lifecycle.settings import ModelLifecycleSettings
from stonks.mcp.remote.settings import McpRemoteSettings
from stonks.ops.config import BackupConfig, CrashWatchConfig, WakeConfig
from stonks.options.live.settings import OptionsLiveSettings
from stonks.people.settings import PeopleSettings
from stonks.platform_alerts.settings import PlatformAlertsSettings
from stonks.platform_view.settings import PlatformSettings
from stonks.portfolio.lots import LotSettings
from stonks.portfolio.settings import ConstructionSettings
from stonks.production.decay import DecaySettings
from stonks.production.decisions_settings import DecisionSettings
from stonks.production.fat_finger import FatFingerSettings
from stonks.production.feature_drift_settings import FeatureDriftSettings
from stonks.production.intraday_pnl_settings import IntradayPnlSettings
from stonks.production.live.settings import LiveSettings
from stonks.production.monitor_settings import RiskMonitorSettings
from stonks.production.new_strategy_watch_settings import NewStrategyWatchSettings
from stonks.production.price_check_settings import PriceCheckSettings
from stonks.production.quit_rule import QuitRuleSettings
from stonks.production.rules.settings import RuleSettings
from stonks.production.sample_check_settings import SampleCheckSettings
from stonks.quotas.settings import QuotaSettings
from stonks.raw_trades.settings import RawTradeSettings
from stonks.records.settings import RecordsSettings
from stonks.retention.settings import RetentionSettings
from stonks.sandbox.settings import SandboxSettings
from stonks.scheduling.config import SchedulerConfig
from stonks.screener.settings import ScreenerSettings
from stonks.signup.settings import SignupSettings
from stonks.slo.settings import SloSettings
from stonks.status_board.settings import StatusBoardConfig
from stonks.store.audit import AuditTolerances
from stonks.store.bars import BarBackend
from stonks.streaming.settings import StreamingSettings
from stonks.tax.settings import TaxConfig
from stonks.telegram.settings import TelegramConfig
from stonks.today.settings import TodaySettings
from stonks.values.settings import StudioSettings

#: The shipped config, relative to the working folder. Callers that need the
#: file itself use :func:`resolve_default_config_path`.
DEFAULT_CONFIG_PATH = Path("config/default.toml")

#: ``src/stonks/config.py`` sits two folders below the project root.
_PROJECT_CONFIG_PATH = Path(__file__).resolve().parents[2] / DEFAULT_CONFIG_PATH


def resolve_default_config_path() -> Path:
    """The config file to load when none is named, as an absolute path.

    ``config/default.toml`` under the working folder wins (the Docker image
    runs from ``/app``, and an operator may keep a local copy), then the one
    in the project that holds this source tree. So running from another
    folder no longer drops the shipped risk limits for the looser code
    defaults. When neither exists the working folder's path comes back and
    :func:`load_settings` warns or fails.
    """
    local = (Path.cwd() / DEFAULT_CONFIG_PATH).resolve()
    if local.is_file():
        return local
    if _PROJECT_CONFIG_PATH.is_file():
        return _PROJECT_CONFIG_PATH
    return local


class ConfigFileMissing(FileNotFoundError):
    """The config file is missing where the caller needs it (serve, tick,
    the scheduler): the code defaults would drop every shipped risk limit."""


#: Same as ``stonks.universes.base.UNIVERSE_ID_PATTERN`` (importing the
#: universes package here would be an import cycle; a test keeps them equal).
UNIVERSE_ID_PATTERN = r"^[a-z0-9][a-z0-9_.-]{0,63}$"


#: What a source's licence allows (REQ-DATA-SRC-11). ``personal``: the
#: person who holds it, here the people of this one install. ``commercial``:
#: also other people and paid services.
SourceLicence = Literal["personal", "commercial"]


class EodhdSourceConfig(BaseModel):
    # A raw str assigned later (tests, scripts) still becomes a SecretStr.
    model_config = ConfigDict(validate_assignment=True)

    base_url: str = "https://eodhd.com/api"
    timeout_seconds: int = 30
    max_retries: int = 3
    retry_backoff_seconds: float = 1.0
    #: From ``EODHD_API_KEY``; a SecretStr so it never shows in a repr.
    api_key: SecretStr | None = None
    #: Commercial only with EODHD's commercial plan.
    licence: SourceLicence = "personal"
    #: API calls per request kind, as EODHD counts them (REQ-DATA-PERF-4).
    call_costs: EodhdCallCosts = Field(default_factory=EodhdCallCosts)


class YahooSourceConfig(BaseModel):
    timeout_seconds: int = 30
    max_retries: int = 3
    retry_backoff_seconds: float = 2.0
    # Yahoo rate-limits aggressively; space consecutive requests out.
    min_request_interval_seconds: float = 0.5
    licence: SourceLicence = "personal"


class DefiLlamaSourceConfig(BaseModel):
    # Free public API, no key. Serves DeFi TVL only (``stonks ingest tvl``).
    base_url: str = "https://api.llama.fi"
    timeout_seconds: int = 30
    max_retries: int = 3
    retry_backoff_seconds: float = 1.0
    #: Least time between two requests, so a backfill over every chain
    #: stays polite to the free host.
    min_request_interval_seconds: float = Field(default=0.5, ge=0.0, le=60.0)
    #: Its terms were not read for other use, so the narrow class holds.
    licence: SourceLicence = "personal"


class IbkrBorrowSourceConfig(BaseModel):
    """IBKR's public short stock files (``stonks ingest borrow``, roadmap
    19.3). The FTP login is IBKR's shared public one, not an account."""

    model_config = ConfigDict(extra="forbid")

    host: str = "ftp2.interactivebrokers.com"
    user: str = "shortstock"
    timeout_seconds: float = 30.0
    #: The markets ``stonks ingest borrow`` pulls when none are named.
    markets: tuple[str, ...] = ("usa",)
    licence: SourceLicence = "personal"


class EdgarSourceConfig(BaseModel):
    """SEC EDGAR filings (``stonks ingest edgar``, roadmap 23.13). Free and
    keyless, but the SEC's fair access rules ask every client to name
    itself: set ``user_agent`` to a name and a contact address, for example
    ``"Jane Trader jane@example.com"`` (or ``STONKS_EDGAR_USER_AGENT``). It
    is not a secret. The SEC allows at most 10 requests a second; the
    default spacing stays under that."""

    model_config = ConfigDict(extra="forbid")

    user_agent: str = ""
    base_url: str = "https://www.sec.gov"
    data_url: str = "https://data.sec.gov"
    timeout_seconds: float = 30.0
    max_retries: int = Field(default=3, ge=0, le=10)
    retry_backoff_seconds: float = Field(default=1.0, ge=0.0)
    #: At least this long between two requests (0.125 s = 8 a second).
    min_request_interval_seconds: float = Field(default=0.125, ge=0.125)
    #: Forms ``stonks ingest edgar --kinds filings`` keeps.
    forms: tuple[str, ...] = ("8-K", "8-K/A", "10-Q", "10-K", "10-K/A")
    #: Filings are public records.
    licence: SourceLicence = "commercial"


class EuropeanFilingsConfig(BaseModel):
    """The free index of European yearly reports (``stonks ingest europe``,
    REQ-LEAD-HIST-14). No key. The index asks a client that reads it
    routinely to name a contact in its user agent, for example ``"stonks
    jane@example.com"``. It is optional and not a secret."""

    model_config = ConfigDict(extra="forbid")

    user_agent: str = ""
    base_url: str = "https://filings.xbrl.org"
    timeout_seconds: float = Field(default=120.0, gt=0.0)
    max_retries: int = Field(default=3, ge=0, le=10)
    min_request_interval_seconds: float = Field(default=1.0, ge=0.5)
    #: The largest answer taken. One year's index lists every report of it.
    max_answer_mb: int = Field(default=256, ge=1, le=2048)
    #: Its terms put no limit on how the data is used.
    licence: SourceLicence = "commercial"


class SourcesConfig(BaseModel):
    eodhd: EodhdSourceConfig = EodhdSourceConfig()
    yahoo: YahooSourceConfig = YahooSourceConfig()
    defillama: DefiLlamaSourceConfig = DefiLlamaSourceConfig()
    ibkr_borrow: IbkrBorrowSourceConfig = IbkrBorrowSourceConfig()
    edgar: EdgarSourceConfig = EdgarSourceConfig()
    european_filings: EuropeanFilingsConfig = EuropeanFilingsConfig()
    #: ``[sources.guard]``: size limits every source applies to vendor
    #: answers (REQ-DATA-SRC-14).
    guard: AnswerGuardConfig = AnswerGuardConfig()


def _env_secret(name: str) -> SecretStr | None:
    value = os.environ.get(name)
    return SecretStr(value) if value else None


class AlpacaBrokerConfig(BaseModel):
    """Alpaca trading API, used only when ``[brokers].kind = "alpaca"``.
    Paper by default; the live endpoint additionally requires
    ``allow_live = true``. Keys are env-only (``ALPACA_API_KEY`` /
    ``ALPACA_SECRET_KEY``), exactly like the API token, so they can never land
    in a checked-in TOML file, and are kept as SecretStr so they never show
    up in reprs or logs."""

    # A rejected TOML key must not be echoed back in the validation error.
    model_config = ConfigDict(hide_input_in_errors=True)

    paper: bool = True
    allow_live: bool = False
    #: Short sales through Alpaca (roadmap 16.1). Off by default.
    allow_short: bool = False
    max_retries: int = 3
    retry_backoff_seconds: float = 1.0
    #: No answer from Alpaca for this long fails the request (REQ-PORT-TICK-10).
    timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    api_key: SecretStr | None = Field(default_factory=lambda: _env_secret("ALPACA_API_KEY"))
    secret_key: SecretStr | None = Field(default_factory=lambda: _env_secret("ALPACA_SECRET_KEY"))

    @model_validator(mode="before")
    @classmethod
    def _reject_file_keys(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        found = [k for k in ("api_key", "secret_key") if k in data]
        if found:
            # Outer models render the offending input in their error message;
            # blank the secrets in place so it can't echo them.
            for key in found:
                data[key] = "**********"
            names = ", ".join(f"brokers.alpaca.{k}" for k in found)
            raise ValueError(
                f"{names} must not be set in config; use ALPACA_API_KEY / ALPACA_SECRET_KEY"
            )
        return data


class BrokersConfig(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    # Which broker the production tick trades through. "simulated" (default)
    # needs no keys; "alpaca" is opt-in and needs ALPACA_API_KEY/SECRET_KEY.
    # "ibkr" trades through the IB Gateway that lists the default portfolio
    # (``[brokers.ibkr]``, roadmap 19.2).
    kind: Literal["simulated", "alpaca", "ibkr"] = "simulated"
    alpaca: AlpacaBrokerConfig = Field(default_factory=AlpacaBrokerConfig)
    # ``[brokers.ibkr]``: the IB Gateways Stonks can reach (roadmap 19.4).
    ibkr: IbkrBrokerConfig = Field(default_factory=IbkrBrokerConfig)


class LakeBarsConfig(BaseModel):
    """Where the lake keeps its OHLCV bars (``[lake.bars]``, roadmap 10.4).

    ``duckdb``: the ``bars`` table in the lake file. ``parquet``:
    hive-partitioned files under ``<lake dir>/bars``, readable by other
    processes while ``stonks serve`` holds the lake. The lake records the
    store it uses, so changing this value alone switches nothing: run
    ``uv run python -m stonks.store.bars_migrate`` to move the bars and
    switch."""

    backend: BarBackend = "duckdb"


class LakeConfig(BaseModel):
    path: Path = Path("data/lake.duckdb")
    bars: LakeBarsConfig = LakeBarsConfig()
    # DuckDB ``memory_limit`` of the lake and of every scratch DuckDB
    # database (a size like "8GB"). Empty: the smaller of 12 GiB and 40
    # percent of RAM (store/duck.py), so DuckDB spills to disk instead of
    # taking 80 percent of RAM, its own default. A bad
    # value is refused here; at startup :class:`Settings` drops it with a
    # warning so the app still starts (P49).
    duckdb_memory_limit: str = Field(default="", max_length=16)
    # DuckDB ``threads``; 0 keeps DuckDB's default (one per core).
    duckdb_threads: int = Field(default=0, ge=0)

    @field_validator("duckdb_memory_limit")
    @classmethod
    def _memory_size(cls, value: str) -> str:
        return check_memory_size(value)


def check_memory_size(value: str) -> str:
    """``value`` stripped, or a plain error when it is not a size like 8GB."""
    from pydantic_core import PydanticCustomError

    from stonks.memory import is_size

    text = value.strip()
    if text and not is_size(text):
        raise PydanticCustomError(
            "memory_size",
            "duckdb_memory_limit {value!r} is not a size like 8GB (or empty for the default)",
            {"value": value},
        )
    return text


class JobsConfig(BaseModel):
    """``[jobs]``: the limits of the in-app job runner. The memory guard
    (app/memory_guard.py, the 2026-12-08 incident): When the app's private
    memory outside DuckDB's cache passes the limit, the guard stops every running research job
    (backtests, lab runs, sweeps) with a plain error, so a runaway job
    cannot take the app and the machine down."""

    # The limit in GB; 0 uses ``memory_fraction`` of RAM instead.
    memory_limit_gb: float = Field(default=0.0, ge=0.0)
    # Share of RAM the app may hold before the guard stops jobs. 0 with
    # ``memory_limit_gb = 0`` turns the guard off.
    memory_fraction: float = Field(default=0.5, ge=0.0, le=1.0)
    # How often the guard samples the app's memory.
    memory_check_seconds: float = Field(default=5.0, gt=0.0)
    # The longest a background job may run, in minutes. Past it the job
    # stops at its next safe point and ends ``failed`` with a plain sentence
    # (REQ-QUAL-RES-7). Ticks and restores always run to their end. 0 turns
    # the limit off.
    timeout_minutes: float = Field(default=1440.0, ge=0.0)
    # Heavy jobs outside the lab (data fetches, exports, tear sheets) one
    # person may have waiting or running (REQ-QUAL-RES-14). Admins are
    # exempt. 0 turns the cap off.
    max_heavy_per_person: int = Field(default=5, ge=0)

    def memory_limit_bytes(self) -> int | None:
        """The limit in bytes, or ``None`` when the guard is off or the
        machine's RAM is unknown."""
        if self.memory_limit_gb > 0:
            return int(self.memory_limit_gb * 2**30)
        if self.memory_fraction <= 0:
            return None
        from stonks.memory import total_ram_bytes

        total = total_ram_bytes()
        return int(total * self.memory_fraction) if total else None


class StateConfig(BaseModel):
    path: Path = Path("data/state.sqlite")


class RegistryConfig(BaseModel):
    artifacts_dir: Path = Path("data/artifacts")
    #: An approved strategy is due for review this many days after its
    #: approval or last review (owner STRAT5, REQ-STRAT-MON-4). A missed
    #: review only alerts the admins; trading goes on. This is the number
    #: for a strategy that trades real money. One that does not is reviewed
    #: less often (REQ-STRAT-INV-7).
    review_every_days: int = Field(default=90, ge=1, le=3650)
    #: ... for a strategy followed on paper or for alerts only.
    review_every_days_paper: int = Field(default=180, ge=1, le=3650)
    #: ... for a strategy nobody follows.
    review_every_days_research: int = Field(default=365, ge=1, le=3650)

    def review_days(self) -> dict[str, int]:
        """Days between reviews per materiality tier
        (``stonks.registry.materiality``)."""
        return {
            "real_money": self.review_every_days,
            "paper": self.review_every_days_paper,
            "research": self.review_every_days_research,
        }


class LoggingConfig(BaseModel):
    level: str = "INFO"
    #: ``stonks serve`` writes its log here, rotated by size
    #: (REQ-OPS-OBS-7). None: stdout and stderr, as Docker wants.
    #: ``STONKS_LOG_FILE`` sets it, as the local PC launchers do.
    file: Path | None = None
    #: A file rotates past this many MB.
    max_mb: int = Field(default=50, ge=1, le=1024)
    #: Files kept, the live one included.
    files: int = Field(default=10, ge=1, le=100)
    #: No line in the file is older than this (REQ-QUAL-PRIV-5).
    max_age_days: int = Field(default=90, ge=1, le=90)


class RiskPolicy(BaseModel):
    """Portfolio construction limits applied between ``strategy.decide`` and
    the broker (``[production.risk]``). Defaults are permissive, so an
    unconfigured install trades exactly what the strategy asks for.

    Weights are fractions of total portfolio value (cash + marked positions)
    before the tick's orders. Sells are never blocked, only clipped to the
    held quantity so they cannot open a short.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    # None = unlimited. Counts distinct tickers held after the tick's orders.
    max_open_positions: int | None = Field(default=None, ge=0)
    max_weight_per_ticker: float = Field(default=1.0, ge=0.0, le=1.0)
    # e.g. {"crypto": 0.2}. Classes not listed are uncapped; when any cap is
    # set, buys of tickers whose class is unknown are blocked.
    max_weight_per_asset_class: dict[AssetClass, Annotated[float, Field(ge=0.0, le=1.0)]] = {}
    # Fraction of portfolio value that must stay in cash after buys.
    cash_buffer_fraction: float = Field(default=0.0, ge=0.0, le=1.0)
    # Buys whose (possibly clipped) notional falls below this are dropped.
    min_order_notional: float = Field(
        default=0.0, ge=0.0, description="In the portfolio's base currency."
    )
    # ``[production.risk.rules.<rule>]``: the W3.1 rules (max_holding,
    # drawdown_scaling, portfolio_vol, risk_per_position, sector_cap,
    # liquidity) and the W3.2 halts (circuit_breaker, operational_halt),
    # every one off by default.
    rules: RuleSettings = RuleSettings()

    def tighter_of(self, *overrides: RiskPolicy | Mapping[str, Any] | None) -> RiskPolicy:
        """This policy tightened by each partial override (a ``RiskPolicy``
        or a mapping of its fields): never looser on any field (P28). Same
        as ``stonks.accounts.book.tighter_of``; ``RiskPolicy.tighter_of(base,
        ...)`` works too."""
        from stonks.accounts.book import tighter_of

        return tighter_of(self, *overrides)


class HealthConfig(BaseModel):
    """Thresholds for ``stonks health`` (``[production.health]``)."""

    model_config = ConfigDict(extra="forbid")

    # Daily prices are stale when more than this many sessions of the
    # ticker's own exchange should be stored and are not (REQ-DATA-FRESH-4,
    # ``scheduling/freshness.py``). Holidays and weekends never count.
    max_missed_sessions: int = Field(default=0, ge=0)
    # The most calendar days a ticker's latest daily bar may be old. A ticker
    # with late prices that is also past it stops new buys for everyone (the
    # operational halt), and an exchange without a calendar is judged by it.
    max_bar_age_days: int = Field(default=4, ge=0)
    # A coin held by a real-money portfolio trades every day, so its latest
    # daily bar may be at most this many days old, weekends and holidays
    # included (REQ-LEAD-COIN-4). A stale coin alerts but never trips the
    # operational halt.
    max_coin_bar_age_days: int = Field(default=2, ge=1)
    stuck_tick_minutes: int = Field(default=60, ge=1)
    stuck_ingest_minutes: int = Field(default=180, ge=1)
    # Ingest runs with status 'error' started within this window are unhealthy.
    ingest_failure_lookback_hours: int = Field(default=24, ge=1)
    # Lab worker jobs queued longer than this with no live worker are
    # unhealthy (roadmap 14.9). Never trips the operational halt.
    stuck_lab_queue_minutes: int = Field(default=30, ge=1)
    # P49: a running lab job with no progress for this long is listed as
    # degraded on the health report. Never trips the operational halt.
    stalled_lab_job_minutes: int = Field(default=30, ge=1)
    # P49: slow state queries (see store/state.py) in this window are listed
    # as degraded on the health report.
    slow_query_window_minutes: int = Field(default=15, ge=1)
    # REQ-OPS-HLT-9: the report fails when the disk holding the lake has
    # less free than either limit. Never trips the operational halt.
    min_free_disk_pct: float = Field(default=15.0, ge=0, le=100)
    min_free_disk_gb: float = Field(default=20.0, ge=0)
    # REQ-OPS-HLT-14: the report fails when the scheduler's heartbeat is
    # older than this. Never trips the operational halt.
    scheduler_heartbeat_minutes: int = Field(default=5, ge=1)
    # REQ-OPS-DEP-20: a scheduled run that started this much after its time
    # (in the last ``late_fire_lookback_hours``) is a warning: the machine
    # probably slept.
    late_fire_minutes: int = Field(default=30, ge=1)
    late_fire_lookback_hours: int = Field(default=24, ge=1)
    # REQ-QUAL-PORT-7: the machine should have a UPS the system can see. Off
    # by default: a cloud server has its own. ``STONKS_EXPECT_POWER_BACKUP``
    # turns it on for a home PC. Running on the battery always warns.
    expect_power_backup: bool = False
    # REQ-QUAL-OBS-6: this many failed sign-ins in 24 hours is a warning.
    failed_signin_warn_per_day: int = Field(default=50, ge=1)
    # REQ-NOTIF-OPS-2: the report fails when a notification is due for longer
    # than this, and tells when no delivery worker ran for as long.
    delivery_waiting_minutes: int = Field(default=5, ge=1)
    # REQ-NOTIF-OPS-3: the report fails, and admins get a system alert, when
    # no delivery succeeded for this long while a delivery was due as long.
    delivery_stalled_minutes: int = Field(default=30, ge=1)
    # REQ-DATA-BF-13: a running backfill that stored nothing for this long is
    # unhealthy. Longer than its own lane wait (60 minutes), which ends the
    # run with a reason. Never trips the operational halt.
    stalled_backfill_minutes: int = Field(default=90, ge=1)
    # REQ-DATA-FRESH-9: a scheduled data job whose last success is older than
    # this many whole days is a warning.
    max_data_job_age_days: int = Field(default=4, ge=0)
    # REQ-OPS-ABS-1: while a portfolio trades real money, a deputy who has
    # not signed in for this many days is a warning, like having none.
    deputy_sign_in_days: int = Field(default=90, ge=1)
    # REQ-OPS-ABS-6: while a portfolio trades real money, a warning when the
    # deputy finished no practice stop for this many days.
    deputy_practice_days: int = Field(default=365, ge=1)
    # REQ-OPS-ABS-4: the report asks again where the keys are kept when the
    # last confirmation is older than this. Always a warning.
    key_location_confirm_days: int = Field(default=365, ge=1)
    # REQ-OPS-ABS-5: a person away this many days while their own portfolio
    # trades real money gets a high alert. Only that person, and it never
    # stops or limits trading (Owner OPS13, S10).
    trader_away_days: int = Field(default=14, ge=1)
    # REQ-OPS-DEP-22: the time server the clock check asks (NTP, UDP 123)
    # at start and in each health run. Empty turns the check off.
    clock_server: str = "pool.ntp.org"
    # The report fails when the server clock is further off than this.
    max_clock_skew_seconds: float = Field(default=2.0, gt=0)


class ProductionConfig(BaseModel):
    # A ticker list, or the id of a stored universe (roadmap 10.5) whose
    # members on the tick's date are traded (stonks.production.universe).
    universe: list[str] | Annotated[str, Field(pattern=UNIVERSE_ID_PATTERN)] = []
    threshold: float = 0.0
    initial_cash: float = 10_000.0
    slippage_bps: float = 0.0
    fee_per_trade: float = 0.0
    max_price_staleness_days: int = 7
    # REQ-PORT-TICK-22: a real tick in the app holds the lake_write lane, so
    # no ingest commits while it reads. It waits this long for the lane,
    # then ends with a plain refusal instead of reading a lake in motion.
    lake_wait_seconds: float = Field(default=600.0, gt=0)
    # REQ-PORT-TICK-10: a phase past its limit is stopped. Scoring (the live
    # strategies, and the test books after the portfolios) gets the first,
    # each portfolio's book gets the second and then ends as ``error``.
    signal_timeout_seconds: float = Field(default=3600.0, gt=0)
    book_timeout_seconds: float = Field(default=900.0, gt=0)
    # Evaluate shadow strategies each tick against virtual portfolios.
    shadow_enabled: bool = True
    # Fraction of each cash dividend withheld as tax in the tick and shadow
    # books (0 = credited in full).
    dividend_withholding_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    risk: RiskPolicy = RiskPolicy()
    health: HealthConfig = HealthConfig()
    # ``[production.construction]``: the global constructor and no-trade
    # buffer (default ``single_winner``, today's behaviour); a portfolio's
    # ``construction_json`` is merged on top. A factory, so importing this
    # module does not run constructor discovery (which imports
    # ``portfolio.pipeline`` and, through it, ``production.risk``).
    construction: ConstructionSettings = Field(default_factory=ConstructionSettings)
    # Which strategies keep a model book: "shadow" (only shadow strategies)
    # or "all" non-retired ones (design section 5). "all" keeps an approved
    # strategy's own record visible (complexity audit F28); it reuses the
    # signal phase's scores, so it costs one decision per active strategy.
    model_books: Literal["shadow", "all"] = "all"
    # How paper books and model books fill (P21): "next_open" keeps an order
    # working and fills it at the next session's open through
    # [backtest.execution] and [backtest.costs], as a backtest does.
    # "close" fills at once at the latest close (the old convention).
    paper_fills: Literal["next_open", "close"] = "next_open"
    # Paper books run the same notional caps, share cap and price band as
    # books at a broker, so a paper soak tests them (REQ-PORT-PRE-9).
    paper_controls: bool = True
    # Trade one book per portfolio from its paper/auto subscriptions (and
    # record notify signals). pf_default follows every active strategy: a
    # promotion subscribes it (accounts.default_book), so it trades like
    # the old single book. false: the old single book over every active
    # strategy, other portfolios idle.
    books_from_subscriptions: bool = True
    # Worker processes that score strategies opting in with
    # ``parallel_scoring`` (0 = every core, 1 = in the tick's process). A
    # pool starts only for at least ``parallel_min_estimates`` estimates.
    # 1 by default: the pool copies a lake snapshot every tick and opens a
    # session per task, which measured slower than serial scoring on the
    # shared bar cache (performance plan row 10). Raise it only for
    # strategies with an expensive ``estimate_return``.
    scoring_workers: int = Field(default=1, ge=0)
    parallel_min_estimates: int = Field(default=2000, ge=1)
    # A tick that runs longer than this sends one admin alert
    # (REQ-PORT-TICK-21). It never stops the tick.
    tick_budget_minutes: float = Field(default=10.0, gt=0)
    # ``[production.quit_rule]`` (BL-29): alert (and with auto_demote, move
    # to shadow) an active strategy whose attributed drawdown passes
    # quit_multiple x its backtest drawdown.
    quit_rule: QuitRuleSettings = QuitRuleSettings()
    # ``[production.fat_finger]`` (REQ-PORT-PRE-14): a large manual opening
    # order needs its amount typed back.
    fat_finger: FatFingerSettings = FatFingerSettings()
    # ``[production.risk_monitor]`` (BL-47): daily VaR and ES snapshots and
    # the violation checks after each real tick.
    risk_monitor: RiskMonitorSettings = RiskMonitorSettings()
    # ``[production.decay]``: the alpha-decay check per strategy sleeve.
    decay: DecaySettings = DecaySettings()
    # ``[production.feature_drift]`` (roadmap 23.10): PSI of model
    # strategies' live features against their training profile, warn only.
    feature_drift: FeatureDriftSettings = FeatureDriftSettings()
    # ``[production.new_strategy_watch]`` (REQ-STRAT-MON-6): the approving
    # admin hears of a new strategy's live fills and rule hits.
    new_strategy_watch: NewStrategyWatchSettings = NewStrategyWatchSettings()
    # ``[production.data_age]`` (REQ-DATA-LOSS-7): past this age, index
    # membership, fundamentals or calendars hold the strategies that read
    # them from opening anything new.
    data_age: DataAgeSettings = DataAgeSettings()

    # ``[production.decisions]``: why a ticker did or did not trade, per
    # tick and book (roadmap 23.7).
    decisions: DecisionSettings = DecisionSettings()
    # ``[production.live]``: live trading at a real broker (roadmap 19).
    live: LiveSettings = LiveSettings()
    # ``[production.price_check]``: the second-source price check before
    # the tick (roadmap 23.6). Off by default.
    price_check: PriceCheckSettings = PriceCheckSettings()
    # ``[production.sample_check]``: the monthly sampled check of stored
    # history against a second source (REQ-LEAD-HIST-13). Off by default.
    sample_check: SampleCheckSettings = SampleCheckSettings()
    # ``[production.options]``: live options at a real broker (roadmap
    # 17.8). Off in each portfolio until its trader sets a level.
    options: OptionsLiveSettings = OptionsLiveSettings()
    # ``[production.intraday_pnl]``: live marks and intraday P&L snapshots
    # of the engine's books (roadmap 21.3.3). Off by default.
    intraday_pnl: IntradayPnlSettings = IntradayPnlSettings()


class GoLivePolicy(BaseModel):
    """Limits a paper-trading period must meet before ``stonks golive check``
    passes (``[golive]``). The gate only reports; promotion stays a human
    action. Every limit is strict about missing data: a period with no
    snapshots, no fills or no backtest expectation fails."""

    model_config = ConfigDict(extra="forbid")

    # Distinct days with a paper snapshot (with ``incubation``, at least the
    # MinTRL of the oos Sharpe, capped at ``min_trl_cap_days``).
    min_days: int = Field(default=63, ge=1)
    # Deepest peak-to-trough fall allowed, as a positive fraction (0.15 = -15%).
    max_drawdown: float = Field(default=0.15, gt=0.0, le=1.0)
    # Largest allowed |paper return - backtest-expected return| over the
    # period; the expectation compounds the ``oos`` survival report's CAGR.
    max_drift: float = Field(default=0.10, ge=0.0)
    # Filled trades during the paper period.
    min_trades: int = Field(default=20, ge=1)
    # Every stored survival report must have passed (and there must be one).
    require_all_survival_passed: bool = True

    # ---- incubation grade (BL-25; ``stonks.production.golive``) ----
    # Adds within_mc_band, quit_rule, promotion_preset, nonzero_costs,
    # hypothesis_recorded and backtest_min_trades; false keeps the six
    # legacy checks.
    incubation: bool = True
    # Day requirement = max(min_days, MinTRL of the oos Sharpe).
    use_min_trl: bool = True
    min_trl_cap_days: int = Field(default=252, ge=1)
    # The track record must reach PSR >= 1 - alpha.
    min_trl_alpha: float = Field(default=0.05, gt=0.0, lt=1.0)
    # De-annualises the oos Sharpe to a per-bar Sharpe for MinTRL.
    periods_per_year: float = Field(default=252.0, gt=0.0)
    # Quit when the paper drawdown exceeds this multiple of the backtest's
    # (or the Monte Carlo 95th percentile, when tighter).
    quit_drawdown_multiple: float = Field(default=1.5, ge=1.0)
    # Survival preset whose registered tests all need a stored report.
    promotion_preset: str = "promotion"
    # Closed trades the backtest must have made (oos or mc_trades n_trades).
    min_backtest_trades: int = Field(default=30, ge=1)
    # Characters of recorded hypothesis (lab run or strategy class).
    min_hypothesis_chars: int = Field(default=20, ge=1)


class WebhookConfig(BaseModel):
    # Secret-bearing (Slack/Discord URLs embed a token): prefer the
    # STONKS_NOTIFY_WEBHOOK_URL env var over committing it to TOML.
    url: str | None = None
    timeout_seconds: float = Field(default=5.0, gt=0)


class OpsAlertLimitConfig(BaseModel):
    """Rate limits for ops alerts on the webhook and the admins' outbox
    (``[notify.ops_limit]``, REQ-OPS-HLT-15). The alerts feed keeps every
    alert."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    # The same problem goes out at most once in this many minutes per channel.
    repeat_minutes: int = Field(default=60, ge=1)
    # More than ``burst_count`` alerts in ``burst_minutes`` on one channel
    # are folded into one summary alert.
    burst_count: int = Field(default=10, ge=1)
    burst_minutes: int = Field(default=10, ge=1)


class NotifyConfig(BaseModel):
    """Alert routing (``[notify]``)."""

    model_config = ConfigDict(extra="forbid")

    # Any of "log", "webhook", "store", "outbox". Empty list disables
    # notifications. "store" persists every notification (all levels,
    # redacted) to the state DB's ``alerts`` table, which ``GET /api/alerts``
    # reads. "outbox" sends each one to every active admin through the
    # per-user outbox (Web Push, email, Telegram, their webhook; see
    # stonks.notify). On by default: ops alerts reach every admin on their
    # own channels (REQ-OPS-HLT-11, Owner OPS6).
    backends: list[Literal["log", "webhook", "store", "outbox"]] = ["log", "store", "outbox"]
    # Notifications below this level are dropped (except by "store").
    min_level: Literal["info", "warning", "error"] = "warning"
    webhook: WebhookConfig = WebhookConfig()
    # Run the per-user delivery worker inside ``stonks serve``: "auto"
    # whenever no scheduler delivers (none hosted, none holding the lock,
    # checked before every pass), "on" always, "off" never. The outbox
    # claim never sends a delivery twice.
    deliver_in_serve: Literal["auto", "on", "off"] = "auto"
    ops_limit: OpsAlertLimitConfig = OpsAlertLimitConfig()


def _api_token_from_env() -> SecretStr | None:
    token = os.environ.get("STONKS_API_TOKEN")
    return SecretStr(token) if token else None


class ApiConfig(BaseModel):
    """REST API server (``stonks serve``). The bearer token is env-only
    (``STONKS_API_TOKEN``) so it can never land in a checked-in TOML file."""

    host: str = "127.0.0.1"
    port: int = 8000
    # The only browser origin CORS lets through (the Angular dev server).
    ui_origin: str = "http://localhost:4200"
    # CORS for ``ui_origin``, with credentials. Off by default, so a server
    # never lets another origin send the session cookie; the dev profile
    # (STONKS_PROFILE=dev) turns it on.
    cors_ui_origin: bool = False
    # GET routes skip the credential when the peer is a loopback address.
    # Off by default; the dev profile (STONKS_PROFILE=dev) turns it on.
    open_reads_on_loopback: bool = False
    # Peers whose X-Forwarded-For / X-Forwarded-Proto uvicorn believes
    # (`stonks serve` passes them as forwarded_allow_ips). IPs or CIDR
    # networks. Behind Caddy in Compose this is the Docker network, so the
    # login limit and the audit log see the real client IP. A forwarded
    # header from any other peer is ignored. Env: STONKS_API_TRUSTED_PROXIES
    # (comma-separated).
    trusted_proxies: list[str] = Field(default_factory=lambda: ["127.0.0.1"])
    # Extra Host header values accepted besides localhost / 127.0.0.1 / ::1
    # (and ``host`` when it names one address). Behind Caddy: the public
    # domain, plus ``api`` for the scheduler on the Compose network. A
    # ``*.example.com`` entry allows its subdomains; a bare ``*`` is refused.
    # Env: STONKS_API_ALLOWED_HOSTS (comma-separated). STONKS_API_HOST sets
    # ``host``.
    allowed_hosts: list[str] = []
    # Size of the general job pool (backtests, lab runs); ticks and ingests
    # each have one dedicated worker on top.
    max_concurrent_jobs: int = Field(default=2, ge=1)
    # A job event stream closes (event ``end``, reason ``timeout``) after this.
    sse_max_stream_seconds: float = Field(default=3600.0, gt=0)
    # The console event stream (GET /api/console/events) ends after this and
    # the console opens a new one at once. Short, so a restart never waits
    # long on an open console's stream (uvicorn lets responses finish).
    console_stream_seconds: float = Field(default=60.0, gt=0, le=3600)
    # Lifetime of a job-scoped ``?token=`` for event streams (EventSource
    # can't send the bearer header); see POST /api/jobs/{id}/stream-token.
    stream_token_ttl_seconds: int = Field(default=300, ge=10, le=3600)
    # How long one busy thread may hold Python's interpreter lock before
    # another gets a turn. Python's own 5 ms makes every step of a request
    # wait behind a lab run in the same process. Read at start.
    switch_interval_ms: float = Field(default=0.2, ge=0.05, le=100)
    default_page_size: int = Field(default=50, ge=1)
    max_page_size: int = Field(default=500, ge=1)
    ui_dist: Path = Path("web/dist")
    token: SecretStr | None = Field(default_factory=_api_token_from_env)
    # Strategy Studio: allow user Python strategies. Any trader may write
    # one; each runs in the locked-down sandbox of [sandbox]. Off by default,
    # and on Linux only: ask stonks.sandbox.boundary.code_strategies_on,
    # never this field.
    allow_code_strategies: bool = False
    # SIGTERM (``docker stop``, a service stop) drains the app first and it
    # leaves once drained, or after this many seconds with the normal
    # shutdown. 0 keeps the old behaviour (shut down at once). Keep it under
    # Compose's stop_grace_period (12m). Env: STONKS_SIGNAL_DRAIN_SECONDS.
    signal_drain_seconds: float = Field(default=540.0, ge=0)
    # The app listens before its startup work (migrations, the scheduler)
    # ends, so the liveness probe answers at once. Other requests wait for
    # that work this long, then get 503 ``starting`` (REQ-QUAL-RES-1).
    startup_wait_seconds: float = Field(default=60.0, ge=0, le=600)
    # The one safety ceiling against runaway scripts: requests a minute per
    # credential (a session or a token), reads and writes. Over it: 429
    # ``rate_limited`` with Retry-After. No per-person quotas (REQ-ACCT-SEC-7).
    # 0 turns the ceiling off. Env: STONKS_API_RATE_CEILING_PER_MINUTE.
    rate_ceiling_per_minute: int = Field(default=600, ge=0)
    # Books work one person may run at a time (REQ-BOOKS-LIM-2): statement
    # import previews and commits, and CSV or tax exports. One more answers
    # 429 ``rate_limited`` with Retry-After ``busy_retry_after_seconds``.
    # 0 turns a limit off.
    imports_at_once_per_person: int = Field(default=3, ge=0)
    exports_at_once_per_person: int = Field(default=10, ge=0)
    busy_retry_after_seconds: int = Field(default=10, ge=1, le=600)
    # Request bodies over this answer 413 ``too_large`` (REQ-API-OPS-3).
    max_body_bytes: int = Field(default=10 * 1024 * 1024, ge=1024)
    # Uploads (multipart bodies: statement imports, files) may be this large.
    max_upload_bytes: int = Field(default=50 * 1024 * 1024, ge=1024)
    # A broker or vendor call inside a request gives up after this and
    # answers 503 ``upstream_unavailable`` (REQ-API-ERR-12).
    upstream_timeout_seconds: float = Field(default=10.0, gt=0, le=120)
    # A read of a slow source (coverage, health report, broker account) waits
    # this long for a fresh answer, then serves the last known one with its
    # age, or 503 ``still_reading`` (REQ-QUAL-RES-2).
    slow_read_wait_seconds: float = Field(default=3.0, gt=0, le=30)
    # A request that has not started its answer after this answers 503
    # ``timeout`` instead of holding the connection (REQ-API-JOBS-9). Long
    # work belongs in a job. 0 turns the budget off.
    request_budget_seconds: float = Field(default=120.0, ge=0, le=3600)
    # A repeated Idempotency-Key returns the first answer for this long.
    idempotency_hours: int = Field(default=24, ge=1, le=168)
    # Finished jobs are kept this long, then the ``api_housekeeping`` job
    # deletes them; a pruned id answers 404 ``job_expired``.
    job_retention_days: int = Field(default=30, ge=1)

    @model_validator(mode="before")
    @classmethod
    def _reject_file_token(cls, data: Any) -> Any:
        if isinstance(data, dict) and "token" in data:
            raise ValueError("api.token must not be set in config; use STONKS_API_TOKEN")
        return data

    @field_validator("allowed_hosts")
    @classmethod
    def _hosts_are_names(cls, value: list[str]) -> list[str]:
        out: list[str] = []
        for raw in value:
            item = raw.strip().lower()
            if not item:
                continue
            if item == "*" or "*" in item.removeprefix("*."):
                raise ValueError(f"api.allowed_hosts: {raw!r} would accept any host; name each one")
            if any(ch in item for ch in "/@ ?#") or "://" in item:
                raise ValueError(f"api.allowed_hosts: {raw!r} is not a host name")
            out.append(item)
        return out

    @field_validator("trusted_proxies")
    @classmethod
    def _proxies_are_networks(cls, value: list[str]) -> list[str]:
        for item in value:
            try:
                ipaddress.ip_network(item, strict=False)
            except ValueError:
                raise ValueError(f"api.trusted_proxies: {item!r} is not an IP or network") from None
        return value


class AuthConfig(BaseModel):
    """``[auth]``: sign-in, sessions and the login limit (docs/security.md).

    Every field can be overridden by ``STONKS_AUTH_<FIELD>`` in the
    environment (e.g. ``STONKS_AUTH_COOKIE_SECURE=false``), a list with commas
    between its values. Secrets never
    live here: ``STONKS_SECRET_KEYS`` and ``STONKS_API_TOKEN`` are env only."""

    model_config = ConfigDict(extra="forbid")

    #: Send cookies with ``Secure``. Browsers accept it on http://localhost too.
    cookie_secure: bool = True
    session_idle_hours: float = Field(default=12.0, gt=0)
    session_absolute_days: float = Field(default=7.0, gt=0)
    #: How long a password-only session may wait for its second factor.
    pending_login_minutes: float = Field(default=10.0, gt=0)
    #: Sensitive actions need a second factor verified this recently.
    step_up_minutes: float = Field(default=10.0, gt=0)
    #: The admin users list marks a person dormant after this many days
    #: with no sign-in and no API token use (REQ-ACCT-ID-13).
    dormant_days: int = Field(default=90, ge=1, le=3650)
    #: Failed attempts allowed in the window: per account for passwords,
    #: per account for second-factor codes, and per client IP.
    max_failures: int = Field(default=5, ge=1)
    failure_window_minutes: float = Field(default=15.0, gt=0)
    #: Wrong codes in a row, over any length of time, before codes stop
    #: working for the account until an admin resets its second factor
    #: (REQ-ACCT-MFA-10). NIST 800-63B allows at most 100.
    max_consecutive_code_failures: int = Field(default=100, ge=5, le=100)
    totp_issuer: str = "Stonks"
    #: Passkeys and phone biometrics (WebAuthn) as a second factor
    #: (docs/security.md#passkeys). Off: nobody can add or use one.
    passkeys_enabled: bool = True
    #: The site name passkeys belong to, e.g. ``stonks.tail1234.ts.net``.
    #: Unset: the host name the browser used. Set it when one install is
    #: reached under several names, so a passkey works under all of them.
    passkey_rp_id: str | None = None
    #: Shown by the phone when it asks for the fingerprint or face.
    passkey_rp_name: str = "Stonks"
    #: Exact origins (``https://host[:port]``) allowed to use passkeys.
    #: Empty: the origin of the request, when it belongs to the site above.
    passkey_origins: list[str] = Field(default_factory=list)
    #: The last Stonks version that accepts the shared ``STONKS_API_TOKEN``
    #: (owner decision ACCT3, REQ-ACCT-TOK-10). A later version refuses it,
    #: so the next release ends it. People and clients use personal tokens.
    legacy_token_last_version: str = Field(default="1.0.0", pattern=r"^\d+\.\d+\.\d+$")
    #: argon2id cost of a password hash (REQ-ACCT-OPS-3): one hash takes
    #: 0.2 to 0.5 s on the reference PC, costly to guess and never a stall.
    #: Stored hashes with other costs are rehashed at the next sign-in.
    password_time_cost: int = Field(default=8, ge=1, le=64)
    #: Memory per hash in KiB (64 MiB). Every sign-in in flight holds it.
    password_memory_kib: int = Field(default=65536, ge=8192, le=1048576)
    #: One lane: a hash then holds one core. With 4 lanes the same wait took
    #: 3.5 times the processor time, and sign-ins at the same moment queued.
    password_parallelism: int = Field(default=1, ge=1, le=16)


class AccountsConfig(BaseModel):
    """``[accounts]``: open sign-up (``[accounts.signup]``), per-person
    quotas (``[accounts.quotas]``, docs/signup.md) and the people portal
    (``[accounts.people]``, docs/people.md)."""

    model_config = ConfigDict(extra="forbid")

    signup: SignupSettings = Field(default_factory=SignupSettings)
    quotas: QuotaSettings = Field(default_factory=QuotaSettings)
    people: PeopleSettings = Field(default_factory=PeopleSettings)
    #: The currency admin totals convert every book to (REQ-ACCT-TEN-6).
    totals_currency: str = Field(default="EUR", pattern=r"^[A-Z]{3}$")
    #: An IP to country range file (``first_ip,last_ip,country_code`` CSV,
    #: plain or gzipped, e.g. DB-IP's free "IP to Country Lite"). Set, the
    #: sign-ups list names the country of each sign-up IP
    #: (REQ-ACCT-REG-14). Unset: no country, Stonks ships no geo-IP data.
    geoip_country_file: Path | None = None


class McpConfig(BaseModel):
    """MCP server (``stonks mcp``): a client of the running REST API, never
    of the lake. The bearer token comes from ``STONKS_API_TOKEN`` only."""

    model_config = ConfigDict(extra="forbid")

    api_url: str = "http://127.0.0.1:8000"
    timeout_seconds: float = Field(default=30.0, gt=0)
    # Upper bound for the wait_for_job tool's timeout argument.
    max_wait_seconds: float = Field(default=600.0, gt=0)
    #: ``[mcp.remote]``: ``stonks mcp --remote`` (Streamable HTTP with OAuth,
    #: loopback and the tailnet only).
    remote: McpRemoteSettings = McpRemoteSettings()


class BacktestSettings(BaseModel):
    """``[backtest]``. ``costs`` (``[backtest.costs]``) is the transaction
    cost model for lab backtests. It defaults to
    ``CostModelSettings.realistic()`` (BL-13): a backtest without costs
    overstates every edge, so zero costs must be asked for explicitly (and
    are logged as a warning). Production can build the same model with
    ``settings.backtest.costs.build()``."""

    model_config = ConfigDict(extra="forbid")

    costs: CostModelSettings = Field(default_factory=CostModelSettings.realistic)
    #: ``[backtest.execution]``: the simulated broker's fill model
    #: (``[backtest.execution.fill]``, BL-30; absent = immediate fills at the
    #: next open) and cash settlement (``settlement_days``).
    execution: ExecutionSettings = ExecutionSettings()
    #: ``[backtest.construction]``: run lab and API backtests through the
    #: production construction pipeline (``None``: each strategy decides
    #: alone, today's behaviour).
    construction: ConstructionSettings | None = None
    #: ``[backtest.lots]``: round order sizes to tradable lots in backtests,
    #: the lab and paper books (roadmap 23.1, ``fractional`` by default).
    lots: LotSettings = LotSettings()
    #: ``[backtest.delisting]``: the return a held name settles at when it
    #: delists (P14, ``return`` applied to the last close, 0.0 by default).
    delisting: DelistingSettings = DelistingSettings()


class LabSettings(BaseModel):
    """``[lab]``: defaults for ``stonks lab run``."""

    model_config = ConfigDict(extra="forbid")

    #: Benchmark every lab backtest is compared against (BL-22): ``auto``
    #: (SPY.US when the lake prices it, else the equal-weight universe),
    #: ``EW``, a ticker such as ``QQQ.US``, or ``none``. Requests override it.
    benchmark: str = Field(default="auto", max_length=32)
    #: Trading bars skipped between the train and the validation window
    #: (BL-20, P9); a strategy's ``label_horizon_bars`` raises it per run.
    embargo_bars: int = Field(default=0, ge=0)
    walk_forward: WalkForwardConfig = WalkForwardConfig()
    #: ``[lab.parallel]``: worker processes for tuning trials and sweeps
    #: (``max_workers = 0``: every core; 1: in-process) and BLAS threads each.
    parallel: ParallelSettings = ParallelSettings()
    #: Run the BL-37 data preflight before tuning: errors stop the run,
    #: warnings ride on the result (``--no-preflight``, request ``preflight``).
    preflight: bool = True
    #: Treat every preflight warning as an error (``--strict``, request
    #: ``strict_preflight``).
    strict_preflight: bool = False
    #: Runs of one strategy class on one validation window before a run
    #: warns that the window has become in-sample (REQ-LAB-DATA-13, P7).
    #: 0 turns the warning off.
    window_reuse_limit: int = Field(default=10, ge=0)
    #: Free (tuned) parameters a run may have before it warns that the
    #: search can overfit (REQ-LAB-TUNE-9, P4). Pinned ones do not count.
    #: 0 turns the warning off.
    free_params_limit: int = Field(default=5, ge=0)
    #: ``[lab.offload]``: run heavy lab jobs in a separate worker process
    #: (roadmap 14.9). Env: ``STONKS_LAB_EXECUTOR``.
    offload: LabOffloadSettings = LabOffloadSettings()
    #: ``[lab.verify]``: reruns from the stored manifest (roadmap 23.9).
    verify: LabVerifySettings = LabVerifySettings()
    #: ``[lab.limits]``: the largest run, backtest and sweep (owner LAB8).
    limits: LabLimitSettings = LabLimitSettings()
    #: ``[lab.fairness]``: lab jobs per person at once (owner LAB3).
    fairness: LabFairnessSettings = LabFairnessSettings()
    #: ``[lab.lockbox]``: the final holdout window (owner LAB2).
    lockbox: LockboxSettings = LockboxSettings()
    #: A job that ran at least this many minutes tells the person who
    #: started it when it ends (web push or Telegram, by their settings;
    #: REQ-LAB-PROG-11, REQ-LAB-PROG-14). 0 turns it off.
    finish_notice_minutes: float = Field(default=2.0, ge=0, le=1440)


class AuditConfig(BaseModel):
    """``[audit]``: relative gaps above which the statement audit (BL-36,
    ``stonks audit statements``) flags a period."""

    model_config = ConfigDict(extra="forbid")

    balance: float = Field(default=AuditTolerances.balance, gt=0.0)
    net_income: float = Field(default=AuditTolerances.net_income, gt=0.0)
    cash: float = Field(default=AuditTolerances.cash, gt=0.0)
    gross_profit: float = Field(default=AuditTolerances.gross_profit, gt=0.0)
    quarterly_sum: float = Field(default=AuditTolerances.quarterly_sum, gt=0.0)

    def tolerances(self) -> AuditTolerances:
        return AuditTolerances(**self.model_dump())


class IngestConfig(BaseModel):
    """``[ingest]``: bar validation (``[ingest.quality]``), the fallback
    source per primary (``[ingest.fallback]``, off by default) and the
    backfill (``[ingest.backfill]``)."""

    model_config = ConfigDict(extra="forbid")

    quality: DataQualityConfig = DataQualityConfig()
    fallback: FallbackConfig = FallbackConfig()
    #: ``[ingest.requests]``: bounds on one ingest request (REQ-DATA-ING-14).
    requests: IngestRequestLimits = IngestRequestLimits()
    #: ``[ingest.backfill]``: the resumable vendor backfill (docs/backfill.md).
    backfill: BackfillSettings = BackfillSettings()
    #: ``[ingest.estimates]``: the weekly refresh of analyst estimates
    #: (REQ-LEAD-HIST-6).
    estimates: EstimatesRefreshSettings = EstimatesRefreshSettings()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Only what :func:`load_settings` passes in. The sections have no
        prefix, so any variable named like one (``PLATFORM``, ``STATE``)
        would otherwise be read as its JSON and stop the app at start."""
        return (init_settings,)

    @model_validator(mode="after")
    def _public_files_stay_apart(self) -> Settings:
        """REQ-LEAD-PUB-3: public files never sit in a folder this app
        serves, or Stonks itself would answer for them without sign-in."""
        folder = self.records.publish.folder.strip()
        if folder:
            served = self.api.ui_dist.resolve()
            public = Path(folder).expanduser().resolve()
            if public == served or served in public.parents or public in served.parents:
                raise ValueError("[records.publish] folder must be apart from the console's files")
        return self

    @model_validator(mode="before")
    @classmethod
    def _drop_bad_memory_limit(cls, data: Any) -> Any:
        """P49: a malformed ``[lake] duckdb_memory_limit`` never stops the
        app from starting. It falls back to the default with a warning;
        :class:`LakeConfig` alone (a console or shell change) refuses it."""
        if not isinstance(data, dict):
            return data
        lake = data.get("lake")
        if not isinstance(lake, dict) or "duckdb_memory_limit" not in lake:
            return data
        value = lake["duckdb_memory_limit"]
        try:
            check_memory_size(value if isinstance(value, str) else "")
            if not isinstance(value, str):
                raise ValueError(value)
        except ValueError:
            logging.getLogger("stonks.config").warning(
                "[lake] duckdb_memory_limit %r is not a size like 8GB; using the default",
                value,
            )
            data = {**data, "lake": {k: v for k, v in lake.items() if k != "duckdb_memory_limit"}}
        return data

    lake: LakeConfig = LakeConfig()
    state: StateConfig = StateConfig()
    registry: RegistryConfig = RegistryConfig()
    logging: LoggingConfig = LoggingConfig()
    brokers: BrokersConfig = Field(default_factory=BrokersConfig)
    sources: SourcesConfig = SourcesConfig()
    production: ProductionConfig = Field(default_factory=ProductionConfig)
    notify: NotifyConfig = NotifyConfig()
    api: ApiConfig = Field(default_factory=ApiConfig)
    # ``[jobs]``: the job runner's memory guard (docs/operations.md).
    jobs: JobsConfig = Field(default_factory=JobsConfig)
    auth: AuthConfig = AuthConfig()
    # ``[accounts]``: open sign-up and per-person quotas (docs/signup.md).
    accounts: AccountsConfig = Field(default_factory=AccountsConfig)
    backtest: BacktestSettings = BacktestSettings()
    lab: LabSettings = LabSettings()
    audit: AuditConfig = AuditConfig()
    golive: GoLivePolicy = GoLivePolicy()
    # ``[lifecycle]``: scheduled retraining and the model swap gate (roadmap 22.6).
    lifecycle: ModelLifecycleSettings = Field(default_factory=ModelLifecycleSettings)
    mcp: McpConfig = McpConfig()
    ingest: IngestConfig = IngestConfig()
    # ``[ensure]``: how on-demand bar fetches run (docs/universes.md).
    ensure: EnsureSettings = Field(default_factory=EnsureSettings)
    backup: BackupConfig = BackupConfig()
    # ``[crash_watch]``: alert the admins when the app keeps crashing (REQ-OPS-DEP-26).
    crash_watch: CrashWatchConfig = Field(default_factory=CrashWatchConfig)
    # ``[wake]``: keep the machine awake in market hours (REQ-OPS-DEP-20).
    wake: WakeConfig = Field(default_factory=WakeConfig)
    scheduler: SchedulerConfig = Field(default_factory=SchedulerConfig)
    # ``[assistant]``: the in-app AI assistant (roadmap 20.4). The key is env only.
    assistant: AssistantConfig = Field(default_factory=AssistantConfig)
    # ``[telegram]``: the Telegram bot (roadmap 20.3). The token is env only.
    telegram: TelegramConfig = Field(default_factory=TelegramConfig)
    # ``[factors]``: the factor panel cache (roadmap 22.2).
    factors: FactorSettings = FactorSettings()
    #: ``[studio]``: block values as you edit and what a test may cost
    #: (docs/design/visual-studio.md section 10).
    studio: StudioSettings = StudioSettings()
    # ``[forecast]``: device and per-batch time budget of forecasting models (ADV6).
    forecast: ForecastRuntimeSettings = Field(default_factory=ForecastRuntimeSettings)
    # ``[streaming]``: live price streams (roadmap 21.1). Off by default.
    streaming: StreamingSettings = Field(default_factory=StreamingSettings)
    # ``[raw_trades]``: raw trades and quotes of a few chosen tickers
    # (REQ-LEAD-TICK-1). Off by default.
    raw_trades: RawTradeSettings = Field(default_factory=RawTradeSettings)
    # ``[screener]``: candidate cap, job threshold and result cache (roadmap 20.11).
    screener: ScreenerSettings = Field(default_factory=ScreenerSettings)
    # ``[records]``: outside timestamps of sealed records (REQ-LEAD-SEAL-4)
    # and where the public files of one go (REQ-LEAD-PUB-3).
    records: RecordsSettings = Field(default_factory=RecordsSettings)
    # ``[calendar_push]``: write calendar events to Google Calendar
    # (REQ-UNIV-CAL-24). The client secret is env only.
    calendar_push: CalendarPushSettings = Field(default_factory=CalendarPushSettings)
    # ``[engine]``: the intraday engine process (roadmap 21.2.5). Off by default.
    engine: EngineSettings = Field(default_factory=EngineSettings)
    # ``[breadth]``: the market breadth card on Today (roadmap 23.14).
    breadth: BreadthSettings = Field(default_factory=BreadthSettings)
    # ``[today]``: moves, exchanges, index charts and headlines on Today
    # (REQ-UX-TODAY-12 to 15).
    today: TodaySettings = Field(default_factory=TodaySettings)
    # ``[tax]``: estimated tax rates per jurisdiction (roadmap 23.5).
    tax: TaxConfig = TaxConfig()
    # ``[deploy]``: automatic deploys on the home PC and the restart drain
    # (docs/deploy.md). Off while ``home`` is empty.
    deploy: DeploySettings = Field(default_factory=DeploySettings)
    # ``[status_board]``: the component health behind
    # ``GET /api/status/components``, read by the status page outside the app.
    status_board: StatusBoardConfig = Field(default_factory=StatusBoardConfig)
    # ``[slo]``: the written service level targets (docs/slo.md).
    slo: SloSettings = Field(default_factory=SloSettings)
    # ``[retention]``: how long each kind of record is kept (docs/retention.md).
    retention: RetentionSettings = Field(default_factory=RetentionSettings)
    # ``[sandbox]``: the limits code strategies run under (REQ-STRAT-CODE-7).
    sandbox: SandboxSettings = Field(default_factory=SandboxSettings)
    # ``[access_alerts]``: spikes in sign-ups, failed sign-ins and 429 answers.
    access_alerts: AccessAlertsSettings = Field(default_factory=AccessAlertsSettings)
    # ``[platform_alerts]``: the platform monitor's warnings sent to admins
    # (docs/monitoring.md "Alerts"). The monitor token is env only.
    platform_alerts: PlatformAlertsSettings = Field(default_factory=PlatformAlertsSettings)
    # ``[platform]``: where the console's Platform tab reads the native
    # platform monitor. Its token is env only (STONKS_MONITOR_TOKEN).
    platform: PlatformSettings = Field(default_factory=PlatformSettings)


#: Secrets read straight from the environment by blocks that keep their own
#: settings (notify channels, broker connections, metrics, encryption keys).
ENV_ONLY_SECRETS: tuple[str, ...] = (
    "STONKS_SECRET_KEYS",
    "STONKS_METRICS_TOKEN",
    "STONKS_SMTP_PASSWORD",
    "STONKS_VAPID_PRIVATE_KEY",
    "STONKS_SNAPTRADE_CONSUMER_KEY",
    "STONKS_ASSISTANT_API_KEY",
    "STONKS_TELEGRAM_BOT_TOKEN",
    "STONKS_API_TOKEN",
    "EODHD_API_KEY",
    "ALPACA_API_KEY",
    "ALPACA_SECRET_KEY",
    "STONKS_IBKR_FLEX_TOKEN",
    "STONKS_CAPTCHA_SECRET",
    "STONKS_GOOGLE_CALENDAR_CLIENT_SECRET",
    "STONKS_MONITOR_TOKEN",
)


def secret_value(value: SecretStr | str | None) -> str | None:
    """The plain text of a secret setting (a raw str is accepted too)."""
    if isinstance(value, SecretStr):
        return value.get_secret_value()
    return value


def _walk_secrets(obj: object, out: list[str]) -> None:
    if isinstance(obj, SecretStr):
        out.append(obj.get_secret_value())
    elif isinstance(obj, BaseModel):
        for name in type(obj).model_fields:
            _walk_secrets(getattr(obj, name, None), out)
    elif isinstance(obj, dict):
        for item in obj.values():
            _walk_secrets(item, out)
    elif isinstance(obj, list | tuple):
        for item in obj:
            _walk_secrets(item, out)


def configured_secrets(
    settings: Settings, *, environ: Mapping[str, str] | None = None
) -> list[str]:
    """Every credential value the server holds, for scrubbing text before it
    is logged, persisted or returned: each ``SecretStr`` in ``settings``, the
    plain secrets (vendor key, global webhook URL) and :data:`ENV_ONLY_SECRETS`.
    ``STONKS_SECRET_KEYS`` also adds each key of its ``id:key`` list."""
    env = os.environ if environ is None else environ
    values: list[str] = []
    _walk_secrets(settings, values)
    values.append(secret_value(settings.sources.eodhd.api_key) or "")
    values.append(settings.notify.webhook.url or "")
    for name in ENV_ONLY_SECRETS:
        raw = env.get(name)
        if not raw:
            continue
        values.append(raw)
        if name == "STONKS_SECRET_KEYS":
            for part in raw.split(","):
                values.append(part.split(":", 1)[-1].strip())
    out: list[str] = []
    for value in values:
        if value and len(value) >= 4 and value not in out:
            out.append(value)
    return out


def load_settings(config_path: Path | None = None, *, required: bool = False) -> Settings:
    """Load settings from TOML + environment (env wins for mapped keys).

    This reads from the *current* process environment only. Callers that
    want ``.env`` loaded first (CLI entry points, live tests) should do
    that themselves before calling this — keeps ``load_settings`` pure
    and test-monkeypatchable.

    A missing config file logs a warning, because the code defaults are
    looser than the shipped policy. With ``required`` it raises
    :class:`ConfigFileMissing` instead (serve, tick and the scheduler).
    """
    if config_path is None:
        config_path = resolve_default_config_path()

    data: dict = {}
    if Path(config_path).is_file():
        with open(config_path, "rb") as f:
            data = tomllib.load(f)
    elif required:
        raise ConfigFileMissing(
            f"config file not found: {Path(config_path).resolve()} "
            "(without it the code defaults drop every shipped risk limit)"
        )
    else:
        logging.getLogger("stonks.config").warning(
            "config file not found: %s; using the code defaults, which are looser "
            "than the shipped risk policy",
            Path(config_path).resolve(),
        )

    _overlay_env(data)
    return Settings(**data)


def _env_list(raw: str) -> list[str]:
    """A list setting from one variable: values between commas."""
    return [part.strip() for part in raw.split(",") if part.strip()]


def _overlay_env(data: dict) -> None:
    api_key = os.environ.get("EODHD_API_KEY")
    if api_key:
        data.setdefault("sources", {}).setdefault("eodhd", {})["api_key"] = api_key

    eodhd_plan = os.environ.get("STONKS_EODHD_PLAN")
    if eodhd_plan is not None and eodhd_plan.strip():
        ensure = data.setdefault("ensure", {})
        ensure.setdefault("plans", {})["eodhd"] = eodhd_plan.strip().lower()

    # The full backfill inside the app (docs/backfill.md), from .env.
    for env, key in (
        ("STONKS_BACKFILL_IN_APP", "run_in_app"),
        ("STONKS_BACKFILL_AUTO_START", "auto_start"),
    ):
        flag = os.environ.get(env)
        if flag is not None and flag.strip():
            backfill = data.setdefault("ingest", {}).setdefault("backfill", {})
            backfill[key] = flag.strip().lower() in ("1", "true", "yes", "on")

    # Where the scheduler runs (auto | api | in_process | local). The Local PC
    # install sets in_process from its start script: it has no local config
    # layer, and the shipped default (auto) expects a separate scheduler.
    scheduler_backend = os.environ.get("STONKS_SCHEDULER_BACKEND")
    if scheduler_backend is not None and scheduler_backend.strip():
        data.setdefault("scheduler", {})["backend"] = scheduler_backend.strip().lower()

    edgar_agent = os.environ.get("STONKS_EDGAR_USER_AGENT")
    if edgar_agent:
        data.setdefault("sources", {}).setdefault("edgar", {})["user_agent"] = edgar_agent

    webhook_url = os.environ.get("STONKS_NOTIFY_WEBHOOK_URL")
    if webhook_url:
        data.setdefault("notify", {}).setdefault("webhook", {})["url"] = webhook_url

    # The dev profile: reads from a loopback peer need no credential (the
    # Angular dev server proxies from 127.0.0.1). Never set it on a server.
    if os.environ.get("STONKS_PROFILE", "").strip().lower() == "dev":
        data.setdefault("api", {})["open_reads_on_loopback"] = True
        data["api"]["cors_ui_origin"] = True

    for name, field in AuthConfig.model_fields.items():
        value = os.environ.get(f"STONKS_AUTH_{name.upper()}")
        if value is not None and value.strip():
            is_list = get_origin(field.annotation) is list
            data.setdefault("auth", {})[name] = _env_list(value) if is_list else value.strip()

    proxies = os.environ.get("STONKS_API_TRUSTED_PROXIES")
    if proxies is not None and proxies.strip():
        data.setdefault("api", {})["trusted_proxies"] = _env_list(proxies)

    ceiling = os.environ.get("STONKS_API_RATE_CEILING_PER_MINUTE")
    if ceiling is not None and ceiling.strip():
        data.setdefault("api", {})["rate_ceiling_per_minute"] = ceiling.strip()

    api_host = os.environ.get("STONKS_API_HOST")
    if api_host is not None and api_host.strip():
        data.setdefault("api", {})["host"] = api_host.strip()

    drain_seconds = os.environ.get("STONKS_SIGNAL_DRAIN_SECONDS")
    if drain_seconds is not None and drain_seconds.strip():
        data.setdefault("api", {})["signal_drain_seconds"] = drain_seconds.strip()

    hosts = os.environ.get("STONKS_API_ALLOWED_HOSTS")
    if hosts is not None and hosts.strip():
        data.setdefault("api", {})["allowed_hosts"] = _env_list(hosts)

    _overlay_assistant_env(data)

    monitor_url = os.environ.get("STONKS_MONITOR_URL")
    if monitor_url is not None and monitor_url.strip():
        # one address for the alerts job and the console's Platform tab (a
        # container reaches the native monitor through the host's loopback)
        data.setdefault("platform_alerts", {})["monitor_url"] = monitor_url.strip()
        data.setdefault("platform", {})["monitor_url"] = monitor_url.strip()

    executor = os.environ.get("STONKS_LAB_EXECUTOR")
    if executor is not None and executor.strip():
        lab = data.setdefault("lab", {})
        lab.setdefault("offload", {})["executor"] = executor.strip()
    reserve = os.environ.get("STONKS_LAB_MEMORY_RESERVE_GB")
    if reserve is not None and reserve.strip():
        # the lab worker's container holds no app and no OS to keep memory for
        lab = data.setdefault("lab", {})
        lab.setdefault("parallel", {})["memory_reserve_gb"] = reserve.strip()

    deploy_home = os.environ.get("STONKS_DEPLOY_HOME")
    if deploy_home is not None and deploy_home.strip():
        # the deployer's launcher sets it, so the app finds the deploy home
        data.setdefault("deploy", {})["home"] = deploy_home.strip()

    log_level = os.environ.get("STONKS_LOG_LEVEL")
    if log_level:
        data.setdefault("logging", {})["level"] = log_level
    log_file = os.environ.get("STONKS_LOG_FILE")
    if log_file is not None and log_file.strip():
        # REQ-OPS-OBS-7: the local PC launchers point serve at app.log.
        data.setdefault("logging", {})["file"] = log_file.strip()

    power_backup = os.environ.get("STONKS_EXPECT_POWER_BACKUP")
    if power_backup is not None and power_backup.strip():
        # REQ-QUAL-PORT-7: a home PC should have a UPS the system can see.
        health = data.setdefault("production", {}).setdefault("health", {})
        health["expect_power_backup"] = power_backup.strip()

    data_dir = os.environ.get("STONKS_DATA_DIR")
    if data_dir:
        # env > TOML for all three store paths (documented precedence).
        base = Path(data_dir)
        data.setdefault("lake", {})["path"] = str(base / "lake.duckdb")
        data.setdefault("state", {})["path"] = str(base / "state.sqlite")
        data.setdefault("registry", {})["artifacts_dir"] = str(base / "artifacts")
        # raw ticks may need a larger drive, so a folder of your own stays
        raw = data.setdefault("raw_trades", {})
        if raw.get("dir", _SHIPPED_RAW_TRADES_DIR) == _SHIPPED_RAW_TRADES_DIR:
            raw["dir"] = str(base / "raw_trades")


#: ``[raw_trades] dir`` as shipped: ``STONKS_DATA_DIR`` moves it, a changed one stays.
_SHIPPED_RAW_TRADES_DIR = "data/raw_trades"


#: ``[assistant]`` keys an env var sets (docs/assistant.md), so the owner
#: picks the endpoint and default model without editing the tracked TOML.
ASSISTANT_ENV: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("STONKS_ASSISTANT_BASE_URL", ("base_url",)),
    ("STONKS_ASSISTANT_MODEL", ("model",)),
    ("STONKS_ASSISTANT_MAX_TOKENS", ("max_tokens",)),
    ("STONKS_ASSISTANT_THINKING", ("thinking_default",)),
    ("STONKS_ASSISTANT_MODEL_CUTOFF", ("research", "model_cutoff")),
)


def _overlay_assistant_env(data: dict) -> None:
    """Env beats TOML for the assistant's endpoint, default model (an id
    from ``[[assistant.models]]``), token limit, thinking switch and the
    default model's training cutoff. Values are validated by the model."""
    for env, path in ASSISTANT_ENV:
        value = os.environ.get(env)
        if env == "STONKS_ASSISTANT_BASE_URL" and (value is None or not value.strip()):
            value = os.environ.get("STONKS_AI_BASE_URL")  # the Compose name, kept working
        if value is None or not value.strip():
            continue
        node = data.setdefault("assistant", {})
        for part in path[:-1]:
            node = node.setdefault(part, {})
        node[path[-1]] = value.strip()
