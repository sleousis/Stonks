"""CLI tests for `stonks universe ...` and `stonks lab run --universe-id`
(roadmap 10.5). No network: sources are fakes."""

from __future__ import annotations

import json
from datetime import date

import pytest
from typer.testing import CliRunner

from stonks.accounts import DEFAULT_OWNER_ID
from stonks.cli import app
from stonks.ingest.schemas import SymbolListing
from stonks.store.lake import DuckDBLake
from tests.fixtures.universes import FakeListingSource, bars


@pytest.fixture
def runner():
    return CliRunner()


@pytest.fixture
def env(tmp_path, monkeypatch, lake_trending):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config").mkdir()
    lake_path = (tmp_path / "lake.duckdb").as_posix()  # the lake_trending file
    (tmp_path / "config" / "default.toml").write_text(
        f"""
[lake]
path = "{lake_path}"

[state]
path = "data/state.sqlite"

[registry]
artifacts_dir = "data/artifacts"
""".strip()
    )
    (tmp_path / "data").mkdir()
    return tmp_path


@pytest.fixture
def source(monkeypatch) -> FakeListingSource:
    fake = FakeListingSource(
        [
            SymbolListing(ticker="AAA.US", security_type="common_stock"),
            SymbolListing(ticker="DEAD.US", security_type="common_stock", is_delisted=True),
        ],
        prices={
            "AAA.US": bars("AAA.US", date(2025, 6, 2), date(2026, 4, 1)),
            "NEW.US": bars("NEW.US", date(2025, 6, 2), date(2026, 4, 1)),
        },
    )
    import stonks.universes.commands as commands

    monkeypatch.setattr(commands, "build_source", lambda source_id, sources: fake)
    return fake


def _run(runner, *args):
    return runner.invoke(app, list(args), catch_exceptions=False)


def test_create_list_show_members_refresh_delete(runner, env):
    r = _run(runner, "universe", "create", "mine", "--kind", "list", "--tickers", "UP.US,FLAT.US")
    assert r.exit_code == 0, r.output
    assert _run(runner, "universe", "create", "mine", "--tickers", "A.US").exit_code == 2

    listed = _run(runner, "universe", "list")
    assert "mine" in listed.output and "list" in listed.output

    r = _run(runner, "universe", "refresh", "mine", "--as-of", "2026-01-02")
    assert r.exit_code == 0, r.output
    assert "2 members" in r.output

    shown = _run(runner, "universe", "show", "mine")
    assert '"tickers"' in shown.output and "UP.US" in shown.output

    members = _run(runner, "universe", "members", "mine", "--as-of", "2026-01-02")
    assert members.exit_code == 0
    assert members.stdout.split() == ["FLAT.US", "UP.US"]
    assert members.stderr.strip() == "2 members on 2026-01-02"
    # REQ-UNIV-SET-14: without a date the default is the UTC date, labelled.
    today = _run(runner, "universe", "members", "mine")
    assert today.stderr.strip().endswith("(today in UTC)")

    coverage = _run(runner, "universe", "coverage", "mine")
    assert coverage.exit_code == 0, coverage.output
    assert "members per year against 2 today" in coverage.output
    as_json = _run(runner, "universe", "coverage", "mine", "--json")
    assert json.loads(as_json.stdout)["expected"] == 2

    assert _run(runner, "universe", "delete", "mine").exit_code == 2  # needs --yes
    assert _run(runner, "universe", "delete", "mine", "--yes").exit_code == 0
    assert "mine" not in _run(runner, "universe", "list").output


def test_create_from_csv_and_unknown_ids(runner, env):
    csv = env / "u.csv"
    csv.write_text("ticker,start_date,end_date\nUP.US,2020-01-01,\nOLD.US,2010-01-01,2019-01-01\n")
    r = _run(runner, "universe", "create", "fromcsv", "--csv", str(csv))
    assert r.exit_code == 0, r.output
    assert _run(runner, "universe", "show", "nope").exit_code == 2
    assert _run(runner, "universe", "members", "nope").exit_code == 2
    bad = _run(runner, "universe", "create", "r", "--kind", "rule", "--spec", '{"min_adv": 1}')
    assert bad.exit_code != 0


def test_exchange_refresh_and_ensure(runner, env, source):
    spec = json.dumps({"exchange": "US", "security_types": ["common_stock"]})
    r = _run(runner, "universe", "create", "us_all", "--kind", "exchange", "--spec", spec)
    assert r.exit_code == 0, r.output
    r = _run(runner, "universe", "refresh", "us_all")
    assert r.exit_code == 0, r.output
    assert source.calls == ["US"]

    r = _run(runner, "universe", "ensure", "us_all", "--start", "2026-03-02", "--end", "2026-03-31")
    assert r.exit_code == 0, r.output
    assert "fetched" in r.output
    assert {c[0] for c in source.price_calls} == {"AAA.US", "DEAD.US"}


