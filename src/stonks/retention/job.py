"""One run of the ``retention`` job over the stores ``settings`` names.

The scheduler backends and the API all call :func:`run_retention_job`:
the API and the in-process backend hand it the server's lake, the local
backend opens the lake itself.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from stonks.core.clock import SYSTEM_CLOCK
from stonks.retention.base import STORES, RetentionContext, RetentionReport, Store, run_retention

if TYPE_CHECKING:
    from stonks.notify.events import Event
    from stonks.store.lake import DuckDBLake
    from stonks.store.state import SqliteState


def router_publisher(state: SqliteState) -> Callable[[Event], None]:
    """Publish through the notification router (per-person channels)."""
    from stonks.notify.router import configured_router

    def publish(event: Event) -> None:
        configured_router(state).publish(event)

    return publish


def run_retention_job(
    settings: Any,
    *,
    lake: DuckDBLake | None,
    stores: Iterable[Store] = STORES,
    dry_run: bool = False,
    clock: Callable[[], datetime] | None = None,
) -> RetentionReport:
    """Apply ``settings.retention`` (a full :class:`stonks.config.Settings`)."""
    from stonks.signup.mailer import mailer_from_env
    from stonks.store.state import SqliteState

    now = (clock or (lambda: SYSTEM_CLOCK.now()))()
    path = Path(settings.state.path)
    with SqliteState(path) as state:
        ctx = RetentionContext(
            settings=settings.retention,
            now=now,
            state=state,
            lake=lake,
            data_dir=path.parent,
            dry_run=dry_run,
            publish=router_publisher(state),
            mailer=mailer_from_env(),
            assistant=settings.assistant,
        )
        return run_retention(ctx, stores=stores)
