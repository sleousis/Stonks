"""Round-trip journal routes (roadmap 23.3): trades, the review, the P&L
calendar, the breakdown and playbooks read the caller's own book, another
user's trade or playbook is a 404, and writes need portfolio.manage."""

from __future__ import annotations

import csv
import io
import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from stonks.accounts import PortfolioRepository, Role, Scope
from stonks.api import create_app
from stonks.app.context import AppContext
from stonks.app.services import Services
from stonks.journal import store as journal_store
from stonks.security import KeyRing, SecretBox, generate_key
from stonks.store.state import SqliteState
from tests.integration.app.test_api import REMOTE
from tests.integration.auth.helpers import add_user, make_service, session_principal

BASE = "https://testserver"


@pytest.fixture
def auth(settings, seeded):
    box = SecretBox(KeyRing.parse(f"k1:{generate_key()}"))
    return make_service(
        settings.state.path, legacy="test-token-123", box=box, clock=lambda: datetime.now(UTC)
    )


@pytest.fixture
def app(settings, seeded, fake_source, auth):
    settings.api.allowed_hosts = ["testserver"]
    svc = Services.create(AppContext(settings, source_factory=lambda: fake_source))
    application = create_app(settings, services=svc)
    application.state.auth = auth
    return application


def _fill(state, pf, cid, ticker, side, price, day, *, context=None) -> int:
    ts = f"2026-03-{day:02d}T15:00:00+00:00"
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, created_at,"
        " updated_at, portfolio_id, origin, decision_context_json)"
        " VALUES (?, ?, ?, 10, 'market', 'filled', ?, ?, ?, 'manual', ?)",
        [cid, ticker, side, ts, ts, pf, json.dumps(context) if context else None],
    )
    cur = state.execute(
        "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at, portfolio_id)"
        " VALUES (?, ?, 10, ?, 0, ?, ?)",
        [cid, ticker, price, ts, pf],
    )
    return int(cur.lastrowid or 0)


@pytest.fixture
def people(settings, auth):
    path = settings.state.path
    alice = add_user(path, "alice@example.com")
    bob = add_user(path, "bob@example.com")
    viewer = add_user(path, "vera@example.com", role=Role.VIEWER)
    with SqliteState(path) as state:
        repo = PortfolioRepository(state)
        pf_a = repo.create(Scope(user_id=alice, role=Role.TRADER), name="Alice").id
        pf_b = repo.create(Scope(user_id=bob, role=Role.TRADER), name="Bob").id
        trade_a = _fill(
            state, pf_a, "a1", "UP.US", "buy", 100.0, 2, context={"plan": {"stop": 95.0}}
        )
        _fill(state, pf_a, "a2", "UP.US", "sell", 110.0, 5)
        trade_b = _fill(state, pf_b, "b1", "BOBONLY.US", "buy", 50.0, 3)
    tokens = {}
    for name, uid, role in (
        ("alice", alice, Role.TRADER),
        ("bob", bob, Role.TRADER),
        ("vera", viewer, Role.VIEWER),
    ):
        scopes = ["read", "trade"] if role is Role.TRADER else ["read"]
        _, token = auth.create_token(session_principal(uid, role), name="t", scopes=scopes)
        tokens[name] = {"Authorization": f"Bearer {token}"}
    return {"pf_a": pf_a, "pf_b": pf_b, "trade_a": trade_a, "trade_b": trade_b, **tokens}


