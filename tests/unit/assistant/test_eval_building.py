"""Building a strategy from words: the cases, the score by meaning, the pass
mark and the times (REQ-LEAD-AI-1, REQ-LEAD-AI-4, REQ-FLOW-AI-3)."""

from __future__ import annotations

import copy
import json
import re

import anyio
import pytest
from typer.testing import CliRunner

from stonks.assistant import eval_building as b
from stonks.assistant.building_cases import BUILDING_CASES, rules
from stonks.assistant.eval_studio import edits_for
from stonks.assistant.evals import SandboxBridge
from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.assistant.prompt import PROMPT_VERSION
from stonks.cli_assistant import app
from stonks.strategies.rules.spec import validate_spec

CASES = {c.name: c for c in BUILDING_CASES}


# ---- the cases ----------------------------------------------------------------------


def test_there_are_20_cases_and_each_is_another_strategy():
    assert len(BUILDING_CASES) == len(CASES) == 20
    meanings = {json.dumps(b.meaning_parts(c.rules), sort_keys=True) for c in BUILDING_CASES}
    assert len(meanings) == 20


@pytest.mark.parametrize("case", BUILDING_CASES, ids=lambda c: c.name)
def test_both_languages_give_the_same_numbers_and_the_rules_are_valid(case):
    validate_spec(case.rules)
    assert re.search("[Α-Ωα-ω]", case.el) and not re.search("[Α-Ωα-ω]", case.en)
    numbers = [sorted(re.findall(r"\d+", t)) for t in (case.en, case.el)]
    assert numbers[0] == numbers[1]
    assert set(case.open_parts) <= set(b.PARTS)


@pytest.mark.parametrize("case", BUILDING_CASES, ids=lambda c: c.name)
def test_every_number_of_the_rules_is_in_the_sentence(case):
    """A model can only be asked for what the sentence says."""
    said = {float(n) for n in re.findall(r"\d+(?:\.\d+)?", case.en)}
    periods = {i["period"] for i in case.rules["indicators"] if "period" in i}
    assert {float(p) for p in periods} <= said
    stops = {k: v for k, v in case.rules["risk"].items() if k.endswith("_pct")}
    assert {round(v * 100, 6) for v in stops.values()} <= said


# ---- the score ----------------------------------------------------------------------


def _changed(case, **parts):
    return {**copy.deepcopy(case.rules), **parts}


def test_other_names_order_and_direction_are_the_same_strategy():
    case = CASES["dip_in_a_rise"]
    spec = {
        **case.rules,
        "name": "My dip",
        "indicators": [
            {"id": "slow", "kind": "sma", "period": 200},
            {"id": "price", "kind": "close"},
            {"id": "strength", "kind": "rsi", "period": 14},
        ],
        "entry": {
            "type": "all",
            "conditions": [
                {
                    "type": "compare",
                    "left": {"type": "indicator", "id": "slow"},
                    "op": "<=",
                    "right": {"type": "indicator", "id": "price"},
                },
                {
                    "type": "not",
                    "condition": {
                        "type": "compare",
                        "left": {"type": "indicator", "id": "strength"},
                        "op": ">=",
                        "right": {"type": "constant", "value": 30},
                    },
                },
            ],
        },
        "exit": {
            "type": "compare",
            "left": {"type": "constant", "value": 55},
            "op": "<",
            "right": {"type": "indicator", "id": "strength"},
        },
        "rank": {"by": "strength", "order": "asc"},
    }
    assert b.wrong_parts(case, spec) is None


def test_selling_once_it_no_longer_qualifies_is_the_typed_opposite():
    case = CASES["with_a_stop"]
    assert b.wrong_parts(case, _changed(case, exit=None, exit_when_entry_false=True)) is None
    two = CASES["busy_days"]  # its opposite also sells on a quiet day
    assert b.wrong_parts(two, _changed(two, exit=None, exit_when_entry_false=True)) == (
        "differs in when it sells"
    )


