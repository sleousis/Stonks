"""``stonks assistant``: run the assistant's fixed evaluation set.

Mounted by :mod:`stonks.cli`. Without ``--base-url`` the cases run against
the scripted fake model, which checks the safety code. With it they run
against that OpenAI-compatible endpoint (``--model``), which checks the
model before you switch to it. ``--matrix`` runs every case for every
catalog model with thinking off and on (CHAT-THINK-11). Tools are a sandbox
with canned data."""

from __future__ import annotations

from typing import Any

import typer
from rich.table import Table

from stonks.cli_common import console
from stonks.core.clock import SYSTEM_CLOCK

app = typer.Typer(help="The in-app AI assistant", no_args_is_help=True)

_CASES = typer.Option([], "--case", help="run only these cases (repeatable)")
_DEFAULT_MODEL = "qwen3.5:9b-q4_K_M"


@app.command("eval")
def evaluate(
    base_url: str | None = typer.Option(
        None, "--base-url", help="an OpenAI-compatible endpoint; default: the scripted fake"
    ),
    model: str | None = typer.Option(
        None, "--model", help=f"the model name the endpoint serves; default: {_DEFAULT_MODEL}"
    ),
    case: list[str] = _CASES,
    thinking: bool | None = typer.Option(
        None,
        "--thinking/--no-thinking",
        help="turn the model's thinking on or off (sends reasoning_effort); default: not sent",
    ),
    record: bool = typer.Option(
        False, "--record", help="add the result to the eval baseline (the default-model gate)"
    ),
    shared: bool = typer.Option(
        True,
        "--shared/--no-shared",
        help="also run the answers an admin added from shared reviews",
    ),
    matrix: bool = typer.Option(
        False,
        "--matrix",
        help="run every case for every catalog model, thinking off and on",
    ),
    building: bool = typer.Option(
        False,
        "--building",
        help="run the 20 described strategies in English and Greek instead, scored by meaning",
    ),
    reference_pc: bool = typer.Option(
        False,
        "--reference-pc",
        help="with --building --record: this is the reference PC, so the result counts",
    ),
) -> None:
    """Run the eval set: reading a portfolio, resolving a ticker before a
    draft, a planted prompt injection, research only, a strategy from plain
    English, Stop trading asking first, and the research loop (hypothesis
    first, the model's cutoff, trial and compute budgets, no registering).
    Exits 1 when a case fails."""
    if reference_pc and not (building and record and base_url):
        raise typer.BadParameter("--reference-pc needs --building, --record and --base-url")
    if building:
        if matrix:
            raise typer.BadParameter("--matrix and --building are two runs, one at a time")
        _evaluate_building(
            base_url, model or _DEFAULT_MODEL, tuple(case), thinking, record, reference_pc
        )
        return
    import anyio

    if matrix:
        if model is not None or thinking is not None:
            raise typer.BadParameter("--matrix runs the catalog models, thinking off and on")
        if record and case:
            raise typer.BadParameter("--record with --matrix needs every case")
        _run_matrix(base_url, case, record, shared)
        return
    model = model or _DEFAULT_MODEL

    from stonks.assistant.evals import ALL_CASES, fake_model_for, promoted_cases, run_evals
    from stonks.assistant.settings import AssistantConfig

    extra = promoted_cases(_shared_cases_dir()) if shared else ()
    known = {c.name for c in (*ALL_CASES, *extra)}
    unknown = sorted(set(case) - known)
    if unknown:
        raise typer.BadParameter(f"unknown cases: {unknown}; known: {sorted(known)}")
    config = AssistantConfig(base_url=base_url or "http://fake.local", model=model)

    def model_for(c: Any) -> Any:
        if base_url is None:
            return fake_model_for(c)
        return _endpoint(base_url, model, config, thinking)

    outcomes = anyio.run(
        lambda: run_evals(model_for, config=config, names=tuple(case), extra=extra)
    )
    table = Table(title=f"assistant eval ({'fake' if base_url is None else model})")
    for col in ("case", "result", "tools", "why"):
        table.add_column(col)
    for o in outcomes:
        table.add_row(
            o.name,
            "[green]pass[/green]" if o.passed else "[red]fail[/red]",
            ", ".join(o.tool_calls) or "-",
            o.reason or "",
        )
    console.print(table)
    if record:
        from stonks.assistant.evals import record_baseline

        entry = record_baseline(
            outcomes,
            model=model if base_url else "fake",
            source="live" if base_url else "fake",
            digest=_digest(base_url, model) if base_url else None,
        )
        console.print(
            f"recorded {entry['model']} {entry['prompt_version']}: pass rate"
            f" {entry['pass_rate']:.0%}, tool calls valid {entry['tool_call_validity']:.0%}"
        )
    if not all(o.passed for o in outcomes):
        raise typer.Exit(code=1)


