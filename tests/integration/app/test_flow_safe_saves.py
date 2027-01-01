"""Safe saves, and what a person reads before a trial and a follow
(REQ-FLOW-VER-2, REQ-FLOW-HONEST-1, REQ-FLOW-TEST-3, -10)."""

from __future__ import annotations

import copy
from datetime import date

import pytest

from stonks.app.errors import NotFoundError
from stonks.app.follow_notes import has_own_sizes
from stonks.app.studio import (
    DraftBacktestRequest,
    DraftCreate,
    DraftMovedError,
    DraftUpdate,
    ValidateRequest,
    studio_service,
)
from stonks.strategies.flow import check
from tests.integration.app.conftest import AUTH
from tests.integration.app.test_studio import TREND
from tests.unit.flow.test_flow_sizing import pair

WINDOW = {"universe": ["UP.US", "DOWN.US"], "start": date(2025, 10, 6), "end": date(2026, 4, 1)}
#: Words of a performance figure. None may come back from writing rules.
FIGURES = ("return", "sharpe", "drawdown", "cagr", "win_rate", "equity", "pnl", "trades")


@pytest.fixture
def studio(services):
    return studio_service(services)


@pytest.fixture
def draft(studio):
    return studio.create_draft(DraftCreate(name="t", spec=TREND))


def _faster(period=8):
    spec = copy.deepcopy(TREND)
    spec["indicators"][0]["period"] = period
    return spec


# ---- saves (REQ-FLOW-VER-2) --------------------------------------------------


def test_a_save_from_an_older_revision_is_refused(studio, draft):
    mine = studio.update_draft(draft.id, DraftUpdate(spec=_faster(), base_revision=1))
    assert (draft.revision, mine.revision) == (1, 2)
    with pytest.raises(DraftMovedError):
        studio.update_draft(draft.id, DraftUpdate(spec=_faster(9), base_revision=1))
    assert studio.get_draft(draft.id) == mine


def test_the_same_save_again_is_accepted_and_adds_nothing(studio, draft):
    """The answer of the first one got lost on the way."""
    body = DraftUpdate(spec=_faster(), base_revision=1)
    first = studio.update_draft(draft.id, body)
    assert studio.update_draft(draft.id, body) == first


def test_the_api_answers_409_with_its_code(client):
    made = client.post("/api/studio/drafts", json={"name": "t", "spec": TREND}, headers=AUTH)
    url = f"/api/studio/drafts/{made.json()['id']}"
    body = {"name": "a", "base_revision": made.json()["revision"]}
    assert client.patch(url, json=body, headers=AUTH).status_code == 200
    refused = client.patch(url, json=body | {"name": "b"}, headers=AUTH)
    assert (refused.status_code, refused.json()["code"]) == (409, "draft_moved")
    assert client.get(url, headers=AUTH).json()["name"] == "a"


def test_a_copy_keeps_the_count_of_its_source(services, studio, draft):
    """Kept apart, "keep mine as a copy" would start the count again."""
    job = studio.submit_backtest(draft.id, DraftBacktestRequest(**WINDOW))
    assert services.jobs.wait(job.id, timeout=120).status == "succeeded"
    mine = studio.create_draft(DraftCreate(name="mine", spec=_faster(), copy_of=draft.id))
    assert studio.checks(mine.id).n_checks == 1
    # unfinished rules too
    wip = studio.create_draft(DraftCreate(name="wip", spec={"version": 1}, copy_of=draft.id))
    assert studio.checks(wip.id).n_checks == 1


def test_only_your_own_draft_can_be_copied(studio, draft):
    with pytest.raises(NotFoundError):
        studio.create_draft(DraftCreate(name="x", spec=TREND, copy_of=draft.id), owner_id="usr_x")
    assert studio.list_drafts(limit=10, offset=0).total == 1


# ---- no figure from an edit (REQ-FLOW-HONEST-1) --------------------------------


def _names(value) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {n for v in value.values() for n in _names(v)}
    return {n for v in value for n in _names(v)} if isinstance(value, list) else set()


def test_writing_rules_starts_no_test_and_answers_no_figure(services, client):
    with services.context.state() as state:
        before = state.sql("SELECT COUNT(*) FROM jobs")[0][0]
    made = client.post("/api/studio/drafts", json={"name": "t", "spec": TREND}, headers=AUTH)
    url = f"/api/studio/drafts/{made.json()['id']}"
    answers = [
        made,
        client.patch(url, json={"spec": _faster()}, headers=AUTH),
        client.get(url, headers=AUTH),
        client.post("/api/studio/spec/validate", json={"spec": _faster()}, headers=AUTH),
        client.post(f"{url}/validate", json={"tickers": ["UP.US"]}, headers=AUTH),
        client.get(f"{url}/jobs", headers=AUTH),
    ]
    for answer in answers:
        assert answer.status_code < 300, answer.text
        found = {n for n in _names(answer.json()) if any(f in n.lower() for f in FIGURES)}
        assert found == set(), answer.url
    with services.context.state() as state:
        assert state.sql("SELECT COUNT(*) FROM jobs")[0][0] == before


def test_an_old_result_is_marked_once_the_rules_trade_differently(services, studio, draft):
    job = studio.submit_backtest(draft.id, DraftBacktestRequest(**WINDOW))
    services.jobs.wait(job.id, timeout=120)
    assert studio.latest_jobs(draft.id).backtest.rules_changed is False
    studio.update_draft(draft.id, DraftUpdate(spec=TREND | {"hypothesis": "Winners keep winning"}))
    assert studio.latest_jobs(draft.id).backtest.rules_changed is False
    studio.update_draft(draft.id, DraftUpdate(spec=_faster()))
    assert studio.latest_jobs(draft.id).backtest.rules_changed is True


