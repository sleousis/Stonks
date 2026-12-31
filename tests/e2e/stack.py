"""A seeded Stonks stack for end-to-end tests: stores, data, people, server.

``build_stack(root)`` lays out a throwaway install under ``root``:

- ``config/default.toml``: paths inside ``root``, the built console, one
  worker for lab runs, the simulated broker;
- ``data/``: both stores migrated, canned bars ingested through the ingest
  pipeline (a split, a dividend, a benchmark and a crypto ticker), four
  active buy-and-hold strategies (one per tradable equity, so a tick limited
  to one ticker always has one order to place) and one shadow strategy per viewport;
- people: the bootstrap admin and a trader, both enrolled with known TOTP
  secrets, and a trader portfolio with its own snapshot.

``start_server(stack)`` runs ``stonks serve`` (through :mod:`tests.e2e.serve`,
which swaps every data source for the canned one) on a free localhost port
and waits for ``/api/health``.

Run it by hand to click around the seeded console::

    uv run python -m tests.e2e.stack --root .e2e-stack
"""

from __future__ import annotations

import argparse
import http.client
import os
import re
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pandas as pd
import pyotp

from stonks.accounts.default_book import ensure_default_subscription
from stonks.accounts.models import DEFAULT_OWNER_ID, DEFAULT_PORTFOLIO_ID
from stonks.accounts.portfolios import PortfolioRepository
from stonks.accounts.scope import Scope
from stonks.accounts.users import UserRepository
from stonks.auth.passwords import PasswordHasher
from stonks.core.protocols import SurvivalReport
from stonks.ingest.pipeline import IngestPipeline
from stonks.options.ingest import ingest_option_quotes
from stonks.options.synthetic import SyntheticChainSpec, SyntheticOptionSource
from stonks.registry.store import StrategyRegistry
from stonks.security.crypto import SecretBox, generate_key
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from stonks.strategies.examples.buy_and_hold import BuyAndHold
from tests.e2e.fake_market import (
    BENCHMARK,
    CRYPTO,
    EQUITIES,
    TICKERS,
    CannedDataSource,
    build_market,
    last_business_day,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DIST = REPO_ROOT / "web" / "dist"

ADMIN_EMAIL = "admin@e2e.test"
TRADER_EMAIL = "trader@e2e.test"
PASSWORD = "correct horse battery staple"
# Fixed so a failing run can be replayed in an authenticator app.
ADMIN_TOTP = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
TRADER_TOTP = "KRSXG5CTMVRXEZLUKRSXG5CTMVRXEZLU"

# One shadow strategy per viewport, so each promote journey starts in shadow.
SHADOW_IDS = {"desktop": "bah_shadow_desktop", "phone": "bah_shadow_phone"}
ACTIVE_IDS = {t: f"bah_{t.split('.')[0].lower()}" for t in (*EQUITIES, CRYPTO)}
TRADER_PORTFOLIO_NAME = "Trader paper book"
TRADER_CASH = 4321.0
ADMIN_CASH = 10000.0


# Cheap argon2 parameters: the server reads them from each stored hash.
_HASHER = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1)


@dataclass
class Person:
    email: str
    password: str
    totp_secret: str
    user_id: str
    role: str
    #: The last TOTP step the server accepted for this person (never reused).
    last_step: int = -1

    def code(self) -> str:
        """A fresh code for a step the server has not seen, waiting for the
        next 30 s step when both usable ones are spent."""
        totp = pyotp.TOTP(self.totp_secret)
        while True:
            now = datetime.now(UTC)
            current = totp.timecode(now)
            step = max(current, self.last_step + 1)
            if step <= current + 1:
                self.last_step = step
                return totp.generate_otp(step)
            time.sleep(1.0)