def test_trades_list_your_own_round_trips(app, people):
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        resp = c.get("/api/journal/trades", headers=people["alice"])
        assert resp.status_code == 200, resp.text
        page = resp.json()
        assert page["total"] == 1
        [leg] = page["items"]
        assert leg["trade_id"] == people["trade_a"]
        assert leg["sleeve"] == "manual"
        assert leg["pnl"] == pytest.approx(100.0)
        assert leg["pnl_base"] == pytest.approx(100.0)
        assert leg["r_multiple"] == pytest.approx(2.0)
        assert leg["stop_source"] == "order_plan"
        assert leg["holding_days"] == pytest.approx(3.0)
        assert "BOBONLY" not in resp.text
        other = c.get(
            "/api/journal/trades", params={"portfolio_id": people["pf_b"]}, headers=people["alice"]
        )
        assert other.status_code == 404
        open_only = c.get(
            "/api/journal/trades", params={"status": "open"}, headers=people["alice"]
        ).json()
        assert open_only["total"] == 0


def test_trade_detail_is_404_for_another_users_trade(app, people):
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        mine = c.get(f"/api/journal/trades/{people['trade_a']}", headers=people["alice"])
        assert mine.status_code == 200, mine.text
        assert len(mine.json()["legs"]) == 1
        theirs = c.get(f"/api/journal/trades/{people['trade_b']}", headers=people["alice"])
        assert theirs.status_code == 404


def test_review_tags_a_trade_and_splits_results(app, people):
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        pb = c.post(
            "/api/journal/playbooks",
            json={"name": "Breakout", "description": "buy the high"},
            headers=people["alice"],
        )
        assert pb.status_code == 201, pb.text
        body = {
            "tags": ["Earnings"],
            "mistakes": ["late entry"],
            "playbook_id": pb.json()["id"],
            "followed_plan": False,
            "review": "chased the gap",
        }
        url = f"/api/journal/trades/{people['trade_a']}/review"
        saved = c.put(url, json=body, headers=people["alice"])
        assert saved.status_code == 200, saved.text
        assert saved.json()["tags"] == ["earnings"]
        leg = c.get("/api/journal/trades", headers=people["alice"]).json()["items"][0]
        assert (leg["playbook_name"], leg["followed_plan"]) == ("Breakout", False)
        tagged = c.get(
            "/api/journal/trades", params={"tag": "earnings"}, headers=people["alice"]
        ).json()
        assert tagged["total"] == 1
        plan = c.get(
            "/api/journal/breakdown", params={"by": "plan"}, headers=people["alice"]
        ).json()
        assert [(g["key"], g["trades"], g["avg_r"]) for g in plan["groups"]] == [
            ("broke", 1, pytest.approx(2.0))
        ]
        by_book = c.get(
            "/api/journal/breakdown", params={"by": "playbook"}, headers=people["alice"]
        ).json()
        assert by_book["groups"][0]["key"] == "Breakout"
        labels = c.get("/api/journal/labels", headers=people["alice"]).json()
        assert labels == {"tags": ["earnings"], "mistakes": ["late entry"]}
        # bob can neither review alice's trade nor use it through his book
        assert c.put(url, json=body, headers=people["bob"]).status_code == 404
        assert (
            c.put(
                url, json=body, params={"portfolio_id": people["pf_a"]}, headers=people["bob"]
            ).status_code
            == 404
        )
        # a viewer may not review
        assert c.put(url, json={}, headers=people["vera"]).status_code == 403
        bad = c.get("/api/journal/breakdown", params={"by": "colour"}, headers=people["alice"])
        assert bad.status_code == 422


def test_another_users_playbook_cannot_be_used_or_edited(app, people):
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        bobs = c.post("/api/journal/playbooks", json={"name": "Secret"}, headers=people["bob"])
        pid = bobs.json()["id"]
        url = f"/api/journal/trades/{people['trade_a']}/review"
        used = c.put(url, json={"playbook_id": pid}, headers=people["alice"])
        assert used.status_code == 404
        edit = c.patch(
            f"/api/journal/playbooks/{pid}", json={"archived": True}, headers=people["alice"]
        )
        assert edit.status_code == 404
        assert c.get("/api/journal/playbooks", headers=people["alice"]).json()["items"] == []
        archived = c.patch(
            f"/api/journal/playbooks/{pid}", json={"archived": True}, headers=people["bob"]
        )
        assert archived.status_code == 200 and archived.json()["archived"] is True
        dup = c.post("/api/journal/playbooks", json={"name": "Secret"}, headers=people["bob"])
        assert dup.status_code == 422


