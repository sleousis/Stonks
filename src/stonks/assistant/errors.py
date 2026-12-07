"""Model failures as plain error codes (design section 6.2, CHAT-FAIL-15, CHAT-FAIL-16).

Every model failure ends the turn with one code from
``web/src/app/api/assistant-events.ts`` ``ErrorCode``, a plain sentence for
everyone (the console shows its own copy for the code) and, for admins only,
a fix line in ``error_detail``. Raw errors never reach the person.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from stonks.assistant.model import ModelError


class ModelTimeout(ModelError):
    """One of the three model-call timeouts fired."""

    def __init__(self, code: str, seconds: float) -> None:
        super().__init__(f"{code} after {seconds:g} s")
        self.code = code
        self.seconds = seconds


@dataclass(frozen=True)
class Failure:
    code: str
    message: str
    admin_fix: str | None = None
    retry_after_ms: int | None = None


MESSAGES: dict[str, tuple[str, str | None]] = {
    "model_offline": (
        "The model server is not running.",
        "Start Ollama (ollama serve) and check [assistant] base_url.",
    ),
    "model_connect_timeout": (
        "The model server did not answer.",
        "Check that the model server runs and that base_url points at it.",
    ),
    "model_first_byte_timeout": (
        "The model took too long to start answering.",
        "The model may be loading or too big for the GPU; check ollama ps.",
    ),
    "model_idle_timeout": (
        "The model stopped sending text.",
        "Check the model server's log; it may be out of memory.",
    ),
    "model_not_found": (
        "The configured model is not installed.",
        "Pull it with ollama pull <model> or change [assistant] model.",
    ),
    "model_oom": (
        "The model ran out of memory.",
        "Lower num_ctx, close other GPU programs, or pick a smaller model.",
    ),
    "model_overloaded": (
        "The model server is busy.",
        "Wait a moment; set OLLAMA_NUM_PARALLEL=1 and OLLAMA_MAX_LOADED_MODELS=1.",
    ),
    "gpu_busy": (
        "The GPU is busy with another program.",
        "Close the other GPU program or wait for it to finish.",
    ),
    "invalid_history": (
        "The model refused the conversation history.",
        "Retry; if it repeats, report the conversation id.",
    ),
    "turn_deadline": ("The answer took too long and was stopped.", None),
    "internal": ("Something went wrong while answering.", "See the server log for the turn id."),
}


def failure(code: str, *, detail: str | None = None) -> Failure:
    message, fix = MESSAGES.get(code, MESSAGES["internal"])
    return Failure(code=code, message=message, admin_fix=fix)


_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("model_not_found", re.compile(r"HTTP 404|model .*not found|not found, try pulling", re.I)),
    ("model_oom", re.compile(r"out of memory|CUDA error|cudaMalloc|OOM", re.I)),
    ("model_overloaded", re.compile(r"HTTP 503|overloaded|server busy", re.I)),
    ("gpu_busy", re.compile(r"gpu busy|device busy", re.I)),
    ("invalid_history", re.compile(r"HTTP 400.*(message|tool|role)", re.I)),
    ("model_offline", re.compile(r"not reachable|ConnectError|Connection refused", re.I)),
)


def classify(exc: BaseException) -> Failure:
    """The failure code of a model error."""
    if isinstance(exc, ModelTimeout):
        return failure(exc.code)
    text = str(exc)
    for code, pattern in _PATTERNS:
        if pattern.search(text):
            return failure(code)
    return failure("internal")


#: Redacted error details are cut to this length (CHAT-PRIV-5).
DETAIL_CHARS = 300


def detail(exc: BaseException) -> str:
    """An admin-only error detail: the error type and a short, scrubbed text."""
    from stonks.assistant.privacy import scrub

    return scrub(f"{type(exc).__name__}: {exc}")[:DETAIL_CHARS]