def test_update_and_history(runner, env):
    assert _run(runner, "universe", "create", "mine", "--tickers", "UP.US").exit_code == 0
    r = _run(runner, "universe", "update", "mine", "--tickers", "UP.US,FLAT.US", "--name", "Mine")
    assert r.exit_code == 0, r.output
    shown = _run(runner, "universe", "show", "mine").output
    assert "FLAT.US" in shown and '"Mine"' in shown
    assert _run(runner, "universe", "update", "nope", "--tickers", "A.US").exit_code == 2
    bad = _run(runner, "universe", "update", "mine", "--kind", "rule", "--spec", '{"min_adv": 1}')
    assert bad.exit_code != 0

    spans = json.dumps(
        {"spans": [{"ticker": "OLD.US", "start_date": "2020-01-02", "end_date": "2021-01-04"}]}
    )
    assert _run(runner, "universe", "update", "mine", "--spec", spans).exit_code == 0
    assert _run(runner, "universe", "refresh", "mine", "--as-of", "2026-01-02").exit_code == 0
    history = _run(runner, "universe", "history", "mine")
    assert history.exit_code == 0, history.output
    assert "OLD.US" in history.output and "2020-01-02" in history.output
    assert "2021-01-04" in history.output
    assert _run(runner, "universe", "history", "nope").exit_code == 2


def test_import_index_history(runner, env):
    csv = env / "idx.csv"
    csv.write_text("date,ticker,action\n2024-01-02,AAPL.US,member\n2023-06-01,NEWCO.US,add\n")
    r = _run(runner, "universe", "import-index", "myindex", str(csv))
    assert r.exit_code == 0, r.output
    assert "1 constituents" in r.output and "1 changes" in r.output
    [row] = _audit(env, "universe.index_imported")
    assert row["actor"] == f"user:{DEFAULT_OWNER_ID}" and row["target_id"] == "myindex"
    assert row["details"]["added"] == ["AAPL.US"]


def _audit(env, action: str) -> list[dict]:
    from stonks.store.state import SqliteState

    with SqliteState(env / "data" / "state.sqlite") as state:
        rows = state.sql(
            "SELECT actor, target_id, details_json FROM audit_log WHERE action = ? ORDER BY id",
            [action],
        )
    return [{**r, "details": json.loads(r["details_json"])} for r in rows]


def test_a_shell_refresh_is_audited_with_the_members_added_and_removed(runner, env):
    """REQ-DATA-UNI-10 from the admin shell."""
    assert _run(runner, "universe", "create", "mine", "--tickers", "UP.US,FLAT.US").exit_code == 0
    assert _run(runner, "universe", "refresh", "mine", "--as-of", "2026-01-02").exit_code == 0
    assert _run(runner, "universe", "update", "mine", "--tickers", "UP.US").exit_code == 0
    assert _run(runner, "universe", "refresh", "mine", "--as-of", "2026-01-02").exit_code == 0
    first, second = _audit(env, "universe.refreshed")
    assert first["actor"].startswith("cli") and first["target_id"] == "mine"
    assert first["details"]["added"] == ["FLAT.US", "UP.US"]
    assert second["details"]["removed"] == ["FLAT.US"] and second["details"]["added"] == []


def test_lab_run_over_a_universe_id(runner, env):
    assert _run(runner, "universe", "create", "mine", "--tickers", "UP.US,FLAT.US").exit_code == 0
    assert _run(runner, "universe", "refresh", "mine", "--as-of", "2026-01-02").exit_code == 0
    out = env / "result.json"
    r = _run(
        runner,
        "lab",
        "run",
        "momentum",
        "--universe-id",
        "mine",
        "--start",
        "2025-10-01",
        "--end",
        "2026-04-01",
        "--budget",
        "1",
        "--grid-size",
        "1",
        "--json-out",
        str(out),
    )
    assert r.exit_code == 0, r.output
    doc = json.loads(out.read_text())
    assert doc["universe_id"] == "mine"


def test_lab_run_with_ensure_data_fetches_missing_bars(runner, env, source):
    assert _run(runner, "universe", "create", "mine", "--tickers", "UP.US,NEW.US").exit_code == 0
    assert _run(runner, "universe", "refresh", "mine", "--as-of", "2026-01-02").exit_code == 0
    r = _run(
        runner,
        "lab",
        "run",
        "momentum",
        "--universe-id",
        "mine",
        "--ensure-data",
        "--start",
        "2025-10-01",
        "--end",
        "2026-04-01",
        "--budget",
        "1",
        "--grid-size",
        "1",
    )
    assert r.exit_code == 0, r.output
    assert "NEW.US" in {c[0] for c in source.price_calls}
    with DuckDBLake(env / "lake.duckdb") as lake:
        assert not lake.get_prices("NEW.US", date(2025, 10, 1), date(2026, 4, 1)).empty


