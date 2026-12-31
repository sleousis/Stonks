"""Live prices through the API (REQ-LEAD-LIVE-5, -6, -8, -9): who gets them
on every price route, what a page shows without them, and the vendor's
written agreement."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta

import pytest

from stonks.accounts.models import DEFAULT_OWNER_ID
from stonks.auth.credentials import hash_secret, random_secret
from stonks.core.interval import Interval
from stonks.core.stream import StreamBar, TradeTick
from stonks.execution.brokers.ibkr.settings import IbkrGatewayConfig
from stonks.store.state import SqliteState
from stonks.streaming.access import may_use_live
from stonks.streaming.writer import BarWriter
from tests.integration.auth.helpers import add_user

from .conftest import accept_documents, bearer

URL = "/api/live-prices"
ACCESS = f"{URL}/access"


def trade(app, ticker: str, price: float, ago: float = 1.0, source: str = "eodhd") -> datetime:
    at = datetime.now(UTC) - timedelta(seconds=ago)
    app.state.services.stream_host.feed.board.on_event(TradeTick(ticker, at, price, 1, source))
    return at


def session(settings, user_id: str) -> dict[str, str]:
    """Headers of a signed-in person whose second factor is fresh."""
    token, csrf = random_secret(), random_secret()
    now = datetime.now(UTC)
    with SqliteState(settings.state.path) as state:
        state.execute(
            "UPDATE users SET mfa_enrolled_at = ? WHERE id = ?", [now.isoformat(), user_id]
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
    return {"Cookie": f"__Host-stonks_session={token}", "X-CSRF-Token": csrf}


@pytest.fixture
def holder(settings, auth, people) -> dict[str, str]:
    """The first active admin, who holds the install's data key."""
    from stonks.accounts import Role

    accept_documents(settings, DEFAULT_OWNER_ID)
    return bearer(auth, DEFAULT_OWNER_ID, Role.ADMIN, ["read", "trade", "lab", "admin"])


def live_of(client, headers, tickers="UP.US") -> list[dict | None]:
    resp = client.get(URL, params={"tickers": tickers}, headers=headers)
    assert resp.status_code == 200, resp.text
    return [p["live"] for p in resp.json()["prices"]]


def answer(client, settings, what: str, **kw):
    body = {"answer": what, "answered_on": "2026-04-01", "note": "mail in the data folder"} | kw
    return client.post(
        ACCESS,
        json=body,
        headers={**session(settings, DEFAULT_OWNER_ID), "Idempotency-Key": random_secret()},
    )


# ---- who sees what (REQ-LEAD-LIVE-9) --------------------------------------------------------


def test_only_the_key_holder_gets_live_prices_everyone_gets_the_close(app, client, people, holder):
    at = trade(app, "UP.US", 211.5)
    [mine] = live_of(client, holder)
    assert mine["price"] == 211.5 and mine["origin"] == "stream"
    assert abs(datetime.fromisoformat(mine["at"]) - at) < timedelta(milliseconds=1)
    for name in ("alice", "bob", "vic", "ada"):  # ada is an admin, and not the holder
        body = client.get(
            URL, params={"tickers": "up.us, NONE.US"}, headers=people[name]["headers"]
        ).json()
        up, none = body["prices"]
        assert up["live"] is None and body["available"] is False, name
        assert (up["close"], up["close_on"]) == (200.0, "2026-04-01")
        assert none["close"] is None and none["live"] is None


def test_an_agreement_opens_them_and_a_refusal_closes_them(app, client, people, holder, settings):
    trade(app, "UP.US", 211.5)
    alice = people["alice"]["headers"]
    before = client.get(ACCESS, headers=holder).json()
    assert (before["answer"], before["everyone"], before["source"]) == (None, False, "eodhd")
    assert answer(client, settings, "refused").json()["everyone"] is False
    assert live_of(client, alice) == [None]
    made = answer(client, settings, "agreed")
    assert made.status_code == 200, made.text
    said = made.json()
    assert said["everyone"] is True and said["answer"]["answered_on"] == "2026-04-01"
    [seen] = live_of(client, alice)
    assert seen["price"] == 211.5
    answer(client, settings, "refused")
    assert live_of(client, alice) == [None]
    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT actor FROM audit_log WHERE action = 'live_prices.vendor_answer'")
    assert [r["actor"] for r in rows] == [f"user:{DEFAULT_OWNER_ID}"] * 3


