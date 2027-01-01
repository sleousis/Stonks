"""Every CLI write that needs the lake runs in the app while the app holds
it (REQ-API-CLI-10). Each case runs the real command against a held lake
and a fake app, and checks what the app was asked."""

from __future__ import annotations

from typing import Any

import duckdb
import pytest
import typer
from fastapi.routing import APIRoute
from pydantic import SecretStr
from typer.testing import CliRunner

from stonks import cli, cli_common
from stonks.scheduling import api_client
from stonks.scheduling.api_client import SchedulerApiError, SchedulerApiUnavailableError
from stonks.store import lake as lake_mod

_HELD = 'IO Error: Could not set lock on file "lake.duckdb": Conflicting lock is held in python.exe'

_ORDER = {
    "status": "filled", "side": "buy", "quantity": 1.0, "ticker": "AAPL.US", "client_id": "c1",
    "reference_price": 10.0, "fill_price": 10.1,
}  # fmt: skip
_UNIVERSE = {"id": "mine", "kind": "list", "name": "Mine", "spec": {"tickers": ["AAPL.US"]}}
_PLAN = {
    "portfolio_id": "pf_default", "source": "targets", "strategy_id": None, "as_of": "2026-01-02",
    "equity": 100.0, "cash": 100.0,
}  # fmt: skip
_JOB = {"id": "job_42", "status": "queued"}