@dataclass
class Stack:
    root: Path
    data_dir: Path
    config_path: Path
    env: dict[str, str]
    admin: Person
    trader: Person
    market_end: date
    trader_portfolio: str
    base_url: str = ""
    process: subprocess.Popen | None = None
    log_path: Path | None = None
    _tick_days: list[date] = field(default_factory=list)

    def add_person(
        self, role: str, email: str, display_name: str, *, notices: bool = True
    ) -> Person:
        """A person with a password and no second factor yet (first sign-in).
        Without ``notices`` they still have the terms to accept."""
        with SqliteState(self.data_dir / "state.sqlite") as state:
            user = UserRepository(state).create(
                display_name=display_name, role=role, actor="test:e2e", email=email
            )
            state.execute(
                "UPDATE users SET password_hash = ?, password_changed_at = ? WHERE id = ?",
                [_HASHER.hash(PASSWORD), datetime.now(UTC).isoformat(), user.id],
            )
            if notices:
                accept_notices(state, user.id)
        return Person(email, PASSWORD, "", user.id, role)

    def notify(self, person: Person, title: str, body: str, category: str = "signal") -> str:
        """Publish one notification to ``person``'s feed, as the tick would."""
        from stonks.notify.events import Audience, Event
        from stonks.notify.router import NotificationRouter

        with SqliteState(self.data_dir / "state.sqlite") as state:
            result = NotificationRouter(state, {}).publish(
                Event(
                    category=category,  # type: ignore[arg-type]
                    title=title,
                    body=body,
                    audience=Audience.users(person.user_id),
                    deep_link="/strategies",
                )
            )
        return result.notification_ids[0]

    def email_link(self, to: str, purpose: str = "verify") -> str:
        """The token of the newest queued account email to ``to`` (the part
        after ``#t=``), opened with the stack's own keys."""
        with SqliteState(self.data_dir / "state.sqlite") as state:
            rows = state.sql(
                "SELECT body_sealed FROM account_emails WHERE to_address = ? AND purpose = ?"
                " ORDER BY id DESC LIMIT 1",
                [to.lower(), purpose],
            )
        if not rows:
            raise AssertionError(f"no {purpose} email queued for {to}")
        body = SecretBox.from_env(self.env).open(rows[0]["body_sealed"], aad="account_emails.body")
        match = re.search(r"#t=([A-Za-z0-9_\-.~]+)", body.decode("utf-8"))
        if match is None:
            raise AssertionError(f"no link in the {purpose} email to {to}")
        return match.group(1)

    def set_setting(self, key: str, value: object) -> None:
        """A console override, as an admin saves it; the server re-reads
        overrides every 2 s."""
        from stonks.config_overrides.store import OverrideStore

        with SqliteState(self.data_dir / "state.sqlite") as state:
            OverrideStore(state).set(key, value, actor="test:e2e", reason="e2e journey")

    def clear_setting(self, key: str) -> None:
        with SqliteState(self.data_dir / "state.sqlite") as state:
            state.execute("DELETE FROM settings_overrides WHERE key = ?", [key])

    def next_tick_date(self) -> date:
        """Increasing business days: a real tick may not go behind the last
        one, so each tick in the suite takes the next date."""
        return self._tick_days.pop(0)


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _config_text(data_dir: Path, dist: Path, scheduler: str = "", lockbox_months: int = 0) -> str:
    def p(path: Path) -> str:
        return path.as_posix()

    universe = ", ".join(f'"{t}"' for t in TICKERS)
    return f"""
[lake]
path = "{p(data_dir / "lake.duckdb")}"

[state]
path = "{p(data_dir / "state.sqlite")}"

[registry]
artifacts_dir = "{p(data_dir / "artifacts")}"

[logging]
level = "WARNING"

[production]
universe = [{universe}]
initial_cash = 10000.0

[lab]
benchmark = "{BENCHMARK}"

[lab.parallel]
max_workers = 1

# The journeys run the lab on the last weeks of synthetic bars, which the
# lockbox (REQ-LAB-DATA-12) would keep back. Its own journeys turn it on.
[lab.lockbox]
months = {lockbox_months}

[brokers]
kind = "simulated"

# Real-time prices need a vendor key. Without one the admin would get the notice
# that prices are end of day in every journey.
[streaming]
enabled = false

[engine]
enabled = false

[backup]
dir = "{p(data_dir.parent / "backups")}"

[notify]
backends = ["log", "store"]

[api]
ui_dist = "{p(dist)}"
max_concurrent_jobs = 2

[scheduler]
catch_up = "none"
{scheduler}
# On, but served by tests.e2e.fake_assistant: nothing listens at this address.
# A loopback address, so the remote model check (CHAT-PRIV-1) lets chats run,
# and provider openai, so no turn waits for an Ollama probe.
[assistant]
base_url = "http://127.0.0.1:9/v1"
provider = "openai"
model = "e2e-keyword"

[assistant.slot]
mode = "off"                      # nothing to load: the fake answers at once
""".lstrip()


