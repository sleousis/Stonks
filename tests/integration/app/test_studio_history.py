"""Studio drafts: revision history (REQ-STRAT-STUDIO-18), duplicate and
start from a registered strategy (REQ-STRAT-STUDIO-19), tunable values in a
draft lab run (REQ-STRAT-STUDIO-20) and the audit rows (REQ-STRAT-AUD-1)."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta

import pytest

import stonks.app.draft_history as history_module
import stonks.app.studio as studio_module
from stonks.app.context import AppContext
from stonks.app.draft_history import REVISION_JOIN
from stonks.app.errors import NotFoundError, ValidationError
from stonks.app.services import Services, default_strategy_sources
from stonks.app.studio import (
    DraftCreate,
    DraftUpdate,
    RuleStrategySource,
    StudioService,
    studio_service,
)
from stonks.lab.lineage import LineageStore
from tests.integration.app.test_studio import TREND, _lab


@pytest.fixture
def svc(settings, seeded, fake_source):
    ctx = AppContext(settings, source_factory=lambda: fake_source)
    services = Services.create(
        ctx, strategy_sources=[*default_strategy_sources(), RuleStrategySource()]
    )
    services.start()
    yield services
    services.shutdown()


@pytest.fixture
def studio(svc) -> StudioService:
    return studio_service(svc)


class _Clock:
    """Moves the Studio's clock forward between saves."""

    def __init__(self) -> None:
        self.at = datetime(2026, 12, 1, 9, 0)

    def __call__(self) -> str:
        return self.at.isoformat(timespec="microseconds") + "+00:00"


@pytest.fixture
def clock(monkeypatch) -> _Clock:
    c = _Clock()
    monkeypatch.setattr(studio_module, "_now", c)
    monkeypatch.setattr(history_module, "_now", c)
    return c


def _audit(svc, draft_id: str) -> list[tuple[str, str, dict]]:
    with svc.context.state() as state:
        rows = state.sql(
            "SELECT actor, action, details_json FROM audit_log"
            " WHERE target_kind = 'strategy_draft' AND target_id = ? ORDER BY id",
            [draft_id],
        )
    return [(r["actor"], r["action"], json.loads(r["details_json"])) for r in rows]


def _slower(spec: dict, period: int) -> dict:
    out = json.loads(json.dumps(spec))
    out["indicators"][1]["period"] = period
    return out


# ---- revisions --------------------------------------------------------------


def test_a_draft_keeps_its_revisions_and_restores_an_earlier_one(studio, clock):
    draft = studio.create_draft(DraftCreate(name="Trend", spec=TREND), actor="user:a")
    clock.at += REVISION_JOIN + timedelta(minutes=1)
    studio.update_draft(draft.id, DraftUpdate(spec=_slower(TREND, 30)), actor="user:a")
    clock.at += REVISION_JOIN + timedelta(minutes=1)
    studio.update_draft(draft.id, DraftUpdate(name="Slow trend"), actor="user:a")

    history = studio.revisions(draft.id, limit=10, offset=0)
    assert [(r.number, r.change) for r in history.items] == [
        (3, "renamed"),
        (2, "edited"),
        (1, "created"),
    ]
    assert history.current == 3
    assert history.items[2].spec["indicators"][1]["period"] == 20

    clock.at += timedelta(minutes=1)
    restored = studio.restore_revision(draft.id, 1, actor="user:a")
    assert restored.name == "Trend"
    assert restored.spec["indicators"][1]["period"] == 20
    after = studio.revisions(draft.id, limit=10, offset=0)
    assert (after.items[0].number, after.items[0].change, after.items[0].restored_from) == (
        4,
        "restored",
        1,
    )
    assert after.total == 4  # nothing was lost by the restore


def test_autosaves_within_ten_minutes_join_one_revision(studio, clock):
    draft = studio.create_draft(DraftCreate(name="Trend", spec=TREND), actor="user:a")
    for period in (21, 22, 23):
        clock.at += timedelta(minutes=2)
        studio.update_draft(draft.id, DraftUpdate(spec=_slower(TREND, period)), actor="user:a")
    history = studio.revisions(draft.id, limit=10, offset=0)
    assert [(r.number, r.change) for r in history.items] == [(2, "edited"), (1, "created")]
    assert history.items[0].spec["indicators"][1]["period"] == 23
    # a save that changes nothing adds nothing
    studio.update_draft(draft.id, DraftUpdate(spec=_slower(TREND, 23)), actor="user:a")
    assert studio.revisions(draft.id, limit=10, offset=0).total == 2


