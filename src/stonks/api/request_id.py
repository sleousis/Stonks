"""The caller's own ``X-Request-ID`` (REQ-API-CORE-5).

A request starts under an id the server makes. Once the caller's credential
checked out, a plain, bounded id it sent takes over, on the answer and on
every log line from then on. An id from anyone else is ignored, so a
stranger cannot write into the logs."""

from __future__ import annotations

import re

from fastapi import Request

from stonks.logging import REQUEST_ID_HEADER, rename_request

__all__ = ["adopt_client_request_id"]

#: Ids a caller may send: safe in a log line and a header.
_REQUEST_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{7,63}")


def adopt_client_request_id(request: Request) -> None:
    """Call only for a caller whose credential checked out."""
    sent = request.headers.getlist(REQUEST_ID_HEADER)
    if len(sent) == 1 and _REQUEST_ID.fullmatch(sent[0]):
        request.state.request_id = sent[0]
        rename_request(sent[0])
