"""Backups taken before an upgrade stay until the new version proved itself
(REQ-OPS-DEP-16).

The deployer records the backup of each update in ``history.jsonl``. Every
such backup is held: neither the deployer's snapshot prune nor the app's
backup retention removes it. The app knows the trading calendar and the
health runs (``stonks.ops.upgrade_hold``), so it decides when the new
version passed one full trading day, and lifts the hold by naming the
backup in ``upgrade_holds.json``. Without that word the backup stays.

Standard library and pydantic only, like the rest of the deployer.
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from stonks.autodeploy.contract import HISTORY_FILE, HistoryRecord
from stonks.autodeploy.files import read_lines, read_model, write_json

HOLDS_FILE = "upgrade_holds.json"


class UpgradeHolds(BaseModel):
    model_config = ConfigDict(extra="ignore")

    #: Backup id to the trading day whose health runs were clean.
    released: dict[str, date] = Field(default_factory=dict)


class HeldBackup(BaseModel):
    backup_id: str
    sha: str
    upgraded_at: datetime


def held_backups(home: Path) -> list[HeldBackup]:
    """The backups of finished updates whose hold is not lifted, oldest
    first. An aborted update changed nothing, so its backup is not held."""
    released = _read(home).released
    found: dict[str, HeldBackup] = {}
    for record in read_lines(home / HISTORY_FILE, HistoryRecord):
        if (
            record.kind == "deploy"
            and record.result in ("deployed", "failed_down")
            and record.backup_id
            and record.backup_id not in released
        ):
            found[record.backup_id] = HeldBackup(
                backup_id=record.backup_id, sha=record.sha, upgraded_at=record.ended_at
            )
    return list(found.values())


def lift_hold(home: Path, backup_id: str, day: date) -> None:
    """The new version passed ``day``: normal retention applies again."""
    holds = _read(home)
    holds.released[backup_id] = day
    write_json(home / HOLDS_FILE, holds)


def _read(home: Path) -> UpgradeHolds:
    return read_model(home / HOLDS_FILE, UpgradeHolds) or UpgradeHolds()