def test_calendar_books_realised_pnl_on_the_exit_day(app, people):
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        cal = c.get("/api/journal/calendar", headers=people["alice"])
        assert cal.status_code == 200, cal.text
        body = cal.json()
        assert body["base_currency"] == "USD"
        assert [(d["key"], d["pnl"]) for d in body["days"]] == [("2026-03-05", 100.0)]
        assert [w["key"] for w in body["weeks"]] == ["2026-W10"]
        assert [m["key"] for m in body["months"]] == ["2026-03"]
        assert body["total"] == pytest.approx(100.0)


# ---- daily notes (REQ-BOOKS-JRN-17) -------------------------------------------------


def test_a_daily_note_shows_on_its_calendar_day(app, people):
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        put = c.put(
            "/api/journal/days/2026-03-05",
            json={"plan": "Wait for the open range.", "review": "Took profit too early."},
            headers=people["alice"],
        )
        assert put.status_code == 200, put.text
        assert put.json()["day"] == "2026-03-05"
        again = c.put(
            "/api/journal/days/2026-03-05",
            json={"plan": "Wait for the open range.", "review": "Held to target."},
            headers=people["alice"],
        )
        assert again.json()["review"] == "Held to target."
        cal = c.get("/api/journal/calendar", headers=people["alice"]).json()
        assert [(n["day"], n["review"]) for n in cal["day_notes"]] == [
            ("2026-03-05", "Held to target.")
        ]
        listed = c.get(
            "/api/journal/days", params={"since": "2026-03-01"}, headers=people["alice"]
        ).json()
        assert [n["day"] for n in listed] == ["2026-03-05"]
        # another person's book never shows it, viewers cannot write
        bob = c.get("/api/journal/days", headers=people["bob"]).json()
        assert bob == []
        other = c.get(
            "/api/journal/days", params={"portfolio_id": people["pf_a"]}, headers=people["bob"]
        )
        assert other.status_code == 404
        denied = c.put("/api/journal/days/2026-03-06", json={"plan": "x"}, headers=people["vera"])
        assert denied.status_code == 403
        cleared = c.put(
            "/api/journal/days/2026-03-05", json={"plan": None, "review": " "},
            headers=people["alice"],
        )  # fmt: skip
        assert cleared.status_code == 200
        assert c.get("/api/journal/days", headers=people["alice"]).json() == []


# ---- screenshots (REQ-BOOKS-JRN-19) -------------------------------------------------

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def _b64(data: bytes) -> str:
    import base64

    return base64.b64encode(data).decode()


def test_up_to_three_screenshots_per_review_private_to_the_owner(app, people):
    trade = people["trade_a"]
    url = f"/api/journal/trades/{trade}/images"
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        ids = []
        for _ in range(3):
            r = c.post(url, json={"data": _b64(PNG)}, headers=people["alice"])
            assert r.status_code == 201, r.text
            assert r.json()["content_type"] == "image/png"
            ids.append(r.json()["id"])
        fourth = c.post(url, json={"data": _b64(PNG)}, headers=people["alice"])
        assert fourth.status_code == 409
        listed = c.get(url, headers=people["alice"]).json()
        assert [i["id"] for i in listed] == ids
        raw = c.get(f"/api/journal/images/{ids[0]}", headers=people["alice"])
        assert raw.status_code == 200 and raw.content == PNG
        assert raw.headers["content-type"] == "image/png"
        assert raw.headers["x-content-type-options"] == "nosniff"
        detail = c.get(f"/api/journal/trades/{trade}", headers=people["alice"]).json()
        assert [i["id"] for i in detail["images"]] == ids
        # private: another person gets a 404 for the image and the list
        assert c.get(f"/api/journal/images/{ids[0]}", headers=people["bob"]).status_code == 404
        assert c.delete(f"/api/journal/images/{ids[0]}", headers=people["bob"]).status_code == 404
        gone = c.delete(f"/api/journal/images/{ids[0]}", headers=people["alice"])
        assert gone.status_code == 204
        assert len(c.get(url, headers=people["alice"]).json()) == 2


