"""The strategy library over the API (REQ-LEAD-LIB-1 to -6): what it lists,
the order, the filters, and what it never says about anybody."""

from __future__ import annotations

import json

import pytest

from stonks.app.library import LibraryEntry, LibraryView
from stonks.app.studio import DraftCreate, studio_service
from stonks.core.protocols import SurvivalReport
from stonks.ideas import builtin_ideas
from stonks.registry.store import StrategyRegistry
from stonks.store.state import SqliteState
from stonks.strategies.examples.buy_and_hold import BuyAndHold
from tests.fixtures.governance import seed_status
from tests.fixtures.w2_6 import mc_report, promotion_reports, set_meta
from tests.integration.app.test_studio import TREND
from tests.paper_seed import days

URL = "/api/strategies/library"


def shelf(client, who=None, **params) -> list[dict]:
    got = client.get(URL, params=params, headers=who["headers"] if who else {})
    assert got.status_code == 200, got.text
    return got.json()["entries"]


def ids(entries: list[dict], kind: str = "strategy") -> list[str]:
    return [e["id"] for e in entries if e["kind"] == kind]


def seed(settings, sid: str, *, reports=(), values=(), created_by=None, params=None) -> None:
    """A strategy on trial with its robustness reports and its model book."""
    with SqliteState(settings.state.path) as state:
        registry = StrategyRegistry(state, settings.registry.artifacts_dir)
        registry.register(
            BuyAndHold(params or {"ticker": "UP.US", "allocation": 1.0}),
            reports=list(reports),
            strategy_id=sid,
            created_by=created_by,
        )
        set_meta(registry, sid)
        tick = state.sql("SELECT id FROM tick_runs LIMIT 1")[0]["id"]
        for day, value in zip(days(len(values)), values, strict=True):
            state.execute(
                "INSERT INTO shadow_portfolio_snapshots (tick_id, strategy_id, as_of, taken_at,"
                " cash, positions_json, total_value) VALUES (?, ?, ?, ?, 0, '{}', ?)",
                [tick, sid, day.isoformat(), f"{day}T21:00:00+00:00", value],
            )


def good() -> list[SurvivalReport]:
    return promotion_reports(mc=mc_report(0.20, p05_return=-0.05))


# ---- what it lists (REQ-LEAD-LIB-1) -------------------------------------------


def test_it_lists_every_strategy_and_every_built_in_idea(client, settings, people):
    with SqliteState(settings.state.path) as state:
        registry = StrategyRegistry(state, settings.registry.artifacts_dir)
        seed(settings, "stopped")
        seed_status(registry, "stopped", "retired")
    entries = shelf(client, people["vic"])
    assert set(ids(entries)) == {"bah_active", "bah_shadow", "stopped"}
    assert set(ids(entries, "idea")) == {i.id for i in builtin_ideas()}
    stopped = next(e for e in entries if e["id"] == "stopped")
    assert stopped["status"] == "retired"
    assert all(e["level"] and e["level_words"] for e in entries)


@pytest.mark.parametrize(
    ("params", "found"),
    [
        ({"q": "down.us"}, ["bah_shadow"]),  # a ticker
        ({"q": "BAH active"}, ["bah_active"]),  # a name
        ({"q": "risk premium"}, ["bah_active", "bah_shadow"]),  # an idea
        ({"q": "RÍSK prémium"}, ["bah_active", "bah_shadow"]),  # accents and case never matter
        ({"q": "no such thing"}, []),
        ({"family": "benchmark"}, ["bah_active", "bah_shadow"]),
        ({"family": "value"}, []),
        ({"asset_class": "equity"}, ["bah_active", "bah_shadow"]),
        ({"asset_class": "crypto"}, []),
        ({"rhythm": "once"}, ["bah_active", "bah_shadow"]),
        ({"rhythm": "monthly"}, []),
        ({"author": "you"}, []),
        ({"level": "tested"}, ["bah_active"]),
        ({"level": "idea", "q": "down.us"}, ["bah_shadow"]),
    ],
)
def test_search_and_filters(client, people, params, found):
    assert sorted(ids(shelf(client, people["vic"], **params))) == found


def test_the_level_counts_follow_the_other_filters(client, people):
    got = client.get(
        URL, params={"level": "tested", "q": "bah"}, headers=people["vic"]["headers"]
    ).json()
    assert [(row["level"], row["count"]) for row in got["levels"]] == [
        ("paper", 0),
        ("lockbox", 0),
        ("robust", 0),
        ("tested", 1),
        ("idea", 1),
    ]
    assert got["total"] == 2 + len(builtin_ideas())


