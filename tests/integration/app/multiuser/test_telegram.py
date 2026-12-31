"""Telegram bot end to end (roadmap 20.3): link codes through the API, the
bot answering as the linked user with a fake Telegram API, the kill switch
with its typed confirmation, and tenant isolation."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta

import pytest

from stonks.accounts import PortfolioRepository, Scope
from stonks.store.state import SqliteState
from stonks.telegram.bot import HostedTelegramBot, TelegramBot
from stonks.telegram.commands import KILL_PHRASE, CommandHandler
from stonks.telegram.fake import FakeTelegramApi
from stonks.telegram.settings import TelegramConfig
from tests.integration.app.stepup import allow_step_up


@pytest.fixture(autouse=True)
def _token(monkeypatch):
    monkeypatch.setenv("STONKS_TELEGRAM_BOT_TOKEN", "1:test-token")


@pytest.fixture
def books(settings, people) -> dict[str, str]:
    """A portfolio each for Alice and Bob; Alice's holds ALICEONLY.US."""
    out: dict[str, str] = {}
    now = datetime.now(UTC).isoformat()
    with SqliteState(settings.state.path) as state:
        for name in ("alice", "bob"):
            p = people[name]
            pid = (
                PortfolioRepository(state)
                .create(Scope(user_id=p["id"], role=p["role"]), name=f"{name} book")
                .id
            )
            out[name] = pid
            positions = {"ALICEONLY.US": 3.0} if name == "alice" else {}
            state.execute(
                "INSERT INTO portfolio_snapshots (tick_id, as_of, taken_at, cash, positions_json,"
                " total_value, portfolio_id) VALUES (NULL, ?, ?, 1000, ?, 1000, ?)",
                [now[:10], now, json.dumps(positions), pid],
            )
    return out


def _code(client, people, name: str) -> str:
    allow_step_up(client.app)  # a code is minted from a signed-in browser session
    resp = client.post("/api/telegram/link-code", headers=people[name]["headers"])
    assert resp.status_code == 201, resp.text
    return resp.json()["code"]


def _bot(app) -> tuple[TelegramBot, FakeTelegramApi]:
    api = FakeTelegramApi()
    context = app.state.services.context
    return TelegramBot(api, context, TelegramConfig(enabled=True)), api


def test_link_status_code_and_unlink_through_the_api(client, people, app):
    alice = people["alice"]["headers"]
    status = client.get("/api/telegram/link", headers=alice).json()
    assert status["bot_configured"] is True and status["linked"] is False
    code = _code(client, people, "alice")
    bot, api = _bot(app)
    api.push(100, f"/link {code}", username="alice_tg")
    bot.poll_once(timeout=0)
    assert api.replies(100)[-1].startswith("Linked.")
    status = client.get("/api/telegram/link", headers=alice).json()
    assert status["linked"] is True and status["username"] == "alice_tg"
    assert client.delete("/api/telegram/link", headers=alice).status_code == 204
    assert client.get("/api/telegram/link", headers=alice).json()["linked"] is False


def test_a_viewer_links_their_own_chat_and_no_token_is_503(client, people, app, monkeypatch):
    """REQ-NOTIF-ROLE-2: the link touches only the viewer, so they may make it.
    Their chat then acts with their viewer role only."""
    bot, api = _bot(app)
    api.push(7, f"/link {_code(client, people, 'vic')}")
    bot.poll_once(timeout=0)
    assert api.replies(7)[-1].startswith("Linked.")
    vic = people["vic"]["headers"]
    assert client.get("/api/telegram/link", headers=vic).json()["linked"] is True
    assert client.delete("/api/telegram/link", headers=vic).status_code == 204
    monkeypatch.delenv("STONKS_TELEGRAM_BOT_TOKEN")
    allow_step_up(client.app)
    resp = client.post("/api/telegram/link-code", headers=people["alice"]["headers"])
    assert resp.status_code == 503 and resp.json()["code"] == "not_configured"


def test_unlinked_chat_only_gets_help(client, people, app):
    bot, api = _bot(app)
    api.push(5, "/positions")
    api.push(5, "/link WRONGCODE")
    bot.poll_once(timeout=0)
    replies = api.replies(5)
    assert "not linked" in replies[0] and "unknown" in replies[1]


