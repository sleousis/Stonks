"""The personal data breach runbook (REQ-QUAL-PRIV-8, GDPR Articles 33 and
34): who decides, the 72 hour notice to the authority, how the people
affected are told, and nothing personal in a public repository."""

from __future__ import annotations

import re
from pathlib import Path

DOCS = Path(__file__).resolve().parents[2] / "docs"
PAGE = (DOCS / "runbooks" / "personal-data-breach.md").read_text(encoding="utf-8")


def _section(heading: str) -> str:
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", PAGE, flags=re.M | re.S)
    assert match, heading
    return match[1]


def test_it_names_who_decides_and_who_stands_in():
    who = _section("Who decides")
    assert "data controller" in who
    assert "owner decides" in who
    # The clock does not stop while the owner is away.
    assert "admin" in who and "48 hours" in who


def test_it_gives_the_72_hour_notice_and_what_it_holds():
    notice = _section("4. Tell the authority within 72 hours")
    for words in ("data protection authority", "kinds of data", "how many people", "late"):
        assert words in notice, words


def test_it_says_how_the_people_affected_are_told():
    told = _section("5. Tell the people affected")
    assert "without delay" in told
    assert "one email each" in told
    for advice in ("change their password", "revoke their API tokens", "broker"):
        assert advice in told, advice


def test_every_breach_is_recorded_outside_the_repository():
    record = _section("3. Write the record")
    assert "33(5)" in record
    assert "outside this public repository" in record


def test_it_holds_no_contact_details():
    assert "@" not in PAGE
    assert not re.search(r"\+?\d[\d ()-]{6,}\d", PAGE)


def test_the_runbook_list_and_the_incident_runbook_link_it():
    assert "runbooks/personal-data-breach.md" in (DOCS / "operations.md").read_text("utf-8")
    incident = (DOCS / "runbooks" / "security-incident.md").read_text(encoding="utf-8")
    assert "personal-data-breach.md" in incident