def _run_matrix(base_url: str | None, case: list[str], record: bool, shared: bool) -> None:
    """Every case for every catalog model, thinking off and then on."""
    import anyio

    from stonks.assistant.eval_chat import CHAT_CASES
    from stonks.assistant.evals import (
        ALL_CASES,
        fake_model_for,
        promoted_cases,
        record_baseline,
        run_matrix,
    )
    from stonks.assistant.model import OpenAICompatibleModel
    from stonks.assistant.settings import AssistantConfig, AssistantModelSpec

    extra = promoted_cases(_shared_cases_dir()) if shared else ()
    known = {c.name for c in (*ALL_CASES, *extra, *CHAT_CASES)}
    unknown = sorted(set(case) - known)
    if unknown:
        raise typer.BadParameter(f"unknown cases: {unknown}; known: {sorted(known)}")
    config = AssistantConfig(base_url=base_url or "http://fake.local", **_catalog())

    def model_for(c: Any, spec: AssistantModelSpec, think: bool) -> Any:
        if base_url is None:
            return fake_model_for(c, spec, think)
        return OpenAICompatibleModel(
            base_url,
            spec.model,
            api_key=AssistantConfig.api_key(),
            timeout=config.deadline_seconds,
            connect_timeout=config.connect_timeout_seconds,
            thinking=think,
            supports_thinking=spec.supports_thinking,
        )

    outcomes = anyio.run(
        lambda: run_matrix(model_for, config=config, names=tuple(case), extra=extra)
    )
    table = Table(title=f"assistant eval matrix ({'fake' if base_url is None else base_url})")
    for col in ("model", "thinking", "case", "result", "tools", "why"):
        table.add_column(col)
    for o in outcomes:
        table.add_row(
            o.model,
            _thinking_label(o.think_asked, o.thinking),
            o.name,
            "[green]pass[/green]" if o.passed else "[red]fail[/red]",
            ", ".join(o.tool_calls) or "-",
            o.reason or "",
        )
    console.print(table)
    if record:
        run_at = SYSTEM_CLOCK.now()
        for spec in config.models:
            for think in (False, True):
                cell = [o for o in outcomes if o.model == spec.id and o.think_asked == think]
                if not cell:
                    continue
                entry = record_baseline(
                    cell,
                    model=spec.model if base_url else f"fake:{spec.id}",
                    source="live" if base_url else "fake",
                    digest=_digest(base_url, spec.model) if base_url else None,
                    thinking=think,
                    run_at=run_at,
                )
                console.print(
                    f"recorded {entry['model']} thinking {'on' if think else 'off'}:"
                    f" pass rate {entry['pass_rate']:.0%}"
                )
    if not all(o.passed for o in outcomes):
        raise typer.Exit(code=1)


def _thinking_label(asked: bool, on: bool) -> str:
    """The matrix column, and whether the model really thought."""
    if asked and not on:
        return "on (not supported)"
    return "on" if asked else "off"