@pytest.mark.parametrize(
    ("name", "change", "says"),
    [
        ("dip_in_a_rise", {"exit": None}, "when it sells"),
        ("dip_in_a_rise", {"rank": {"by": "rsi_14", "order": "desc"}}, "which comes first"),
        ("dip_in_a_rise", {"sizing": {"max_positions": 6}}, "how many and how much"),
        ("dip_in_a_rise", {"risk": {"stop_loss_pct": 0.1}}, "the stops"),
        ("every_hour", {"interval": "1d"}, "how often it decides"),
        ("crypto_trend", {"universe": {"asset_classes": ["equity"]}}, "which names"),
        ("half_in_cash", {"sizing": {"max_positions": 5}}, "how many and how much"),
    ],
)
def test_a_valid_draft_that_means_something_else_is_wrong(name, change, says):
    case = CASES[name]
    assert b.wrong_parts(case, _changed(case, **change)) == f"differs in {says}"


def test_a_level_is_not_a_cross():
    case = CASES["average_cross"]
    level = rules("sma:50 > sma:200", "sma:50 < sma:200", first="high roc:120", most=10)
    assert b.wrong_parts(case, level) == "differs in when it buys, when it sells"


def test_what_the_sentence_leaves_open_is_never_wrong():
    case = CASES["two_named_funds"]
    other = _changed(case, rank={"by": "sma_200", "order": "asc"})
    assert b.wrong_parts(case, other) is None


def test_no_draft_and_a_broken_draft_are_wrong():
    case = CASES["quick_bounce"]
    assert b.wrong_parts(case, None) == "no draft was made"
    assert b.wrong_parts(case, {"version": 1}).startswith("the draft is not valid")


# ---- running ------------------------------------------------------------------------


class Clock:
    """Each reading is ``step`` seconds after the last."""

    def __init__(self, step: float) -> None:
        self.now, self.step = 0.0, step

    def __call__(self) -> float:
        self.now += self.step
        return self.now


def _run(model_for, **kwargs):
    return anyio.run(lambda: b.run_building(model_for, **kwargs))


def test_the_scripted_builder_gets_all_40_right():
    outcomes = _run(b.fake_builder)
    assert [(o.name, o.reason) for o in outcomes if not o.right] == []
    result = b.summary(outcomes)
    assert result["right"] == result["cases"] == {"en": 20, "el": 20}
    assert b.passes(result)


def test_a_wrong_first_draft_can_be_corrected():
    case = CASES["quick_bounce"]
    model = FakeChatModel(
        [
            Script(calls=(call("propose_flow_edits", {"edits": [{"op": "add_block"}]}),)),
            Script(
                calls=(call("propose_flow_edits", {"edits": edits_for(case.rules)}, id="again"),)
            ),
            Script(text="Fixed."),
        ]
    )
    (outcome,) = _run(lambda _: model, names=(case.name,), languages=("en",))
    assert outcome.right and outcome.first_draft is not None


def test_the_sandbox_offers_the_tools_the_chat_has():
    names = {t.name for t in anyio.run(b.DraftBridge(SandboxBridge()).tools)}
    assert {"find_strategy_blocks", "propose_flow_edits", "get_draft_flow"} <= names
    assert not {"update_draft", "get_rule_schema"} & names


def test_a_suggestion_with_something_missing_builds_nothing():
    named = {"edits": [], "missing": ["news"]}
    model = FakeChatModel([Script(calls=(call("propose_flow_edits", named),))])
    (o,) = _run(lambda _: model, names=("new_high",), languages=("en",))
    assert (o.reason, o.first_draft) == ("no draft was made", None)


def test_times_run_from_the_message_to_the_first_valid_draft():
    (o,) = _run(b.fake_builder, names=("new_high",), languages=("el",), clock=Clock(1.0))
    assert o.first_sign == 1.0
    assert o.first_draft is not None and o.first_draft >= o.first_sign


def test_a_model_that_only_talks_made_no_draft_in_time():
    (o,) = _run(
        lambda _: FakeChatModel([Script(text="Buying low is a fine idea.")]),
        names=("new_high",),
        languages=("en",),
    )
    assert (o.reason, o.first_draft) == ("no draft was made", None)