def test_screenshots_must_be_real_images_of_at_most_5_mb(app, people):
    url = f"/api/journal/trades/{people['trade_a']}/images"
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        svg = c.post(
            url, json={"data": _b64(b"<svg xmlns='http://www.w3.org/2000/svg'/>")},
            headers=people["alice"],
        )  # fmt: skip
        assert svg.status_code == 422
        big = PNG + b"\x00" * (5 * 1024 * 1024)
        too_big = c.post(url, json={"data": _b64(big)}, headers=people["alice"])
        assert too_big.status_code == 422
        other = c.post(
            f"/api/journal/trades/{people['trade_b']}/images",
            json={"data": _b64(PNG)},
            headers=people["alice"],
        )
        assert other.status_code == 404
        viewer = c.post(url, json={"data": _b64(PNG)}, headers=people["vera"])
        assert viewer.status_code == 403


def test_a_screenshot_is_png_or_jpeg_and_a_big_one_is_refused_unread(app, people):
    """REQ-BOOKS-LIM-4: the declared length alone is enough to refuse it."""
    url = f"/api/journal/trades/{people['trade_a']}/images"
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        webp = b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 32
        refused = c.post(url, json={"data": _b64(webp)}, headers=people["alice"])
        assert refused.status_code == 422 and "PNG or JPEG" in refused.json()["detail"]
        jpeg = c.post(url, json={"data": _b64(b"\xff\xd8\xff" + b"0" * 9)}, headers=people["alice"])
        assert jpeg.json()["content_type"] == "image/jpeg"
        huge = c.post(
            url,
            content=b"{",
            headers=people["alice"]
            | {"content-type": "application/json", "content-length": str(7 * 1024 * 1024)},
        )
        assert huge.status_code == 413
        assert huge.json()["detail"] == "a screenshot is at most 5 MB"
        assert len(c.get(url, headers=people["alice"]).json()) == 1


def test_costly_mistakes_are_the_portfolios_own(app, people):
    """REQ-BOOKS-JRN-20 (the rule itself: tests/unit/test_journal_analytics.py)."""
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        got = c.get("/api/journal/mistakes", headers=people["alice"])
        assert got.status_code == 200, got.text
        assert got.json()["flags"] == [] and got.json()["portfolio_id"] == people["pf_a"]
        other = c.get(
            "/api/journal/mistakes",
            params={"portfolio_id": people["pf_a"]},
            headers=people["bob"],
        )
        assert other.status_code == 404


def test_trades_carry_their_return_series(app, people, settings):
    """REQ-BOOKS-INT-1: trades entered before the move to real money read
    paper, and the list filters by series."""
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO live_stage_changes (portfolio_id, from_stage, to_stage, direction,"
            " actor, reason, gate_report_json, created_at) VALUES (?, 'broker_paper',"
            " 'live_small', 'promote', 'user:t', 'go', '{}', '2026-03-04T22:00:00+00:00')",
            [people["pf_a"]],
        )
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        items = c.get("/api/journal/trades", headers=people["alice"]).json()["items"]
        assert [t["series"] for t in items] == ["paper"]
        live = c.get("/api/journal/trades", params={"series": "live"}, headers=people["alice"])
        assert live.json()["total"] == 0


# ---- review history, filters, round-trip CSV and limits ----------------------------
# REQ-BOOKS-JRN-16, JRN-18, JRN-21, JRN-22, LIM-1