def test_commands_act_as_the_linked_user_only(client, people, app, books):
    bot, api = _bot(app)
    api.push(1, f"/link {_code(client, people, 'alice')}")
    api.push(2, f"/link {_code(client, people, 'bob')}")
    bot.poll_once(timeout=0)
    api.push(1, "/positions")
    api.push(2, "/positions")
    api.push(2, f"/positions {books['alice']}")
    api.push(2, "/status")
    api.push(2, "/today")
    api.push(2, "/signals")
    bot.poll_once(timeout=0)
    alice_says = api.replies(1)[-1]
    bob_says = api.replies(2)
    assert "ALICEONLY.US" in alice_says
    assert all("ALICEONLY" not in text for text in bob_says)
    assert "not found" in bob_says[-4].lower()
    assert "No halt in force" in bob_says[-3]
    assert "Today" in bob_says[-2]
    assert "follow no strategy" in bob_says[-1]


def test_status_today_and_positions_stamp_and_name_each_book(client, people, app, books, settings):
    """REQ-NOTIF-TG-8: PAPER or LIVE, then the book's name, never the id alone."""
    bot, api = _bot(app)
    api.push(1, f"/link {_code(client, people, 'alice')}")
    bot.poll_once(timeout=0)
    for command in ("/status", "/today", "/positions"):
        api.push(1, command)
    bot.poll_once(timeout=0)
    status, today, positions = api.replies(1)[-3:]
    label = f"PAPER · alice book ({books['alice']})"
    assert label in status and label in positions and label in today
    from stonks.production.live.stages import change_stage

    with SqliteState(settings.state.path) as state:
        for to in ("gateway_readonly", "broker_paper", "live_small"):
            change_stage(
                state, books["alice"], to, actor="user:test", reason="test",  # type: ignore[arg-type]
                gate_report={"target": to, "passed": True},
            )  # fmt: skip
    api.push(1, "/positions")
    bot.poll_once(timeout=0)
    assert f"LIVE · alice book ({books['alice']})" in api.replies(1)[-1]


def test_hidden_amounts_stay_out_of_every_reply(client, people, app, books):
    """REQ-BOOKS-INT-5: the bot's replies go to Telegram too."""
    bot, api = _bot(app)
    api.push(1, f"/link {_code(client, people, 'alice')}")
    commands = ("/status", "/today", "/positions")
    for command in commands:
        api.push(1, command)
    bot.poll_once()
    shown = api.replies(1)[-3:]
    assert any(" USD" in r or " EUR" in r for r in shown)
    hidden = client.put(
        "/api/notifications/privacy",
        json={"hide_amounts": True},
        headers=people["alice"]["headers"],
    )
    assert hidden.status_code == 200, hidden.text
    for command in commands:
        api.push(1, command)
    bot.poll_once()
    for before, reply in zip(shown, api.replies(1)[-3:], strict=True):
        assert not re.search(r"\d\.\d{2}\b(?!%)", reply), reply
        assert ("\u2022\u2022\u2022" in reply) == bool(re.search(r"\d\.\d{2}\b(?!%)", before))
    assert "ALICEONLY.US: 3" in api.replies(1)[-1]


def test_kill_needs_the_typed_confirmation(client, people, app, books, settings):
    bot, api = _bot(app)
    api.push(1, f"/link {_code(client, people, 'alice')}")
    api.push(1, "/kill")
    api.push(1, "kill all please")
    bot.poll_once(timeout=0)
    assert "Type KILL ALL" in api.replies(1)[-2]
    assert api.replies(1)[-1] == "Stop trading cancelled."
    api.push(1, "/kill")
    api.push(1, KILL_PHRASE)
    bot.poll_once(timeout=0)
    assert api.replies(1)[-1].startswith("Trading stopped (halt #")
    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT scope, user_id, kind, halt FROM risk_halts")
    assert [tuple(r) for r in rows] == [("user", people["alice"]["id"], "kill", "all")]


def test_kill_says_which_orders_are_still_at_the_broker(
    client, people, app, books, settings, monkeypatch
):
    def down(_portfolio_id):
        raise ConnectionError("no route to the gateway")

    monkeypatch.setattr("stonks.app.halts.settings_brokers", lambda _context: down)
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
            " portfolio_id, created_at, updated_at)"
            " VALUES ('b1', 'A.US', 'buy', 1, 'market', 'pending', ?, 'x', 'x')",
            [books["alice"]],
        )
    bot, api = _bot(app)
    api.push(1, f"/link {_code(client, people, 'alice')}")
    api.push(1, "/kill")
    api.push(1, KILL_PHRASE)
    bot.poll_once(timeout=0)
    reply = api.replies(1)[-1]
    assert reply.startswith("Trading stopped (halt #")
    assert "1 order at a broker is NOT cancelled. Stonks tries again every few minutes." in reply
    assert reply.endswith("Resume in the web app with a fresh second factor.")


