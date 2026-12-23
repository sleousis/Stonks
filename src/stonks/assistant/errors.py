"""Model failures as plain error codes (design section 6.2, CHAT-FAIL-15, CHAT-FAIL-16).

Every model failure ends the turn with one code from
``web/src/app/api/assistant-events.ts`` ``ErrorCode``, a plain sentence for
everyone (the console shows its own copy for the code) and, for admins only,
a fix line in ``error_detail``. Raw errors never reach the person.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from stonks.assistant.context import ContextOverflow
from stonks.assistant.model import ModelError


class ModelTimeout(ModelError):
    """One of the three model-call timeouts fired."""

    def __init__(self, code: str, seconds: float) -> None:
        super().__init__(f"{code} after {seconds:g} s")
        self.code = code
        self.seconds = seconds


class ModelUnavailable(ModelError):
    """The model slot could not give the turn its model (CHAT-FAIL-31):
    ``slot_code`` is the switch's code (``low_memory``, ``stuck``, ...) and
    ``reason`` its plain sentence."""

    def __init__(
        self,
        slot_code: str | None,
        reason: str | None,
        *,
        retry_in_seconds: float | None = None,
    ) -> None:
        self.slot_code = slot_code or "unknown"
        self.reason = (reason or "").strip().rstrip(".")
        #: When the slot tries a load again (``gpu_busy``, CHAT-FAIL-22).
        self.retry_in_seconds = retry_in_seconds
        super().__init__(f"{self.slot_code}: {self.reason or 'the model is not available now'}")


#: Slot codes that mean the server lacks memory for the model.
_LOW_MEMORY = frozenset({"low_memory", "out_of_memory"})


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
    "model_low_memory": (
        "The model could not load because the server is low on memory. Try again in a few minutes.",
        "Free RAM on the model server (close programs or lower num_ctx), then retry.",
    ),
    "model_load_failed": (
        "The model could not load.",
        "See the model switch on the health page and the Ollama server log.",
    ),
    "context_overflow": (
        "This message does not fit in the model's memory. Remove attachments or start a new chat.",
        "Raise the loaded context: OLLAMA_CONTEXT_LENGTH, [assistant] num_ctx or a Modelfile"
        " num_ctx.",
    ),
    "turn_deadline": ("The answer took too long and was stopped.", None),
    "internal": ("Something went wrong while answering.", "See the server log for the turn id."),
}


def failure(code: str, *, detail: str | None = None) -> Failure:
    message, fix = MESSAGES.get(code, MESSAGES["internal"])
    return Failure(code=code, message=message, admin_fix=fix)


_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("model_not_found", re.compile(r"HTTP 404|model .*not found|not found, try pulling", re.I)),
    (
        "model_oom",
        re.compile(
            r"out of memory|CUDA error|cudaMalloc|OOM|requires more system memory"
            r"|insufficient memory|not enough memory",
            re.I,
        ),
    ),
    (
        "model_load_failed",
        re.compile(r"waiting for llama-server|llama runner|failed to load model", re.I),
    ),
    ("model_overloaded", re.compile(r"HTTP 503|overloaded|server busy", re.I)),
    ("gpu_busy", re.compile(r"gpu busy|device busy", re.I)),
    ("invalid_history", re.compile(r"HTTP 400.*(message|tool|role)", re.I)),
    ("model_offline", re.compile(r"not reachable|ConnectError|Connection refused", re.I)),
)


#: The model name in an Ollama "not found" error.
_MISSING_MODEL = re.compile(r"model ['\"]([^'\"\s]+)['\"] not found", re.I)


def classify(exc: BaseException) -> Failure:
    """The failure code of a model error, with its admin fix line."""
    if isinstance(exc, ModelTimeout):
        return failure(exc.code)
    if isinstance(exc, ContextOverflow):
        return failure("context_overflow")
    if isinstance(exc, ModelUnavailable):
        return _unavailable(exc)
    text = str(exc)
    for code, pattern in _PATTERNS:
        if pattern.search(text):
            found = failure(code)
            missing = _MISSING_MODEL.search(text) if code == "model_not_found" else None
            if missing is not None:
                return Failure(
                    code=code,
                    message=found.message,
                    admin_fix=f"Run ollama pull {missing.group(1)}, or change [assistant] model.",
                )
            return found
    return failure("internal")


def detail_with_fix(exc: BaseException, f: Failure) -> str:
    """The admin-only detail of a failed turn: the scrubbed error, then the
    fix line of its code (CHAT-FAIL-16)."""
    base = detail(exc)
    return f"{base} Fix: {f.admin_fix}" if f.admin_fix else base


def _unavailable(exc: ModelUnavailable) -> Failure:
    """A plain sentence that says the model could not load and why."""
    if exc.slot_code in _LOW_MEMORY:
        return failure("model_low_memory")
    if exc.slot_code == "gpu_busy":
        # another program holds the GPU: say so, with when to try again (CHAT-FAIL-22)
        busy = failure("gpu_busy")
        retry = exc.retry_in_seconds
        return Failure(
            code=busy.code,
            message=busy.message,
            admin_fix=busy.admin_fix,
            retry_after_ms=int(retry * 1000) if retry else None,
        )
    base = failure("model_load_failed")
    if not exc.reason:
        return base
    return Failure(
        code=base.code, message=f"{base.message} {exc.reason}.", admin_fix=base.admin_fix
    )


#: Redacted error details are cut to this length (CHAT-PRIV-5).
DETAIL_CHARS = 300


def detail(exc: BaseException) -> str:
    """An admin-only error detail: the error type and a short, scrubbed text."""
    from stonks.assistant.privacy import scrub

    return scrub(f"{type(exc).__name__}: {exc}")[:DETAIL_CHARS]