def test_only_an_admin_with_a_fresh_second_factor_records_an_answer(
    client, people, settings, holder
):
    body = {"answer": "agreed", "answered_on": "2026-04-01", "note": "mail"}
    for name in ("alice", "vic"):
        headers = people[name]["headers"]
        assert client.get(ACCESS, headers=headers).status_code == 403
        assert client.post(ACCESS, json=body, headers=headers).status_code == 403
    # an API token has no second factor
    assert client.post(ACCESS, json=body, headers=holder).status_code == 403
    tomorrow = (datetime.now(UTC).date() + timedelta(days=2)).isoformat()
    assert answer(client, settings, "agreed", answered_on=tomorrow).status_code == 422
    assert answer(client, settings, "agreed", note="").status_code == 422
    assert client.get(ACCESS, headers=holder).json()["answer"] is None


def test_the_minutes_the_stream_wrote_are_hidden_on_the_chart_and_bars(app, client, people, holder):
    """The final minutes of the vendor stay for everyone, the streamed ones
    show only to someone who may see live prices."""
    minute = datetime(2026, 4, 2, 14, 30, tzinfo=UTC)
    with app.state.services.context.lake() as lake:
        writer = BarWriter(lake.bar_store)
        writer.add(
            [
                StreamBar(
                    "UP.US", minute, Interval.MIN_1, 210, 212, 209, 211, 5, "eodhd", False, "venue"
                )
            ]
        )
        writer.flush()
    for path, params in (
        (
            "/api/market/bars",
            {"ticker": "UP.US", "interval": "1m", "start": "2026-04-01", "end": "2026-04-03"},
        ),
        ("/api/charts/UP.US", {"interval": "1m", "start": "2026-04-01", "end": "2026-04-03"}),
    ):
        mine = client.get(path, params=params, headers=holder)
        assert mine.status_code == 200, mine.text
        assert "211" in mine.text, path
        for name in ("alice", "ada"):
            other = client.get(path, params=params, headers=people[name]["headers"])
            assert other.status_code == 200 and "211" not in other.text, path


def test_a_ticker_list_is_checked(client, people):
    headers = people["alice"]["headers"]
    many = ",".join(f"T{i}.US" for i in range(201))
    assert client.get(URL, params={"tickers": many}, headers=headers).status_code == 422
    assert client.get(URL, params={"tickers": " , "}, headers=headers).status_code == 422
    assert client.get(URL, params={"tickers": "UP.US"}).status_code == 401


# ---- a person's own broker login (REQ-LEAD-LIVE-8) ------------------------------------------


def test_a_broker_s_prices_are_for_its_own_person_alone(app, client, people, holder, settings):
    from stonks.streaming.feed import LivePriceBoard

    bob = people["bob"]
    app.state.services.context.settings.brokers.ibkr.gateways = {
        "bobs": IbkrGatewayConfig(host="gw", port=4003, mode="live", owner=bob["id"])
    }
    prices = app.state.services.live_prices.personal
    prices.look = lambda _user: None  # no gateway is dialled here
    board = prices._boards[bob["id"]] = LivePriceBoard(coverage=lambda _t: "full")
    board.on_event(TradeTick("UP.US", datetime.now(UTC), 212.0, 1, "ibkr"))
    [his] = live_of(client, bob["headers"])
    assert (his["price"], his["origin"], his["venue"]) == (212.0, "broker", None)
    answer(client, settings, "agreed")  # the vendor's word never covers a broker's prices
    for headers in (people["alice"]["headers"], people["ada"]["headers"], holder):
        assert live_of(client, headers) == [None]


