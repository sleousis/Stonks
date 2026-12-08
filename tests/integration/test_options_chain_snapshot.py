"""The daily option chain snapshot covers holdings plus watchlists (owner
decision ADV3, REQ-ADV-OPTDATA-8), collected forward only (ADV2), with an
``ingest_runs`` row of the underlyings that loaded and failed."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.accounts import PortfolioRepository, Role, Scope, UserRepository
from stonks.ingest.option_schemas import OptionQuoteRow
from stonks.ingest.sources.base import DataSourceError
from stonks.options.snapshot import snapshot_underlyings
from stonks.scheduling.config import SchedulerConfig

DAY = date(2026, 10, 15)


@pytest.fixture
def people(state):
    repo = UserRepository(state)
    alice = repo.create(display_name="Alice", role=Role.TRADER, actor="service:system")
    bob = repo.create(display_name="Bob", role=Role.TRADER, actor="service:system")
    pf = PortfolioRepository(state).create(Scope.for_user(alice), name="Main")
    held = {"AAPL.US": 10, "OLD.US": 0, "MSFT.US:2026-11-20:C:400": -1, "VOD.LSE": 5}
    state.execute(
        "INSERT INTO portfolio_snapshots (portfolio_id, as_of, taken_at, cash, positions_json,"
        " total_value) VALUES (?, ?, ?, ?, ?, ?)",
        [pf.id, "2026-10-14", "2026-10-14T21:00:00", 100.0, json.dumps(held), 1000.0],
    )
    state.execute(
        "INSERT INTO watchlists (id, owner_id, name, tickers_json, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        ["wl_1", bob.id, "Income", json.dumps(["KO.US", "AAPL.US"]), "2026-10-01", "2026-10-01"],
    )
    return {"alice": alice, "bob": bob}


def test_the_snapshot_covers_held_and_watched_us_underlyings(state, people):
    # an option position adds its underlying; a closed position and a
    # non-US listing are left out
    assert snapshot_underlyings(state) == ["AAPL.US", "KO.US", "MSFT.US"]


def test_a_disabled_persons_watchlist_is_left_out(state, people):
    state.execute("UPDATE users SET status = 'disabled' WHERE id = ?", [people["bob"].id])
    assert snapshot_underlyings(state) == ["AAPL.US", "MSFT.US"]


def test_the_job_ships_off_and_exists_on_every_backend():
    from stonks.scheduling.api_backend import API_ACTIONS
    from stonks.scheduling.in_process import IN_PROCESS_ACTIONS
    from stonks.scheduling.local import LOCAL_ACTIONS

    [job] = [j for j in SchedulerConfig().jobs if j.name == "options_chain_snapshot"]
    assert job.enabled is False and job.action == "options_chain_snapshot"
    for registry in (LOCAL_ACTIONS, API_ACTIONS, IN_PROCESS_ACTIONS):
        assert "options_chain_snapshot" in registry.names()


class FakeOptions:
    source_id = "fake"

    def __init__(self, broken: set[str] = frozenset()):  # type: ignore[assignment]
        self.broken = broken
        self.asked: list[tuple[str, date | None, date | None]] = []

    def fetch_option_quotes(self, underlying, since, until):
        self.asked.append((underlying, since, until))
        if underlying in self.broken:
            raise DataSourceError(f"no chain for {underlying}")
        return [
            OptionQuoteRow(
                underlying=underlying,
                as_of=DAY,
                expiry=DAY + timedelta(days=36),
                strike=100.0,
                right="call",
                bid=1.0,
                ask=1.2,
                underlying_price=100.0,
            )
        ]


def _ctx(settings):
    from stonks.scheduling.jobs import JobSpec, RunContext
    from stonks.scheduling.triggers import Fire, SessionTrigger

    at = datetime(2026, 10, 15, 21, 10, tzinfo=UTC)
    return RunContext(
        spec=JobSpec(
            "options_chain_snapshot",
            "options_chain_snapshot",
            SessionTrigger("XNYS", "close", timedelta(minutes=70)),
        ),
        fire=Fire(at, DAY, "k"),
        run_id="srun_t",
        now=at,
        settings=settings,
        notifier=None,  # type: ignore[arg-type]
    )


def test_the_local_job_stores_the_days_chains_with_a_run_row(tmp_path, monkeypatch):
    from stonks.config import Settings
    from stonks.scheduling import local
    from stonks.store.lake import DuckDBLake
    from stonks.store.state import SqliteState

    settings = Settings(
        state={"path": tmp_path / "state.sqlite"},
        lake={"path": tmp_path / "lake.duckdb"},
        notify={"backends": []},
    )
    with SqliteState(settings.state.path) as st:
        st.migrate()
        repo = UserRepository(st)
        alice = repo.create(display_name="Alice", role=Role.TRADER, actor="service:system")
        st.execute(
            "INSERT INTO watchlists (id, owner_id, name, tickers_json, created_at, updated_at)"
            " VALUES ('wl_1', ?, 'W', ?, '2026-10-01', '2026-10-01')",
            [alice.id, json.dumps(["AAPL.US", "BAD.US"])],
        )
    fake = FakeOptions(broken={"BAD.US"})
    monkeypatch.setattr(local, "build_source", lambda sid, sources: fake)

    out = local.LOCAL_ACTIONS.get("options_chain_snapshot")(_ctx(settings))

    assert out.status == "succeeded", out.detail
    assert (out.detail["tickers_ok"], out.detail["tickers_failed"]) == (1, 1)
    assert fake.asked == [("AAPL.US", DAY, DAY), ("BAD.US", DAY, DAY)]  # this session only
    with DuckDBLake(settings.lake.path, read_only=True) as lake:
        row = lake.sql(
            "SELECT kind, status, tickers_ok, tickers_failed FROM ingest_runs WHERE id = ?",
            [out.detail["ingest_run_id"]],
        ).iloc[0]
    assert (row.kind, row.status, row.tickers_ok, row.tickers_failed) == (
        "options",
        "partial",
        1,
        1,
    )


def test_the_local_job_skips_with_nothing_held_or_watched(tmp_path):
    from stonks.config import Settings
    from stonks.scheduling import local
    from stonks.store.state import SqliteState

    settings = Settings(
        state={"path": tmp_path / "state.sqlite"},
        lake={"path": tmp_path / "lake.duckdb"},
        notify={"backends": []},
    )
    with SqliteState(settings.state.path) as st:
        st.migrate()
    out = local.LOCAL_ACTIONS.get("options_chain_snapshot")(_ctx(settings))
    assert out.status == "skipped" and out.detail["reason"] == "no_underlyings"