class FakeApp:
    """Records every call and answers with ``answers[path]``, else a job."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.answers: dict[str, Any] = {}
        self.error: Exception | None = None

    def __call__(self, _url: str, **_options: Any) -> FakeApp:
        return self

    def _answer(self, method: str, path: str, body: Any = None) -> Any:
        self.calls.append((method, path, body))
        if self.error is not None:
            raise self.error
        return self.answers.get(path, _JOB)

    def get(self, path: str) -> Any:
        return self._answer("GET", path)

    def post(self, path: str, body: Any) -> Any:
        return self._answer("POST", path, body)

    def put(self, path: str, body: Any) -> Any:
        return self._answer("PUT", path, body)

    def delete(self, path: str) -> Any:
        return self._answer("DELETE", path)

    def close(self) -> None:
        pass


@pytest.fixture
def app(tmp_path, monkeypatch) -> FakeApp:
    """A shell with a migrated state, a lake another process holds and an
    app that answers."""
    from stonks.config import LakeConfig, Settings, StateConfig
    from stonks.store.state import SqliteState

    settings = Settings(
        lake=LakeConfig(path=tmp_path / "lake.duckdb"),
        state=StateConfig(path=tmp_path / "state.sqlite"),
    )
    settings.sources.eodhd.api_key = SecretStr("test")
    settings.sources.edgar.user_agent = "Test Person test@example.com"
    settings.ensure.plans["eodhd"] = "all_in_one"
    with SqliteState(settings.state.path) as state:
        state.migrate()

    def held(*_a: Any, **_k: Any) -> Any:
        raise duckdb.IOException(_HELD)

    fake = FakeApp()
    monkeypatch.setattr(lake_mod.duckdb, "connect", held)
    monkeypatch.setattr(api_client, "SchedulerApiClient", fake)
    monkeypatch.setattr(cli, "_settings", lambda: settings)
    monkeypatch.setattr(cli, "_require_config", lambda: None)
    monkeypatch.setattr(cli_common, "interactive", lambda: False)
    monkeypatch.setenv("STONKS_CLI_TOKEN", "stk_a_b")
    monkeypatch.setenv("COLUMNS", "300")
    monkeypatch.delenv("STONKS_API_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    return fake


INGEST = "/api/ingest/runs"
_WHY = "a sweep that looks for an edge in momentum"

#: command line, then what the app is asked: ``(method, path, part of the body)``
FORWARDED: list[tuple[str, list[tuple[str, str, dict[str, Any] | None]]]] = [
    (
        "ingest prices --asset-class crypto --source eodhd",
        [("POST", INGEST, {"kind": "prices", "exchange": "CC"})],
    ),
    (
        "ingest fundamentals --tickers AAPL.US",
        [("POST", INGEST, {"kind": "fundamentals", "tickers": ["AAPL.US"]})],
    ),
    (
        "ingest metadata --tickers AAPL.US,MSFT.US",
        [("POST", INGEST, {"kind": "metadata", "tickers": ["AAPL.US", "MSFT.US"]})],
    ),
    (
        "ingest intraday --tickers AAPL.US --interval 1h --since 2026-01-02",
        [("POST", INGEST, {"kind": "intraday", "interval": "1h", "since": "2026-01-02"})],
    ),
    (
        "ingest macro --countries usa --indicators ALL",
        [("POST", INGEST, {"kind": "macro", "countries": ["USA"], "indicators": ["all"]})],
    ),
    (
        "ingest tvl --chains ethereum",
        [("POST", INGEST, {"kind": "tvl", "source": "defillama", "chains": ["ethereum"]})],
    ),
    ("ingest fx --pairs EURUSD", [("POST", INGEST, {"kind": "fx", "pairs": ["EURUSD"]})]),
    ("ingest borrow --markets usa", [("POST", INGEST, {"kind": "borrow", "markets": ["usa"]})]),
    ("ingest funds --tickers SPY.US", [("POST", INGEST, {"kind": "funds"})]),
    (
        "ingest edgar --tickers AAPL.US --filers 1067983 --kinds filings,insiders,holdings,facts",
        [
            ("POST", INGEST, {"kind": "filings", "tickers": ["AAPL.US"]}),
            ("POST", INGEST, {"kind": "insiders", "tickers": ["AAPL.US"]}),
            ("POST", INGEST, {"kind": "holdings", "filers": ["1067983"]}),
            ("POST", INGEST, {"kind": "facts", "tickers": ["AAPL.US"]}),
        ],
    ),
    (
        "ingest aggregate --tickers AAPL.US --from 1h --to 4h",
        [("POST", INGEST, {"kind": "aggregate", "interval": "1h", "target_interval": "4h"})],
    ),
    (
        "ingest all-intervals --tickers AAPL.US --intraday-since 2026-01-02",
        [("POST", INGEST, {"kind": "all_intervals", "intraday_since": "2026-01-02"})],
    ),
    (
        "ingest backfill run --exchanges US --budget 10",
        [("POST", "/api/ingest/backfill/start", {"exchanges": ["US"], "budget": 10})],
    ),
    ("options ingest --underlyings AAPL.US", [("POST", INGEST, {"kind": "options"})]),
    ("audit statements", [("POST", INGEST, {"kind": "statement_audit", "tickers": []})]),
    (
        "calendars refresh --countries us --no-alerts",
        [("POST", "/api/calendars/refresh", {"countries": ["US"], "alerts": False})],
    ),
    (
        "universe create mine --tickers AAPL.US",
        [("POST", "/api/universes", {"id": "mine", "kind": "list"})],
    ),
    (
        "universe update mine --name Other",
        [
            ("GET", "/api/universes/mine", None),
            ("PUT", "/api/universes/mine", {"name": "Other", "spec": _UNIVERSE["spec"]}),
        ],
    ),
    ("universe delete mine --yes", [("DELETE", "/api/universes/mine", None)]),
    ("universe refresh mine", [("POST", "/api/universes/mine/refresh", {})]),
    (
        "universe ensure mine --start 2025-01-01 --end 2025-02-01",
        [("POST", "/api/universes/mine/ensure", {"start": "2025-01-01", "interval": "1d"})],
    ),
    (
        "universe import-index sp500 history.csv",
        [("POST", "/api/universes/index-history", {"index_id": "sp500", "format": "csv"})],
    ),
    (
        "universe delete-index-day sp500 2026-01-05 --reason wrong",
        [("DELETE", "/api/universes/index-history/sp500/2026-01-05?reason=wrong", None)],
    ),
    ("screener save cheap --spec {}", [("POST", "/api/screener/screens", {"name": "cheap"})]),
    ("screener delete scr_1", [("DELETE", "/api/screener/screens/scr_1", None)]),
    (
        'factors ranking save top --spec {"root":{"children":[{"factor":"$close"}]}}',
        [("POST", "/api/factors/rankings", {"name": "top"})],
    ),
    ("factors ranking delete rks_1", [("DELETE", "/api/factors/rankings/rks_1", None)]),
    (
        "factors ranktest rks_1 --start 2023-01-01 --end 2024-01-01 --tickers AAPL.US",
        [("POST", "/api/factors/rank-tests", {"factor": "rks_1", "universe": ["AAPL.US"]})],
    ),
    (
        "factors bench classic --start 2023-01-01 --end 2024-01-01 --tickers AAPL.US",
        [("POST", "/api/factors/bench", {"factors": "classic", "universe": ["AAPL.US"]})],
    ),
    (
        "factors ranking-model save ml --recipe recipe.json",
        [("POST", "/api/factors/ranking-models", {"name": "ml"})],
    ),
    (
        "factors ranking-model train rkm_1 --through 2025-12-31",
        [("POST", "/api/factors/ranking-models/rkm_1/train", {"through": "2025-12-31"})],
    ),
    (
        "factors ranking-model delete rkm_1",
        [("DELETE", "/api/factors/ranking-models/rkm_1", None)],
    ),
    (
        "ingest europe --tickers EX.PA --since 2022-01-01",
        [("POST", "/api/ingest/runs", {"kind": "europe", "tickers": ["EX.PA"]})],
    ),
    (
        "screener universe cheap --screen scr_1 --mode snapshot",
        [("POST", "/api/screener/universes", {"screen_id": "scr_1", "refresh": True})],
    ),
    (
        "screener alerts-run --as-of 2026-01-02",
        [("POST", "/api/screener/alerts/evaluate", {"as_of": "2026-01-02"})],
    ),
    (
        "price-alerts run --as-of 2026-01-02",
        [("POST", "/api/price-alerts/evaluate", {"as_of": "2026-01-02"})],
    ),
    ("plans run", [("POST", "/api/plans/run", {})]),
    ("lab verify run_1", [("POST", "/api/lab/verify", {"targets": ["run_1"], "alert": False})]),
    (
        "registry retrain s_1 --force",
        [("POST", "/api/model-versions/retrain", {"strategy_ids": ["s_1"], "force": True})],
    ),
    (
        "orders place --ticker AAPL.US --side buy --quantity 1 --reason test --portfolio pf_default",
        [("POST", "/api/orders/manual", {"ticker": "AAPL.US", "portfolio_id": "pf_default"})],
    ),
    (
        "orders change c1 --quantity 2 --reason test --portfolio pf_default",
        [("POST", "/api/orders/c1/change", {"quantity": 2.0})],
    ),
    (
        "orders cancel c1 --reason test --portfolio pf_default",
        [("POST", "/api/orders/c1/cancel", {"reason": "test"})],
    ),
    (
        "cash-flows record --kind deposit --amount 100 --currency eur",
        [("POST", "/api/portfolios/pf_default/cash-flows", {"amount": 100.0, "currency": "EUR"})],
    ),
    ("health --tickers AAPL.US", [("POST", "/api/health/run", {"tickers": ["AAPL.US"]})]),
    ("retention run", [("POST", "/api/ops/retention", {"dry_run": False})]),
    (
        "data quarantine release 7 --reason checked",
        [("POST", "/api/data/quarantine/7/release", {"reason": "checked"})],
    ),
    (
        "data source move AAPL.US --to yahoo --reason checked",
        [
            (
                "POST",
                "/api/source-moves",
                {"ticker": "AAPL.US", "to_source": "yahoo", "from_source": "eodhd"},
            )
        ],
    ),
    ("tick --dry-run --tickers AAPL.US", [("POST", "/api/ticks", {"dry_run": True})]),
    (
        "lab run momentum --start 2023-01-01 --end 2024-01-01 --tickers AAPL.US --seed 3",
        [("POST", "/api/lab/runs", {"universe": ["AAPL.US"], "seed": 3})],
    ),
    (
        "lab sweep --start 2023-01-01 --end 2024-01-01 --tickers AAPL.US --strategies momentum",
        [("POST", "/api/lab/sweeps", {"universe": ["AAPL.US"], "strategies": ["momentum"]})],
    ),
]


def _invoke(line: str) -> Any:
    args = line.split()
    if line.startswith("lab sweep"):
        args += ["--hypothesis", _WHY, "--premortem", "the edge is gone after costs"]
    return CliRunner().invoke(cli.app, args)


@pytest.fixture
def answers(app, tmp_path) -> FakeApp:
    (tmp_path / "recipe.json").write_text(
        '{"factors": "alpha158", "universe_id": "sp500", "first_cutoff": "2020-12-31",'
        ' "last_cutoff": "2024-12-31"}',
        encoding="utf-8",
    )
    (tmp_path / "history.csv").write_text(
        "date,ticker,action\n2024-01-02,AAPL.US,add\n", encoding="utf-8"
    )
    alerts = {"rules": 1, "checked": 1, "fired": 0, "published": 0}
    app.answers = {
        "/api/ingest/backfill/start": {"state": "running"},
        "/api/universes": _UNIVERSE,
        "/api/universes/mine": _UNIVERSE,
        "/api/universes/index-history": {"constituents": 1, "changes": 0},
        "/api/screener/screens": {"id": "scr_1", "name": "cheap"},
        "/api/factors/rankings": {"id": "rks_1", "name": "top", "factor_count": 1},
        "/api/factors/ranking-models": {"id": "rkm_1", "name": "ml", "untrained": 1},
        "/api/screener/universes": {"universe": _UNIVERSE, "warnings": [], "refresh_job": _JOB},
        "/api/price-alerts/evaluate": alerts,
        "/api/plans/run": dict.fromkeys(
            ("plans", "worked", "skipped", "missed", "waiting", "failed"), 0
        ),
        "/api/orders/manual": _ORDER,
        "/api/orders/c1/change": _ORDER,
        "/api/orders/c1/cancel": {"cancelled": True, "client_id": "c1", "status": "cancelled"},
        "/api/portfolios/pf_default/cash-flows": {
            "kind": "deposit",
            "amount": 110.0,
            "currency": "USD",
            "flow_date": "2026-01-02",
        },
        "/api/health/run": {
            "healthy": True,
            "checks": [{"name": "freshness", "ok": True, "detail": "fresh"}],
        },
        "/api/ops/retention": {"rules": [{"rule": "r", "status": "done", "counts": {"rows": 1}}]},
        "/api/source-moves": {"status": "active", "detail": "60 sessions agree"},
        "/api/data/quarantine/7/release": {
            "ticker": "AAPL.US",
            "timestamp": "2026-01-02",
            "interval": "1d",
        },
    }
    return app


@pytest.mark.parametrize(("line", "asked"), FORWARDED, ids=[line for line, _ in FORWARDED])
def test_the_app_does_the_write(answers, line, asked):
    result = _invoke(line)
    assert result.exit_code == 0, result.output
    assert "the app holds the lake" in result.output
    assert [(m, p) for m, p, _ in answers.calls] == [(m, p) for m, p, _ in asked]
    for (_, _, body), (_, _, part) in zip(answers.calls, asked, strict=True):
        if part is not None:
            assert {k: body[k] for k in part} == part


def test_the_reason_typed_at_the_shell_goes_along(answers):
    """REQ-QUAL-LIFT-2."""
    from stonks.cli_common import NO_REASON

    for line in (
        "ingest --reason gap prices --tickers AAPL.US",
        "ingest prices --tickers AAPL.US",
        "retention run --reason tidy",
    ):
        assert _invoke(line).exit_code == 0
    assert [body["reason"] for _, _, body in answers.calls] == ["gap", NO_REASON, "tidy"]


def _flatten(routes: Any) -> list[APIRoute]:
    out: list[APIRoute] = []
    for r in routes:
        if isinstance(r, APIRoute):
            out.append(r)
        elif hasattr(r, "original_router"):
            out += _flatten(r.original_router.routes)
    return out


@pytest.fixture(scope="module")
def routes() -> list[APIRoute]:
    from stonks.api.routers import API_ROUTERS

    return [route for router in API_ROUTERS for route in _flatten(router.routes)]


def _refused(routes: list[APIRoute], method: str, path: str, body: Any) -> str | None:
    """Why the app's own route would not take this request, or None."""
    path = path.partition("?")[0]
    for route in routes:
        if method not in route.methods or not route.path_regex.match(path):
            continue
        if route.body_field is None:
            return None
        _, errors = route.body_field.validate(body, {}, loc=("body",))
        return str(errors) if errors else None
    return "no such route"


