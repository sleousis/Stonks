"""Who has to say why they change data or take a backup (REQ-QUAL-LIFT-2)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from stonks.app.backups import SCRIPT_REASON, BackupService, BackupStart
from stonks.app.errors import ValidationError
from stonks.app.reasons import person_reason


def _who(kind: str, via: str = "token"):
    return SimpleNamespace(kind=kind, via=via, user_id="u", actor=f"{kind}:u")


def test_a_person_needs_a_reason_and_a_service_does_not():
    assert person_reason(_who("human"), "why") == "why"  # type: ignore[arg-type]
    assert person_reason(_who("service"), None) is None  # type: ignore[arg-type]
    with pytest.raises(ValidationError, match="reason"):
        person_reason(_who("human"), None)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("who", "body", "reason"),
    [
        (_who("human", "session"), BackupStart(reason="before the update"), "before the update"),
        (_who("human", "token"), None, SCRIPT_REASON),
        (_who("service", "token"), None, None),
    ],
)
def test_the_reason_of_a_backup(who, body, reason):
    seen: dict = {}
    service = BackupService.__new__(BackupService)
    service.submit = lambda **kw: seen.update(kw)  # type: ignore[method-assign]
    service.submit_as(body, who)
    assert seen["reason"] == reason


def test_a_browser_session_must_say_why_it_takes_a_backup():
    service = BackupService.__new__(BackupService)
    with pytest.raises(ValidationError, match="reason"):
        service.submit_as(None, _who("human", "session"))  # type: ignore[arg-type]