def test_restoring_a_missing_revision_is_a_404(studio):
    draft = studio.create_draft(DraftCreate(name="Trend", spec=TREND))
    with pytest.raises(NotFoundError):
        studio.restore_revision(draft.id, 9)


def test_revisions_go_with_their_draft(studio, svc):
    draft = studio.create_draft(DraftCreate(name="Trend", spec=TREND))
    studio.delete_draft(draft.id)
    with svc.context.state() as state:
        left = state.sql("SELECT COUNT(*) FROM draft_revisions WHERE draft_id = ?", [draft.id])
    assert left[0][0] == 0


def _edit_blocks(studio, draft_id: str, *edits: dict) -> None:
    from stonks.app.studio_flow import FlowEditRequest

    revision = studio.flow.get(draft_id).revision
    studio.flow.edit(
        draft_id, FlowEditRequest.model_validate({"revision": revision, "edits": list(edits)})
    )


def _period(studio, draft_id: str) -> int:
    with studio._ctx.state() as state:
        flow = state.sql("SELECT flow_json FROM strategy_drafts WHERE id = ?", [draft_id])[0][0]
    fast = next(b for b in json.loads(flow)["blocks"] if b["id"] == "fast")
    return fast["set"]["period"]


def test_a_blocks_edit_is_a_version_and_going_back_brings_the_blocks_back(studio, clock):
    draft = studio.create_draft(DraftCreate(name="Trend", spec=TREND), owner_id=None)
    clock.at += REVISION_JOIN + timedelta(minutes=1)
    _edit_blocks(studio, draft.id, {"op": "set_fields", "id": "fast", "set": {"period": 7}})
    clock.at += REVISION_JOIN + timedelta(minutes=1)
    _edit_blocks(studio, draft.id, {"op": "set_fields", "id": "fast", "set": {"period": 9}})
    # a move of a block alone is not a version
    _edit_blocks(studio, draft.id, {"op": "set_view", "id": "fast", "view": {"x": 40, "y": 8}})

    history = studio.revisions(draft.id, limit=10, offset=0)
    assert [(r.number, r.change) for r in history.items] == [
        (3, "edited"),
        (2, "edited"),
        (1, "created"),
    ]
    before = studio.get_draft(draft.id).revision
    restored = studio.restore_revision(draft.id, 2)
    assert _period(studio, draft.id) == 7
    assert restored.spec["indicators"][0]["period"] == 7
    assert restored.revision == before + 1  # a page opened before cannot overwrite it


def test_a_copy_keeps_the_blocks_and_counts_as_the_same_strategy(studio, svc):
    draft = studio.create_draft(DraftCreate(name="Trend", spec=TREND), owner_id=None)
    _edit_blocks(studio, draft.id, {"op": "set_fields", "id": "fast", "set": {"period": 7}})
    copy = studio.duplicate_draft(draft.id)
    assert _period(studio, copy.id) == 7
    assert copy.name == "Copy of Trend"
    assert studio.flow.get(copy.id).document.name == "Copy of Trend"
    with svc.context.state() as state:
        rows = state.sql(
            "SELECT id, lineage_id FROM strategy_drafts WHERE id IN (?, ?)", [draft.id, copy.id]
        )
    lineages = {r["id"]: r["lineage_id"] for r in rows}
    assert lineages[copy.id] is not None and lineages[copy.id] == lineages[draft.id]


# ---- duplicate and start from a strategy -----------------------------------


def test_duplicate_makes_a_fresh_copy_named_copy_of(studio, svc):
    draft = studio.create_draft(DraftCreate(name="Trend", spec=TREND), owner_id=None)
    copy = studio.duplicate_draft(draft.id)
    assert copy.id != draft.id
    assert copy.name == "Copy of Trend"
    assert copy.spec == draft.spec
    assert copy.status == "draft" and copy.registered_strategy_id is None
    history = studio.revisions(copy.id, limit=10, offset=0)
    assert [r.change for r in history.items] == ["duplicated"]
    assert _audit(svc, copy.id)[0][2] == {"kind": "rule", "copied_from": draft.id}


def test_a_long_name_still_fits_after_copy_of(studio):
    draft = studio.create_draft(DraftCreate(name="x" * 100, spec=TREND))
    assert len(studio.duplicate_draft(draft.id).name) == 100


def test_a_draft_starts_from_a_registered_rule_strategy(studio):
    source = studio.create_draft(DraftCreate(name="Trend", spec=TREND))
    sid = studio.register_draft(source.id).registered_strategy_id
    copy = studio.draft_from_strategy(sid)
    assert copy.name == "Copy of trend"  # the rules' own name
    assert [(i["id"], i["period"]) for i in copy.spec["indicators"]] == [("fast", 5), ("slow", 20)]
    assert copy.status == "draft"
    with pytest.raises(NotFoundError):
        studio.draft_from_strategy("nope")