def test_viewer_kill_is_refused(client, people, app, auth, settings):
    from stonks.telegram.links import LinkStore

    with SqliteState(settings.state.path) as state:
        store = LinkStore(state)
        code, _ = store.create_code(people["vic"]["id"], minutes=5, actor="t")
    bot, api = _bot(app)
    api.push(9, f"/link {code}")
    api.push(9, "/kill")
    api.push(9, KILL_PHRASE)
    bot.poll_once(timeout=0)
    assert api.replies(9)[1] == "Your role cannot use Stop trading."
    with SqliteState(settings.state.path) as state:
        assert state.sql("SELECT COUNT(*) FROM risk_halts")[0][0] == 0


def test_kill_confirmation_expires(client, people, app, books):
    clock = [datetime.now(UTC)]
    context = app.state.services.context
    handler = CommandHandler(
        context, TelegramConfig(kill_confirm_minutes=1), clock=lambda: clock[0]
    )
    api = FakeTelegramApi()
    bot = TelegramBot(api, context, handler=handler)
    api.push(1, f"/link {_code(client, people, 'alice')}")
    bot.poll_once(timeout=0)
    api.push(1, "/kill")
    bot.poll_once(timeout=0)
    clock[0] += timedelta(minutes=2)
    api.push(1, KILL_PHRASE)
    bot.poll_once(timeout=0)
    assert "expired" in api.replies(1)[-1]


def test_offset_is_stored_so_a_restart_never_answers_twice(client, people, app):
    bot, api = _bot(app)
    api.push(3, "/help")
    bot.poll_once(timeout=0)
    assert len(api.sent) == 1
    fresh = TelegramBot(api, app.state.services.context)
    fresh.poll_once(timeout=0)
    assert len(api.sent) == 1
    assert api.offsets[-1] == 2


def test_one_bad_update_does_not_stop_the_loop(client, people, app, monkeypatch):
    bot, api = _bot(app)
    calls = {"n": 0}
    real = bot._handler.handle

    def flaky(update):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("boom")
        return real(update)

    monkeypatch.setattr(bot._handler, "handle", flaky)
    api.push(3, "/help")
    api.push(4, "/help")
    assert bot.poll_once(timeout=0) == 2
    assert api.replies(4) and not api.replies(3)


def test_group_chats_are_refused(client, people, app):
    bot, api = _bot(app)
    api.push(-50, "/status", chat_type="group")
    bot.poll_once(timeout=0)
    assert api.replies(-50) == ["Stonks only answers private chats."]


def test_hosted_bot_runs_only_when_enabled(app):
    context = app.state.services.context
    assert HostedTelegramBot(context, TelegramConfig(enabled=False)).start() is False
    api = FakeTelegramApi()
    hosted = HostedTelegramBot(
        context,
        TelegramConfig(enabled=True, poll_timeout_seconds=0, error_backoff_seconds=0.01),
        bot=TelegramBot(api, context, TelegramConfig(poll_timeout_seconds=0)),
    )
    api.push(8, "/help")
    assert hosted.last_poll_at is None
    assert hosted.start() is True and hosted.running
    for _ in range(200):
        if api.sent and hosted.last_poll_at is not None:
            break
        import time

        time.sleep(0.01)
    hosted.stop()
    assert api.replies(8) and not hosted.running
    # the status board reads when the bot last reached Telegram
    assert hosted.last_poll_at is not None


def test_an_api_token_cannot_make_a_link_code(client, people):
    # a leaked token must not link an attacker's chat, which then acts as
    # the person with their full role (review 2026-09-27)
    resp = client.post("/api/telegram/link-code", headers=people["alice"]["headers"])
    assert resp.status_code == 403


def _linked(client, people, app, name: str, chat: int):
    bot, api = _bot(app)
    api.push(chat, f"/link {_code(client, people, name)}")
    bot.poll_once(timeout=0)
    assert api.replies(chat)[-1].startswith("Linked.")
    return bot, api


def test_five_wrong_codes_make_a_chat_wait(client, people, app):
    """REQ-NOTIF-TG-15. The wait holds for the right code and after a restart."""
    clock = {"now": datetime.now(UTC)}
    context = app.state.services.context

    def bot():
        handler = CommandHandler(context, TelegramConfig(), clock=lambda: clock["now"])
        return TelegramBot(api, context, TelegramConfig(), handler=handler)

    api = FakeTelegramApi()
    code = _code(client, people, "alice")
    for _ in range(5):
        api.push(100, "/link WRONGONE")
        bot().poll_once(timeout=0)
        assert "unknown, used or expired" in api.replies(100)[-1]
    clock["now"] += timedelta(minutes=3)
    api.push(100, f"/link {code}")
    bot().poll_once(timeout=0)
    assert api.replies(100)[-1] == "Too many wrong codes. Wait 7 minutes, then try again."
    # Another chat is not held up.
    api.push(200, "/link WRONGONE")
    bot().poll_once(timeout=0)
    assert "unknown, used or expired" in api.replies(200)[-1]
    clock["now"] += timedelta(minutes=7, seconds=1)
    api.push(100, "/link WRONGONE")
    bot().poll_once(timeout=0)
    assert "unknown, used or expired" in api.replies(100)[-1]