@pytest.mark.parametrize("line", [line for line, _ in FORWARDED])
def test_the_app_accepts_what_is_sent(answers, routes, line):
    """The fake app takes anything. The real routes do not, so each body is
    checked against the model of the route it goes to (review 131)."""
    _invoke(line)
    assert answers.calls
    for method, path, body in answers.calls:
        assert _refused(routes, method, path, body) is None, f"{method} {path}: {body}"


def test_a_forwarded_backfill_says_why_and_drops_no_option(answers):
    from stonks.cli_common import NO_REASON

    assert _invoke("ingest --reason gap backfill run --budget 10").exit_code == 0
    assert _invoke("ingest backfill run").exit_code == 0
    assert [body["reason"] for _, _, body in answers.calls] == ["gap", NO_REASON]
    for option in ("--until-budget", "--max-calls 5"):
        refused = _invoke(f"ingest backfill run {option}")
        assert refused.exit_code == 3, refused.output
        assert option.split()[0] in refused.output
    assert len(answers.calls) == 2


def test_a_backfill_preview_asks_the_app_that_holds_the_lake(app):
    """It only reads, but the lake is the app's while it runs."""
    path = "/api/ingest/backfill/preview?phase=insider_lines"
    app.answers[path] = {
        "phase": "insider_lines",
        "units": 2,
        "rows": 1500,
        "requests": 900,
        "hours": 0.1,
    }
    result = _invoke("ingest backfill preview")
    assert result.exit_code == 0, result.output
    assert app.calls == [("GET", path, None)]
    assert "1,500 stored rows of 2 tickers" in result.output


