"""The assistant's line in ``stonks health`` (CHAT-OBS-12): whether the
model server answers, whether the model is loaded, its share on the GPU
and the context it really has. The assistant is optional, so a problem is
a warning, never an unhealthy app."""

from __future__ import annotations

from stonks.assistant.ollama import ModelInfo, OllamaProbe
from stonks.assistant.settings import AssistantConfig
from stonks.production.health import HealthCheck

NAME = "assistant_model"
#: The context below which the chat cuts history too early (design: 32k).
CONTEXT_FLOOR = 32768


def model_check(cfg: AssistantConfig, info: ModelInfo | None) -> HealthCheck | None:
    """The check from a probe. ``info`` None: an OpenAI-style endpoint that
    is not probed. None when no model is configured."""
    if not cfg.enabled:
        return None
    model = cfg.model_name
    if info is None:
        return HealthCheck(NAME, True, f"{model} on an OpenAI-style endpoint, not probed")
    if not info.reachable:
        return HealthCheck(
            NAME,
            False,
            f"the model server does not answer, so the chat cannot reply ({model})",
            warning=True,
            alert_key="unreachable",
            error_detail=info.error,
        )
    if not info.installed:
        return HealthCheck(
            NAME,
            False,
            f"{model} is not installed on the model server (ollama pull {model})",
            warning=True,
            alert_key="not_installed",
        )
    context = info.loaded_context or cfg.num_ctx
    parts = [model, f"context {context:,} tokens"]
    problems: list[str] = []
    if info.loaded:
        share = info.gpu_share
        parts.insert(1, "loaded")
        if share is not None:
            parts.insert(2, f"{share:.0%} on the GPU")
            if share < 1.0:
                problems.append("part of it runs on the CPU, so answers are slow")
    else:
        parts.insert(1, "not loaded, loads on the first message")
    if context < CONTEXT_FLOOR:
        problems.append(f"the context is below {CONTEXT_FLOOR:,} tokens")
    detail = ", ".join(parts)
    if problems:
        return HealthCheck(
            NAME,
            False,
            f"{detail}: {'; '.join(problems)}",
            warning=True,
            alert_key="degraded",
        )
    return HealthCheck(NAME, True, detail)


async def probe_check(cfg: AssistantConfig) -> HealthCheck | None:
    """Probe the model server (two seconds at most per read) and judge it."""
    if not cfg.enabled:
        return None
    probe = OllamaProbe(cfg.base_url or "")
    if cfg.provider == "openai":
        return model_check(cfg, None)
    if cfg.provider == "auto" and await probe.version() is None:
        url = (cfg.base_url or "").rstrip("/")
        if url.endswith("/v1"):
            return model_check(cfg, None)
    return model_check(cfg, await probe.info(cfg.model_name))