def test_delete_is_refused_while_a_rule_universe_starts_from_it(runner, env):
    """The shell keeps the same guard as the API (REQ-UNIV-SET-24)."""
    assert _run(runner, "universe", "create", "base", "--tickers", "UP.US").exit_code == 0
    spec = '{"universe_id": "base", "start": "2026-01-05"}'
    made = _run(runner, "universe", "create", "derived", "--kind", "rule", "--spec", spec)
    assert made.exit_code == 0, made.output
    refused = _run(runner, "universe", "delete", "base", "--yes")
    assert refused.exit_code == 2 and "rule universe derived" in " ".join(refused.output.split())
    assert _run(runner, "universe", "delete", "derived", "--yes").exit_code == 0
    assert _run(runner, "universe", "delete", "base", "--yes").exit_code == 0


def test_a_universe_made_in_the_shell_is_owned_by_its_admin(runner, env):
    from stonks.store.state import SqliteState

    r = _run(runner, "universe", "create", "shell_made", "--tickers", "UP.US")
    assert r.exit_code == 0, r.output
    with SqliteState(env / "data" / "state.sqlite") as state:
        rows = state.sql(
            "SELECT owner_id, shared FROM universe_access WHERE universe_id = 'shell_made'"
        )
    assert [(r["owner_id"], r["shared"]) for r in rows] == [(DEFAULT_OWNER_ID, 1)]


def _refused(runner, *args) -> str:
    result = runner.invoke(app, list(args), env={"COLUMNS": "300"})
    assert result.exit_code == 2, result.output
    return result.output


def test_the_universe_the_daily_run_trades_changes_only_with_a_reason(runner, env):
    config = env / "config" / "default.toml"
    config.write_text(config.read_text() + '\n[production]\nuniverse = "core"\n')
    create = ("universe", "create", "core", "--tickers", "UP.US")
    assert "say why you change it" in _refused(runner, *create)
    assert _run(runner, *create, "--reason", "the first list").exit_code == 0

    update = ("universe", "update", "core", "--tickers", "UP.US,FLAT.US")
    assert "say why you change it" in _refused(runner, *update)
    assert "FLAT.US" not in _run(runner, "universe", "show", "core").output
    assert _run(runner, *update, "--reason", "FLAT joins").exit_code == 0

    [made] = _audit(env, "universe.created")
    [changed] = _audit(env, "universe.updated")
    assert made["details"]["reason"] == "the first list"
    assert changed["details"]["reason"] == "FLAT joins"
    assert changed["details"]["old"]["spec"] == {"tickers": ["UP.US"]}
    assert changed["details"]["new"]["spec"] == {"tickers": ["UP.US", "FLAT.US"]}
    assert changed["actor"] == f"user:{DEFAULT_OWNER_ID}"


def test_an_import_for_the_index_the_daily_run_follows_needs_a_reason(runner, env):
    config = env / "config" / "default.toml"
    config.write_text(config.read_text() + '\n[production]\nuniverse = "core"\n')
    spec = '{"index_id": "myindex"}'
    made = _run(
        runner, "universe", "create", "core", "--kind", "index", "--spec", spec, "--reason", "ours"
    )
    assert made.exit_code == 0, made.output
    csv = env / "idx.csv"
    csv.write_text("date,ticker,action\n2024-01-02,AAPL.US,member\n")
    load = ("universe", "import-index", "myindex", str(csv))
    assert "say why you change it" in _refused(runner, *load)
    assert _run(runner, *load, "--reason", "the new year").exit_code == 0
    [row] = _audit(env, "universe.index_imported")
    assert row["details"]["reason"] == "the new year"


def test_a_shell_delete_leaves_no_owner_behind_and_says_why(runner, env):
    from stonks.store.state import SqliteState

    assert _run(runner, "universe", "create", "mine", "--tickers", "UP.US").exit_code == 0
    gone = _run(runner, "universe", "delete", "mine", "--yes", "--reason", "not used")
    assert gone.exit_code == 0, gone.output
    with SqliteState(env / "data" / "state.sqlite") as state:
        assert state.sql("SELECT * FROM universe_access") == []
    [row] = _audit(env, "universe.deleted")
    assert row["details"]["reason"] == "not used"


def test_an_index_import_dated_in_the_future_is_refused(runner, env):
    csv = env / "future.csv"
    csv.write_text("date,ticker,action\n2999-01-02,UP.US,member\n")
    r = _run(runner, "universe", "import-index", "myindex", str(csv))
    assert r.exit_code == 2, r.output
    assert "future" in r.output


def test_an_index_day_is_deleted_from_the_shell(runner, env):
    for day, ticker in (("2026-01-02", "UP.US"), ("2026-02-02", "DOWN.US")):
        csv = env / f"{day}.csv"
        csv.write_text(f"date,ticker,action\n{day},{ticker},member\n")
        assert _run(runner, "universe", "import-index", "myindex", str(csv)).exit_code == 0
    r = _run(
        runner, "universe", "delete-index-day", "myindex", "2026-02-02", "--reason", "wrong file"
    )
    assert r.exit_code == 0, r.output
    assert "2026-01-02" in r.output
    again = _run(runner, "universe", "delete-index-day", "myindex", "2026-02-02", "--reason", "x y")
    assert again.exit_code == 2, again.output
