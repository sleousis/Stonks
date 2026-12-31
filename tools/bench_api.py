"""Latency of the API as people use it (REQ-QUAL-PERF-1, REQ-QUAL-PERF-2).

    uv run python -m tools.benchmark reads --clients 20 --seconds 30
    uv run python -m tools.benchmark prices --clients 20 --seconds 30
    uv run python -m tools.benchmark actions --samples 40 --broker-seconds 0.25

Both start the seeded e2e server (``tests/e2e/stack.py``) in a temp folder
and talk to it over HTTP with real sessions. Nothing touches the network.

- ``bench_reads``: N people, each signed in with their own session and their
  own paper book, read the common console pages with a pause between
  requests (``tools/api_load.py``).
- ``bench_actions``: one request at a time, the actions a person waits for
  with money on their mind: the kill switch, approving a batch of tickets,
  the order preview of a paper book, and the live book's order preview
  through the broker's what-if. The broker is the fake one, and each call to
  it takes ``broker_seconds``.

- ``bench_prices``: the same people with a page of live prices open each,
  while a scripted vendor on this machine sends trades for 50 symbols
  (REQ-LEAD-LIVE-6). It times every price from the vendor's send to the
  open page, and the common pages read beside it.

A failed request stops the benchmark: a fast error is not a fast answer.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from tools.api_load import percentile, run_load

if TYPE_CHECKING:
    from tests.e2e.stack import Stack

#: Seconds each person waits between two requests.
THINK_SECONDS = 1.0


@contextmanager
def seeded_server(
    env: Mapping[str, str | None] | None = None,
    *,
    aged: bool = False,
    stream_url: str | None = None,
) -> Iterator[Stack]:
    """The seeded e2e stack with its server running, gone afterwards.
    ``aged``: with a year of use in its state file. ``stream_url``: the
    vendor whose live prices the app streams."""
    from tests.e2e.stack import build_stack, start_server, stop_server
    from tools.benchmark import workdir

    with workdir() as root:
        # No step-up prompt half way through a benchmark.
        stack = build_stack(
            root / "stack", env={"STONKS_AUTH_STEP_UP_MINUTES": "60", **(env or {})}
        )
        if aged:
            _age(stack)
        if stream_url is not None:
            _stream_from(stack, stream_url)
        start_server(stack)
        try:
            yield stack
        finally:
            stop_server(stack)


def _age(stack: Stack) -> None:
    from stonks.store.state import SqliteState
    from tools.bench_aged import seed_aged_state

    with SqliteState(stack.data_dir / "state.sqlite") as state:
        seed_aged_state(state, datetime.now(UTC))


def _stream_from(stack: Stack, url: str) -> None:
    text = stack.config_path.read_text(encoding="utf-8")
    switched = text.replace(
        "[streaming]\nenabled = false",
        f'[streaming]\nenabled = true\n[streaming.eodhd]\nurl = "{url}"',
    )
    if switched == text:
        raise RuntimeError("the e2e stack's config has no [streaming] switch to turn on")
    stack.config_path.write_text(switched, encoding="utf-8")


def sign_in(stack: Stack, user_id: str) -> dict[str, str]:
    """Request headers of a new session of ``user_id`` whose second factor
    was just checked. Written to the state store: the password and code
    checks are not what is measured."""
    from stonks.auth.credentials import hash_secret, random_secret
    from stonks.store.state import SqliteState

    now = datetime.now(UTC)
    token, csrf = random_secret(), random_secret()
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        state.execute(
            "UPDATE users SET mfa_enrolled_at = COALESCE(mfa_enrolled_at, ?) WHERE id = ?",
            [now.isoformat(), user_id],
        )
        state.execute(
            "INSERT INTO sessions (id_hash, user_id, csrf_hash, created_at, last_seen_at,"
            " expires_at, mfa_verified_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                hash_secret(token),
                user_id,
                hash_secret(csrf),
                now.isoformat(),
                now.isoformat(),
                (now + timedelta(days=1)).isoformat(),
                now.isoformat(),
            ],
        )
    return {"Cookie": f"stonks_session={token}", "X-CSRF-Token": csrf}


def add_trader(stack: Stack, name: str) -> tuple[str, str]:
    """A trader with one paper book: the user id and the portfolio id."""
    from stonks.accounts import PortfolioRepository, Scope
    from stonks.accounts.users import UserRepository
    from stonks.store.state import SqliteState

    person = stack.add_person("trader", f"{name}@bench.test", name)
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        scope = Scope.for_user(UserRepository(state).get(person.user_id))
        book = PortfolioRepository(state).create(scope, name=f"{name} book", initial_cash=10_000.0)
    return person.user_id, book.id


# ---- reads (REQ-QUAL-PERF-1) ----------------------------------------------------------


def bench_reads(
    clients: int = 20,
    seconds: float = 30.0,
    *,
    think_seconds: float = THINK_SECONDS,
    aged: bool = False,
) -> dict[str, Any]:
    """Read latency with ``clients`` signed-in people at once, on a new
    install or on one with a year of use (``aged``)."""
    with seeded_server(aged=aged) as stack:
        people = [sign_in(stack, add_trader(stack, f"reader{i}")[0]) for i in range(clients)]
        # The first read of each page pays for imports and caches.
        run_load(stack.base_url, people=people, clients=1, seconds=1.0, think_seconds=0.0)
        load = run_load(
            stack.base_url,
            people=people,
            clients=clients,
            seconds=seconds,
            think_seconds=think_seconds,
        )
    if load.errors:
        raise RuntimeError(f"{load.errors} of {load.requests} reads failed")
    return {"clients": clients, "think_seconds": think_seconds, "aged": aged, **asdict(load)}


# ---- live prices (REQ-LEAD-LIVE-6) ----------------------------------------------------


class _Vendor:
    """A vendor on loopback that speaks EODHD's protocol: one trade per
    subscribed symbol every ``every`` seconds, stamped with its moment."""

    KEY = "bench-key"

    def __init__(self, every: float) -> None:
        self.every = every
        self._stop = threading.Event()

    def __enter__(self) -> _Vendor:
        from websockets.sync.server import serve

        self._server = serve(self._handle, "127.0.0.1", 0, compression=None)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        self.url = f"ws://127.0.0.1:{self._server.socket.getsockname()[1]}/ws"
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        self._server.shutdown()

    def _handle(self, ws: Any) -> None:
        from websockets.exceptions import ConnectionClosed

        symbols: list[str] = []
        lock = threading.Lock()

        def listen() -> None:
            try:
                for raw in ws:
                    said = json.loads(raw)
                    named = [s.strip() for s in said["symbols"].split(",") if s.strip()]
                    with lock:
                        kept = [s for s in symbols if s not in named]
                        symbols[:] = kept + (named if said["action"] == "subscribe" else [])
            except ConnectionClosed:
                return

        try:
            ws.send(json.dumps({"status_code": 200, "message": "Authorized"}))
            threading.Thread(target=listen, daemon=True).start()
            n = 0
            while not self._stop.is_set():
                with lock:
                    now = list(symbols)
                if not now:
                    self._stop.wait(0.05)
                    continue
                n += 1
                ws.send(
                    json.dumps(
                        {
                            "s": now[n % len(now)],
                            "p": str(100 + n % 97 / 10),
                            "q": "1",
                            "t": time.time_ns() // 1_000_000,
                        }
                    )
                )
                self._stop.wait(self.every / len(now))
        except ConnectionClosed:
            return


def _watch_prices(
    base: str, headers: Mapping[str, str], tickers: Sequence[str], until: float, out: list[float]
) -> None:
    """One open page: ask for its tickers, then take what the server sends.
    Adds the seconds from the vendor's send of each price to its arrival."""
    named = ",".join(tickers)
    request = urllib.request.Request(
        f"{base}/api/live-prices?tickers={named}", headers=dict(headers)
    )
    with urllib.request.urlopen(request, timeout=30) as answer:
        answer.read()
    while time.time() < until:
        events = urllib.request.Request(base + "/api/console/events", headers=dict(headers))
        event = ""
        with urllib.request.urlopen(events, timeout=30) as stream:
            for raw in stream:
                line = raw.decode().strip()
                if line.startswith("event:"):
                    event = line[6:].strip()
                elif line.startswith("data:") and event == "prices":
                    seen = time.time()
                    for price in json.loads(line[5:])["prices"]:
                        at = datetime.fromisoformat(price["at"].replace("Z", "+00:00"))
                        out.append(seen - at.timestamp())
                if time.time() >= until:
                    return