def _seed_market(data_dir: Path, market_end: date) -> None:
    market = build_market(market_end)
    source = CannedDataSource(market)
    lake = DuckDBLake(data_dir / "lake.duckdb")
    try:
        lake.migrate()
        pipeline = IngestPipeline(source, lake)
        pipeline.run_metadata(list(TICKERS))
        pipeline.run_prices(list(TICKERS), until=market_end)
        _seed_options(lake, market)
        _seed_reports(lake, market)
    finally:
        lake.close()


def _seed_reports(lake: DuckDBLake, market) -> None:
    """Two and a half years of quarterly reports, each filed 40 days after
    its quarter. AAA has a report before its first bar. BBB files its first
    ones half a year in, so its figures start later than its prices. CCC has
    none."""
    for ticker, skip in (("AAA.US", 0), ("BBB.US", 6)):
        shares = 1_000_000.0
        price = float(market.bars[ticker][0].close)
        first = market.start - timedelta(days=430)
        ends = [d.date() for d in pd.date_range(first, market.end, freq="QE")][skip:]
        rows = []
        for i, end in enumerate(ends):
            earned = price * shares * 0.015 * (1 + 0.08 * i)  # about 6% of the price a year
            rows.append(
                {
                    "ticker": ticker,
                    "period_end": end,
                    "frequency": "Q",
                    "filing_date": end + timedelta(days=40),
                    "revenue": earned * 8,
                    "gross_profit": earned * 3,
                    "net_income": earned,
                    "free_cash_flow": earned * 0.8,
                    "total_assets": earned * 60,
                    "total_liabilities": earned * 25,
                    "total_stockholder_equity": earned * 35,
                    "common_stock_shares_outstanding": shares,
                }
            )
        key = ["ticker", "period_end", "frequency", "filing_date"]
        frame = pd.DataFrame(rows)
        lake.upsert_income_statement(frame[[*key, "revenue", "gross_profit", "net_income"]])
        lake.upsert_cash_flow_statement(frame[[*key, "free_cash_flow"]])
        balance = ["total_assets", "total_liabilities", "total_stockholder_equity"]
        lake.upsert_balance_sheet(frame[[*key, *balance, "common_stock_shares_outstanding"]])


#: The underlying with stored option chains (roadmap 17.6), and for how long.
OPTIONS_UNDERLYING = "AAA.US"
OPTION_DAYS = 60


