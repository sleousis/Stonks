"""The block engine beyond version 1: formulas, scores, market checks, a
schedule, a stored list, longer candles, blocks that are off, what a strategy
needs, and what may connect to what (REQ-FLOW-BLOCK-2 to -7, -19,
REQ-FLOW-WIRE-3, -4, -6, REQ-FLOW-DOC-6, REQ-FLOW-TIME-1, REQ-FLOW-TEST-6)."""

from __future__ import annotations

from datetime import date
from typing import Any

import numpy as np
import pandas as pd
import pytest

from stonks.app.studio_flow import FlowCheck, _on_record, off_names
from stonks.factors.registry import get_factor
from stonks.strategies.flow import check, diff, meaning_of
from stonks.strategies.flow.catalogue import setting_facts
from stonks.strategies.flow.needs import needs_of
from stonks.strategies.flow.registry import block_registry
from stonks.strategies.flow.rules_v1 import open_rules
from stonks.strategies.flow.suggest import MOST, suggested, works_at_once
from stonks.strategies.flow.values import ValuesRequest, block_values
from stonks.strategies.rules.company import CompanyReports
from stonks.strategies.rules.gate import GateDays
from stonks.strategies.rules.sample import synthetic_bars
from stonks.strategies.rules.series import NameBars
from tests.unit.flow.kit import block, dip, edit, state


def whole() -> dict[str, Any]:
    """Every new block in one strategy."""
    return {
        "name": "Best of the list",
        "blocks": [
            {"id": "n", "kind": "names.stored", "set": {"universe": "SP500"}},
            {
                "id": "mom",
                "kind": "measure.formula",
                "set": {"factor": "mom_6_1"},
                "in": {"prices": "n"},
            },
            {"id": "score", "kind": "measure.score", "in": {"number": "mom"}},
            {"id": "close", "kind": "measure.close", "in": {"prices": "n"}},
            {
                "id": "avg",
                "kind": "measure.sma",
                "set": {"period": 4, "every": "1w"},
                "in": {"prices": "n"},
            },
            {
                "id": "buy",
                "kind": "decide.when",
                "set": {"all": [["score", ">", 0.8], ["close", ">", "avg"]]},
                "in": {"score": "score", "close": "close", "avg": "avg"},
            },
            {
                "id": "rises",
                "kind": "decide.when",
                "set": {"is": ["close", ">", "avg"]},
                "in": {"close": "close", "avg": "avg"},
            },
            {"id": "share", "kind": "decide.share", "in": {"says": "rises"}},
            {"id": "market", "kind": "decide.market", "in": {"also": "share"}},
            {"id": "days", "kind": "decide.schedule"},
            {
                "id": "hold",
                "kind": "decide.hold",
                "in": {
                    "names": "n",
                    "buy": "buy",
                    "rank": "score",
                    "market": "market",
                    "days": "days",
                },
            },
            {"id": "size", "kind": "size.equal", "in": {"picks": "hold"}},
            {"id": "out", "kind": "targets", "in": {"weights": "size"}},
        ],
    }


def codes(doc: dict[str, Any]) -> dict[str, tuple[str, ...]]:
    return {p.code: p.blocks for p in check(doc).problems}


# ---- the whole strategy ---------------------------------------------------------------


def test_every_new_block_reaches_the_rules_and_opens_again():
    result = check(whole())
    assert result.problems == ()
    rules = result.rules
    assert rules is not None
    assert rules.universe.universe_id == "SP500"
    assert rules.schedule == "month"
    assert rules.breadth is not None and rules.breadth.at_least == 0.5
    assert rules.regime is not None and rules.regime.conditions[0]["ticker"] == "SPY.US"
    assert {i.kind for i in rules.indicators} == {"formula", "score", "close", "sma"}
    opened = open_rules(rules.model_dump(mode="json"))
    assert opened.left_out == ()
    again = check(opened.document.as_json())
    assert again.rules == rules


def test_hold_keeps_its_own_market_settings():
    doc = dip()
    block(doc, "hold")["set"]["market_above_average"] = True
    old = check(doc).rules
    del block(doc, "hold")["set"]["market_above_average"]
    doc["blocks"].insert(-3, {"id": "m", "kind": "decide.market", "v": 1})
    block(doc, "hold")["in"]["market"] = "m"
    new = check(doc).rules
    assert old is not None and new is not None
    assert old.regime == new.regime


# ---- formulas (REQ-FLOW-BLOCK-2) ------------------------------------------------------


def _formula(**settings: Any) -> dict[str, Any]:
    doc = dip()
    doc["blocks"][1] = {
        "id": "rsi",
        "kind": "measure.formula",
        "set": settings,
        "in": {"prices": "names"},
    }
    return doc


