"""CLI writes through the running app (REQ-API-CLI-10).

DuckDB lets one process write a lake file. While ``stonks serve`` holds it,
a write command (``stonks ingest prices``, ``stonks tick``) hands its work
to the app's own job route instead of failing: the app runs it, and the
command prints the job id to follow on the console's Jobs page.

The app's URL: ``STONKS_API_URL``, ``[scheduler].api_url`` or
``[mcp].api_url``. The token: ``STONKS_CLI_TOKEN`` (a personal token),
else the shared ``STONKS_API_TOKEN`` until it is removed.
"""

from __future__ import annotations

import os
from typing import Any

import typer
from rich.console import Console

console = Console()


def app_url(settings: Any) -> str:
    from stonks.scheduling.config import resolved_api_url

    return resolved_api_url(settings.scheduler, os.environ) or settings.mcp.api_url


def forward(settings: Any, path: str, body: dict[str, Any], *, what: str) -> dict[str, Any]:
    """POST ``body`` to the app's job route ``path`` and print the job.
    Exits with 2 when the app cannot take it, with one plain sentence."""
    from stonks.auth.client_token import client_token
    from stonks.scheduling.api_client import SchedulerApiClient, SchedulerApiError

    token = client_token()
    if token is None:
        console.print(
            "the lake is open in the running app; set STONKS_CLI_TOKEN to a personal API "
            "token so this command can send the work to the app",
            style="red",
            markup=False,
        )
        raise typer.Exit(code=2)
    url = app_url(settings)
    try:
        client = SchedulerApiClient(url, token=token)
    except ValueError as exc:
        console.print(str(exc), style="red", markup=False)
        raise typer.Exit(code=2) from exc
    try:
        view = client.post(path, body)
    except SchedulerApiError as exc:
        console.print(f"the app refused the {what}: {exc}", style="red", markup=False)
        raise typer.Exit(code=2) from exc
    finally:
        client.close()
    job_id = (view.get("id") or view.get("job_id")) if isinstance(view, dict) else None
    console.print(
        f"the app holds the lake, so it runs the {what} as job {job_id}; "
        f"follow it on the Jobs page or with GET /api/jobs/{job_id}",
        markup=False,
    )
    return view if isinstance(view, dict) else {}