def _note(settings, user_id: str, strategy_id: str | None = "momentum") -> int:
    with SqliteState(settings.state.path) as state:
        return state.execute(
            "INSERT INTO notification_outbox (user_id, category, level, urgency, title, body,"
            " strategy_id, created_at) VALUES (?, 'signal', 'info', 'normal', 't', 'b', ?, ?)",
            [user_id, strategy_id, datetime.now(UTC).isoformat(timespec="seconds")],
        ).lastrowid


def _mutes(settings) -> list[tuple[str, str]]:
    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT user_id, strategy_id FROM notification_mutes")
        return [(r["user_id"], r["strategy_id"]) for r in rows]


def test_the_mute_button_mutes_and_unmutes_for_its_owner_only(client, people, app, settings):
    """REQ-NOTIF-TG-11."""
    bot, api = _linked(client, people, app, "alice", 100)
    alice, bob = people["alice"]["id"], people["bob"]["id"]
    mine, theirs = _note(settings, alice), _note(settings, bob)
    api.press(100, f"mute:{theirs}")
    api.press(999, f"mute:{mine}")  # a chat that is not linked
    bot.poll_once(timeout=0)
    assert api.replies(100)[-1] == "This button no longer works."
    assert _mutes(settings) == []
    api.press(100, f"mute:{mine}")
    bot.poll_once(timeout=0)
    assert api.replies(100)[-1].startswith("Muted ")
    assert _mutes(settings) == [(alice, "momentum")]
    (undo,) = api.buttons[-1]
    api.press(100, undo.data)
    bot.poll_once(timeout=0)
    assert _mutes(settings) == []
    assert len(api.answered) == 4


@pytest.mark.parametrize("data", ["buy:1", "approve:1", "kill:1", "mute:x", "mute:", ""])
def test_no_other_button_does_anything(client, people, app, settings, data):
    bot, api = _linked(client, people, app, "alice", 100)
    api.press(100, data)
    bot.poll_once(timeout=0)
    assert api.replies(100)[-1] == "This button no longer works."


def test_a_button_never_confirms_a_pending_kill(client, people, app, books, settings):
    bot, api = _linked(client, people, app, "alice", 100)
    api.push(100, "/kill")
    api.press(100, KILL_PHRASE)
    bot.poll_once(timeout=0)
    with SqliteState(settings.state.path) as state:
        assert state.sql("SELECT COUNT(*) FROM risk_halts")[0][0] == 0


def test_today_is_the_persons_day(client, people, app, books, settings):
    """REQ-ACCT-ID-9: their date and their day's orders, not the UTC ones."""
    from datetime import timedelta

    from stonks.accounts import UserRepository

    now = datetime.now(UTC)
    # Kiritimati is UTC+14 and Pago Pago UTC-11: one of them is on another date.
    zone = "Pacific/Kiritimati" if now.hour >= 10 else "Pacific/Pago_Pago"
    offset = timedelta(hours=14 if now.hour >= 10 else -11)
    with SqliteState(settings.state.path) as state:
        UserRepository(state).set_timezone(people["alice"]["id"], zone, actor="service:test")
    bot, api = _bot(app)
    api.push(1, f"/link {_code(client, people, 'alice')}")
    api.push(1, "/today")
    bot.poll_once(timeout=0)
    assert f"Today ({(now + offset).date().isoformat()})" in api.replies(1)[-1]


