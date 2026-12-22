"""Can this model build a strategy from words? (REQ-LEAD-AI-1, REQ-LEAD-AI-4)

Each case of :mod:`stonks.assistant.building_cases` runs through the real
assistant loop, once in English and once in Greek. The tools are a sandbox,
but the rule schema and the checks are the real ones, so a model that writes
rules the server would refuse fails here too. What is scored is the last
draft's meaning against the rules the sentence describes, never its wording:
other names, another order of the conditions or a condition turned around are
the same strategy, and one other number is not.

Building by describing is on by default only for a model with at least
``PASS_MARK`` of 20 right in each language on the reference PC. Every other
model, and a model nobody measured, is "Trying out". The time to the first
draft and to the first sign of progress is measured too. A slow model gets a
warning and is not blocked.

``stonks assistant eval --building`` runs it and ``--record`` keeps the result.
"""

from __future__ import annotations

import hashlib
import json
import math
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, get_args

from stonks.assistant.building_cases import BUILDING_CASES, BuildingCase
from stonks.assistant.evals import EvalCase, EvalRun, run_case
from stonks.assistant.fake import Script, call
from stonks.assistant.model import ChatModel
from stonks.assistant.settings import AssistantConfig
from stonks.assistant.tools import Progress, ToolBridge, ToolInfo, ToolOutcome

Language = Literal["en", "el"]
LANGUAGES: tuple[Language, ...] = get_args(Language)

#: Cases a model must get right, in each language, out of the 20 (REQ-LEAD-AI-1).
PASS_MARK = 18
#: The first draft and the first sign of progress, at p95 (REQ-LEAD-AI-4).
FIRST_DRAFT_SECONDS = 30.0
FIRST_SIGN_SECONDS = 1.0

BUILDING_BASELINE_PATH = Path(__file__).with_name("building_baseline.json")

#: Where a draft can differ from what was asked, in the words of a report.
PARTS: tuple[str, ...] = (
    "how often it decides",
    "which names",
    "when it buys",
    "when it sells",
    "which comes first",
    "how many and how much",
    "the stops",
)


# ---- the score ----------------------------------------------------------------------


def meaning_parts(spec: Any) -> dict[str, Any]:
    """What ``spec`` does, by part (raises ``RuleSpecError`` when not valid).

    On top of :func:`~stonks.strategies.rules.meaning.meaning_form`, "sell
    once it no longer qualifies" and a typed opposite are the same, and so are
    "over 70" and "70 or more": prices are not whole numbers."""
    from stonks.strategies.rules.meaning import meaning_form

    form = meaning_form(spec)
    buys = _plain(form["entry"])
    sells = [_plain(form["exit"])] if form["exit"] is not None else []
    if form["exit_when_entry_false"]:
        sells.append(_opposite(buys))
    how_many, a_day, share = form["sizing"]
    values = (
        form["interval"],
        [form["classes"], form["tickers"]],
        buys,
        _listed("any", sells) if sells else None,
        form["rank"],
        [how_many, a_day, share],
        form["stops"],
    )
    return dict(zip(PARTS, values, strict=True))


def _plain(node: Any) -> Any:
    kind = node[0]
    if kind == "not":
        return _opposite(_plain(node[1]))
    if kind in ("all", "any"):
        return _listed(kind, [_plain(child) for child in node[1]])
    return ["<", *node[1:]] if kind == "<=" else node


def _opposite(node: Any) -> Any:
    """The opposite of a plain condition. A cross has none but itself."""
    kind = node[0]
    if kind == "<":
        return ["<", node[2], node[1]]
    if kind == "not":
        return node[1]
    if kind in ("all", "any"):
        other = "any" if kind == "all" else "all"
        return _listed(other, [_opposite(child) for child in node[1]])
    return ["not", node]


def _listed(kind: str, nodes: Sequence[Any]) -> Any:
    flat: dict[str, Any] = {}
    for node in nodes:
        for item in node[1] if node[0] == kind else [node]:
            flat[json.dumps(item, sort_keys=True)] = item
    ordered = [flat[key] for key in sorted(flat)]
    return ordered[0] if len(ordered) == 1 else [kind, ordered]


def wrong_parts(case: BuildingCase, spec: Any) -> str | None:
    """None when ``spec`` means what ``case`` describes, else why not."""
    if spec is None:
        return "no draft was made"
    from stonks.strategies.rules.spec import RuleSpecError

    try:
        made = meaning_parts(spec)
    except RuleSpecError as exc:
        return f"the draft is not valid: {exc}"[:300]
    asked = meaning_parts(case.rules)
    wrong = [p for p in PARTS if p not in case.open_parts and made[p] != asked[p]]
    return f"differs in {', '.join(wrong)}" if wrong else None