def test_pinned_lab_params_go_along(app):
    args = [
        "lab",
        "run",
        "momentum",
        "--start",
        "2023-01-01",
        "--end",
        "2024-01-01",
        "--tickers",
        "AAPL.US",
        "--params",
    ]
    result = CliRunner().invoke(cli.app, [*args, '{"lookback_days": 50}'])
    assert result.exit_code == 0, result.output
    assert app.calls[0][2]["strategy"]["params"] == {"lookback_days": 50}


def test_the_day_of_the_options_strategies_runs_in_the_app(app):
    """With no strategy there is no lake to open, so this one starts one."""
    from stonks.accounts.portfolios import PortfolioRepository
    from stonks.accounts.scope import Scope
    from stonks.accounts.users import UserRepository
    from stonks.options.live.strategy_runs import start_run
    from stonks.store.state import SqliteState

    with SqliteState(cli._settings().state.path) as state:
        tess = UserRepository(state).create(display_name="Tess", role="trader", actor="test")
        scope = Scope(user_id=tess.id, role="trader")
        book = PortfolioRepository(state).create(scope, name="Paper", initial_cash=1_000.0)
        start_run(state, book.id, "vertical_spread", {}, ["AAPL.US"], actor=scope.actor)
    day = {"strategy": "vertical_spread", "status": "ok", "filled": 0, "tickets": 2}
    app.answers["/api/options/runs/evaluate"] = {"skipped": False, "detail": {"osr_1": day}}
    result = _invoke("options paper-day --as-of 2026-01-02")
    assert result.exit_code == 0, result.output
    assert app.calls == [("POST", "/api/options/runs/evaluate", {"as_of": "2026-01-02"})]
    assert "vertical_spread: ok, 0 filled, 2 new" in result.output


