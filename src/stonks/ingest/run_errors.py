"""Plain sentences for ``ingest_runs.error`` (REQ-DATA-ING-10).

A run's ``error`` column is read by everyone, so it holds a plain sentence
picked from the kind of failure. The raw vendor error (credential-scrubbed)
goes to ``error_detail``, which the API returns to admins only.
"""

from __future__ import annotations

from stonks.ingest.key_refusals import KEY_REFUSED_MESSAGE
from stonks.ingest.sources.base import (
    DataSourceError,
    KeyRefusedError,
    QuotaExceededError,
    RateLimitedError,
    UnsupportedCapabilityError,
)

QUOTA_MESSAGE = "The data provider's daily allowance is used up. It resets at midnight UTC."
RATE_MESSAGE = "The data provider asked us to slow down. Try again later."
UNSUPPORTED_MESSAGE = "This data source does not offer this kind of data."
#: A run that ended because the source stopped answering.
OUTAGE_MESSAGE = "The data provider is not answering, so the update stopped."
#: A run that stopped on an error on our side (a bug, a lake error, a stop).
ABORTED_MESSAGE = (
    "The data update stopped because of a problem on our side. An admin can see the details."
)


def known_cause(exc: BaseException) -> str | None:
    """The sentence for a failure whose cause a person can act on, else ``None``."""
    if isinstance(exc, KeyRefusedError):
        return KEY_REFUSED_MESSAGE
    if isinstance(exc, QuotaExceededError):
        return QUOTA_MESSAGE
    if isinstance(exc, RateLimitedError):
        return RATE_MESSAGE
    if isinstance(exc, UnsupportedCapabilityError):
        return UNSUPPORTED_MESSAGE
    return None


def outage_error(exc: BaseException, *, not_tried: int) -> str:
    """The sentence for a run that stopped on an outage whose last failure
    was ``exc``, with ``not_tried`` units never asked for."""
    said = known_cause(exc) or OUTAGE_MESSAGE
    if not not_tried:
        return said
    were = "1 item was" if not_tried == 1 else f"{not_tried} items were"
    return f"{said} {were} not asked for."


def plain_run_error(exc: BaseException, *, failed: int, total: int) -> str:
    """The sentence everyone reads for a run whose last failure was ``exc``,
    with ``failed`` of ``total`` units failed."""
    cause = known_cause(exc)
    if cause is not None:
        return cause
    count = f"{failed} of {total}" if total else str(failed)
    count += " item" if (total or failed) == 1 else " items"
    if isinstance(exc, DataSourceError | OSError | ValueError):
        # vendor, transport and parse errors (requests and JSON errors are
        # OSError and ValueError subclasses)
        return f"The data provider could not supply {count}. An admin can see the details."
    return f"{count} failed because of a problem on our side. An admin can see the details."