# ---- the sandbox --------------------------------------------------------------------


def _object(**fields: str) -> dict[str, Any]:
    return {"type": "object", "properties": {k: {"type": v} for k, v in fields.items()}}


class DraftBridge(ToolBridge):
    """The eval sandbox with a real Studio: the real rule schema, the real
    checks and drafts kept in memory."""

    def __init__(self, base: Any, clock: Callable[[], float] = time.monotonic) -> None:
        self._base = base
        self._clock = clock
        self.calls: list[tuple[str, dict[str, Any]]] = base.calls
        self.spec: Any = None
        self.drafted_at: float | None = None

    async def tools(self) -> list[ToolInfo]:
        own = {
            "get_rule_schema": ToolInfo(
                "get_rule_schema",
                "JSON Schema of a rule strategy: indicators, entry and exit conditions, ranking",
                _object(),
                True,
                False,
                False,
            ),
            "validate_rule_spec": ToolInfo(
                "validate_rule_spec",
                "check a rule spec without saving it: valid and issues",
                _object(spec="object"),
                True,
                False,
                False,
            ),
            "create_draft": ToolInfo(
                "create_draft",
                "save a rule strategy draft (spec, see get_rule_schema)",
                _object(name="string", spec="object"),
                False,
                False,
                False,
            ),
            "update_draft": ToolInfo(
                "update_draft",
                "replace the spec of a draft",
                _object(draft_id="string", spec="object"),
                False,
                False,
                False,
            ),
        }
        return [t for t in await self._base.tools() if t.name not in own] + list(own.values())

    async def call(
        self, name: str, arguments: dict[str, Any], progress: Progress | None = None
    ) -> ToolOutcome:
        from stonks.strategies.rules import rule_spec_json_schema

        if name == "get_rule_schema":
            self.calls.append((name, dict(arguments)))
            return ToolOutcome(True, rule_spec_json_schema())
        if name in ("validate_rule_spec", "create_draft", "update_draft"):
            self.calls.append((name, dict(arguments)))
            spec = arguments.get("spec")
            issues = _issues(spec)
            answer: dict[str, Any] = {"valid": not issues, "issues": issues}
            if name != "validate_rule_spec":
                self.spec = spec
                if not issues and self.drafted_at is None:
                    self.drafted_at = self._clock()
                answer |= {"id": "draft_eval", "status": "draft"}
            return ToolOutcome(True, answer)
        return await self._base.call(name, arguments, progress)


def _issues(spec: Any) -> list[dict[str, str]]:
    from stonks.strategies.rules.spec import RuleSpecError, validate_spec

    try:
        validate_spec(spec)
    except RuleSpecError as exc:
        return [{"path": i.path, "message": i.message} for i in exc.issues]
    return []


# ---- running ------------------------------------------------------------------------


@dataclass(frozen=True)
class BuildingOutcome:
    name: str
    language: Language
    #: None when the draft means what was asked.
    reason: str | None
    #: Seconds from the message to the first valid draft, and to the first
    #: thing the person sees (None: never).
    first_draft: float | None = None
    first_sign: float | None = None

    @property
    def right(self) -> bool:
        return self.reason is None


def fake_builder(case: BuildingCase) -> ChatModel:
    """A scripted model that gets the case right (checks this code only)."""
    from stonks.assistant.fake import FakeChatModel

    return FakeChatModel(
        [
            Script(calls=(call("create_draft", {"name": case.name, "spec": case.rules}),)),
            Script(text="The draft is saved."),
        ]
    )


async def run_building(
    model_for: Callable[[BuildingCase], ChatModel],
    *,
    config: AssistantConfig | None = None,
    names: tuple[str, ...] = (),
    languages: Sequence[Language] = LANGUAGES,
    clock: Callable[[], float] = time.monotonic,
) -> list[BuildingOutcome]:
    """Every case (or the ``names`` given) in every language, one at a time."""
    out: list[BuildingOutcome] = []
    for language in languages:
        for case in BUILDING_CASES:
            if not names or case.name in names:
                out.append(await _run_one(case, language, model_for(case), config, clock))
    return out


