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

    min_free_memory_gb: float = Field(default=8.0, ge=0)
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
    backup_timeout_seconds: int = 3600
    #: How the app runs: ``task`` (the hidden ``Stonks app`` task and
    #: ``run-app.ps1``) or ``compose`` (Docker Compose in the WSL distro,
    #: containers plan section 6). Switch only after the cutover runbook.
    runner: Literal["task", "compose"] = "task"
    #: The Compose runner: every call is ``wsl.exe -d <distro> --cd <dir> --
    #: docker ...`` with no window.
    wsl_distro: str = "stonks"
    compose_dir: str = "/opt/stonks/deploy"
    compose_files: list[str] = Field(default_factory=lambda: ["compose.yaml", "compose.pc.yaml"])
    compose_project: str = "stonks"
    #: The image CI pushes as ``<image_repo>:sha-<full sha>`` (docs/images.md).
    image_repo: str = "ghcr.io/sleousis/stonks"
    #: ``gh``: ``gh attestation verify`` must pass before a pulled image is
    #: used; ``off`` skips it (a scratch PC without ``gh``).
    image_attestation: Literal["gh", "off"] = "gh"
    #: ``compose stop -t``: above the app's 9 minute signal drain, equal to
    #: the api's ``stop_grace_period: 12m``. Used only after ``drained``.
    compose_stop_seconds: int = Field(default=720, ge=60)
    #: The api's data and its backups inside the distro (for the rehearsal).
    compose_backups_dir: str = "/srv/stonks/data/backups"
    #: A failed build is retried at most this often (section 11).
    build_retry_minutes: int = 15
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