def bench_prices(
    clients: int = 20,
    seconds: float = 30.0,
    *,
    symbols: int = 50,
    every: float = 1.0,
    think_seconds: float = THINK_SECONDS,
    settle_seconds: float = 5.0,
) -> dict[str, Any]:
    """``clients`` signed-in people, each with all ``symbols`` on an open
    page while each symbol trades every ``every`` seconds, and the common
    pages read beside it. The vendor's written agreement is on record, so
    everyone sees the prices. The pages open one after the other over half of
    ``settle_seconds``, as people do, not in the same instant."""
    from stonks.store.state import SqliteState
    from stonks.streaming.access import record_answer

    tickers = [f"S{i:02d}-USD.CC" for i in range(symbols)]
    with (
        _Vendor(every) as vendor,
        seeded_server({"EODHD_API_KEY": vendor.KEY}, stream_url=vendor.url) as stack,
    ):
        people = [sign_in(stack, add_trader(stack, f"watcher{i}")[0]) for i in range(clients)]
        now = datetime.now(UTC)
        with SqliteState(stack.data_dir / "state.sqlite") as state:
            record_answer(
                state,
                source="eodhd",
                answer="agreed",
                answered_on=now.date(),
                note="benchmark",
                actor="service:bench",
                now=now,
            )
        run_load(stack.base_url, people=people, clients=1, seconds=1.0, think_seconds=0.0)
        arrivals: list[list[float]] = [[] for _ in people]
        until = time.time() + settle_seconds + seconds
        failures: list[BaseException] = []

        def page(person: Mapping[str, str], out: list[float], after: float) -> None:
            time.sleep(after)
            try:
                _watch_prices(stack.base_url, person, tickers, until, out)
            except BaseException as exc:
                failures.append(exc)

        pages = [
            threading.Thread(
                target=page, args=(p, out, i * settle_seconds / clients / 2), daemon=True
            )
            for i, (p, out) in enumerate(zip(people, arrivals, strict=True))
        ]
        for thread in pages:
            thread.start()
        # the first page makes the app subscribe
        time.sleep(settle_seconds)
        for out in arrivals:
            out.clear()
        load = run_load(
            stack.base_url,
            people=people,
            clients=clients,
            seconds=seconds,
            think_seconds=think_seconds,
        )
        for thread in pages:
            thread.join(60)
    if failures:
        raise RuntimeError(f"{len(failures)} pages lost their prices") from failures[0]
    if load.errors:
        raise RuntimeError(f"{load.errors} of {load.requests} reads failed")
    if not all(arrivals):
        raise RuntimeError("a page got no price")
    late = [s for out in arrivals for s in out]
    return {
        "clients": clients,
        "symbols": symbols,
        "prices": len(late),
        "p50_seconds": round(percentile(late, 0.50), 3),
        "p95_seconds": round(percentile(late, 0.95), 3),
        "max_seconds": round(max(late), 3),
        "reads": asdict(load),
    }