# ---- before Put on trial (REQ-FLOW-TEST-10) -------------------------------------


def _trades_daily(services, *names):
    services.context.settings.production.universe = list(names)


def test_names_the_daily_run_does_not_trade_are_counted_and_five_named(services, studio):
    _trades_daily(services, "UP.US")
    names = ["UP.US", *(f"X{i}.US" for i in range(7))]
    spec = TREND | {"universe": {"asset_classes": ["equity"], "tickers": names}}
    check = studio.trial_check(studio.create_draft(DraftCreate(name="t", spec=spec)).id)
    assert (check.n_names, check.n_untraded, check.n_traded_daily) == (8, 7, 1)
    assert check.untraded == names[1:6]


def test_without_names_of_its_own_the_newest_test_counts(services, studio, draft):
    _trades_daily(services, "UP.US")
    assert studio.trial_check(draft.id).n_names == 0
    job = studio.submit_backtest(draft.id, DraftBacktestRequest(**WINDOW))
    services.jobs.wait(job.id, timeout=120)
    check = studio.trial_check(draft.id)
    assert (check.n_names, check.untraded) == (2, ["DOWN.US"])


def test_unfinished_rules_have_no_names_yet(studio):
    draft = studio.create_draft(DraftCreate(name="wip", spec={"universe": "soon"}))
    assert studio.trial_check(draft.id).n_names == 0


def test_an_empty_daily_list_trades_none_of_them(services, studio):
    _trades_daily(services)
    spec = TREND | {"universe": {"asset_classes": ["equity"], "tickers": ["UP.US"]}}
    check = studio.trial_check(studio.create_draft(DraftCreate(name="t", spec=spec)).id)
    assert (check.n_untraded, check.n_traded_daily) == (1, 0)


def test_the_smoke_check_still_runs(studio, draft):
    assert studio.validate_draft(draft.id, ValidateRequest()).valid


# ---- before a follow (REQ-FLOW-TEST-3) -------------------------------------------


def test_a_portfolio_that_sizes_the_book_says_so(client, services, studio, seeded):
    sid = studio.register_draft(
        studio.create_draft(DraftCreate(name="t", spec=TREND)).id
    ).registered_strategy_id

    def notes(strategy_id):
        answer = client.get(
            "/api/subscriptions/notes", params={"strategy_id": strategy_id}, headers=AUTH
        )
        assert answer.status_code == 200, answer.text
        return {n["portfolio_id"]: n for n in answer.json()["portfolios"]}

    settings = services.context.settings.production
    settings.construction = settings.construction.model_copy(
        update={"method": "inverse_vol", "params": {}}
    )
    found = notes(sid)
    assert found and all(n["own_exits_ignored"] for n in found.values())
    assert not any(n["scores_differ"] for n in found.values())
    # only rule strategies have rules of their own to ignore
    assert notes(seeded["active_id"]) == {}

    settings.construction = settings.construction.model_copy(update={"method": "single_winner"})
    followed = {
        s["portfolio_id"]
        for s in client.get("/api/subscriptions", headers=AUTH).json()["items"]
        if s["enabled"] and s["mode"] != "notify"
    }
    found = notes(sid)
    assert set(found) == followed
    assert all(n["scores_differ"] and not n["own_exits_ignored"] for n in found.values())
    assert not any(n["own_sizes_ignored"] or n["shorts_not_allowed"] for n in found.values())


def test_a_mixed_portfolio_says_it_sets_the_sizes(client, services, studio, seeded):
    """REQ-FLOW-BLOCK-9, and a pair that shorts where it may not (-11)."""
    settings = services.context.settings.production
    settings.construction = settings.construction.model_copy(update={"method": "single_winner"})

    def notes(spec):
        draft = studio.create_draft(DraftCreate(name="t", spec=spec))
        sid = studio.register_draft(draft.id).registered_strategy_id
        answer = client.get("/api/subscriptions/notes", params={"strategy_id": sid}, headers=AUTH)
        return answer.json()["portfolios"]

    sized = copy.deepcopy(TREND)
    sized["sizing"] = {
        **sized.get("sizing", {}),
        "own": {"kind": "volatility", "swing": 0.03, "period": 20, "cap": 0.25},
    }
    found = notes(sized)
    assert found and all(n["own_sizes_ignored"] and n["scores_differ"] for n in found)
    assert not any(n["shorts_not_allowed"] for n in found)

    rules = check(pair(["UP.US", "DOWN.US"], also_short=True)).rules
    found = notes(rules.model_dump(mode="json"))
    assert found and all(n["shorts_not_allowed"] for n in found)


@pytest.mark.parametrize(
    ("class_path", "params"),
    [
        ("stonks.strategies.examples.fixed_mix:FixedMix", {}),
        ("stonks.strategies.examples.market_switch:MarketSwitch", {}),
        (
            "stonks.strategies.regime:RegimeFilter",
            {"inner_class_path": "stonks.strategies.examples.fixed_mix:FixedMix"},
        ),
    ],
)
def test_a_strategy_with_typed_shares_says_so_too(class_path, params):
    """60/40 is not 60/40 in a portfolio that sizes by score (REQ-LEAD-DRAW-2)."""
    assert has_own_sizes(class_path, params)


@pytest.mark.parametrize(
    "class_path",
    [
        "stonks.strategies.examples.momentum:Momentum",
        "stonks.strategies.examples.gone:Gone",
        "stonks_user_strategies.mine:Mine",
    ],
)
def test_other_strategies_leave_the_sizes_to_the_portfolio(class_path):
    assert not has_own_sizes(class_path, {})