def test_today_leaves_a_deposit_out_of_the_change(client, people, app, books, settings):
    """U-04, by hand: 1,000 yesterday, 500 paid in today, no trade, so 0 was
    made and never +500. A deposit in money without an exchange rate leaves
    the change unknown, and the bot says why."""
    from stonks.accounts import UserRepository

    alice, pid = people["alice"], books["alice"]
    now = datetime.now(UTC)
    with SqliteState(settings.state.path) as state:
        UserRepository(state).set_timezone(alice["id"], "UTC", actor="service:test")
        state.execute("UPDATE portfolio_snapshots SET positions_json = '{}'")
        state.execute(
            "INSERT INTO portfolio_snapshots (tick_id, as_of, taken_at, cash, positions_json,"
            " total_value, portfolio_id) VALUES (NULL, ?, ?, 1000, '{}', 1000, ?)",
            [
                (now - timedelta(days=1)).date().isoformat(),
                (now - timedelta(days=1)).isoformat(),
                pid,
            ],
        )
    paid = client.post(
        f"/api/portfolios/{pid}/cash-flows",
        json={"kind": "deposit", "amount": 500, "flow_date": now.date().isoformat()},
        headers=alice["headers"],
    )
    assert paid.status_code == 201, paid.text
    bot, api = _bot(app)
    api.push(1, f"/link {_code(client, people, 'alice')}")
    api.push(1, "/today")
    bot.poll_once(timeout=0)
    assert "P&L change: +0.00 (+0.00%)" in api.replies(1)[-1]
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO broker_connections (id, user_id, provider, status, created_at,"
            " updated_at) VALUES ('c1', ?, 'fake', 'active', ?, ?)",
            [alice["id"], now.isoformat(), now.isoformat()],
        )
        state.execute(
            "INSERT INTO broker_activities (connection_id, portfolio_id, external_account_id,"
            " provider_activity_id, kind, amount, currency, trade_date, synced_at)"
            " VALUES ('c1', ?, 'a1', 'x1', 'deposit', 100, 'XAU', ?, ?)",
            [pid, now.date().isoformat(), now.isoformat()],
        )
    api.push(1, "/today")
    bot.poll_once(timeout=0)
    assert (
        "P&L change: not known, a deposit or withdrawal has no exchange rate"
        in (api.replies(1)[-1])
    )


def test_a_restart_drops_a_pending_kill_and_says_send_kill_again(client, people, app, settings):
    """REQ-NOTIF-TG-12: the confirmation lives in memory, so after a restart
    the typed phrase fails closed with a reason."""
    bot, api = _bot(app)
    api.push(1, f"/link {_code(client, people, 'alice')}")
    api.push(1, "/kill")
    bot.poll_once(timeout=0)
    restarted, _ = _bot(app)
    restarted._api = api
    api.push(1, KILL_PHRASE)
    restarted.poll_once(timeout=0)
    assert "Send /kill again" in api.replies(1)[-1]
    with SqliteState(settings.state.path) as state:
        assert state.sql("SELECT COUNT(*) FROM risk_halts")[0][0] == 0


def test_linking_warns_that_bot_chats_are_not_end_to_end_encrypted(client, people, app):
    """REQ-NOTIF-TG-10."""
    bot, api = _bot(app)
    api.push(2, f"/link {_code(client, people, 'alice')}")
    bot.poll_once(timeout=0)
    reply = api.replies(2)[-1]
    assert "not end-to-end encrypted" in reply and "/positions" in reply


def test_a_refused_token_shows_on_the_link_screen_and_blocks_codes(client, people, app, settings):
    """REQ-NOTIF-TG-14: the hosted poll loop meets a 401 and marks the token."""
    from stonks.telegram.api import TelegramApiError

    context = app.state.services.context
    api = FakeTelegramApi(poll_error=TelegramApiError("getUpdates: HTTP 401", status=401))
    hosted = HostedTelegramBot(
        context,
        TelegramConfig(enabled=True, poll_timeout_seconds=0, error_backoff_seconds=0.01),
        bot=TelegramBot(api, context, TelegramConfig(poll_timeout_seconds=0)),
    )
    assert hosted.start() is True
    alice = people["alice"]["headers"]
    import time

    for _ in range(300):
        if client.get("/api/telegram/link", headers=alice).json()["bot_refused"]:
            break
        time.sleep(0.01)
    hosted.stop()
    status = client.get("/api/telegram/link", headers=alice).json()
    assert status["bot_refused"] is True and status["bot_configured"] is True
    allow_step_up(client.app)
    resp = client.post("/api/telegram/link-code", headers=alice)
    assert resp.status_code == 503 and "refused" in resp.json()["detail"]
    # Telegram answers the same token after a restart: the mark goes.
    config = TelegramConfig(enabled=True, poll_timeout_seconds=0, error_backoff_seconds=0.01)
    again = HostedTelegramBot(context, config, bot=TelegramBot(FakeTelegramApi(), context, config))
    assert again.start() is True
    for _ in range(300):
        if not client.get("/api/telegram/link", headers=alice).json()["bot_refused"]:
            break
        time.sleep(0.01)
    again.stop()
    assert client.get("/api/telegram/link", headers=alice).json()["bot_refused"] is False