def _lineage(svc, draft_id: str) -> str:
    with svc.context.state() as state:
        rows = state.sql("SELECT lineage_id FROM strategy_drafts WHERE id = ?", [draft_id])
    return rows[0][0]


def test_a_copy_of_your_own_tuned_strategy_goes_on_counting_its_checks(studio, svc):
    """P2: a lab run may register rules it tuned, so they no longer say what
    the draft says. A copy of them is still the same idea of the same person."""
    source = studio.create_draft(DraftCreate(name="Trend", spec=TREND))
    sid = studio.register_draft(source.id).registered_strategy_id
    with svc.context.state() as state:
        params = json.loads(
            state.sql("SELECT params_json FROM strategies WHERE id = ?", [sid])[0][0]
        )
        params["spec"] = _slower(params["spec"], 37)
        state.execute(
            "UPDATE strategies SET params_json = ? WHERE id = ?", [json.dumps(params), sid]
        )
    copy = studio.draft_from_strategy(sid)
    assert copy.spec["indicators"][1]["period"] == 37
    assert _lineage(svc, copy.id) == _lineage(svc, source.id)


@pytest.mark.lockbox
def test_a_copy_of_somebody_elses_strategy_keeps_back_their_months(studio, svc, monkeypatch):
    """A copy a year later opens no month its author's tests keep back."""
    monkeypatch.setattr("stonks.app.lab_lockbox._today", lambda: date(2026, 1, 15))
    with svc.context.state() as state:
        for user in ("usr_a", "usr_b"):
            state.execute(
                "INSERT INTO users (id, email, display_name, role, kind, status, created_at)"
                " VALUES (?, ?, ?, 'trader', 'human', 'active', '2026-01-01T00:00:00+00:00')",
                [user, f"{user}@example.com", user],
            )
    source = studio.create_draft(DraftCreate(name="Trend", spec=TREND), owner_id="usr_a")
    sid = studio.register_draft(source.id).registered_strategy_id
    monkeypatch.setattr("stonks.app.lab_lockbox._today", lambda: date(2027, 1, 15))
    copy = studio.draft_from_strategy(sid, owner_id="usr_b")
    own = studio.create_draft(DraftCreate(name="Own", spec=_slower(TREND, 33)), owner_id="usr_b")
    assert _lineage(svc, copy.id) != _lineage(svc, source.id)
    with svc.context.state() as state:
        ends = {
            r["id"]: r["practice_end"]
            for r in state.sql("SELECT id, practice_end FROM flow_lineages")
        }
    assert ends[_lineage(svc, copy.id)] == ends[_lineage(svc, source.id)] == "2025-01-14"
    assert ends[_lineage(svc, own.id)] == "2026-01-14"


def _saw(svc, draft_id: str, n: int, *, tries: int = 1) -> None:
    """``n`` results of the draft somebody saw, each of ``tries`` settings."""
    with svc.context.state() as state:
        store = LineageStore(state)
        lineage = _lineage(svc, draft_id)
        for i in range(n):
            look = store.open_look(
                lineage,
                f"{draft_id}-{i}",
                meaning="m",
                kind="backtest",
                start=date(2020, 1, 1),
                end=date(2023, 1, 1),
            )
            store.show(look, n_trials=tries)


def test_a_copy_of_somebody_elses_strategy_keeps_their_count_in_view(studio, svc):
    """REQ-LEAD-LIB-6: the best of twelve tries stays the best of twelve
    tries. The copy's own count starts at nothing, and the author hears of
    no copy."""
    with svc.context.state() as state:
        for user in ("usr_a", "usr_b", "usr_c"):
            state.execute(
                "INSERT INTO users (id, email, display_name, role, kind, status, created_at)"
                " VALUES (?, ?, ?, 'trader', 'human', 'active', '2026-01-01T00:00:00+00:00')",
                [user, f"{user}@example.com", user],
            )
    source = studio.create_draft(DraftCreate(name="Trend", spec=TREND), owner_id="usr_a")
    _saw(svc, source.id, 3, tries=4)
    sid = studio.register_draft(source.id, actor="user:usr_a").registered_strategy_id
    copy = studio.draft_from_strategy(sid, owner_id="usr_b", actor="user:usr_b")
    checks = studio.checks(copy.id)
    assert (checks.n_checks, checks.n_checks_before, checks.n_checks_person) == (0, 3, 0)
    with svc.context.state() as state:
        store = LineageStore(state)
        assert store.evidence(_lineage(svc, copy.id)).n_before == 12

    # copied again: raised to the newest count, never added twice
    _saw(svc, source.id, 4, tries=4)
    again = studio.draft_from_strategy(sid, owner_id="usr_b", actor="user:usr_b")
    assert studio.checks(again.id).n_checks_before == 4

    # a copy of the copy carries both
    _saw(svc, copy.id, 2)
    theirs = studio.register_draft(copy.id, actor="user:usr_b").registered_strategy_id
    third = studio.draft_from_strategy(theirs, owner_id="usr_c", actor="user:usr_c")
    assert studio.checks(third.id).n_checks_before == 6

    # the author's own copy is the same strategy, and nobody told them
    own = studio.draft_from_strategy(sid, owner_id="usr_a", actor="user:usr_a")
    assert studio.checks(own.id).n_checks_before == 0
    with svc.context.state() as state:
        told = state.sql("SELECT COUNT(*) FROM alerts")[0][0]
        told += state.sql("SELECT COUNT(*) FROM notification_outbox")[0][0]
    assert told == 0