def test_paper_futures_go_through_the_running_app(app, tmp_path):
    """REQ-LEAD-FUT-4: contracts, prices, positions and the roll need the lake."""
    contracts = tmp_path / "contracts.csv"
    contracts.write_text("symbol,root\nMESH27,MES\n", encoding="utf-8")
    prices = tmp_path / "prices.csv"
    prices.write_text("symbol,day,close\nMESH27,2026-12-28,6900\n", encoding="utf-8")
    book = "/api/futures/books/pf_default/position"
    app.answers = {
        "/api/futures/contracts": {"stored": 1},
        "/api/futures/prices": {"stored": 1},
        book: {"positions": [{"symbol": "MESH27", "quantity": 1}]},
        "/api/futures/run": {
            "as_of": "2026-12-28", "books": 1, "rolled": 1, "closed": 0, "failed": 0, "broken": 0,
        },
    }  # fmt: skip
    for args in (
        ["import-contracts", str(contracts)],
        ["import-prices", str(prices)],
        ["hold", "MESH27", "--weight", "0.5", "--portfolio", "pf_default"],
        ["run", "--as-of", "2026-12-28"],
    ):
        result = CliRunner().invoke(cli.app, ["futures", *args])
        assert result.exit_code == 0, result.output
    assert app.calls == [
        ("POST", "/api/futures/contracts", {"contracts": [{"symbol": "MESH27", "root": "MES"}]}),
        ("POST", "/api/futures/prices",
         {"prices": [{"symbol": "MESH27", "day": "2026-12-28", "close": "6900"}]}),
        ("PUT", book, {"symbol": "MESH27", "weight": 0.5}),
        ("POST", "/api/futures/run", {"as_of": "2026-12-28"}),
    ]  # fmt: skip


