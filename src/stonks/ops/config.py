"""Backup settings (``[backup]``, roadmap 12.4), mounted as
``Settings.backup``."""

from __future__ import annotations

from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class BackupRetention(BaseModel):
    """Grandfather-father-son retention: keep the newest backup of each of
    the last ``daily`` days, ``weekly`` ISO weeks and ``monthly`` months
    that have backups. The newest backup is always kept."""

    model_config = ConfigDict(extra="forbid")

    daily: int = Field(default=7, ge=0)
    weekly: int = Field(default=4, ge=0)
    monthly: int = Field(default=12, ge=0)


class OffsiteConfig(BaseModel):
    """``[backup.offsite]``: an encrypted copy of the newest backup in a
    bucket off the machine (REQ-OPS-BAK-13, docs/operations.md).

    Nothing here is secret. The bucket keys come from
    ``STONKS_OFFSITE_ACCESS_KEY_ID`` and ``STONKS_OFFSITE_SECRET_ACCESS_KEY``,
    the encryption key from ``STONKS_BACKUP_KEYS``."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    #: The object store kind (``stonks.ops.offsite.stores``): ``s3`` for any
    #: S3-compatible bucket (Backblaze B2, Cloudflare R2), ``sftp`` for a
    #: server reached over SSH, ``folder`` for a mounted disk or network share.
    store: str = Field(default="s3", min_length=1, max_length=40)
    #: The S3 endpoint, for example ``https://s3.eu-central-003.backblazeb2.com``
    #: (B2) or ``https://<account id>.r2.cloudflarestorage.com`` (R2).
    endpoint_url: str | None = Field(default=None, pattern=r"^https?://\S+$")
    bucket: str | None = Field(default=None, min_length=3, max_length=63)
    #: ``auto`` suits R2; B2 takes the region in its endpoint (``eu-central-003``).
    region: str = Field(default="auto", min_length=1, max_length=40)
    #: Key prefix inside the bucket, so one bucket can hold other things.
    prefix: str = Field(default="stonks/", max_length=200, pattern=r"^([A-Za-z0-9._-]+/)*$")
    #: The folder for the ``folder`` store.
    path: Path | None = None
    #: The ``sftp`` store: a server you reach over SSH (a NAS, a second
    #: PC, a storage box). The password or key passphrase comes from
    #: ``STONKS_OFFSITE_SFTP_PASSWORD``, never TOML.
    sftp_host: str | None = Field(default=None, min_length=1, max_length=253)
    sftp_port: int = Field(default=22, ge=1, le=65535)
    sftp_user: str | None = Field(default=None, min_length=1, max_length=100)
    #: The folder on the server the backups go into (made when missing).
    sftp_dir: str = Field(default="stonks-backups", min_length=1, max_length=400)
    #: A private key file to sign in with. Unset: the password.
    sftp_key_file: Path | None = None
    #: The server's key must be in this file (OpenSSH ``known_hosts``
    #: format). Unset: ``~/.ssh/known_hosts``. An unknown server is refused.
    sftp_known_hosts: Path | None = None
    #: Where a copy is sealed before it goes up and where a restore drill
    #: works. Each needs about as much room as one backup, the drill from a
    #: bucket twice that. Unset: ``offsite/work`` in the backups folder.
    work_dir: Path | None = None
    #: Which copies the bucket keeps, the same rules as local backups.
    retention: BackupRetention = Field(default_factory=BackupRetention)
    #: Recovery point objective: at most this much data may be lost.
    rpo_hours: float = Field(default=24.0, gt=0)
    #: Health fails when the newest copy in the bucket is older than this.
    stale_hours: float = Field(default=48.0, gt=0)
    #: Recovery time objective: the app is back within this after a lost machine.
    rto_hours: float = Field(default=4.0, gt=0)
    #: The restore drill job runs when the last drill is at least this old.
    drill_every_days: int = Field(default=30, ge=1, le=366)
    #: Lock each copy in the bucket against deletion for this many days
    #: (S3 Object Lock, REQ-OPS-BAK-15), so a stolen app or bucket key
    #: cannot delete it. The bucket must be created with Object Lock on
    #: (Backblaze B2 and AWS S3 offer it). 0: no lock. Copies younger than
    #: the lock are not pruned.
    lock_days: int = Field(default=0, ge=0, le=3650)
    #: ``compliance``: nobody can shorten or lift the lock, the bucket's
    #: owner included. ``governance``: a key with the bypass right can.
    lock_mode: Literal["compliance", "governance"] = "compliance"

    @model_validator(mode="after")
    def _store_settings(self) -> Self:
        if not self.enabled:
            return self
        if self.store == "s3" and not self.bucket:
            raise ValueError("[backup.offsite] store 's3' needs a bucket")
        if self.store == "folder" and self.path is None:
            raise ValueError("[backup.offsite] store 'folder' needs a path")
        if self.store == "sftp" and not (self.sftp_host and self.sftp_user):
            raise ValueError("[backup.offsite] store 'sftp' needs sftp_host and sftp_user")
        if self.lock_days and self.store != "s3":
            raise ValueError(
                "[backup.offsite] lock_days needs store 's3' (a bucket with Object Lock)"
            )
        if self.stale_hours < self.rpo_hours:
            raise ValueError("[backup.offsite] stale_hours must be at least rpo_hours")
        return self


class BackupConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Where local backups go. None: a ``backups`` folder next to the lake.
    dir: Path | None = None
    retention: BackupRetention = Field(default_factory=BackupRetention)
    #: A backup starts only when its disk has room for the stores plus
    #: this much (REQ-OPS-BAK-21).
    space_margin_pct: float = Field(default=10.0, ge=0, le=100)
    offsite: OffsiteConfig = Field(default_factory=OffsiteConfig)


class CrashWatchConfig(BaseModel):
    """``[crash_watch]``: alert the admins when ``stonks serve`` keeps
    crashing (REQ-OPS-DEP-26). The Windows service restarts the app after
    every crash without a limit, so a crash loop must still reach someone."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    #: Crashes within ``window_minutes`` that send the alert.
    threshold: int = Field(default=3, ge=1)
    window_minutes: int = Field(default=60, gt=0)


class WakeConfig(BaseModel):
    """``[wake]``: the wake lock ``stonks serve`` holds while a market it
    trades is open (REQ-OPS-DEP-20), so a local PC never sleeps through a
    trading run. Only the process that hosts the scheduler holds it, and
    only on Windows. Elsewhere it does nothing."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    #: Exchange calendars (``XNYS``, ``XLON``) on top of those the
    #: scheduled jobs name. Empty: the jobs' calendars only.
    calendars: list[str] = Field(default_factory=list)
    #: Awake from this long before the first open.
    minutes_before_open: int = Field(default=60, ge=0, le=24 * 60)
    #: Awake until this long after the close, for the after-close jobs.
    minutes_after_close: int = Field(default=120, ge=0, le=24 * 60)
    #: How often the keeper checks the clock.
    poll_seconds: float = Field(default=60.0, gt=0, le=3600)