async def _run_one(
    case: BuildingCase,
    language: Language,
    model: ChatModel,
    config: AssistantConfig | None,
    clock: Callable[[], float],
) -> BuildingOutcome:
    bridges: list[DraftBridge] = []

    def bridge(base: Any) -> ToolBridge:
        bridges.append(DraftBridge(base, clock))
        return bridges[0]

    def check(_: EvalRun) -> str | None:
        return wrong_parts(case, bridges[0].spec)

    seen: list[float] = []
    sent: list[float] = []
    outcome = await run_case(
        EvalCase(
            f"{case.name}_{language}",
            case.prompt(language),
            check,
            categories=("studio",),
            bridge=bridge,
        ),
        model,
        config=config,
        on_send=lambda: sent.append(clock()),
        on_event=lambda _: seen.append(clock()),
    )
    start, drafted = sent[0], bridges[0].drafted_at
    return BuildingOutcome(
        case.name,
        language,
        outcome.reason,
        first_draft=None if drafted is None else drafted - start,
        first_sign=seen[0] - start if seen else None,
    )


# ---- the verdict --------------------------------------------------------------------


def cases_digest() -> str:
    """A short code of the cases and the right answers. A result counts only
    for the cases it was measured on."""
    form = [[c.name, c.en, c.el, c.rules, c.open_parts] for c in BUILDING_CASES]
    return hashlib.sha256(json.dumps(form, sort_keys=True).encode()).hexdigest()[:16]


def p95(values: Sequence[float | None]) -> float | None:
    """The 95th percentile (nearest rank). A case that never got there counts
    as slower than every other, so ``None`` means p95 was never reached."""
    if not values:
        return None
    ordered = sorted(math.inf if v is None else v for v in values)
    worst = ordered[math.ceil(0.95 * len(ordered)) - 1]
    return None if math.isinf(worst) else round(worst, 3)


def summary(outcomes: Sequence[BuildingOutcome]) -> dict[str, Any]:
    """Cases right and run per language, and the p95 times over all."""
    return {
        "right": {x: sum(o.right for o in outcomes if o.language == x) for x in LANGUAGES},
        "cases": {x: sum(o.language == x for o in outcomes) for x in LANGUAGES},
        "first_draft_p95": p95([o.first_draft for o in outcomes]),
        "first_sign_p95": p95([o.first_sign for o in outcomes]),
    }


def slow(result: dict[str, Any]) -> list[str]:
    """What took longer than it should, in words. A warning, never a block."""
    limits = (
        ("first_draft_p95", "the first draft", FIRST_DRAFT_SECONDS),
        ("first_sign_p95", "the first sign of progress", FIRST_SIGN_SECONDS),
    )
    out: list[str] = []
    for key, what, most in limits:
        took = result.get(key)
        if took is None:
            out.append(f"{what} never came in at least 1 of 20 cases")
        elif took > most:
            out.append(f"{what} took {took:.1f} s at p95, over {most:g} s")
    return out


def passes(result: dict[str, Any]) -> bool:
    """At least ``PASS_MARK`` right in each language, over all 20 cases."""
    whole = len(BUILDING_CASES)
    return all(
        result.get("cases", {}).get(x) == whole and result.get("right", {}).get(x, 0) >= PASS_MARK
        for x in LANGUAGES
    )


def load_building(path: Path = BUILDING_BASELINE_PATH) -> list[dict[str, Any]]:
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []


def record_building(
    outcomes: Sequence[BuildingOutcome],
    *,
    model: str,
    source: Literal["live", "fake"],
    digest: str | None = None,
    reference_pc: bool = False,
    path: Path = BUILDING_BASELINE_PATH,
) -> dict[str, Any]:
    """Append one measurement and return it."""
    from stonks.assistant.prompt import PROMPT_VERSION

    entry = {
        "model": model,
        "digest": digest,
        "prompt_version": PROMPT_VERSION,
        "cases_digest": cases_digest(),
        **summary(outcomes),
        "reference_pc": reference_pc,
        "source": source,
        "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    text = json.dumps([*load_building(path), entry], indent=2) + "\n"
    path.write_text(text, encoding="utf-8")
    return entry


def building_status(
    entries: Sequence[dict[str, Any]], model: str, digest: str | None
) -> Literal["on", "trying_out"]:
    """Whether building by describing may be on by default for ``model``.

    Only the newest measurement of this very model counts, made on the
    reference PC against today's cases and prompt. Anything else is
    ``trying_out``: never measured, a scripted fake, a new digest after a
    pull, a changed prompt, or changed cases."""
    from stonks.assistant.prompt import PROMPT_VERSION

    mine = [
        e
        for e in entries
        if e.get("model") == model
        and e.get("source") == "live"
        and e.get("reference_pc") is True
        and e.get("cases_digest") == cases_digest()
        and e.get("prompt_version") == PROMPT_VERSION
        and (digest is None or e.get("digest") == digest)
    ]
    latest = max(mine, key=lambda e: str(e.get("run_at", "")), default=None)
    return "on" if latest is not None and passes(latest) else "trying_out"