def test_a_futures_book_opens_and_shows_next_to_the_running_app(app):
    """Both only need the state database."""
    opened = _invoke("futures open --portfolio pf_default --cash 100000")
    assert opened.exit_code == 0, opened.output
    shown = _invoke("futures show --portfolio pf_default")
    assert shown.exit_code == 0, shown.output
    assert "100,000.00" in shown.output
    assert app.calls == []


# ---- every command is in one of these groups -------------------------------------------

#: Read the lake, or only print. While the app holds it they end with one
#: sentence and exit code 3: the console and the API show the same thing.
READS = {
    "audit filed-facts", "audit filing-review draw", "audit filing-review score", "audit sample-check",
    "audit source-compare", "calendars earnings-check", "calendars news", "calendars show",
    "data quarantine list",
    "db info", "factors bench", "factors check", "factors dataset", "factors list",
    "factors rank-gap", "factors ranking explain", "factors ranking-model list",
    "factors ranking-model show", "factors ranking list", "factors ranking scores", "factors ranking show",
    "factors ranking versions",
    "factors ranktest", "factors ranktest-verify", "factors show", "factors sources",
    "factors tearsheet",
    "factors values", "futures contracts", "ingest exchanges",
    "lab forecasters", "lab ic",
    "lab importance", "lab objectives", "lab tuners", "live preview", "options backtest",
    "options chain", "options covered-calls", "options iv-history", "options strategies",
    "options stress",
    "options surface", "orders list", "orders preview", "plan preview", "pnl",
    "report", "retention show", "studio tradingview", "screener list", "screener metrics", "screener run", "tax dividends",
    "tax gains", "tax lots", "tax pack", "tca calibrate", "tca intraday", "universe coverage",
    "universe history", "universe list", "universe listed", "universe members", "universe show",
    "registry swap-check", "registry calibration", "ops away",
}  # fmt: skip
#: Write the state database only, which takes many writers, so they work
#: next to the running app.
STATE_ONLY_GROUPS = {
    "algos", "halts", "imports", "journal", "live", "plans", "price-alerts", "reconcile", "registry",
    "screener", "settings", "starter", "tca", "tax", "telegram", "tickets", "users", "cash-flows",
    "golive", "assistant", "backup", "schedule", "ingest backfill", "security", "record",
    "ideas", "options runs", "options paper-start", "options paper-stop",
    "data source list", "data source decide",
    # a folder of files, and the volumes for a guess when the lake is free
    "raw-trades",
    # paper futures: these two need the state database only
    "futures open", "futures show",
}  # fmt: skip
#: The lake work of these is the running app's own, so there is nothing to
#: send: it migrates at start and fills the benchmarks after every run.
APPS_OWN = {"db init", "tca refresh"}
#: Talk to the running app by their own client (:mod:`stonks.cli_ops`,
#: :mod:`stonks.cli_chat`).
ASK_THE_APP = {"ops restart", "ops drain", "ops cancel", "ops status", "chat", "ask"}
SERVERS = {"serve", "mcp"}


def _commands(command: Any, path: tuple[str, ...] = ()) -> list[str]:
    children = getattr(command, "commands", None)
    if children is None:
        return [" ".join(path)]
    return [c for name, child in children.items() for c in _commands(child, (*path, name))]