def test_the_newer_of_the_two_prices_shows(app, client, people, holder):
    from stonks.streaming.feed import LivePriceBoard

    app.state.services.context.settings.brokers.ibkr.gateways = {
        "own": IbkrGatewayConfig(host="gw", port=4003, mode="live", owner=DEFAULT_OWNER_ID)
    }
    prices = app.state.services.live_prices.personal
    prices.look = lambda _user: None
    board = prices._boards[DEFAULT_OWNER_ID] = LivePriceBoard()
    now = datetime.now(UTC)
    board.on_event(TradeTick("UP.US", now - timedelta(seconds=5), 212.0, 1, "ibkr"))
    trade(app, "UP.US", 213.0, ago=2)
    assert live_of(client, holder)[0]["origin"] == "stream"
    board.on_event(TradeTick("UP.US", now, 214.0, 1, "ibkr"))
    assert live_of(client, holder)[0]["price"] == 214.0


# ---- on an open page (REQ-LEAD-LIVE-6) ------------------------------------------------------


def events(client, headers) -> list[dict]:
    """The ``prices`` events of one connection."""
    out, name = [], ""
    with client.stream("GET", "/api/console/events", headers=headers) as resp:
        for line in resp.iter_lines():
            if line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:") and name == "prices":
                out += json.loads(line[5:])["prices"]
    return out


def test_an_open_page_is_sent_what_moves_and_only_its_own_tickers(
    app, client, people, holder, settings
):
    app.state.sse_poll_seconds = 0.05
    settings.api.console_stream_seconds = 2.0
    trade(app, "UP.US", 210.0)
    trade(app, "FLAT.US", 51.0)
    live_of(client, holder, "UP.US")
    live_of(client, people["alice"]["headers"], "UP.US")
    timer = threading.Timer(
        1.0, lambda: (trade(app, "UP.US", 211.0, ago=0), trade(app, "DOWN.US", 9.0))
    )
    timer.start()
    try:
        sent = events(client, holder)
        # Alice asked for the same ticker and may not see it live
        assert events(client, people["alice"]["headers"]) == []
    finally:
        timer.join()
    assert [(p["ticker"], p["price"]) for p in sent] == [("UP.US", 210.0), ("UP.US", 211.0)]


def test_what_someone_has_open_joins_the_stream_and_is_told_to_nobody(app, client, people, holder):
    live = app.state.services.live_prices
    live_of(client, holder, "UP.US,FLAT.US")
    live_of(client, people["alice"]["headers"], "DOWN.US")
    open_now = live.looking()
    assert set(open_now[DEFAULT_OWNER_ID]) == {"UP.US", "FLAT.US"}
    # her tickers are not streamed: the prices are not for her yet
    picked = app.state.services.stream_host._symbols()
    assert "UP.US" in picked and "DOWN.US" not in picked
    assert "DOWN.US" not in client.get("/api/stream/status", headers=holder).text


def test_the_shell_s_token_gets_closes(client, people):
    from tests.integration.app.conftest import AUTH

    [live] = live_of(client, AUTH)
    assert live is None


def test_a_new_admin_does_not_take_over_the_key(app, client, people, settings, auth, holder):
    from stonks.accounts import Role

    trade(app, "UP.US", 211.5)
    uid = add_user(settings.state.path, "eve@example.com", Role.ADMIN)
    accept_documents(settings, uid)
    assert live_of(client, bearer(auth, uid, Role.ADMIN, ["read", "admin"])) == [None]


def test_twenty_open_pages_read_who_may_see_them_once(app, people, monkeypatch):
    """REQ-LEAD-LIVE-6: a read each made every page open the state file in
    the same moment, and the other pages waited."""
    from stonks.app import live_prices as module

    service = app.state.services.live_prices
    reads: list[str] = []
    real = module.people_with_live

    def counted(state, source):
        reads.append(source)
        return real(state, source)

    monkeypatch.setattr(module, "people_with_live", counted)
    service._allowed_at = None
    seen = {name: service._may_stream(person["id"]) for name, person in people.items()}
    assert len(reads) == 1
    with app.state.services.context.state() as state:
        assert seen == {n: may_use_live(state, p["id"]) for n, p in people.items()}