def _seed_options(lake: DuckDBLake, market) -> None:
    """Generated end-of-day chains for the last ``OPTION_DAYS`` of AAA.US,
    on a fixed strike grid so contracts stay listed from day to day."""
    bars = market.bars[OPTIONS_UNDERLYING][-OPTION_DAYS:]
    closes = {b.date: float(b.close) for b in bars}
    lo, hi = min(closes.values()) * 0.7, max(closes.values()) * 1.3
    strikes = [float(k) for k in range(int(lo // 5) * 5, int(hi) + 5, 5)]
    source = SyntheticOptionSource(
        {OPTIONS_UNDERLYING: closes},
        SyntheticChainSpec(horizon_days=70),
        fixed_strikes={OPTIONS_UNDERLYING: strikes},
    )
    ingest_option_quotes(source, lake, [OPTIONS_UNDERLYING])


def _seal_totp(box: SecretBox, user_id: str, secret: str) -> str:
    # Same associated data as AuthService, so the server can open it.
    return box.seal(secret.encode(), aad=f"users.totp_secret:{user_id}").token


def accept_notices(state: SqliteState, user_id: str) -> None:
    """Record the current Terms, Privacy and Risk notices as accepted, as
    a person does once (open sign-up, 5.8), so sign-in lands on the app
    rather than the consent step."""
    from stonks.accounts.consents import ConsentService
    from stonks.signup.settings import SignupSettings

    s = SignupSettings()
    versions = {"terms": s.terms_version, "privacy": s.privacy_version, "risk": s.risk_version}
    ConsentService(state).accept(user_id, list(versions), versions, actor="test:e2e")


def _seen_the_studio(state: SqliteState, user_id: str) -> None:
    """The seeded people have used the Studio before, so /studio opens their
    list. A journey that wants a first visit adds a new person."""
    from stonks.app.studio import STUDIO_FIRST_VISIT_STEP

    state.execute(
        "INSERT INTO onboarding_steps (user_id, step, state, updated_at) VALUES (?, ?, 'done', ?)",
        [user_id, STUDIO_FIRST_VISIT_STEP, datetime.now(UTC).isoformat()],
    )


def _seed_people(state: SqliteState, box: SecretBox) -> tuple[Person, Person, str]:
    hasher = _HASHER
    users = UserRepository(state)
    trader_user = users.create(
        display_name="Tess Trader", role="trader", actor="test:e2e", email=TRADER_EMAIL
    )
    now = datetime.now(UTC).isoformat()
    for user_id, email, secret in (
        (DEFAULT_OWNER_ID, ADMIN_EMAIL, ADMIN_TOTP),
        (trader_user.id, TRADER_EMAIL, TRADER_TOTP),
    ):
        state.execute(
            "UPDATE users SET email = ?, password_hash = ?, password_changed_at = ?,"
            " totp_secret_enc = ?, mfa_enrolled_at = ? WHERE id = ?",
            [email, hasher.hash(PASSWORD), now, _seal_totp(box, user_id, secret), now, user_id],
        )
    state.execute("UPDATE users SET display_name = 'Ada Admin' WHERE id = ?", [DEFAULT_OWNER_ID])
    for user_id in (DEFAULT_OWNER_ID, trader_user.id):
        accept_notices(state, user_id)
        _seen_the_studio(state, user_id)

    portfolio = PortfolioRepository(state).create(
        Scope.for_user(trader_user), name=TRADER_PORTFOLIO_NAME, initial_cash=TRADER_CASH
    )
    admin = Person(ADMIN_EMAIL, PASSWORD, ADMIN_TOTP, DEFAULT_OWNER_ID, "admin")
    trader = Person(TRADER_EMAIL, PASSWORD, TRADER_TOTP, trader_user.id, "trader")
    return admin, trader, portfolio.id


def _seed_snapshot(
    state: SqliteState, label: str, portfolio_id: str, as_of: date, cash: float
) -> None:
    """A starting snapshot (cash only), so each book has a value before any tick.

    The run's id holds ``label`` and never the portfolio, like a real run's
    id: everyone can list the runs, and the privacy journeys look for a
    portfolio id in every answer."""
    tick_id = f"tick-e2e-seed-{label}"
    state.execute(
        "INSERT INTO tick_runs (id, started_at, finished_at, status) VALUES (?, ?, ?, 'ok')",
        [tick_id, f"{as_of}T21:00:00+00:00", f"{as_of}T21:01:00+00:00"],
    )
    state.execute(
        "INSERT INTO portfolio_snapshots (tick_id, portfolio_id, as_of, taken_at, cash,"
        " positions_json, total_value) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [tick_id, portfolio_id, as_of.isoformat(), f"{as_of}T21:00:00+00:00", cash, "{}", cash],
    )


def _seed_strategies(state: SqliteState, artifacts: Path) -> None:
    registry = StrategyRegistry(state=state, artifacts_dir=artifacts)
    report = SurvivalReport(test_id="oos", passed=True, metrics={"sharpe_oos": 1.2})
    for ticker, sid in ACTIVE_IDS.items():
        registry.register(BuyAndHold({"ticker": ticker, "allocation": 0.2}), [report], sid)
        registry.set_status(
            sid, "active", actor="test:e2e", reason="seeded for the e2e stack", override=True
        )
        # like a promotion: the default book follows every active strategy
        ensure_default_subscription(state, sid)
    # Registered strategies start in shadow: the go-live gate refuses it.
    for sid in SHADOW_IDS.values():
        registry.register(BuyAndHold({"ticker": "CCC.US", "allocation": 0.5}), [report], sid)


def build_stack(
    root: Path,
    *,
    dist: Path = DEFAULT_DIST,
    market_end: date | None = None,
    seed_market: bool = True,
    seed_strategies: bool = True,
    env: dict[str, str | None] | None = None,
    scheduler: str = "",
    lockbox_months: int = 0,
) -> Stack:
    """The seeded install. ``seed_strategies=False`` leaves the catalog
    empty (no approved strategy, so the default book follows nothing);
    ``seed_market=False`` leaves the lake empty, as on a fresh install;
    ``env`` adds to the server's environment or, with ``None``, drops a
    name; ``scheduler`` is extra ``[scheduler]`` lines; ``lockbox_months``
    turns the lockbox on (off by default, REQ-LAB-DATA-12)."""
    root = Path(root).resolve()
    data_dir = root / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (root / "config").mkdir(exist_ok=True)
    config_path = root / "config" / "default.toml"
    config_path.write_text(
        _config_text(data_dir, Path(dist).resolve(), scheduler, lockbox_months), encoding="utf-8"
    )

    market_end = market_end or last_business_day(datetime.now(UTC).date())
    server_env: dict[str, str] = {
        "STONKS_SECRET_KEYS": f"e2e:{generate_key()}",
        # The server loads a developer's .env with override off: naming the
        # data folder here keeps a STONKS_DATA_DIR in that file from pointing
        # the journeys at a real lake.
        "STONKS_DATA_DIR": str(data_dir),
        "STONKS_AUTH_COOKIE_SECURE": "false",
        # `fake_trading` is the one a journey connects as a broker that takes orders.
        "STONKS_CONNECTIONS_ENABLED_PROVIDERS": "fake,fake_trading",
        "STONKS_E2E_MARKET_END": market_end.isoformat(),
        "STONKS_LOG_LEVEL": "WARNING",
        # A second factor counts as fresh for 15 s only, so the kill switch
        # journey sees the step-up prompt without waiting ten minutes.
        "STONKS_AUTH_STEP_UP_MINUTES": "0.25",
        # Every journey signs in from 127.0.0.1, and several refuse a wrong
        # password or code on purpose. The per-IP limit of 5 would lock out
        # later journeys on the same stack; the limit itself has unit tests.
        "STONKS_AUTH_MAX_FAILURES": "100",
        # One signed-in context walks every page in a burst (the axe sweep),
        # well past 600 requests a minute; the ceiling itself has its own
        # tests (tests/integration/app/test_api_hardening.py).
        "STONKS_API_RATE_CEILING_PER_MINUTE": "0",
        # Account emails count as available and stay queued for the sign-up
        # journeys to read (tests/e2e/serve.py); no SMTP server is asked.
        "STONKS_E2E_MAIL": "1",
    }
    for name, value in (env or {}).items():
        if value is None:
            server_env.pop(name, None)
        else:
            server_env[name] = value
    box = SecretBox.from_env(server_env)

    if seed_market:
        _seed_market(data_dir, market_end)
    else:
        with DuckDBLake(data_dir / "lake.duckdb") as lake:
            lake.migrate()
    with SqliteState(data_dir / "state.sqlite") as state:
        state.migrate()
        admin, trader, trader_pf = _seed_people(state, box)
        _seed_snapshot(state, "trader", trader_pf, market_end - timedelta(days=25), TRADER_CASH)
        _seed_snapshot(
            state, "default", DEFAULT_PORTFOLIO_ID, market_end - timedelta(days=25), ADMIN_CASH
        )
        if seed_strategies:
            _seed_strategies(state, data_dir / "artifacts")

    days = [market_end - timedelta(days=i) for i in range(20)]
    tick_days = sorted(d for d in days if d.weekday() < 5)[-8:]
    return Stack(
        root=root,
        data_dir=data_dir,
        config_path=config_path,
        env=server_env,
        admin=admin,
        trader=trader,
        market_end=market_end,
        trader_portfolio=trader_pf,
        _tick_days=tick_days,
    )


def _server_env(stack: Stack) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("STONKS_", "ALPACA_")) and k != "EODHD_API_KEY"
    }
    env.update(stack.env)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(REPO_ROOT), env.get("PYTHONPATH")]))
    env["PYTHONUNBUFFERED"] = "1"
    return env


