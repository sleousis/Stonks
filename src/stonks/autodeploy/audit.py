"""What an admin did on the PC while the app was down, for the app's audit
log (REQ-OPS-CD-23).

Restore and roll back runs while the app is stopped, and the state DB it
would write to is being replaced. So the command leaves a record in
``audit-outbox/`` and hands it over once the app is up: right after the
restored release passes its gate, else on a later pass of the deployer. The
app writes each record once. A release too old to know the route leaves the
record queued for a newer one.
"""

from __future__ import annotations

from pathlib import Path

from stonks.autodeploy.app_client import AppClient, AppRefused, AppUnavailable
from stonks.autodeploy.contract import AUDIT_OUTBOX_DIR, DeployAuditRecord
from stonks.autodeploy.files import read_model, write_json


class AuditOutbox:
    def __init__(self, home: Path, app: AppClient) -> None:
        self.folder = home / AUDIT_OUTBOX_DIR
        self.app = app

    def add(self, record: DeployAuditRecord) -> None:
        write_json(self.folder / f"{record.id}.json", record)

    def flush(self) -> int:
        """Hand queued records to the app; returns how many it took."""
        if not self.folder.is_dir():
            return 0
        sent = 0
        for path in sorted(self.folder.glob("*.json")):
            record = read_model(path, DeployAuditRecord)
            if record is None:
                continue  # unreadable: left for a person to look at
            try:
                self.app.audit(record)
            except (AppUnavailable, AppRefused):
                break
            path.unlink(missing_ok=True)
            sent += 1
        return sent