def test_each_review_save_is_a_version_with_author_and_time(app, people):
    """REQ-BOOKS-JRN-22: a save never overwrites the one before it."""
    url = f"/api/journal/trades/{people['trade_a']}"
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        empty = c.get(f"{url}/review-history", headers=people["alice"])
        assert empty.status_code == 200 and empty.json()["items"] == []
        first = {"tags": ["breakout"], "review": "clean entry", "followed_plan": True}
        assert c.put(f"{url}/review", json=first, headers=people["alice"]).status_code == 200
        second = {"tags": ["breakout", "earnings"], "mistakes": ["sized too big"]}
        assert c.put(f"{url}/review", json=second, headers=people["alice"]).status_code == 200
        history = c.get(f"{url}/review-history", headers=people["alice"]).json()["items"]
        assert [v["version"] for v in history] == [2, 1]
        newest, oldest = history
        assert newest["tags"] == ["breakout", "earnings"] and newest["review"] is None
        assert newest["mistakes"] == ["sized too big"]
        assert oldest["review"] == "clean entry" and oldest["followed_plan"] is True
        assert all(v["saved_by"].startswith("user:") and v["saved_at"] for v in history)
        # the current review is the last save
        detail = c.get(url, headers=people["alice"]).json()
        assert detail["review"] is None and detail["tags"] == ["breakout", "earnings"]
        # another person's trade, or no such trade, is a 404
        theirs = f"/api/journal/trades/{people['trade_b']}/review-history"
        assert c.get(theirs, headers=people["alice"]).status_code == 404
        assert (
            c.get("/api/journal/trades/999999/review-history", headers=people["alice"]).status_code
            == 404
        )


def test_a_review_version_cannot_be_changed(app, people, settings):
    url = f"/api/journal/trades/{people['trade_a']}/review"
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        assert c.put(url, json={"review": "first"}, headers=people["alice"]).status_code == 200
    with SqliteState(settings.state.path) as state, pytest.raises(Exception, match="append-only"):
        state.execute("UPDATE trade_review_versions SET review = 'rewritten'")


@pytest.fixture
def mixed(people, settings):
    """Alice also has a losing short on DN.US, closed on the 9th."""
    with SqliteState(settings.state.path) as state:
        _fill(state, people["pf_a"], "a3", "DN.US", "sell", 50.0, 6)
        _fill(state, people["pf_a"], "a4", "DN.US", "buy", 55.0, 9)
    return people


def test_trades_and_calendar_filter_by_side_and_outcome(app, mixed):
    """REQ-BOOKS-JRN-21: side and win or loss narrow the list, the calendar
    and the results like every other filter."""
    alice = mixed["alice"]
    with TestClient(app, client=REMOTE, base_url=BASE) as c:

        def tickers(**params):
            r = c.get("/api/journal/trades", params=params, headers=alice)
            assert r.status_code == 200, r.text
            return [t["ticker"] for t in r.json()["items"]]

        assert sorted(tickers()) == ["DN.US", "UP.US"]
        assert tickers(side="short") == ["DN.US"]
        assert tickers(outcome="win") == ["UP.US"]
        assert tickers(outcome="loss", side="long") == []
        assert c.get("/api/journal/trades", params={"side": "up"}, headers=alice).status_code == 422
        cal = c.get("/api/journal/calendar", params={"outcome": "loss"}, headers=alice).json()
        assert [(d["key"], d["pnl"]) for d in cal["days"]] == [("2026-03-09", -50.0)]
        cal = c.get("/api/journal/calendar", params={"ticker": "UP.US"}, headers=alice).json()
        assert [d["key"] for d in cal["days"]] == ["2026-03-05"]
        results = c.get(
            "/api/journal/breakdown", params={"by": "side", "outcome": "win"}, headers=alice
        ).json()
        assert [(g["key"], g["trades"]) for g in results["groups"]] == [("long", 1)]


