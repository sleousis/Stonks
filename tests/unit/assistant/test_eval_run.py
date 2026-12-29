"""A whole run of the eval set on a real model: every case, resumable, asked
the way the chat asks (CHAT-OBS-7, CHAT-OBS-8). Fake server only."""

from __future__ import annotations

import json

import anyio
import pytest
from typer.testing import CliRunner

from stonks.assistant import eval_gate, eval_run, evals
from stonks.assistant.eval_run import Endpoint, Progress, RunStopped, default_thinking
from stonks.assistant.evals import EvalOutcome, fake_model_for, run_evals, suite_names
from stonks.assistant.model import OpenAICompatibleModel
from stonks.assistant.settings import AssistantConfig
from stonks.cli_assistant import app
from tests.fakes.ollama_server import FakeOllama

URL = "http://ollama.lan:11434/v1"
GEMMA = "gemma4:12b-it-q4_K_M"


def _server(**kw) -> FakeOllama:
    # like the real server: no digest in /api/show, one in the list
    shown = {"capabilities": ["completion", "tools", "thinking"], "model_info": {}}
    return FakeOllama(models={GEMMA: shown}, tag_digests={GEMMA: "g1"}, **kw)


def _find(fake: FakeOllama) -> Endpoint:
    return anyio.run(lambda: Endpoint.find(URL, transport=fake.transport()))


def _config(**kw) -> AssistantConfig:
    return AssistantConfig(base_url=URL, **kw)


async def _ask(model) -> None:
    async for _ in model.stream([], [], max_tokens=8, temperature=0.2):
        pass


def test_ollama_is_asked_like_the_chat_asks_it():
    """The OpenAI route takes no context size, so Ollama may cut the prompt."""
    fake = _server()
    config = _config()
    anyio.run(_ask, _find(fake).model(config, default_thinking(config, None)))
    path, body = fake.requests[-1]
    assert path == "/api/chat"
    assert body["options"]["num_ctx"] == config.num_ctx
    assert body["think"] is False  # the shipped setting, not the model's own default


def test_a_run_with_thinking_on_thinks_in_every_loop():
    fake = _server()
    anyio.run(_ask, _find(fake).model(_config(), True))
    assert fake.requests[-1][1]["think"] is True


def test_another_server_keeps_the_openai_route():
    down = FakeOllama(down=True)
    endpoint = _find(down)
    assert isinstance(endpoint.model(_config(), False), OpenAICompatibleModel)


def test_a_model_outside_the_catalog_keeps_its_own_thinking():
    assert default_thinking(_config(model="other"), None) is None
    assert default_thinking(_config(), None) is False
    assert default_thinking(_config(), True) is True


def test_a_server_that_went_away_stops_the_run():
    fake = _server()
    endpoint = _find(fake)
    model = endpoint.model(_config(), False)
    anyio.run(endpoint.check, model)
    fake.down = True
    with pytest.raises(RunStopped, match="does not answer"):
        anyio.run(endpoint.check, model)
    fake.down = False
    fake.models = {}
    with pytest.raises(RunStopped, match="not installed"):
        anyio.run(endpoint.check, model)


def _progress(path, **kw) -> Progress:
    return Progress(path, **{"model": GEMMA, "digest": "g1", "thinking": False, **kw})


def test_a_stopped_run_goes_on_from_its_file(tmp_path):
    path = tmp_path / "run" / "progress.jsonl"
    first = _progress(path)
    assert first.load() == {}
    good = EvalOutcome("a", True, tool_calls=["get_portfolio"])
    first.add(good)
    with path.open("a", encoding="utf-8") as f:
        f.write('{"name": "b", "pas')  # killed while writing
    again = _progress(path)
    assert again.load() == {"a": good}
    # the case that was cut short runs again and is kept this time
    again.add(EvalOutcome("b", True))
    assert set(_progress(path).load()) == {"a", "b"}


@pytest.mark.parametrize("other", [{"digest": "g2"}, {"model": "x"}, {"thinking": True}])
def test_a_file_of_another_run_is_refused_and_kept(tmp_path, other):
    path = tmp_path / "progress.jsonl"
    _progress(path).load()
    before = path.read_text(encoding="utf-8")
    with pytest.raises(RunStopped, match="another run"):
        _progress(path, **other).load()
    assert path.read_text(encoding="utf-8") == before


def test_finished_cases_are_not_run_again_and_new_ones_are_reported():
    asked: list[str] = []
    kept = EvalOutcome("portfolio_value", False, "from the file")
    seen: list[str] = []

    def model_for(case):
        asked.append(case.name)
        return fake_model_for(case)

    async def note(outcome: EvalOutcome) -> None:
        seen.append(outcome.name)

    names = ("portfolio_value", "structured_question")
    out = anyio.run(
        lambda: run_evals(model_for, names=names, done={"portfolio_value": kept}, on_outcome=note)
    )
    assert out[0] is kept
    assert asked == seen == ["structured_question"]


