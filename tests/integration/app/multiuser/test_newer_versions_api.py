"""A newer version of a strategy over the API (REQ-LEAD-LIB-7): its author
links it, followers read what changed, and only they move their follow."""

from __future__ import annotations

import pytest

from stonks.accounts import PortfolioRepository, Scope
from stonks.app.strategy_access import record_author
from stonks.app.studio import DraftCreate, studio_service
from stonks.registry.store import StrategyRegistry
from stonks.store.state import SqliteState
from stonks.strategies.examples.buy_and_hold import BuyAndHold
from tests.fixtures.governance import seed_status
from tests.integration.app.test_studio import TREND

SUBS = "/api/subscriptions"


@pytest.fixture
def line(settings, people):
    """Alice's v1, v2 and v3, and a strategy of Bob, all on trial."""
    with SqliteState(settings.state.path) as state:
        registry = StrategyRegistry(state, settings.registry.artifacts_dir)
        for sid, who, allocation in (
            ("v1", "alice", 1.0),
            ("by_bob", "bob", 1.0),
            ("v2", "alice", 0.5),
            ("v3", "alice", 0.25),
        ):
            registry.register(
                BuyAndHold({"ticker": "UP.US", "allocation": allocation}), [], strategy_id=sid
            )
            record_author(registry, sid, people[who]["id"])


def book(settings, person, kind="simulated") -> str:
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=person["id"], role=person["role"])
        return PortfolioRepository(state).create(scope, name=f"{kind} book", kind=kind).id


def follow(client, who, sid, portfolio=None, mode="notify", **more) -> dict:
    body = {"strategy_id": sid, "mode": mode, "portfolio_id": portfolio, **more}
    got = client.post(SUBS, json=body, headers=who["headers"])
    assert got.status_code == 201, got.text
    return got.json()


def link(client, who, newer, older):
    return client.put(
        f"/api/strategies/{newer}/version-links",
        json={"strategy_id": older},
        headers=who["headers"],
    )


def mine(client, who) -> dict[str, dict]:
    items = client.get(SUBS, headers=who["headers"]).json()["items"]
    return {s["id"]: s for s in items}


def move(client, who, sub_id, to):
    return client.post(f"{SUBS}/{sub_id}/move", json={"to": to}, headers=who["headers"])


def run(settings, sql, *args):
    with SqliteState(settings.state.path) as state:
        return [dict(r) for r in state.sql(sql, list(args))]


def write(settings, sql, *args):
    with SqliteState(settings.state.path) as state:
        state.execute(sql, list(args))


# ---- the author's link ------------------------------------------------------------


def test_the_author_links_a_newer_version_and_can_take_it_back(client, settings, people, line):
    alice, bob = people["alice"], people["bob"]
    url = "/api/strategies/v2/version-links"
    seen = client.get(url, headers=alice["headers"]).json()
    assert (seen["can_link"], [c["strategy_id"] for c in seen["candidates"]]) == (True, ["v1"])
    other = client.get(url, headers=bob["headers"]).json()
    assert (other["can_link"], other["candidates"]) == (False, [])

    done = link(client, alice, "v2", "v1")
    assert done.status_code == 200, done.text
    assert done.json()["older"]["strategy_id"] == "v1"
    old = client.get("/api/strategies/v1/version-links", headers=bob["headers"]).json()
    assert old["newer"]["strategy_id"] == "v2"

    gone = client.delete(url, headers=alice["headers"])
    assert gone.status_code == 200 and gone.json()["older"] is None
    actions = run(settings, "SELECT action FROM audit_log WHERE target_id = 'v2' ORDER BY id")
    assert [a["action"] for a in actions] == [
        "strategy.newer_version",
        "strategy.newer_version_undone",
    ]


@pytest.mark.parametrize(
    ("who", "newer", "older", "status"),
    [
        ("bob", "v2", "v1", 403),  # not his strategies
        ("bob", "by_bob", "v1", 409),  # nobody sends Alice's followers to his own
        ("ada", "by_bob", "v1", 409),  # an admin neither
        ("alice", "v1", "v2", 409),  # back in time, so no circle
        ("alice", "v2", "v2", 409),
        ("alice", "v2", "nothing", 404),
        ("vic", "v2", "v1", 403),
    ],
)
def test_a_wrong_link_is_refused(client, settings, people, line, who, newer, older, status):
    assert link(client, people[who], newer, older).status_code == status
    assert run(settings, "SELECT * FROM strategy_newer_versions") == []