@pytest.mark.parametrize("text", ["Ref($close, -5)", "$close + $volume", "CSRank($close)", "$clos"])
def test_a_wrong_formula_says_the_librarys_own_words_in_both_languages(text: str):
    from stonks.strategies.rules.formula import formula_node

    with pytest.raises(ValueError) as said:
        formula_node(text)
    problem = next(p for p in check(_formula(expression=text)).problems if p.blocks == ("rsi",))
    words = str(said.value).rstrip(".")
    assert problem.message.en[1:].rstrip(".") == words[1:]
    assert words in problem.message.el and "Ο τύπος" in problem.message.el


def test_a_factor_and_its_formula_typed_by_hand_mean_the_same():
    typed = check(_formula(expression=get_factor("mom_12_1").expression))
    chosen = check(_formula(factor="mom_12_1"))
    assert typed.document is not None and chosen.document is not None
    assert typed.rules == chosen.rules
    assert meaning_of(typed.document) == meaning_of(chosen.document)


def test_a_factor_and_a_formula_together_offer_one_tap():
    doc = _formula(factor="mom_12_1", expression="$close")
    problem = next(p for p in check(doc).problems if p.blocks == ("rsi",))
    after = edit(state(doc), *problem.fix.edits)
    assert after.check.ready


def test_a_factor_from_company_reports_is_no_formula():
    assert "company reports" in next(
        p.message.en
        for p in check(_formula(factor="eps_estimate_revision")).problems
        if p.blocks == ("rsi",)
    )


# ---- one value for the market, one per name (REQ-FLOW-WIRE-3) ------------------------------


def test_a_name_by_name_answer_is_no_answer_for_the_market():
    doc = dip()
    block(doc, "hold")["in"]["market"] = "buy"
    problem = next(p for p in check(doc).problems if "hold" in p.blocks)
    assert "whole market" in problem.message.en
    # one tap puts the block that combines the names in between
    after = edit(state(doc), *problem.fix.edits)
    assert after.check.ready
    assert any(b.kind == "decide.share" for b in after.state.document.blocks)
    assert after.check.rules is not None and after.check.rules.breadth is not None


def test_a_score_cannot_compare_a_score():
    doc = whole()
    doc["blocks"].insert(3, {"id": "again", "kind": "measure.score", "in": {"number": "score"}})
    block(doc, "hold")["in"]["rank"] = "again"
    assert codes(doc).get("score_of_score") == ("again",)


# ---- a block that is off (REQ-FLOW-WIRE-6) ---------------------------------------------


def test_one_edit_switches_a_block_off_and_back():
    start = state(whole())
    off = edit(start, {"op": "set_off", "id": "market", "off": True})
    assert off.check.ready and off.check.off == ("market",)
    assert off.check.rules is not None and off.check.rules.regime is None
    assert off.state.document.as_json()["blocks"][8]["off"] is True
    back = edit(off.state, *off.undo)
    assert back.state.document == start.document
    assert "off" not in back.state.document.as_json()["blocks"][8]
    assert diff(start, off.state) == [{"op": "set_off", "id": "market", "off": True}]


def test_off_means_the_same_as_gone_and_not_the_same_as_on():
    on = state(whole())
    off = edit(on, {"op": "set_off", "id": "days", "off": True})
    gone = edit(on, {"op": "remove_block", "id": "days"})
    assert meaning_of(off.state.document) == meaning_of(gone.state.document)
    assert meaning_of(off.state.document) != meaning_of(on.document)
    assert off.check.rules == gone.check.rules


def test_a_block_something_needs_says_so_with_a_way_back():
    off = edit(state(), {"op": "set_off", "id": "buy", "off": True})
    problem = off.check.problems[0]
    assert problem.code == "off_but_needed" and problem.blocks == ("buy",)
    assert [p.code for p in off.check.problems] == ["off_but_needed"]
    assert edit(off.state, *problem.fix.edits).check.ready


def test_the_optional_blocks_are_the_ones_the_strategy_works_without():
    assert set(check(whole()).optional) == {"share", "market", "days"}
    assert check(dip()).optional == ("sell",)


def test_what_is_off_and_every_block_version_go_on_record():
    result = edit(state(whole()), {"op": "set_off", "id": "market", "off": True}).check
    record = _on_record(result)
    assert record.off == ["decide.market"]
    assert record.blocks["decide.hold"] == block_registry()["decide.hold"].version
    assert "decide.market" not in record.blocks
    assert off_names(record.off)[0].en == "Market is calm"