def test_a_strategy_that_cannot_be_read_hides_no_other(client, settings, people):
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
            " VALUES ('broken', 'nowhere.at_all:X', '{}', 'shadow', 'now', 'now')"
        )
        state.execute(
            "INSERT INTO survival_reports (strategy_id, test_id, passed, metrics_json, created_at)"
            " VALUES ('broken', 'oos', 1, 'not json', 'now')"
        )
    entries = shelf(client, people["vic"])
    broken = next(e for e in entries if e["id"] == "broken")
    assert (broken["unavailable"], broken["level"]) == (True, "idea")
    assert {"bah_active", "bah_shadow"} <= set(ids(entries))


# ---- the order (REQ-LEAD-LIB-3) -------------------------------------------------


def test_a_higher_return_with_a_lower_level_is_never_listed_first(client, settings, people):
    """The strategy that tripled is an untested idea. The flat ones passed."""
    seed(settings, "a_tripled", values=[10_000 * (1 + i / 40) for i in range(80)])
    seed(settings, "z_robust_long", reports=good(), values=[10_000.0] * 80)
    seed(settings, "b_robust_short", reports=good(), values=[10_000.0] * 70)
    seed(settings, "a_robust_short", reports=good(), values=[10_000.0] * 70)
    entries = shelf(client, people["vic"])
    listed = [i for i in ids(entries) if i not in ("bah_active", "bah_shadow")]
    assert listed == ["z_robust_long", "a_robust_short", "b_robust_short", "a_tripled"]


def test_strategies_with_the_same_rules_fold_under_one_entry(client, settings, people):
    """REQ-LEAD-LIB-8: the one with more evidence leads."""
    same = {"ticker": "TWIN.US", "allocation": 1.0}
    seed(settings, "a_twin", params=same)
    seed(settings, "z_lead", params=same, reports=good())
    by_id = {e["id"]: e for e in shelf(client, people["vic"])}
    assert by_id["z_lead"]["almost_same_as"] is None
    folded = by_id["a_twin"]["almost_same_as"]
    assert (folded["strategy_id"], folded["reason"]) == ("z_lead", "same_rules")


def test_it_says_how_often_a_test_told_the_truth_and_no_share_below_ten(client, people):
    """REQ-LEAD-LIB-9."""
    record = client.get(URL, headers=people["vic"]["headers"]).json()["track_record"]
    assert (record["shown"], record["held_up"], record["min_shown"]) == (False, None, 10)


def test_no_route_offers_a_sort_by_return_or_sharpe(app):
    for path, methods in app.openapi()["paths"].items():
        if not path.startswith("/api/strategies"):
            continue
        for operation in methods.values():
            for parameter in operation.get("parameters", []):
                if parameter["name"] in ("sort", "order", "order_by", "rank_by"):
                    text = json.dumps(parameter).lower()
                    assert "sharpe" not in text and "return" not in text, path
    assert not {p["name"] for p in _library(app)["parameters"]} & {"sort", "order"}


def _library(app) -> dict:
    return app.openapi()["paths"][URL]["get"]


def test_an_entry_has_no_field_for_a_return_or_an_amount():
    fields = set(LibraryEntry.model_fields) | set(LibraryView.model_fields)
    for word in ("return", "sharpe", "cagr", "value", "amount", "position", "portfolio", "money"):
        assert not [f for f in fields if word in f]


# ---- falling short (REQ-LEAD-LIB-4) -----------------------------------------------


def test_it_says_since_when_a_strategy_falls_short_and_keeps_it(client, settings, people):
    seed(settings, "fell", reports=good(), values=[10_000.0] * 70)
    before = next(e for e in shelf(client, people["vic"]) if e["id"] == "fell")
    assert (before["fell_short_on"], before["days_on_paper"]) == (None, 70)
    with SqliteState(settings.state.path) as state:  # the next trading run
        tick = state.sql("SELECT id FROM tick_runs LIMIT 1")[0]["id"]
        day = days(71)[-1].isoformat()
        state.execute(
            "INSERT INTO shadow_portfolio_snapshots (tick_id, strategy_id, as_of, taken_at,"
            " cash, positions_json, total_value) VALUES (?, 'fell', ?, ?, 0, '{}', 7000)",
            [tick, day, f"{day}T21:00:00+00:00"],
        )
    after = next(e for e in shelf(client, people["vic"]) if e["id"] == "fell")
    assert (after["fell_short_on"], after["days_on_paper"]) == (day, 0)


# ---- what it never says (REQ-LEAD-LIB-5) --------------------------------------------

#: Every route that answers with library entries. A new one joins this list.
LIBRARY_ROUTES = [URL]


def test_every_library_route_is_checked_below(app):
    def answers_with_entries(operation: dict) -> bool:
        return "/Library" in json.dumps(operation.get("responses", {}))

    routes = [
        path
        for path, methods in app.openapi()["paths"].items()
        if any(answers_with_entries(op) for op in methods.values())
    ]
    assert routes == LIBRARY_ROUTES