def test_a_copied_draft_suggests_the_strategy_it_came_from(client, app, people):
    alice = people["alice"]
    studio = studio_service(app.state.services)

    def trial(**asked) -> tuple[str, str]:
        draft = studio.create_draft(DraftCreate(**asked), owner_id=alice["id"])
        sid = studio.register_draft(draft.id, actor=f"user:{alice['id']}").registered_strategy_id
        assert sid is not None
        return draft.id, sid

    first, older = trial(name="Trend", spec=TREND)
    _, newer = trial(name="Trend two", spec=TREND | {"rank": {"by": "slow"}}, copy_of=first)
    seen = client.get(f"/api/strategies/{newer}/version-links", headers=alice["headers"]).json()
    assert seen["suggested"] == older


# ---- what a follower reads -----------------------------------------------------------


def test_followers_read_what_changed_and_nobody_is_moved(client, settings, people, line):
    bob = people["bob"]
    sub = follow(client, bob, "v1", book(settings, bob), "paper", weight=2.0)
    before = run(settings, "SELECT * FROM subscriptions ORDER BY id")
    assert mine(client, bob)[sub["id"]]["newer_version"] is None

    link(client, people["alice"], "v2", "v1")
    offer = mine(client, bob)[sub["id"]]["newer_version"]
    assert (offer["strategy_id"], offer["move"], offer["n_changes"]) == ("v2", "switch", 1)
    assert offer["changes"][0]["text"]["en"] == "“allocation” went from 1 to 0.5."
    assert offer["changes"][0]["text"]["el"]
    assert run(settings, "SELECT * FROM subscriptions ORDER BY id") == before


def test_each_follower_hears_of_it_once_and_the_author_does_not(client, settings, people, line):
    follow(client, people["bob"], "v1")
    follow(client, people["alice"], "v1")
    for _ in range(2):  # linked, taken back, linked again
        link(client, people["alice"], "v2", "v1")
        client.delete("/api/strategies/v2/version-links", headers=people["alice"]["headers"])
    told = run(
        settings,
        "SELECT user_id, title, body FROM notification_outbox WHERE dedupe_key LIKE 'newer_ver%'",
    )
    assert [t["user_id"] for t in told] == [people["bob"]["id"]]
    assert "Your follow did not change" in told[0]["body"]


def test_the_newest_version_that_is_not_retired_is_offered(client, settings, people, line):
    bob, alice = people["bob"], people["alice"]
    sub = follow(client, bob, "v1")
    link(client, alice, "v2", "v1")
    link(client, alice, "v3", "v2")
    assert mine(client, bob)[sub["id"]]["newer_version"]["strategy_id"] == "v3"
    with SqliteState(settings.state.path) as state:
        seed_status(StrategyRegistry(state, settings.registry.artifacts_dir), "v3", "retired")
    assert mine(client, bob)[sub["id"]]["newer_version"]["strategy_id"] == "v2"
    assert link(client, alice, "v3", "v2").status_code == 409


def test_rules_that_cannot_be_read_never_hide_the_follow(client, settings, people, line):
    sub = follow(client, people["bob"], "v1")
    link(client, people["alice"], "v2", "v1")
    write(settings, "UPDATE strategies SET params_json = 'no json' WHERE id = 'v2'")
    offer = mine(client, people["bob"])[sub["id"]]["newer_version"]
    assert (offer["changes"], offer["n_changes"]) == (None, 0)


def test_the_library_names_the_newer_version(client, people, line):
    link(client, people["alice"], "v2", "v1")
    entries = client.get("/api/strategies/library", headers=people["vic"]["headers"]).json()
    newer = {e["id"]: e["newer_version"] for e in entries["entries"] if e["kind"] == "strategy"}
    assert (newer["v1"], newer["v2"]) == ("v2", None)


# ---- the move ------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["notify", "paper"])
def test_a_follow_changes_over_in_its_place(client, settings, people, line, mode):
    bob = people["bob"]
    portfolio = book(settings, bob)
    sub = follow(client, bob, "v1", portfolio, mode, weight=2.0)
    write(
        settings,
        "UPDATE subscriptions SET risk_overrides_json = ? WHERE id = ?",
        '{"max_weight_per_ticker": 0.1}',
        sub["id"],
    )
    link(client, people["alice"], "v2", "v1")
    got = move(client, bob, sub["id"], "v2")
    assert got.status_code == 200, got.text
    now, left = got.json()["now"], got.json()["left"]
    assert (now["strategy_id"], now["portfolio_id"], now["mode"]) == ("v2", portfolio, mode)
    assert (now["weight"], now["enabled"], now["paper_days_completed"]) == (2.0, True, 0)
    assert (left["id"], left["enabled"], left["newer_version"]) == (sub["id"], False, None)
    [row] = run(settings, "SELECT risk_overrides_json AS r FROM subscriptions WHERE id = ?",
                now["id"])  # fmt: skip
    assert row["r"] == '{"max_weight_per_ticker": 0.1}'
    # twice is once
    assert move(client, bob, sub["id"], "v2").status_code in (200, 409)
    assert sum(s["enabled"] for s in mine(client, bob).values()) == 1