def start_server(stack: Stack, *, port: int | None = None, timeout: float = 60.0) -> Stack:
    """Start ``stonks serve`` and wait for ``/api/health``. With no ``port``
    it picks a free one, and picks again if the server could not bind it:
    parallel xdist workers each pick a port, and two picks can race."""
    attempts = 1 if port is not None else 3
    for attempt in range(attempts):
        try:
            return _start_server_once(stack, port or free_port(), timeout)
        except _PortTaken:
            if attempt == attempts - 1:
                raise
    raise AssertionError("unreachable")


class _PortTaken(RuntimeError):
    pass


def _start_server_once(stack: Stack, port: int, timeout: float) -> Stack:
    stack.log_path = stack.root / "server.log"
    log = open(stack.log_path, "wb")  # noqa: SIM115 - closed with the process
    stack.process = subprocess.Popen(
        [sys.executable, "-m", "tests.e2e.serve", "--port", str(port)],
        cwd=stack.root,
        env=_server_env(stack),
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    stack.base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if stack.process.poll() is not None:
            log.close()
            text = stack.log_path.read_text(errors="replace")
            if "address already in use" in text.lower() or "10048" in text:
                raise _PortTaken(f"port {port} taken:\n{text}")
            raise RuntimeError(f"server exited early:\n{text}")
        try:
            with urllib.request.urlopen(f"{stack.base_url}/api/health", timeout=2) as resp:
                if resp.status == 200:
                    return stack
        # HTTPException: on loopback a connection to a port nobody listens on
        # yet can reach itself and read its own request back.
        except (OSError, http.client.HTTPException):
            time.sleep(0.25)
    stop_server(stack)
    raise RuntimeError("server did not answer /api/health in time")


#: How often :func:`scheduler_alive` checks in: well inside the time after
#: which Stonks calls a scheduler stopped.
HEARTBEAT_SECONDS = 10.0


@contextmanager
def scheduler_alive(stack: Stack) -> Iterator[None]:
    """A scheduler that keeps checking in, as on a healthy server. The stack
    runs none, so every page says that a part of Stonks is down. Only its row
    in this throwaway state file is written: no job runs."""

    def check_in() -> None:
        now = datetime.now(UTC).isoformat()
        with closing(sqlite3.connect(stack.data_dir / "state.sqlite", timeout=20)) as db, db:
            db.execute(
                "INSERT INTO scheduler_instances (id, host, pid, started_at, heartbeat_at)"
                " VALUES ('e2e', 'e2e', 0, ?, ?)"
                " ON CONFLICT (id) DO UPDATE SET heartbeat_at = excluded.heartbeat_at",
                (now, now),
            )

    done = threading.Event()

    def beat() -> None:
        while not done.wait(HEARTBEAT_SECONDS):
            check_in()

    check_in()
    thread = threading.Thread(target=beat, name="e2e-scheduler", daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join(timeout=30)


def stop_server(stack: Stack) -> None:
    proc = stack.process
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path(".e2e-stack"))
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    if args.root.exists() and any(args.root.iterdir()):
        parser.error(f"{args.root} is not empty; pick a new --root")
    stack = start_server(build_stack(args.root), port=args.port)
    print(f"Stonks e2e stack on {stack.base_url}")  # noqa: T201 - output of the manual stack command
    # Test-only accounts, but keep their secrets out of the terminal and logs.
    creds = args.root / "credentials.txt"
    creds.write_text(
        "".join(
            f"{p.role}: {p.email} / {p.password}  TOTP {p.totp_secret}\n"
            for p in (stack.admin, stack.trader)
        ),
        encoding="utf-8",
    )
    print(f"  Test sign-ins: {creds}")  # noqa: T201 - output of the manual stack command
    print("Ctrl+C to stop.")  # noqa: T201 - output of the manual stack command
    try:
        assert stack.process is not None
        stack.process.wait()
    except KeyboardInterrupt:
        stop_server(stack)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