def test_a_code_strategy_cannot_start_a_rule_draft(studio, svc):
    with svc.context.state() as state:
        state.execute(
            "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
            " VALUES ('code_1', 'stonks_user_strategies.x:X', '{}', 'shadow', 'now', 'now')"
        )
    with pytest.raises(ValidationError, match="Studio rules"):
        studio.draft_from_strategy("code_1")


# ---- audit ------------------------------------------------------------------


def test_each_draft_action_writes_one_audit_row_without_the_rules(studio, svc):
    draft = studio.create_draft(DraftCreate(name="Secret plan", spec=TREND), actor="user:a")
    studio.update_draft(draft.id, DraftUpdate(spec=_slower(TREND, 30)), actor="user:a")
    studio.update_draft(draft.id, DraftUpdate(name="Other plan"), actor="user:a")
    sid = studio.register_draft(draft.id, actor="user:a").registered_strategy_id
    studio.delete_draft(draft.id, actor="user:a")
    rows = _audit(svc, draft.id)
    assert [(a, action) for a, action, _ in rows] == [
        ("user:a", "studio.draft.created"),
        ("user:a", "studio.draft.renamed"),
        ("user:a", "studio.draft.trial"),
        ("user:a", "studio.draft.deleted"),
    ]
    assert rows[2][2] == {"strategy_id": sid}
    text = json.dumps([d for *_, d in rows])
    assert "Secret" not in text and "Other" not in text and "indicators" not in text


def test_a_code_save_is_audited_with_a_fingerprint_only(studio, svc, settings):
    from tests.integration.app.test_studio import GOOD_CODE

    settings.api.allow_code_strategies = True
    draft = studio.create_draft(
        DraftCreate(name="c", kind="code", source_code=GOOD_CODE), actor="user:a"
    )
    studio.update_draft(draft.id, DraftUpdate(source_code=GOOD_CODE + "\n# v2\n"), actor="user:a")
    rows = _audit(svc, draft.id)
    assert [action for _, action, _ in rows] == ["studio.draft.created", "studio.draft.code_saved"]
    assert set(rows[1][2]) == {"kind", "code_sha256"}
    assert "AlwaysUp" not in json.dumps(rows)


# ---- tunables in a draft lab run -------------------------------------------


def test_a_draft_lab_run_tunes_the_marked_values_and_counts_every_trial(svc, studio):
    spec = TREND | {"tunables": [{"path": "indicators[0].period", "low": 3, "high": 8}]}
    draft = studio.create_draft(DraftCreate(name="Tuned", spec=spec))
    done = svc.jobs.wait(studio.submit_lab_run(draft.id, _lab(budget=4)).id, timeout=180)
    assert done.status == "succeeded", done.error
    best = done.result["best_params"]
    assert 3 <= best["spec"]["indicators"][0]["period"] <= 8
    page = studio.backtests(draft.id, limit=10, offset=0)
    assert page.n_lab_trials == 4


# ---- benchmarks on the draft's backtest ------------------------------------