def test_results_carry_expectancy_and_the_largest_win_and_loss(app, mixed):
    """REQ-BOOKS-JRN-18."""
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        body = c.get("/api/journal/breakdown", headers=mixed["alice"]).json()
    [group] = body["groups"]
    assert group["trades"] == 2
    assert group["expectancy"] == pytest.approx((100.0 - 50.0) / 2)
    assert group["largest_win"] == pytest.approx(100.0)
    assert group["largest_loss"] == pytest.approx(-50.0)
    assert group["profit_factor"] == pytest.approx(2.0)


def test_round_trips_download_as_csv_with_review_fields(app, mixed):
    """REQ-BOOKS-JRN-16: every leg with R, excursions and the review."""
    alice = mixed["alice"]
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        url = f"/api/journal/trades/{mixed['trade_a']}/review"
        body = {"tags": ["=breakout"], "mistakes": ["late"], "review": "ok", "followed_plan": True}
        assert c.put(url, json=body, headers=alice).status_code == 200
        r = c.get("/api/exports/round-trips", headers=alice)
        assert r.status_code == 200, r.text
        assert r.headers["content-type"].startswith("text/csv")
        assert "stonks-round-trips-" in r.headers["content-disposition"]
        rows = list(csv.DictReader(io.StringIO(r.text)))
        assert {row["ticker"] for row in rows} == {"UP.US", "DN.US"}
        up = next(row for row in rows if row["ticker"] == "UP.US")
        assert up["trade_id"] == str(mixed["trade_a"]) and up["status"] == "closed"
        assert float(up["r_multiple"]) == pytest.approx(2.0)
        assert float(up["pnl"]) == pytest.approx(100.0)
        assert up["followed_plan"] == "true" and up["review"] == "ok"
        assert up["tags"] == "'=breakout"  # a formula never reaches a spreadsheet
        assert up["mistakes"] == "late"
        for column in ("mae_pct", "mfe_pct", "exit_efficiency", "exit_trigger", "leg_id"):
            assert column in up
        theirs = c.get(
            "/api/exports/round-trips", params={"portfolio_id": mixed["pf_b"]}, headers=alice
        )
        assert theirs.status_code == 404


def test_a_round_trip_file_cut_by_the_row_cap_says_so(app, mixed, monkeypatch):
    """REQ-BOOKS-X-14: the journal's round trips name the days they hold."""
    monkeypatch.setattr("stonks.app.exports.MAX_EXPORT_ROWS", 1)
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        r = c.get("/api/exports/round-trips", headers=mixed["alice"])
    assert r.status_code == 200, r.text
    assert len(list(csv.DictReader(io.StringIO(r.text)))) == 1
    assert r.headers["x-export-cut"] == "1"
    first, last = r.headers["x-export-range"].split("/")
    assert f"-cut-{first}-to-{last}.csv" in r.headers["content-disposition"]


def test_playbook_and_label_totals_are_capped_and_named(app, people, monkeypatch):
    """REQ-BOOKS-LIM-1 at small caps: the refusal names the limit."""
    monkeypatch.setattr(journal_store, "MAX_PLAYBOOKS", 2)
    monkeypatch.setattr(journal_store, "MAX_DISTINCT_LABELS", 2)
    alice = people["alice"]
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        for name in ("One", "Two"):
            made = c.post("/api/journal/playbooks", json={"name": name}, headers=alice)
            assert made.status_code == 201
        refused = c.post("/api/journal/playbooks", json={"name": "Three"}, headers=alice)
        assert refused.status_code == 422
        assert "2 playbooks" in refused.json()["detail"]
        url = f"/api/journal/trades/{people['trade_a']}/review"
        assert c.put(url, json={"tags": ["a", "b"]}, headers=alice).status_code == 200
        # the same trade may swap its own labels
        assert c.put(url, json={"tags": ["c"]}, headers=alice).status_code == 200
        too_many = c.put(url, json={"tags": ["c", "d", "e"]}, headers=alice)
        assert too_many.status_code == 422
        assert "at most 2 distinct tags" in too_many.json()["detail"]