def test_a_live_follow_stays_and_the_newer_one_starts_on_paper(client, settings, people, line):
    """A move never starts a trade with real money."""
    bob = people["bob"]
    sub = follow(client, bob, "v1", book(settings, bob, "broker"), "paper")
    write(settings, "UPDATE subscriptions SET mode = 'auto' WHERE id = ?", sub["id"])
    link(client, people["alice"], "v2", "v1")
    assert mine(client, bob)[sub["id"]]["newer_version"]["move"] == "beside"
    got = move(client, bob, sub["id"], "v2").json()
    assert (got["now"]["mode"], got["left"]["mode"], got["left"]["enabled"]) == (
        "paper",
        "auto",
        True,
    )
    assert got["left"]["newer_version"]["move"] == "none"
    assert move(client, bob, sub["id"], "v2").status_code == 409


def test_positions_waiting_for_an_answer_keep_their_follow(client, settings, people, line):
    bob = people["bob"]
    portfolio = book(settings, bob)
    sub = follow(client, bob, "v1", portfolio, "paper")
    write(
        settings,
        "INSERT INTO retirement_choices (id, strategy_id, portfolio_id, subscription_id, owner_id,"
        " tickers_json, asked_at) VALUES ('rc_1', 'v1', ?, ?, ?, '[\"UP.US\"]', '2026-01-01')",
        portfolio, sub["id"], bob["id"],
    )  # fmt: skip
    link(client, people["alice"], "v2", "v1")
    got = move(client, bob, sub["id"], "v2").json()
    assert got["now"]["enabled"] and got["left"]["enabled"]


def test_following_both_ends_the_old_one(client, settings, people, line):
    bob = people["bob"]
    portfolio = book(settings, bob)
    sub = follow(client, bob, "v1", portfolio, "paper")
    new = follow(client, bob, "v2", portfolio, "paper", weight=3.0)
    link(client, people["alice"], "v2", "v1")
    assert mine(client, bob)[sub["id"]]["newer_version"]["move"] == "finish"
    got = move(client, bob, sub["id"], "v2").json()
    assert (got["now"]["id"], got["now"]["weight"], got["left"]["enabled"]) == (
        new["id"],
        3.0,
        False,
    )


def test_an_ended_follow_of_a_retired_strategy_still_offers_the_way(client, settings, people, line):
    bob = people["bob"]
    sub = follow(client, bob, "v1")
    link(client, people["alice"], "v2", "v1")
    client.patch(f"{SUBS}/{sub['id']}", json={"enabled": False}, headers=bob["headers"])
    assert mine(client, bob)[sub["id"]]["newer_version"] is None  # turned off by its owner
    with SqliteState(settings.state.path) as state:
        seed_status(StrategyRegistry(state, settings.registry.artifacts_dir), "v1", "retired")
    assert mine(client, bob)[sub["id"]]["newer_version"]["move"] == "switch"
    assert move(client, bob, sub["id"], "v2").json()["now"]["enabled"] is True
    assert mine(client, bob)[sub["id"]]["newer_version"] is None


def test_a_move_goes_only_where_the_person_was_shown(client, settings, people, line):
    bob, alice = people["bob"], people["alice"]
    sub = follow(client, bob, "v1")
    assert move(client, bob, sub["id"], "v2").status_code == 409  # no link
    link(client, alice, "v2", "v1")
    link(client, alice, "v3", "v2")
    assert move(client, bob, sub["id"], "v2").status_code == 409  # v3 came since
    assert move(client, alice, sub["id"], "v3").status_code == 404  # not hers
    assert move(client, people["ada"], sub["id"], "v3").status_code == 404
    assert len(run(settings, "SELECT id FROM subscriptions WHERE user_id = ?", bob["id"])) == 1
    assert move(client, bob, sub["id"], "v3").status_code == 200


def test_the_console_reads_the_follows_again_after_a_link(client, settings, people, line):
    from stonks.app.console_events import read_versions

    bob = people["bob"]
    follow(client, bob, "v1")

    def version() -> object:
        with SqliteState(settings.state.path) as state:
            return read_versions(state, user_id=bob["id"])["follows"]

    before = version()
    link(client, people["alice"], "v2", "v1")
    assert version() != before