# ---- the verdict --------------------------------------------------------------------


def _outcomes(en: int, el: int, draft: float | None = 5.0, sign: float | None = 0.5):
    return [
        b.BuildingOutcome(c.name, x, None if i < right else "differs", draft, sign)
        for x, right in (("en", en), ("el", el))
        for i, c in enumerate(BUILDING_CASES)
    ]


@pytest.mark.parametrize(
    ("en", "el", "passes"), [(18, 18, True), (20, 17, False), (17, 20, False), (20, 20, True)]
)
def test_the_pass_mark_is_18_of_20_in_each_language(en, el, passes):
    assert b.passes(b.summary(_outcomes(en, el))) is passes


def test_half_a_run_never_passes():
    assert not b.passes(b.summary(_outcomes(20, 20)[:39]))


def test_a_slow_model_is_warned_about_and_still_passes():
    result = b.summary(_outcomes(20, 20, draft=41.0, sign=2.0))
    assert b.passes(result)
    assert b.slow(result) == [
        "the first draft took 41.0 s at p95, over 30 s",
        "the first sign of progress took 2.0 s at p95, over 1 s",
    ]
    assert b.slow(b.summary(_outcomes(20, 20))) == []


def test_p95_counts_a_case_that_never_got_there_as_the_slowest():
    assert b.p95([float(i) for i in range(1, 41)]) == 38.0
    assert b.p95([1.0] * 38 + [None] * 2) == 1.0
    assert b.p95([1.0] * 37 + [None] * 3) is None
    assert b.p95([]) is None


def _recorded(tmp_path, en=19, el=18, **kwargs):
    path = tmp_path / "building.json"
    options = {"model": "m", "source": "live", "digest": "d1", "reference_pc": True, **kwargs}
    b.record_building(_outcomes(en, el), path=path, **options)
    return b.load_building(path)


def test_only_a_measured_model_is_on_by_default(tmp_path):
    entries = _recorded(tmp_path)
    assert entries[0]["prompt_version"] == PROMPT_VERSION
    assert b.building_status(entries, "m", "d1") == "on"
    assert b.building_status(entries, "other", None) == "trying_out"
    assert b.building_status(entries, "m", "d2") == "trying_out"  # a new pull
    assert b.building_status([], "m", None) == "trying_out"


@pytest.mark.parametrize("change", [{"source": "fake"}, {"reference_pc": False}, {"el": 17}])
def test_a_result_that_does_not_count_is_trying_out(tmp_path, change):
    assert b.building_status(_recorded(tmp_path, **change), "m", "d1") == "trying_out"


def test_changed_cases_or_a_changed_prompt_need_a_new_run(tmp_path, monkeypatch):
    entries = _recorded(tmp_path)
    assert b.building_status([{**entries[0], "prompt_version": "old"}], "m", "d1") == "trying_out"
    monkeypatch.setattr(b, "BUILDING_CASES", BUILDING_CASES[:-1])
    assert b.building_status(entries, "m", "d1") == "trying_out"


def test_a_later_worse_run_takes_the_pass_away(tmp_path):
    good, bad = _recorded(tmp_path)[0], _recorded(tmp_path, en=10)[-1]
    later = {**bad, "run_at": "2999-01-01T00:00:00+00:00"}
    assert b.building_status([good, later], "m", "d1") == "trying_out"


def test_the_checked_in_record_can_be_read():
    assert isinstance(json.loads(b.BUILDING_BASELINE_PATH.read_text(encoding="utf-8")), list)


# ---- the command --------------------------------------------------------------------


def test_the_command_runs_the_cases_against_the_fake():
    result = CliRunner().invoke(app, ["--building", "--case", "new_high"])
    assert result.exit_code == 0, result.output
    assert "en: 1 of 1 right in meaning" in result.output
    assert "The scripted model checks this code" in result.output
    assert "passes" not in result.output


def test_the_command_refuses_to_record_a_part_run_or_a_fake():
    for args in (["--building", "--record"], ["--reference-pc"], ["--building", "--case", "nope"]):
        assert CliRunner().invoke(app, args).exit_code == 2