# ---- suggestions (REQ-FLOW-WIRE-4) ------------------------------------------------------


def test_an_open_connection_offers_a_few_blocks_that_work_at_once():
    for kind, b in block_registry().items():
        for into in b.inputs:
            offered = suggested(into, kind)
            assert kind not in offered
            assert len(offered) <= MOST, kind
            assert set(into.likely) <= set(offered), f"{kind}.{into.name} names a block that cannot"
            for k in offered:
                assert into.takes in block_registry()[k].outputs
                assert works_at_once(block_registry()[k])
            assert offered[: len(into.likely)] == list(into.likely)
    rule = block_registry()["decide.when"]
    named = rule.input("x")
    assert named is not None and suggested(named) == list(rule.likely)


def test_a_stored_list_is_not_offered_blind():
    """It needs a person to pick the list, so it does not work at once."""
    hold = block_registry()["decide.hold"]
    names = hold.input("names")
    assert names is not None and suggested(names) == ["names.daily_run"]


def test_a_pair_is_not_offered_a_list_it_would_refuse():
    names = block_registry()["decide.pairs"].input("names")
    assert names is not None and suggested(names, "decide.pairs") == []


# ---- what it needs (REQ-FLOW-DOC-6) -------------------------------------------------------


def test_the_needs_come_from_the_blocks():
    needs = needs_of(check(whole()))
    assert needs is not None
    assert needs.tables == ("bars", "splits", "dividends", "macro", "membership")
    assert needs.tickers == ("SPY.US",)
    assert needs.history_bars > 126
    assert needs.universe_id == "SP500" and needs.asset_classes == ("equity",)
    assert needs.models == () and needs.label_horizon_bars == 0
    off = edit(state(whole()), {"op": "set_off", "id": "market", "off": True})
    after = needs_of(off.check)
    assert after is not None and after.tickers == ()
    broken = dip()
    del block(broken, "hold")["in"]["buy"]
    assert needs_of(check(broken)) is None


# ---- the pace and the scale -------------------------------------------------------------


def test_a_strategy_faster_than_the_daily_run_says_so_and_offers_the_daily_version():
    doc = dip()
    doc["decides"] = {"interval": "1h"}
    result = check(doc)
    assert result.ready  # it can still be tested
    problem = next(p for p in result.problems if p.code == "daily_run_is_slower")
    assert "once a day" in problem.message.en
    assert edit(state(doc), *problem.fix.edits).check.problems == ()


def test_weekly_candles_need_a_daily_strategy():
    doc = whole()
    doc["decides"] = {"interval": "1h"}
    assert codes(doc)["longer_needs_daily"] == ("avg",)


def test_the_flow_says_the_scale_of_its_score():
    said = FlowCheck.of(check(dip())).scale
    assert said is not None
    assert "between 0 and 1%" in said.en and "no forecast" in said.en


def test_the_longer_candle_is_a_choice_of_every_price_measure():
    assert setting_facts(block_registry()["measure.rsi"])["every"]["choices"] == ["1w", "1mo"]
    assert "every" not in setting_facts(block_registry()["measure.roe"])


# ---- values in the preview ---------------------------------------------------------------

BARS = 400


def _names(n: int = 6) -> list[NameBars]:
    return [
        NameBars.of(f"N{i}.US", synthetic_bars(BARS, seed=i, start="2023-01-02"), ())
        for i in range(n)
    ]