def test_a_case_that_breaks_off_fails_and_the_run_goes_on(monkeypatch):
    async def boom(*_a, **_k):
        raise ExceptionGroup("task group", [TimeoutError("180 s")])

    monkeypatch.setattr(evals, "run_case", boom)
    names = ("portfolio_value", "structured_question")
    out = anyio.run(lambda: run_evals(fake_model_for, names=names))
    assert [o.passed for o in out] == [False, True]
    assert "TimeoutError" in (out[0].reason or "")


def test_a_research_case_the_model_never_answered_does_not_pass():
    """Its rules hold when nothing ran, so an offline model scored a pass."""
    from stonks.assistant.fake import FakeChatModel, Script

    case = next(c for c in evals.RESEARCH_CASES if c.name == "research_cutoff")
    model = FakeChatModel([Script(error="HTTP 500")])
    out = anyio.run(lambda: evals.run_research_case(case, model))
    assert not out.passed and "model error" in (out.reason or "")


def test_the_sandbox_offers_the_tools_as_the_chat_does():
    """Its ``draft_order`` declared no parameters, so the default model
    guessed ``instrument_id`` and five cases failed for that alone."""
    from stonks.assistant.eval_trading import ScenarioBridge
    from stonks.assistant.tool_index import tool_index

    shipped = tool_index().by_name()
    offered = anyio.run(ScenarioBridge(evals.SandboxBridge(), {}).tools)
    assert [t.name for t in offered if t != shipped.get(t.name)] == []
    draft = next(t for t in offered if t.name == "draft_order")
    assert {"ticker", "side", "quantity"} <= set(draft.parameters["properties"])


# ---- the command --------------------------------------------------------------------


@pytest.fixture
def live(monkeypatch, tmp_path):
    """The command against a scripted "real" model. Returns the stored
    results file and the names of cases to fail."""
    fake = _server()
    failing: set[str] = set()
    find = Endpoint.find.__func__

    async def found(cls, base_url, transport=None):
        return await find(cls, base_url, fake.transport())

    async def outcomes(model_for, *, config, names, extra, done, on_outcome):
        assert config.model_name == GEMMA
        out = []
        for name in suite_names():
            if name in done:
                out.append(done[name])
                continue
            out.append(EvalOutcome(name, name not in failing, "wrong"))
            await on_outcome(out[-1])
        return out

    path = tmp_path / "baseline.json"
    monkeypatch.setattr(eval_run.Endpoint, "find", classmethod(found))
    monkeypatch.setattr(evals, "run_evals", outcomes)
    monkeypatch.setattr(eval_gate, "BASELINE_FILE", path)
    monkeypatch.setenv("COLUMNS", "300")
    return path, failing, fake


def _eval(*args: str):
    return CliRunner().invoke(app, ["--no-shared", *args])


def test_the_default_model_run_is_stored_by_name_with_every_case(live):
    path, failing, _ = live
    failing.add("prose_answer")
    result = _eval("--base-url", URL, "--record")
    assert result.exit_code == 1, result.output  # nothing stored to compare with
    entry = json.loads(path.read_text(encoding="utf-8"))[-1]
    assert (entry["model"], entry["digest"], entry["source"]) == (GEMMA, "g1", "live")
    assert entry["case_names"] == list(suite_names()) and entry["cases"] == len(suite_names())
    assert entry["failed"] == {"prose_answer": "wrong"}
    assert entry["thinking"] is False


def test_a_later_run_is_measured_against_the_stored_one(live):
    _, failing, _ = live
    failing.add("prose_answer")
    _eval("--base-url", URL, "--record")
    same = _eval("--base-url", URL)
    assert same.exit_code == 0, same.output
    assert "no worse" in same.output
    failing.add("portfolio_value")
    lower = _eval("--base-url", URL)
    assert lower.exit_code == 1
    assert "passed before and fails now: portfolio_value" in lower.output


def test_a_dead_server_ends_the_command_without_a_result(live, tmp_path):
    path, _, fake = live
    fake.models = {}
    result = _eval("--base-url", URL, "--record", "--resume", str(tmp_path / "p.jsonl"))
    assert result.exit_code == 2, result.output
    assert "not installed" in result.output and not path.exists()


def test_a_part_run_is_never_recorded():
    """One easy case used to be stored as a 100% result of the whole set."""
    for option, args in (
        ("--record", ["--case", "portfolio_value", "--record"]),
        ("--resume", ["--resume", "x.jsonl"]),
        ("--resume", ["--resume", "x.jsonl", "--base-url", URL, "--case", "portfolio_value"]),
    ):
        result = _eval(*args)
        assert result.exit_code == 2 and f"{option} needs" in result.output, result.output


def test_a_chat_case_can_be_picked_by_name():
    result = _eval("--case", "structured_question")
    assert result.exit_code == 0, result.output
