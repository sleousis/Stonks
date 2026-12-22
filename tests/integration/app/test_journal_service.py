"""JournalService over a real lake (roadmap 23.3): excursions from stored
daily bars, the open-leg mark, and base-currency conversion."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pandas as pd
import pytest

from stonks.accounts import DEFAULT_PORTFOLIO_ID, Scope
from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError, ValidationError
from stonks.app.journal import AnnotationRequest, JournalService, PlaybookCreate, TradeFilter
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

NOW = datetime(2026, 3, 31, tzinfo=UTC)
OPERATOR = Scope.service("cli")


def _fill(state, pf, cid, ticker, side, qty, price, ts) -> int:
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, created_at,"
        " updated_at, portfolio_id, origin) VALUES (?, ?, ?, ?, 'market', 'filled', ?, ?, ?,"
        " 'manual')",
        [cid, ticker, side, qty, ts, ts, pf],
    )
    cur = state.execute(
        "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at, portfolio_id)"
        " VALUES (?, ?, ?, ?, 0, ?, ?)",
        [cid, ticker, qty, price, ts, pf],
    )
    return int(cur.lastrowid or 0)


@pytest.fixture
def service(settings, seeded):
    return JournalService(AppContext(settings), now=NOW)


def test_default_book_trades_have_excursions_from_lake_bars(service):
    page = service.trades(DEFAULT_PORTFOLIO_ID)
    assert page.total >= 1
    leg = page.items[0]
    assert leg.ticker == "UP.US" and leg.is_open
    assert leg.sleeve == "bah_active"
    assert leg.mfe_pct is not None and leg.mfe_pct > 0  # UP.US rises every day
    assert leg.mae_pct is not None and leg.mae_pct <= 0
    assert leg.exit_price > leg.entry_price


def test_manual_round_trip_in_a_foreign_base_currency_needs_an_fx_rate(settings, seeded):
    lake = DuckDBLake(settings.lake.path)
    try:
        lake.con.execute("UPDATE instruments SET currency = 'USD' WHERE id = 'FLAT.US'")
    finally:
        lake.close()
    with SqliteState(settings.state.path) as state:
        state.execute(
            "UPDATE portfolios SET base_currency = 'EUR' WHERE id = ?", [DEFAULT_PORTFOLIO_ID]
        )
        _fill(state, DEFAULT_PORTFOLIO_ID, "m1", "FLAT.US", "buy", 4, 50.0, "2026-03-23T15:00:00")
        _fill(state, DEFAULT_PORTFOLIO_ID, "m2", "FLAT.US", "sell", 4, 52.0, "2026-03-24T15:00:00")
    service = JournalService(AppContext(settings), now=NOW)
    page = service.trades(DEFAULT_PORTFOLIO_ID, TradeFilter(sleeve="manual"))
    [leg] = page.items
    assert leg.pnl == pytest.approx(8.0)
    assert (leg.currency, leg.pnl_base) == ("USD", None)
    cal = service.calendar(DEFAULT_PORTFOLIO_ID)
    assert cal.unconverted == 1 and cal.fx_missing == ["USD"]
    # REQ-BOOKS-X-12: with a rate, the trade and the calendar say its day
    lake = DuckDBLake(settings.lake.path)
    try:
        lake.upsert_fx_rates(
            pd.DataFrame(
                [
                    {
                        "base_currency": "EUR",
                        "quote_currency": "USD",
                        "observation_date": date(2026, 3, 23),
                        "rate": 1.25,
                        "source": "fake",
                    }
                ]
            )
        )
    finally:
        lake.close()
    [leg] = service.trades(DEFAULT_PORTFOLIO_ID, TradeFilter(sleeve="manual")).items
    assert (leg.pnl_base, leg.fx_date) == (pytest.approx(6.4), date(2026, 3, 23))
    cal = service.calendar(DEFAULT_PORTFOLIO_ID)
    assert cal.fx_first_day == cal.fx_last_day == date(2026, 3, 23)
    assert cal.fx_stale_day is None  # one day old
    # REQ-BOOKS-ST-3: a trade closed weeks after the last rate says its day
    with SqliteState(settings.state.path) as state:
        _fill(state, DEFAULT_PORTFOLIO_ID, "m3", "FLAT.US", "buy", 4, 50.0, "2026-04-20T15:00:00")
        _fill(state, DEFAULT_PORTFOLIO_ID, "m4", "FLAT.US", "sell", 4, 52.0, "2026-04-21T15:00:00")
    later = JournalService(AppContext(settings), now=datetime(2026, 4, 30, tzinfo=UTC))
    assert later.calendar(DEFAULT_PORTFOLIO_ID).fx_stale_day == date(2026, 3, 23)
    assert later.breakdown(DEFAULT_PORTFOLIO_ID, by="plan").fx_stale_day == date(2026, 3, 23)
    # flat bars: high 50.5 and low 49.5 around a 50 entry
    assert leg.mae_pct == pytest.approx(-0.01)
    assert leg.exit_efficiency == pytest.approx(1.0)


def test_operator_reviews_and_errors(settings, seeded, service):
    trade_id = service.trades(DEFAULT_PORTFOLIO_ID).items[0].trade_id
    pb = service.create_playbook(OPERATOR, PlaybookCreate(name="Trend"))
    saved = service.annotate(
        OPERATOR,
        DEFAULT_PORTFOLIO_ID,
        trade_id,
        AnnotationRequest(tags=["core"], playbook_id=pb.id, followed_plan=True),
    )
    assert saved.updated_by == "service:cli"
    assert [p.name for p in service.playbooks(OPERATOR)] == ["Trend"]
    detail = service.trade(DEFAULT_PORTFOLIO_ID, trade_id)
    assert detail.playbook_name == "Trend" and detail.tags == ["core"]
    with pytest.raises(NotFoundError):
        service.annotate(OPERATOR, DEFAULT_PORTFOLIO_ID, 999_999, AnnotationRequest())
    with pytest.raises(ValidationError):
        service.annotate(
            OPERATOR, DEFAULT_PORTFOLIO_ID, trade_id, AnnotationRequest(tags=["x" * 41])
        )
    with pytest.raises(ValidationError):
        service.breakdown(DEFAULT_PORTFOLIO_ID, by="colour")  # type: ignore[arg-type]


def test_acting_as_a_viewer_from_the_shell_cannot_write(settings, seeded, service):
    """``stonks journal ... --user`` acts with a bare Scope: a viewer is
    refused like the API refuses them."""
    from stonks.accounts import Role
    from stonks.auth.errors import PermissionDenied

    viewer = Scope(user_id="usr_viewer", role=Role.VIEWER)
    trade_id = service.trades(DEFAULT_PORTFOLIO_ID).items[0].trade_id
    with pytest.raises(PermissionDenied):
        service.annotate(viewer, DEFAULT_PORTFOLIO_ID, trade_id, AnnotationRequest(tags=["x"]))
    with pytest.raises(PermissionDenied):
        service.create_playbook(viewer, PlaybookCreate(name="Mine"))


@pytest.mark.parametrize(
    ("sort", "direction", "expected"),
    [
        ("pnl", "desc", [8.0, 2.0, -6.0]),
        ("pnl", "asc", [-6.0, 2.0, 8.0]),
        # held: 3 days, 2 days, 1 day
        ("held", "desc", [-6.0, 2.0, 8.0]),
        ("held", "asc", [8.0, 2.0, -6.0]),
    ],
)
def test_trades_sort_by_a_column_across_every_page(settings, seeded, sort, direction, expected):
    """The trades table sorts on the server, so the order holds across pages."""
    with SqliteState(settings.state.path) as state:
        fills = [
            ("s1", "buy", 4, 50.0, "2026-03-20T15:00:00"),
            ("s2", "sell", 4, 52.0, "2026-03-21T15:00:00"),
            ("s3", "buy", 2, 50.0, "2026-03-23T15:00:00"),
            ("s4", "sell", 2, 51.0, "2026-03-25T15:00:00"),
            ("s5", "buy", 3, 50.0, "2026-03-25T16:00:00"),
            ("s6", "sell", 3, 48.0, "2026-03-28T16:00:00"),
        ]
        for cid, side, qty, price, ts in fills:
            _fill(state, DEFAULT_PORTFOLIO_ID, cid, "FLAT.US", side, qty, price, ts)
    service = JournalService(AppContext(settings), now=NOW)
    manual = TradeFilter(sleeve="manual")
    page = service.trades(DEFAULT_PORTFOLIO_ID, manual, sort=sort, direction=direction, limit=2)
    rest = service.trades(
        DEFAULT_PORTFOLIO_ID, manual, sort=sort, direction=direction, limit=2, offset=2
    )
    pnls = [leg.pnl for leg in [*page.items, *rest.items]]
    assert pnls == pytest.approx(expected)


def _audit_rows(settings) -> list[dict]:
    import json

    with SqliteState(settings.state.path) as state:
        rows = state.sql(
            "SELECT * FROM audit_log WHERE action LIKE 'journal.%' ORDER BY id",
        )
        return [{**dict(r), "details": json.loads(r["details_json"])} for r in rows]


def test_every_journal_write_is_audited_with_old_and_new_values(settings, seeded, service):
    """REQ-BOOKS-X-8. Free text appears as its length, never as words."""
    import base64
    from datetime import date

    from stonks.app.journal import DayNoteRequest, ImageUpload, PlaybookUpdate

    pf = DEFAULT_PORTFOLIO_ID
    trade_id = service.trades(pf).items[0].trade_id
    pb = service.create_playbook(OPERATOR, PlaybookCreate(name="Trend", description="buy strength"))
    service.update_playbook(OPERATOR, pb.id, PlaybookUpdate(name="Momentum", archived=True))
    service.annotate(OPERATOR, pf, trade_id, AnnotationRequest(tags=["core"], review="secret plan"))
    service.annotate(OPERATOR, pf, trade_id, AnnotationRequest(tags=["b", "a"], followed_plan=True))
    service.save_day_note(OPERATOR, pf, date(2026, 3, 30), DayNoteRequest(plan="secret day"))
    service.save_day_note(OPERATOR, pf, date(2026, 3, 30), DayNoteRequest())
    png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 16).decode()
    image = service.add_image(OPERATOR, pf, trade_id, ImageUpload(data=png))
    service.delete_image(OPERATOR, pf, image.id)

    rows = _audit_rows(settings)
    assert {r["actor"] for r in rows} == {"service:cli"}
    seen = [(r["action"], r["target_id"], r["portfolio_id"], r["details"]) for r in rows]
    trend = {"name": "Trend", "description_chars": 12, "archived": False}
    first = {
        "tags": ["core"],
        "mistakes": [],
        "playbook_id": None,
        "followed_plan": None,
        "review_chars": 11,
    }
    second = {**first, "tags": ["a", "b"], "followed_plan": True, "review_chars": 0}
    note = {"plan_chars": 10, "review_chars": 0}
    shot = {"trade_id": trade_id, "size_bytes": 24}
    assert seen == [
        ("journal.playbook.create", pb.id, None, {"old": None, "new": trend}),
        (
            "journal.playbook.update",
            pb.id,
            None,
            {"old": trend, "new": {**trend, "name": "Momentum", "archived": True}},
        ),
        ("journal.review", str(trade_id), pf, {"old": None, "new": first}),
        ("journal.review", str(trade_id), pf, {"old": first, "new": second}),
        ("journal.day_note", "2026-03-30", pf, {"old": None, "new": note}),
        ("journal.day_note", "2026-03-30", pf, {"old": note, "new": None}),
        ("journal.image.add", image.id, pf, {"old": None, "new": shot}),
        ("journal.image.delete", image.id, pf, {"old": shot, "new": None}),
    ]
    assert "secret" not in str(rows)


def test_a_refused_review_leaves_no_audit_row(settings, seeded, service):
    trade_id = service.trades(DEFAULT_PORTFOLIO_ID).items[0].trade_id
    with pytest.raises(NotFoundError):
        service.annotate(
            OPERATOR, DEFAULT_PORTFOLIO_ID, trade_id, AnnotationRequest(playbook_id="pbk_nope")
        )
    assert _audit_rows(settings) == []
