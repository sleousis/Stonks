"""The app keeps its crash watch files (REQ-OPS-DEP-26): a clean stop leaves
nothing behind, and starts after unclean stops alert every admin."""

from __future__ import annotations

from fastapi.testclient import TestClient

from stonks.api import create_app
from stonks.ops.crash_watch import CRASHES_FILE, RUNNING_FILE
from stonks.store.state import SqliteState
from tests.integration.app.conftest import LOOPBACK


def test_clean_stop_and_crash_loop(settings, seeded, fake_source):
    settings.api.allowed_hosts = ["testserver"]
    folder = settings.state.path.parent

    def run_once():
        app = create_app(settings, source_factory=lambda: fake_source)
        with TestClient(app, client=LOOPBACK) as c:
            assert (folder / RUNNING_FILE).exists()
            assert c.get("/api/health").status_code == 200

    run_once()
    assert not (folder / RUNNING_FILE).exists()

    # Three starts that each find the last run unfinished (a crash).
    for _ in range(3):
        (folder / RUNNING_FILE).write_text("{}", encoding="utf-8")
        run_once()
    assert (folder / CRASHES_FILE).exists()
    with SqliteState(settings.state.path) as state:
        rows = state.sql(
            "SELECT title FROM alerts WHERE user_id IS NULL AND title = 'Stonks keeps crashing'"
        )
    assert len(rows) == 1