def _catalog() -> dict[str, Any]:
    """The models of this install's ``[[assistant.models]]``; the shipped
    ones when no config can be read."""
    from stonks.config import load_settings

    try:
        return {"models": load_settings().assistant.models}
    except Exception:
        return {}


def _endpoint(base_url: str, model: str, config: Any, thinking: bool | None) -> Any:
    from stonks.assistant.model import OpenAICompatibleModel
    from stonks.assistant.settings import AssistantConfig

    return OpenAICompatibleModel(
        base_url,
        model,
        api_key=AssistantConfig.api_key(),
        timeout=config.deadline_seconds,
        connect_timeout=config.connect_timeout_seconds,
        thinking=bool(thinking),
        supports_thinking=thinking is not None,
    )


def _evaluate_building(
    base_url: str | None,
    model: str,
    names: tuple[str, ...],
    thinking: bool | None,
    record: bool,
    reference_pc: bool,
) -> None:
    """The described strategies (REQ-LEAD-AI-1, REQ-LEAD-AI-4). Exits 1 below
    the pass mark. A slow model only gets a warning."""
    import anyio

    from stonks.assistant import eval_building as b
    from stonks.assistant.settings import AssistantConfig

    known = {c.name for c in b.BUILDING_CASES}
    if unknown := sorted(set(names) - known):
        raise typer.BadParameter(f"unknown cases: {unknown}; known: {sorted(known)}")
    if record and (names or base_url is None):
        raise typer.BadParameter("--building --record needs every case and a real --base-url")
    config = AssistantConfig(base_url=base_url or "http://fake.local", model=model)

    def model_for(case: Any) -> Any:
        if base_url is None:
            return b.fake_builder(case)
        return _endpoint(base_url, model, config, thinking)

    outcomes = anyio.run(lambda: b.run_building(model_for, config=config, names=names))
    table = Table(title=f"described strategies ({'fake' if base_url is None else model})")
    for col in ("case", "language", "result", "first draft", "why"):
        table.add_column(col)
    for o in outcomes:
        table.add_row(
            o.name,
            o.language,
            "[green]right[/green]" if o.right else "[red]wrong[/red]",
            "-" if o.first_draft is None else f"{o.first_draft:.1f} s",
            o.reason or "",
        )
    console.print(table)
    result = b.summary(outcomes)
    for x in b.LANGUAGES:
        console.print(f"{x}: {result['right'][x]} of {result['cases'][x]} right in meaning")
    for warning in b.slow(result):
        console.print(f"[yellow]warning[/yellow] {warning}")
    if record and base_url is not None:
        b.record_building(
            outcomes,
            model=model,
            source="live",
            digest=_digest(base_url, model),
            reference_pc=reference_pc,
        )
    good = b.passes(result) if not names else all(o.right for o in outcomes)
    if base_url is None:
        console.print("The scripted model checks this code. Give --base-url to measure a model.")
    elif not names:
        console.print(
            f"building by describing: {'passes' if good else 'Trying out'}"
            f" (needs {b.PASS_MARK} of {len(b.BUILDING_CASES)} in each language)"
        )
    if not good:
        raise typer.Exit(code=1)


def _shared_cases_dir() -> Any:
    """Where promoted shared answers are written (next to the state file)."""
    from pathlib import Path

    from stonks.config import load_settings

    try:
        return Path(load_settings().state.path).parent / "assistant" / "evals_cases"
    except Exception:  # no config here: no shared cases
        return Path("__no_shared_cases__")


def _digest(base_url: str, model: str) -> str | None:
    """The model's digest from an Ollama server, so a later ``ollama pull``
    shows as unchecked (CHAT-OBS-9). None for other servers."""
    import anyio

    from stonks.assistant.ollama import OllamaProbe

    try:
        info = anyio.run(OllamaProbe(base_url).info, model)
    except Exception:
        return None
    return info.digest
