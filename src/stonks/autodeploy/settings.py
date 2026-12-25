"""``deploy.toml``: the deployer's settings (docs/design/auto-deploy.md
section 5). Secrets never live here: the app token, the optional GitHub
token and the Telegram bot token are read from the env file."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

#: Where the deploy home lives when none is named.
DEFAULT_HOME_ENV = "STONKS_DEPLOY_HOME"
SETTINGS_FILE = "deploy.toml"
#: The build's own memory. Measured on the home PC on 2026-12-10 with the
#: deployer's build steps run one after another on a fresh tree: uv sync
#: peaked at 0.09 GB, npm ci at 0.74 GB and npm run build at 2.45 GB (the
#: summed working set of each step's process tree). 3 GB adds headroom for
#: the rehearsal serve, which was not measured.
BUILD_MEMORY_GB = 3.0


def default_home() -> Path:
    """``%LOCALAPPDATA%\\StonksDeploy`` (or ``STONKS_DEPLOY_HOME``)."""
    explicit = os.environ.get(DEFAULT_HOME_ENV)
    if explicit:
        return Path(explicit)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "StonksDeploy"


def default_heavy_lock() -> Path:
    temp = os.environ.get("TEMP") or os.environ.get("TMP") or str(Path.home())
    return Path(temp) / "stonks-heavy.lock"


class DeploySettings(BaseModel):
    """Every limit of the pipeline, with the design's defaults."""

    model_config = ConfigDict(extra="forbid")

    #: The public repository, fetched over HTTPS without a token.
    repo_url: str = "https://github.com/sleousis/Stonks.git"
    #: ``owner/name`` for the checks API.
    github_repo: str = "sleousis/Stonks"
    github_api: str = "https://api.github.com"
    branch: str = "main"
    #: Each must have a ``success`` run on the main commit itself (CD-2).
    required_checks: list[str] = Field(default_factory=lambda: ["test", "ui", "e2e"])
    #: Optional read-only token, read from this variable in the env file (CD-7).
    github_token_env: str = "STONKS_DEPLOY_GITHUB_TOKEN"

    poll_seconds: int = Field(default=30, ge=5)
    quiet_seconds: int = Field(default=120, ge=0)
    checks_timeout_minutes: int = Field(default=60, ge=1)

    #: One env file and one data folder for every release (CD-16).
    env_file: Path = Path("C:/Git/Stonks/.env")
    data_dir: Path = Path("C:/Git/Stonks/data/eodhd")
    #: Backups the rehearsal copies its state DB from (read only). Empty:
    #: ``<data_dir>/backups``.
    backup_dir: Path | None = None
    #: Non-secret environment for the app (``bin/app-env.json``).
    app_env: dict[str, str] = Field(
        default_factory=lambda: {
            "STONKS_EODHD_PLAN": "all_in_one",
            "STONKS_BACKFILL_IN_APP": "true",
            "STONKS_BACKFILL_AUTO_START": "true",
            "PYTHONUNBUFFERED": "1",
            "PYTHONIOENCODING": "utf-8",
        }
    )
    #: The app's log (``run-app.ps1`` appends to it). Empty: ``<data_dir>/app.log``.
    app_log: Path | None = None

    host: str = "127.0.0.1"
    port: int = 8001
    rehearsal_port: int = 8011
    task_name: str = "Stonks app"
    #: What starts the app (CD-41): ``task`` is the hidden scheduled task
    #: above, ``service`` the WinSW Windows service of DEP-26.
    runner: Literal["task", "service"] = "task"
    #: The Windows service's id (``deploy/pc/winsw/StonksApp.xml``).
    service_name: str = Field(default="StonksApp", pattern=r"^[A-Za-z0-9_.-]{1,80}$")

    #: What the new release needs once the old one exited. The old app's
    #: working set counts toward it, less ``memory_margin_gb``.
    min_free_memory_gb: float = Field(default=8.0, ge=0)
    memory_margin_gb: float = Field(default=1.0, ge=0)
    #: The build and rehearsal run beside the old app: they need this much
    #: free now, on top of ``memory_floor_gb`` that always stays free.
    build_memory_gb: float = Field(default=BUILD_MEMORY_GB, ge=0)
    memory_floor_gb: float = Field(default=2.0, ge=0)
    min_free_disk_gb: float = Field(default=10.0, ge=0)
    guard_recheck_seconds: int = Field(default=60, ge=1)
    heavy_lock: Path = Field(default_factory=default_heavy_lock)
    heavy_lock_stale_minutes: int = 45
    keep_releases: int = Field(default=5, ge=1)

    #: Readiness: a trading job due within this many minutes defers (CD-8).
    trading_lead_minutes: int = 15
    app_timeout_seconds: float = 10.0
    drain_deadline_seconds: int = 600
    drain_expiry_seconds: int = 900
    #: The owner's choice for lab-type jobs under a deploy drain (CD-49).
    long_jobs: str = "wait"
    banner_seconds: int = 60
    exit_wait_seconds: int = 60
    db_init_timeout_seconds: int = 600
    health_timeout_seconds: int = 60
    gate_stable_seconds: int = 120
    rehearsal_timeout_seconds: int = 60
    #: The backup is judged by its progress: one that stands still this long
    #: has failed (the copy of the lake is one step without counts).
    backup_stall_seconds: int = Field(default=1200, ge=60)
    #: The longest the app is kept drained for a backup that does move.
    backup_timeout_seconds: int = 3600
    #: The longest the deployer's own check of the backup may take, while the
    #: app stays drained. An app from before 2026-12-15 cannot verify a large
    #: backup within one request, so the deployer runs ``stonks backup
    #: verify`` itself (4.3 million bar files took about 90 min to back up).
    backup_verify_timeout_seconds: int = Field(default=6 * 3600, ge=60)
    #: The longest wait for the part made before the drain, while the app works.
    backup_prepare_timeout_seconds: int = Field(default=6 * 3600, ge=60)
    #: After a failed backup the app is not drained for another one before
    #: this long, whatever is merged meanwhile. Each wait doubles.
    backup_retry_minutes: int = Field(default=60, ge=1)
    backup_retry_max_minutes: int = Field(default=720, ge=1)
    #: A failed build is retried at most this often (section 11).
    build_retry_minutes: int = 15
    #: The previous release failed its gate as well (CD-21): it is tried
    #: again after this long, and each wait doubles up to the maximum.
    rollback_retry_minutes: int = Field(default=5, ge=1)
    rollback_retry_max_minutes: int = Field(default=60, ge=1)
    #: One deferral notice per blocker at most this often (CD-8).
    notice_repeat_hours: float = 6.0
    deploy_lock_stale_hours: float = 2.0

    @field_validator("long_jobs")
    @classmethod
    def _long_jobs(cls, value: str) -> str:
        if value not in ("wait", "checkpoint"):
            raise ValueError("long_jobs must be 'wait' or 'checkpoint'")
        return value

    @property
    def app_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def backups_root(self) -> Path:
        return self.backup_dir or self.data_dir / "backups"

    def log_path(self) -> Path:
        return self.app_log or self.data_dir / "app.log"


class SettingsError(ValueError):
    """``deploy.toml`` is missing or invalid."""


def load_settings(home: Path) -> DeploySettings:
    """Read ``<home>/deploy.toml``; a missing file stops the deployer (CD-16)."""
    path = home / SETTINGS_FILE
    if not path.is_file():
        raise SettingsError(f"{path} is missing; run deploy/pc/install.ps1")
    try:
        # utf-8-sig: Windows PowerShell 5.1 writes UTF-8 with a BOM.
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise SettingsError(f"{path} cannot be read: {exc}") from exc
    section = data.get("deploy", data)
    try:
        return DeploySettings(**section)
    except ValueError as exc:
        raise SettingsError(f"{path} is invalid: {exc}") from exc


def read_env_file(path: Path) -> dict[str, str]:
    """``KEY=VALUE`` lines of the env file. Values are never logged."""
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :]
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key:
            values[key] = value
    return values