# ---- actions (REQ-QUAL-PERF-2) --------------------------------------------------------


def post(base: str, path: str, headers: Mapping[str, str], body: Mapping[str, Any]) -> Any:
    request = urllib.request.Request(
        base + path,
        data=json.dumps(dict(body)).encode(),
        # The console sends a new key with every POST, and the API asks for it.
        headers={
            **headers,
            "Content-Type": "application/json",
            "Idempotency-Key": uuid.uuid4().hex,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:500]
        raise RuntimeError(f"POST {path} answered {exc.code}: {detail}") from exc


def timed(samples: int, act: Callable[[], Any]) -> dict[str, float]:
    """p50, p95 and the worst of ``samples`` calls, in seconds. ``act``
    returns the seconds of its own timed part."""
    act()  # warm-up: imports and caches
    seconds = [float(act()) for _ in range(samples)]
    return {
        "p50_seconds": round(percentile(seconds, 0.50), 4),
        "p95_seconds": round(percentile(seconds, 0.95), 4),
        "max_seconds": round(max(seconds), 4),
    }


def _live_trader(stack: Stack) -> tuple[str, str]:
    """A trader with a broker book on the fake broker, which follows one
    active strategy in auto mode: the user id and the portfolio id."""
    from stonks.accounts import Mode, PortfolioRepository, Scope
    from stonks.accounts.subscriptions import SubscriptionRepository
    from stonks.accounts.users import UserRepository
    from stonks.connections.service import ConnectionService
    from stonks.connections.settings import ConnectionsConfig
    from stonks.security.crypto import SecretBox
    from stonks.store.state import SqliteState
    from tests.e2e.serve import EMPTY_BROKER_TOKEN
    from tests.e2e.stack import ACTIVE_IDS

    person = stack.add_person("trader", "live@bench.test", "live")
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        scope = Scope.for_user(UserRepository(state).get(person.user_id))
        service = ConnectionService(
            state,
            ConnectionsConfig(enabled_providers=("fake_trading",)),
            box=SecretBox.from_env(stack.env),
        )
        service.connect_with_keys(scope, "fake_trading", {"token": EMPTY_BROKER_TOKEN})
        [book] = PortfolioRepository(state).list(scope)
        followed = SubscriptionRepository(state).subscribe(
            scope,
            strategy_id=next(iter(ACTIVE_IDS.values())),
            mode=Mode.PAPER,
            portfolio_id=book.id,
        )
        # Straight to auto: the twenty paper days are not what is measured.
        state.execute("UPDATE subscriptions SET mode = 'auto' WHERE id = ?", [followed.id])
    return person.user_id, book.id


def _tickets(stack: Stack, portfolio_id: str, n: int, batch: str) -> list[str]:
    """``n`` tickets of ``portfolio_id`` that wait for approval."""
    from stonks.core.types import Order
    from stonks.production.tickets import SubmitWindow, write_tickets
    from stonks.store.state import SqliteState

    now = datetime.now(UTC)
    orders = [
        Order(
            client_id=f"bench:{batch}:{i}",
            ticker=f"T{i:04d}.US",
            side="buy",
            quantity=5.0,
            portfolio_id=portfolio_id,
            decision_price=20.0,
        )
        for i in range(n)
    ]
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        written = write_tickets(
            state,
            orders,
            portfolio_id=portfolio_id,
            tick_id=None,
            as_of=now.date(),
            window=SubmitWindow(now + timedelta(hours=1), now + timedelta(days=3)),
            hold=lambda _: "approve_mode",
            now=now,
        )
    return [t.id for t in written]


def bench_actions(
    samples: int = 20, *, batch: int = 50, broker_seconds: float = 0.0
) -> dict[str, Any]:
    """p50, p95 and the worst answer of each action, over HTTP."""
    from tests.e2e.serve import BROKER_ENV
    from tests.e2e.stack import EQUITIES

    env = {
        BROKER_ENV: str(broker_seconds),
        "STONKS_CONNECTIONS_ENABLED_PROVIDERS": "fake,fake_trading",
    }
    out: dict[str, Any] = {"samples": samples, "batch": batch, "broker_seconds": broker_seconds}
    with seeded_server(env) as stack:
        user, book = add_trader(stack, "actor")
        me = sign_in(stack, user)
        live_user, live_book = _live_trader(stack)
        live = sign_in(stack, live_user)

        def call(
            path: str, headers: Mapping[str, str], body: Mapping[str, Any]
        ) -> tuple[Any, float]:
            started = time.perf_counter()
            answer = post(stack.base_url, path, headers, body)
            return answer, time.perf_counter() - started

        def kill() -> float:
            halt, seconds = call("/api/halts/kill", me, {"scope": "user", "reason": "bench"})
            call(f"/api/halts/{halt['id']}/resume", me, {"reason": "bench"})
            return seconds

        batches = iter(range(samples + 1))

        def approve() -> float:
            ids = _tickets(stack, live_book, batch, str(next(batches)))
            answer, seconds = call(
                "/api/tickets/approve", live, {"ticket_ids": ids, "reason": "bench"}
            )
            if [t["status"] for t in answer["items"]] != ["approved"] * batch:
                raise RuntimeError("the batch was not approved")
            return seconds

        order = {"portfolio_id": book, "ticker": EQUITIES[0], "side": "buy", "quantity": 1}

        def preview_paper() -> float:
            return call("/api/orders/manual/preview", me, {**order, "reason": "bench"})[1]

        def preview_live() -> float:
            answer, seconds = call(f"/api/portfolios/{live_book}/live/preview", live, {})
            if not answer["orders"] or any(o["what_if"] is None for o in answer["orders"]):
                raise RuntimeError(f"the live preview asked no what-if: {answer}")
            return seconds

        out["kill_switch"] = timed(samples, kill)
        out["ticket_approval"] = timed(samples, approve)
        out["preview_paper"] = timed(samples, preview_paper)
        out["preview_live"] = timed(samples, preview_live)
    return out
