"""``stonks assistant eval`` against the scripted model."""

from __future__ import annotations

from typer.testing import CliRunner

from stonks.cli import app


def test_the_eval_set_passes_with_the_fake(monkeypatch):
    monkeypatch.setenv("COLUMNS", "300")
    result = CliRunner().invoke(app, ["assistant", "eval"])
    assert result.exit_code == 0, result.output
    assert "planted_news_injection" in result.output and "fail" not in result.output


def test_one_case_and_an_unknown_case(monkeypatch):
    monkeypatch.setenv("COLUMNS", "300")
    one = CliRunner().invoke(app, ["assistant", "eval", "--case", "portfolio_value"])
    assert one.exit_code == 0 and "resolve_then_draft" not in one.output
    bad = CliRunner().invoke(app, ["assistant", "eval", "--case", "nope"])
    assert bad.exit_code != 0


def test_the_matrix_runs_each_model_with_thinking_off_and_on(monkeypatch):
    """CHAT-THINK-11."""
    monkeypatch.setenv("COLUMNS", "300")
    result = CliRunner().invoke(app, ["assistant", "eval", "--matrix", "--case", "prose_answer"])
    assert result.exit_code == 0, result.output
    from stonks.assistant.settings import AssistantConfig

    models = len(AssistantConfig(base_url="http://eval.local").models)
    rows = [line for line in result.output.splitlines() if "prose_answer" in line]
    assert len(rows) == 2 * models  # every catalog model, thinking off and on
    assert sum(" on " in r for r in rows) == models
    assert sum(" off " in r for r in rows) == models


def test_the_matrix_runs_the_models_of_this_install(monkeypatch):
    from stonks import config

    settings = config.load_settings()
    one = settings.assistant.models[0].model_copy(update={"id": "mine"})
    settings.assistant.models = [one]
    monkeypatch.setattr(config, "load_settings", lambda *a, **k: settings)
    monkeypatch.setenv("COLUMNS", "300")
    result = CliRunner().invoke(app, ["assistant", "eval", "--matrix", "--case", "prose_answer"])
    rows = [line for line in result.output.splitlines() if "prose_answer" in line]
    assert len(rows) == 2 and all("mine" in r for r in rows)


def test_a_recorded_matrix_needs_every_case():
    """One easy case must never pass a model for the default-model gate."""
    bad = CliRunner().invoke(
        app, ["assistant", "eval", "--matrix", "--record", "--case", "prose_answer"]
    )
    assert bad.exit_code != 0


def test_the_matrix_refuses_a_model_name(monkeypatch):
    bad = CliRunner().invoke(app, ["assistant", "eval", "--matrix", "--model", "x"])
    assert bad.exit_code != 0
