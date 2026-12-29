"""``/.well-known/security.txt`` (RFC 9116, REQ-QUAL-SEC-17): where to
report a vulnerability, and the disclosure policy. Public, and outside the
OpenAPI document: it is plain text for people and scanners, not an API.

The admin's contact address comes from the same setting as the contact page
(``accounts.signup.contact_email``), so no address is written in the
repository. The project's private advisory form is always listed too."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from fastapi.responses import PlainTextResponse, RedirectResponse

from stonks.api.deps import get_signup, needs
from stonks.api.mounts import Mount
from stonks.auth import Permission
from stonks.core.clock import SYSTEM_CLOCK

PROJECT = "https://github.com/sleousis/Stonks"
ADVISORY_FORM = f"{PROJECT}/security/advisories/new"
POLICY = f"{PROJECT}/blob/main/SECURITY.md"
#: RFC 9116 asks for an expiry less than a year ahead. The file is made on
#: each request, so it never goes stale.
EXPIRES_AFTER = timedelta(days=180)
PATH = "/.well-known/security.txt"

router = APIRouter(tags=["security"])


def security_txt(contact_email: str | None, now: datetime) -> str:
    """The file's text for a server whose admin set ``contact_email``."""
    expires = (now.astimezone(UTC) + EXPIRES_AFTER).replace(microsecond=0)
    contacts = [f"mailto:{contact_email}"] if contact_email else []
    contacts.append(ADVISORY_FORM)
    lines = [
        "# Report a vulnerability privately. Please do not open a public issue.",
        *(f"Contact: {c}" for c in contacts),
        f"Expires: {expires.isoformat().replace('+00:00', 'Z')}",
        f"Policy: {POLICY}",
        "Preferred-Languages: en, el",
    ]
    return "\n".join(lines) + "\n"


@router.get(
    PATH,
    response_class=PlainTextResponse,
    include_in_schema=False,
    dependencies=needs(Permission.PUBLIC),
)
def get_security_txt(signup: Annotated[Any, Depends(get_signup)]) -> PlainTextResponse:
    return PlainTextResponse(security_txt(signup.settings.contact_email, SYSTEM_CLOCK.now()))


@router.get(
    "/security.txt",
    response_class=RedirectResponse,
    include_in_schema=False,
    dependencies=needs(Permission.PUBLIC),
)
def legacy_security_txt() -> RedirectResponse:
    """RFC 9116 section 3: the old place points at the well-known one."""
    return RedirectResponse(PATH, status_code=308)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router, "public"),)