def test_every_command_is_classified():
    """A new command that writes the lake needs a way through the app."""
    forwarded = {
        "plan confirm",
        "options paper-day",
        "futures import-contracts",
        "futures import-prices",
        "futures hold",
        "futures run",
    }
    names = set(_commands(typer.main.get_command(cli.app)))
    for line, _ in FORWARDED:
        forwarded |= {name for name in names if line.startswith(f"{name} ") or line == name}
    known = forwarded | READS | APPS_OWN | ASK_THE_APP | SERVERS
    assert known - SERVERS <= names
    unknown = {
        name
        for name in names - known
        if not any(name == g or name.startswith(f"{g} ") for g in STATE_ONLY_GROUPS)
    }
    assert unknown == set()


@pytest.mark.parametrize(
    "line", ["tca refresh", "db info", "universe list", "universe coverage sp500"]
)
def test_the_rest_end_with_one_sentence(app, monkeypatch, capsys, line):
    monkeypatch.setattr("sys.argv", ["stonks", *line.split()])
    with pytest.raises(SystemExit) as code:
        cli.main()
    assert code.value.code == 3
    out = capsys.readouterr().err
    assert "running app" in out and "Traceback" not in out
    assert app.calls == []


# ---- refusals ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "universe refresh mine --as-of 2026-01-02",
        "options ingest --underlyings AAPL.US --strike-band 0.5",
        "ingest backfill run --max-calls 5",
        "lab verify run_1 --json",
        "health --notify",
        "lab run momentum --start 2023-01-01 --end 2024-01-01 --tickers AAPL.US --workers 2",
        "screener save cheap --spec {} --user u_owner",
    ],
)
def test_an_option_the_app_cannot_take_is_refused_not_dropped(answers, line):
    result = _invoke(line)
    assert result.exit_code == 3, result.output
    assert answers.calls == []


@pytest.mark.parametrize(
    ("error", "code", "text"),
    [
        (SchedulerApiError("Forbidden (403)", status=403), 2, "refused"),
        (SchedulerApiUnavailableError("not reachable"), 3, "before you try again"),
    ],
    ids=["refused", "no-answer"],
)
def test_the_apps_answer_is_one_sentence(app, error, code, text):
    app.error = error
    result = _invoke("ingest funds --tickers SPY.US")
    assert result.exit_code == code
    assert text in result.output and "Traceback" not in result.output


def test_an_unhealthy_app_is_exit_1(app):
    app.answers["/api/health/run"] = {
        "healthy": False,
        "checks": [{"name": "freshness", "ok": False, "detail": "stale"}],
    }
    result = _invoke("health")
    assert result.exit_code == 1
    assert "stale" in result.output


# ---- plan confirm: preview, question, tickets -------------------------------------------

_CONFIRM = "plan confirm --portfolio pf_default --reason rebalance --targets AAPL.US=0.5"


@pytest.fixture
def plan(app, monkeypatch) -> FakeApp:
    from types import SimpleNamespace

    from stonks import cli_execution
    from stonks.app import planner

    view = SimpleNamespace(lines=[SimpleNamespace(side="buy")])
    monkeypatch.setattr(
        planner, "RebalancePlanView", SimpleNamespace(model_validate=lambda _body: view)
    )
    monkeypatch.setattr(cli_execution, "_print_plan", lambda _plan: None)
    app.answers = {
        "/api/planner/plan": _PLAN,
        "/api/planner/confirm": {"written": 1, "key": "k", "ticket_ids": ["tkt_1"]},
    }
    return app


def test_a_plan_is_previewed_then_confirmed_in_the_app(plan):
    result = _invoke(f"{_CONFIRM} --yes")
    assert result.exit_code == 0, result.output
    assert [p for _, p, _ in plan.calls] == ["/api/planner/plan", "/api/planner/confirm"]
    assert plan.calls[1][2]["reason"] == "rebalance"
    assert "tkt_1" in result.output


def test_a_plan_with_nobody_to_ask_writes_nothing(plan):
    result = _invoke(_CONFIRM)
    assert result.exit_code == 2
    assert [p for _, p, _ in plan.calls] == ["/api/planner/plan"]
