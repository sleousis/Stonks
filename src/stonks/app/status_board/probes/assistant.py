"""The assistant's local model server."""

from __future__ import annotations

from stonks.app.status_board.registry import ProbeEnv, ProbeResult, status_probe


@status_probe("assistant", name="Assistant model", group="assistant", order=60, audience="everyone")
def assistant(env: ProbeEnv) -> ProbeResult:
    """The health report's shared, bounded ping of the model."""
    if not env.services.assistant.config.enabled:
        return ProbeResult("off", "The assistant is not set up.")
    reachable = env.services.degraded.assistant_reachable()
    if reachable is None:
        return ProbeResult("unknown", "The assistant model has not been checked yet.")
    if not reachable:
        return ProbeResult("down", "The assistant model does not answer.")
    return ProbeResult("up", "The assistant model answers.")
