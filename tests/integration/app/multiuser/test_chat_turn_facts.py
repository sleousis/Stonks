"""The person's portfolios and the data plan reach the model in the turn
context (CHAT-MEM-13, CHAT-MEM-14). Scripted model, no network."""

from __future__ import annotations

from stonks.assistant.fake import Script
from stonks.production.live import stamp as stamp_mod
from tests.integration.app.multiuser.test_assistant_chat_api import (
    _chat,
    _send,
    _wait,
    model,  # noqa: F401  (fixture)
)


def _portfolio(client, headers, name: str, currency: str = "USD") -> str:
    made = client.post(
        "/api/portfolios", json={"name": name, "base_currency": currency}, headers=headers
    )
    assert made.status_code in (200, 201), made.text
    return made.json()["id"]


def _system(app, client, headers, model) -> str:  # noqa: F811
    cid = _chat(client, headers)
    model.turns = [Script(text="Noted.")]
    turn = _send(client, headers, cid, "which book?", "c-00000001").json()["turn"]["id"]
    _wait(app, turn)
    messages, _tools, _ = model.requests[-1]
    return messages[0].content


def test_the_turn_context_lists_own_portfolios_with_mode_stage_and_currency(
    app,
    client,
    people,
    model,  # noqa: F811
    monkeypatch,
):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    growth = _portfolio(client, alice, "Growth", "EUR")
    real = _portfolio(client, alice, "Real cash", "USD")
    _portfolio(client, bob, "Bob secret book")
    real_live = stamp_mod.BookStamps.live

    def live(self, portfolio_id: str) -> bool:
        return True if portfolio_id == real else real_live(self, portfolio_id)

    monkeypatch.setattr(stamp_mod.BookStamps, "live", live)
    text = _system(app, client, alice, model)
    assert f'"Growth" (id {growth}): PAPER, live stage sim_paper, base currency EUR' in text
    assert f'"Real cash" (id {real}): LIVE, live stage sim_paper, base currency USD' in text
    assert "Bob secret book" not in text
    assert "ask_user" in text
    # the facts sit before the per-turn time, so the prompt prefix stays stable
    assert text.index("The person's portfolios") < text.index("Today is")


def test_the_turn_context_states_the_data_plan(app, client, people, model):  # noqa: F811
    alice = people["alice"]["headers"]
    settings = app.state.services.context.settings
    settings.ensure.plans = {"eodhd": "free"}
    text = _system(app, client, alice, model)
    assert "Data plan: EODHD free: daily prices only, the last 365 days." in text
    assert "Never promise data the plan cannot hold" in text
    assert "has no portfolios yet" in text or "The person's portfolios" in text

    settings.ensure.plans = {"eodhd": "all_in_one"}
    text = _system(app, client, alice, model)
    assert "EODHD all_in_one: daily prices, full daily history, fundamentals" in text