@pytest.mark.parametrize("route", LIBRARY_ROUTES)
def test_nothing_changes_when_another_member_trades_it_with_real_money(
    client, settings, people, route
):
    """Bob gets a real-money book with holdings that follows both strategies.
    Nobody else's library changes by a byte, and it names nobody."""
    seed(settings, "by_alice", reports=good(), created_by=people["alice"]["id"])

    def answers() -> dict[str, str]:
        return {
            who: client.get(route, headers=people[who]["headers"]).text
            for who in ("alice", "bob", "vic", "ada")
        }

    before = answers()
    bob = people["bob"]["id"]
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO portfolios (id, owner_id, name, kind, status, universe, created_at)"
            " SELECT 'pf_bob_real', ?, 'Bobs secret book', kind, status,"
            " '[\"SECRET.US\"]', created_at FROM portfolios WHERE id = 'pf_default'",
            [bob],
        )
        for i, sid in enumerate(("bah_shadow", "by_alice")):
            state.execute(
                "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode,"
                " enabled, created_at, updated_at) VALUES (?, ?, ?, 'pf_bob_real', 'auto', 1,"
                " '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')",
                [f"sub_bob_{i}", bob, sid],
            )
        tick = state.sql("SELECT id FROM tick_runs LIMIT 1")[0]["id"]
        state.execute(
            "INSERT INTO portfolio_snapshots (tick_id, portfolio_id, as_of, taken_at, cash,"
            " positions_json, total_value) VALUES (?, 'pf_bob_real', '2026-03-20',"
            " '2026-03-20T21:00:00+00:00', 1, '{\"SECRET.US\": 5}', 987654)",
            [tick],
        )
        state.execute(
            "INSERT INTO risk_snapshots (as_of, tick_id, portfolio_id, strategy_id, value,"
            " realized_return, pnl, created_at) VALUES ('2026-03-20', ?, 'pf_bob_real',"
            " 'by_alice', 987654, -0.9, -5, '2026-03-20T21:00:00+00:00')",
            [tick],
        )
    assert answers() == before
    for text in before.values():
        assert not [p for p in people.values() if p["id"] in text]
        assert "@example.com" not in text and "SECRET" not in text


@pytest.mark.parametrize(
    ("who", "author"), [("alice", "you"), ("bob", "member"), ("ada", "member")]
)
def test_an_author_is_you_or_a_member_never_a_person(client, settings, people, who, author):
    seed(settings, "by_alice", created_by=people["alice"]["id"])
    entry = next(e for e in shelf(client, people[who]) if e["id"] == "by_alice")
    assert entry["author"] == author
    assert ids(shelf(client, people[who], author=author)) == ["by_alice"]


# ---- copying (REQ-LEAD-LIB-6) ----------------------------------------------------------


def test_a_rule_strategy_is_copied_in_one_call_and_starts_at_the_bottom(
    client, app, settings, people
):
    studio = studio_service(app.state.services)
    alice, bob = people["alice"], people["bob"]
    draft = studio.create_draft(DraftCreate(name="Alices trend", spec=TREND), owner_id=alice["id"])
    sid = studio.register_draft(draft.id, actor=f"user:{alice['id']}").registered_strategy_id
    entry = next(e for e in shelf(client, bob) if e["id"] == sid)
    assert (entry["copying"], entry["author"]) == ("rules", "member")

    copied = client.post(f"/api/studio/drafts/from-strategy/{sid}", headers=bob["headers"])
    assert copied.status_code == 201, copied.text
    drafts = client.get("/api/studio/drafts", headers=alice["headers"]).text
    assert copied.json()["id"] not in drafts  # the author sees no copy

    put = client.post(
        f"/api/studio/drafts/{copied.json()['id']}/register", json={}, headers=bob["headers"]
    )
    assert put.status_code in (200, 201), put.text
    mine = [e for e in shelf(client, bob, author="you") if e["kind"] == "strategy"]
    assert [(e["level"], e["days_on_paper"]) for e in mine] == [("idea", 0)]


def test_a_code_strategy_keeps_its_code_private(client, settings, people):
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
            " VALUES ('code_1', 'stonks_user_strategies.x:X', '{\"ticker\": \"HIDDEN.US\"}',"
            " 'shadow', 'now', 'now')"
        )
    entry = next(e for e in shelf(client, people["bob"]) if e["id"] == "code_1")
    assert entry["copying"] == "private_code"
    assert "HIDDEN" not in json.dumps(entry) and "stonks_user_strategies" not in json.dumps(entry)
    refused = client.post(
        "/api/studio/drafts/from-strategy/code_1", headers=people["bob"]["headers"]
    )
    assert refused.status_code == 422