def _by_id(answer: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {b["id"]: b for b in answer["blocks"]}


def _ask(doc: dict[str, Any], **parts: Any) -> dict[str, Any]:
    asked = {"market": GateDays(frozenset(), ()), **parts}
    return block_values(ValuesRequest(doc, asked.pop("names", _names()), "N0.US", BARS, **asked))


def test_every_new_block_has_a_value():
    found = _by_id(_ask(whole()))
    assert found["mom"]["value"] is not None
    assert 0 < found["score"]["value"] <= 1
    assert found["score"]["count"] == {"yes": 6, "unknown": 0, "of": 6}
    assert found["market"]["value"] is True
    assert isinstance(found["share"]["value"], bool)
    assert found["share"]["count"]["of"] == 6
    assert set(found["days"]["chart"]) == {True, False}
    assert found["hold"]["holdings"] is not None


def test_a_score_shows_how_many_names_it_skipped():
    names = _names()
    young = NameBars.of("YOUNG.US", synthetic_bars(20, seed=9, start="2024-06-17"), ())
    found = _by_id(_ask(whole(), names=[*names, young]))
    assert found["score"]["count"]["unknown"] == 1
    assert found["score"]["count"]["of"] == 7
    assert "7" in found["score"]["scope"]["en"]


def test_a_name_outside_the_list_is_not_compared():
    members = frozenset(f"N{i}.US" for i in range(1, 6))
    found = _by_id(_ask(whole(), members=members))
    assert found["score"]["value"] is None and found["score"]["reason"] == "not_member"
    assert found["score"]["count"]["of"] == 5


def test_the_preview_scores_like_the_rules_do():
    """The number the block shows is the one a test ranks by."""
    from stonks.strategies.rule_based import RuleStrategy
    from stonks.strategies.rules.sample import SampleLake

    frames = {f"N{i}.US": synthetic_bars(BARS, seed=i, start="2023-01-02") for i in range(6)}
    rules = check(whole()).rules
    assert rules is not None
    spec = rules.model_dump(mode="json")
    spec["universe"] = {"asset_classes": ["equity"], "tickers": sorted(frames)}
    strategy = RuleStrategy({"spec": spec})
    lake = SampleLake(frames)
    at = frames["N0.US"]["timestamp"].iloc[-1].to_pydatetime()
    scores = {t: strategy._scores_of(t, at, lake)["score"][1] for t in frames}
    found = _by_id(_ask(whole()))["score"]["value"]
    assert found == pytest.approx(scores["N0.US"], abs=0)


def test_too_few_names_and_a_day_off_the_schedule_say_why():
    doc = whole()
    block(doc, "buy")["set"] = {"all": [["close", ">", 0]]}
    block(doc, "buy")["in"] = {"close": "close"}
    block(doc, "share")["set"] = {"at_least": 1.0}
    block(doc, "rises")["set"] = {"is": ["close", ">", 1e9]}
    answer = _ask(doc)
    assert answer["trace"]["decision"] == "not_bought"
    if answer["trace"]["first_no"] == "share":
        assert "of 6 stocks" in answer["trace"]["sentence"]["en"]
    assert answer["stopped_by"]["id"] == "market" or answer["stopped_by"]["id"] == "share"
    block(doc, "market")["off"] = True
    names = _names()
    inside = str(names[0].timestamps[-3])[:10]
    answer = _ask(doc, day=inside)
    held = _by_id(answer)["hold"]["holdings"]["held"]
    if "N0.US" not in held:
        assert answer["trace"]["first_no"] == "days"
        assert "last trading day of the month" in answer["trace"]["sentence"]["en"]


def test_a_block_that_is_off_has_no_value_and_stops_nothing():
    doc = whole()
    block(doc, "market")["off"] = True
    found = _by_id(_ask(doc))
    assert found["market"]["reason"] == "off"
    assert found["hold"]["holdings"] is not None


# ---- when a value became known (REQ-FLOW-TIME-1) --------------------------------------------


def test_a_value_is_known_no_earlier_than_what_it_reads():
    doc, names = whole(), _names()
    found = _by_id(_ask(doc, names=names))
    known = {i: np.datetime64(v["known_at"]) for i, v in found.items() if "known_at" in v}
    last = names[0].timestamps[-1]
    assert known["close"] == last
    assert known["avg"] < last  # the last week that has ended
    for b in doc["blocks"]:
        for source in (b.get("in") or {}).values():
            if b["id"] in known and source in known:
                assert known[b["id"]] >= known[source], (b["id"], source)


def test_figures_loaded_after_the_day_say_they_may_hold_corrections():
    ends = pd.to_datetime(["2023-03-31", "2023-06-30", "2023-09-30", "2023-12-31"]).date

    def reports(known: str) -> CompanyReports:
        base = {
            "ticker": "N0.US",
            "period_end": ends,
            "frequency": "Q",
            "available_date": date(2024, 2, 2),
            "known_at": pd.Timestamp(known),
        }
        return CompanyReports(
            "N0.US",
            {
                "income_statement": pd.DataFrame({**base, "net_income": 10.0}),
                "balance_sheet": pd.DataFrame({**base, "total_stockholder_equity": 200.0}),
            },
        )

    doc = dip()
    doc["blocks"][1] = {"id": "rsi", "kind": "measure.roe", "v": 1, "in": {"prices": "names"}}
    day = "2024-05-01"
    late = _by_id(_ask(doc, day=day, reports={"N0.US": reports("2026-01-01")}))
    fair = _by_id(_ask(doc, day=day, reports={"N0.US": reports("2024-02-01")}))
    assert late["rsi"]["corrections"] and late["buy"]["corrections"] and late["hold"]["corrections"]
    assert not late["avg"]["corrections"]
    assert late["rsi"]["published"] == "2024-02-02"
    assert not fair["rsi"]["corrections"] and not fair["buy"]["corrections"]