def test_a_draft_backtest_stands_next_to_a_ticker_and_the_equal_weight_universe(svc, studio):
    """REQ-STRAT-STUDIO-24 (P15): buy and hold of the benchmark and of the
    equal-weight universe, on the same dates and capital."""
    from tests.integration.app.test_studio import _bt

    draft = studio.create_draft(DraftCreate(name="t", spec=TREND))
    done = svc.jobs.wait(studio.submit_backtest(draft.id, _bt(benchmark="UP.US")).id, timeout=120)
    assert done.status == "succeeded", done.error
    result = done.result
    assert result["benchmark"]["name"] == "UP.US"
    assert result["equal_weight"]["name"] == "EW"
    assert sorted(result["equal_weight"]["members"]) == ["DOWN.US", "UP.US"]
    assert len(result["equal_weight_equity"]) == len(result["equity"])
    assert result["equal_weight_equity"][0]["value"] == pytest.approx(result["equity"][0]["value"])

    ew_only = svc.jobs.wait(studio.submit_backtest(draft.id, _bt(benchmark="EW")).id, timeout=120)
    assert ew_only.result["benchmark"]["name"] == "EW"
    assert ew_only.result["equal_weight"] is None


# ---- versions in words (REQ-FLOW-VER-1, -3) ----------------------------------


def _later(clock, **by) -> None:
    clock.at += timedelta(**by)


def test_each_version_says_what_it_changed(studio, clock):
    draft = studio.create_draft(DraftCreate(name="Trend", spec=TREND))
    _later(clock, minutes=11)
    _edit_blocks(studio, draft.id, {"op": "set_fields", "id": "fast", "set": {"period": 7}})
    _later(clock, minutes=11)
    studio.update_draft(draft.id, DraftUpdate(name="Slow trend"))
    page = studio.revisions(draft.id, limit=2, offset=0)
    assert [[t.en for t in r.changes] for r in page.items] == [
        ["Renamed to “Slow trend”."],
        ["“Average price (7)”: “Length” went from 5 to 7."],
    ]
    first = studio.revisions(draft.id, limit=2, offset=2).items[0]
    assert (first.number, first.changes, first.tested) == (1, [], False)


def test_a_tested_version_is_never_changed_or_thinned_out(studio, svc, clock):
    draft = studio.create_draft(DraftCreate(name="Trend", spec=TREND))
    job = studio.submit_backtest(draft.id, _backtest())
    # a minute later: it would join the version, but that one has a result
    _later(clock, minutes=1)
    for period in range(6, 16):
        _edit_blocks(
            studio, draft.id, {"op": "set_fields", "id": "fast", "set": {"period": period}}
        )
        _later(clock, minutes=1)
    items = studio.revisions(draft.id, limit=50, offset=0).items
    assert [(r.number, r.tested) for r in items] == [(2, False), (1, True)]
    with svc.context.state() as state:
        assert state.sql("SELECT revision FROM draft_runs WHERE job_id = ?", [job.id])[0][0] == 1

    for period in (20, 21, 22):  # three versions in one week, long ago
        _later(clock, minutes=20)
        _edit_blocks(
            studio, draft.id, {"op": "set_fields", "id": "fast", "set": {"period": period}}
        )
    _later(clock, days=100)
    _edit_blocks(studio, draft.id, {"op": "set_fields", "id": "fast", "set": {"period": 30}})
    kept = studio.revisions(draft.id, limit=50, offset=0).items
    assert [r.number for r in kept] == [6, 5, 1]  # the newest, the week's last, the tested one


def _backtest():
    from stonks.app.studio import DraftBacktestRequest

    return DraftBacktestRequest(
        universe=["UP.US", "DOWN.US"], start=date(2025, 11, 1), end=date(2026, 4, 1)
    )


def test_two_versions_side_by_side(studio, svc, clock):
    draft = studio.create_draft(DraftCreate(name="Trend", spec=TREND))
    alone = studio.submit_backtest(draft.id, _backtest())
    assert svc.jobs.wait(alone.id, timeout=120).status == "succeeded"
    _later(clock, minutes=11)
    _edit_blocks(studio, draft.id, {"op": "set_fields", "id": "fast", "set": {"period": 7}})
    half = studio.versions.compare(draft.id, 2, 1)
    assert (half.before.number, half.after.number) == (1, 2)
    assert half.before.result is not None and half.after.result is None
    assert half.caveat is not None and half.caveat.en.startswith("Test both versions")

    second = studio.submit_backtest(draft.id, _backtest())
    assert svc.jobs.wait(second.id, timeout=120).status == "succeeded"
    both = studio.versions.compare(draft.id, 1, 2)
    assert both.caveat is None
    assert [c.kind for c in both.changes] == ["changed"]
    assert both.before.result.job_id == alone.id and both.after.result.job_id == second.id
    assert (both.before.result.n_checks, both.after.result.n_checks) == (1, 2)
    # few trades: no Sharpe to compare
    assert both.after.result.sharpe is None

    with pytest.raises(NotFoundError):
        studio.versions.compare(draft.id, 1, 9)
    with pytest.raises(ValidationError):
        studio.versions.compare(draft.id, 1, 1)
