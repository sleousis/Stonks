"""Putting a deleted item back, in the services' own errors (REQ-UX-SAFE-9).
The copy and the restore are :mod:`stonks.store.undo`."""

from __future__ import annotations

from stonks.app.errors import ConflictError, NotFoundError
from stonks.auth.principal import Principal
from stonks.store import undo
from stonks.store.state import SqliteState


def put_back(
    state: SqliteState, principal: Principal, kind: str, item_id: str, *, taken: str
) -> None:
    """Restore the caller's deleted ``item_id``. ``taken`` is the sentence for
    when something new stands in its place."""
    try:
        undo.restore(state, principal.user_id, kind, item_id)
    except undo.NothingToRestore as exc:
        raise NotFoundError("there is nothing to undo. The time for it may be over") from exc
    except undo.CannotRestore as exc:
        raise ConflictError(taken) from exc
