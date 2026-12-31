"""Strategies as blocks: the catalogue, and reading, checking and changing a
draft's document (docs/design/visual-studio.md).

The rules of the document itself live in :mod:`stonks.strategies.flow`. This
service stores it on the draft, beside the version 1 rules it runs as, so
backtests, lab runs and registration keep their one path. Nothing is stored
until the owner first changes the strategy as blocks: until then the version 1
rules are opened as blocks on every read (REQ-FLOW-MIG-1).

A change names the ``revision`` it was made on. The revision is a short code
of what is stored, so two editors, two tabs or a person and a program never
overwrite each other without knowing (REQ-FLOW-API-3).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from contextlib import nullcontext
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, Field

from stonks.app.context import AppContext
from stonks.app.draft_history import actor_of, record_revision
from stonks.app.errors import ConflictError, NotFoundError, SaidError, ValidationError
from stonks.app.ownership import check_owner
from stonks.app.universe_access import UniverseAccess
from stonks.auth.principal import Principal
from stonks.strategies.flow import (
    Applied,
    Check,
    FlowDocument,
    FlowEdit,
    FlowRefused,
    FlowState,
    Problem,
    Words,
    apply_edits,
    block_registry,
    check,
    diff,
    meaning_of,
    open_rules,
    search_blocks,
)
from stonks.strategies.flow.base import LANE_WORDS, Block, Lane, Unit
from stonks.strategies.flow.blocks.names_stored import NamesStored
from stonks.strategies.flow.catalogue import (
    LIMITS,
    STATE_WORDS,
    BlockState,
    SettingType,
    document_schema,
    setting_facts,
)
from stonks.strategies.flow.clock import clock_words
from stonks.strategies.flow.document import BlockView
from stonks.strategies.flow.edits import MAX_EDITS, parse_edits
from stonks.strategies.flow.finding import compact, every_block, find_blocks
from stonks.strategies.flow.needs import needs_of
from stonks.strategies.flow.notes import notes_of
from stonks.strategies.flow.suggest import suggested
from stonks.strategies.flow.types import TYPE_WORDS, FlowType
from stonks.strategies.flow.upgrades import upgrades_of
from stonks.strategies.rule_based import RULE_SCORE_CAP, RULE_STRATEGY_CLASS_PATH
from stonks.strategies.rules import RuleSpec, RuleSpecError, validate_spec

#: ``rules``: never changed as blocks, the version 1 rules are the draft.
DraftFormat = Literal["rules", "blocks"]

#: Problems named in the one sentence of an error. All are in ``errors``.
_NAMED = 3


#: The assistant suggests, and only its person changes a strategy.
SUGGEST_INSTEAD = Words(
    "The assistant changes no strategy itself. Suggest the change with propose_flow_edits, and "
    "the person accepts it.",
    "Ο βοηθός δεν αλλάζει ο ίδιος στρατηγική. Προτείνει την αλλαγή και το άτομο την αποδέχεται.",
)


def only_suggests(principal: Principal | None) -> None:
    """Refuse a change of rules that comes from the assistant (REQ-FLOW-AI-1)."""
    if principal is not None and principal.via == "assistant":
        raise SaidError(SUGGEST_INSTEAD.en, SUGGEST_INSTEAD.el)


# ---- words and the catalogue ---------------------------------------------------


class Text(BaseModel):
    """One text in both console languages."""

    en: str
    el: str

    @classmethod
    def of(cls, words: Words) -> Self:
        return cls(en=words.en, el=words.el)


class IdeaBlocks(BaseModel):
    """The blocks for one part of an idea."""

    idea: str
    kinds: list[str] = Field(description="Best match first, described in `blocks`.")
    missing: list[MissingThing] = Field(description="What in it no block can do.")


class MissingThing(BaseModel):
    id: str
    name: Text


class FoundBlocks(BaseModel):
    """Blocks for an idea in plain words, short enough for a small model."""

    ideas: list[IdeaBlocks]
    blocks: list[dict[str, Any]] = Field(
        description="Each kind with what it gives, reads (`in`) and sets (`set`, with bounds)."
    )
    every_block: dict[str, str] = Field(
        description="Every kind there is with its name. What none of them does cannot be built."
    )


class CatalogueType(BaseModel):
    id: FlowType
    name: Text
    gives: Text = Field(description='Ends a sentence: "The average price is a number".')
    needs: Text = Field(description='Ends a sentence: "Buy needs a yes or no".')


class CatalogueState(BaseModel):
    id: BlockState
    name: Text


class CatalogueLane(BaseModel):
    id: Lane
    name: Text


class CatalogueQuestion(BaseModel):
    id: str
    text: Text


class CatalogueInput(BaseModel):
    name: str
    takes: FlowType
    label: Text
    required: bool
    suggested: list[str] = Field(
        description="At most 6 kinds that fit here and work as soon as they are added, most "
        "likely first."
    )


class CatalogueChoice(BaseModel):
    id: str = Field(description="The value to send.")
    name: Text


class CatalogueSetting(BaseModel):
    name: str
    type: SettingType = Field(
        description="`choices` is several of a list, `texts` a list of texts, `rows` a list of "
        "conditions and `row` one condition."
    )
    label: Text
    help: Text | None
    unit: Unit | None
    required: bool
    default: Any = Field(description="What a setting that is left out means.")
    minimum: float | None
    maximum: float | None
    above: float | None = Field(description="The value must be greater than this.")
    below: float | None = Field(description="The value must be less than this.")
    choices: list[CatalogueChoice] | None
    stamped: bool = Field(description="Stonks writes it. An edit cannot.")
    can_try: bool = Field(
        description="The lab may try a range of its values, or of the numbers in its conditions, "
        "with the edit `set_try`."
    )


class CatalogueBlock(BaseModel):
    kind: str
    version: int
    lane: Lane
    question: str = Field(description="Id of the question it answers.")
    name: Text
    trade_name: Text
    sentence: Text
    offered: bool = Field(description="In the Add list. Others only open older strategies.")
    outputs: list[FlowType]
    inputs: list[CatalogueInput]
    named_inputs: FlowType | None = Field(
        description="Also takes any number of inputs of this type, each under a name of its own."
    )
    named_suggested: list[str] = Field(
        description="At most 6 kinds to connect under a new name, most likely first."
    )
    start: dict[str, Any] = Field(description="Settings to send with a new block of this kind.")
    settings: list[CatalogueSetting]
    asset_class: str | None = Field(description="The one asset class it has values for.")
    hindsight: Text | None = Field(description="Show this with the block and every result.")


class BlockCatalogue(BaseModel):
    """Everything a client needs to draw, label and check blocks."""

    blocks: list[CatalogueBlock] = Field(description="In the order of the Add list.")
    questions: list[CatalogueQuestion] = Field(description="The groups of the Add list, in order.")
    lanes: list[CatalogueLane]
    types: list[CatalogueType]
    states: list[CatalogueState] = Field(description="In order: the first that applies is shown.")
    limits: dict[str, int]


# ---- documents -----------------------------------------------------------------


class FlowFix(BaseModel):
    text: Text
    edits: list[dict[str, Any]] = Field(
        description="Edits that do it, for one tap. Empty when a person has to decide."
    )


class FlowProblem(BaseModel):
    code: str
    blocks: list[str]
    field: str
    message: Text
    fix: FlowFix
    weight: Literal["refused", "unfinished", "warning"] = Field(
        description="`refused` cannot be saved, `unfinished` cannot be tested, `warning` stops "
        "nothing."
    )

    @classmethod
    def of(cls, p: Problem) -> Self:
        return cls(
            code=p.code,
            blocks=list(p.blocks),
            field=p.field,
            message=Text.of(p.message),
            fix=FlowFix(text=Text.of(p.fix.text), edits=list(p.fix.edits)),
            weight=p.weight,
        )


class FlowNeedsView(BaseModel):
    """What the strategy needs, worked out from its blocks."""

    tables: list[str] = Field(description="Tables of the lake it reads.")
    tickers: list[str] = Field(description="Tickers it reads and never buys.")
    history_bars: int = Field(description="Candles it needs before its first decision.")
    label_horizon_bars: int = Field(description="Candles a learned label looks ahead. 0: none.")
    models: list[str] = Field(description="Forecast models it asks.")
    asset_classes: list[str]
    universe_id: str | None = Field(description="The stored universe it chooses from.")


#: How far the score of a rule strategy says anything (REQ-FLOW-BLOCK-7).
SCALE = Words(
    "In a portfolio shared with other strategies, its best stocks get a score between 0 and {cap}. "
    "The score only puts its stocks in order and is no forecast, so a high price or volume never "
    "wins a place by its size.",
    "Σε χαρτοφυλάκιο που μοιράζεται με άλλες στρατηγικές, οι καλύτεροι τίτλοι της παίρνουν βαθμό "
    "από 0 έως {cap}. Ο βαθμός βάζει μόνο τους τίτλους της σε σειρά και δεν είναι πρόβλεψη, οπότε "
    "μια υψηλή τιμή ή ένας μεγάλος όγκος δεν κερδίζει θέση από το μέγεθός του.",
).fill(cap=f"{RULE_SCORE_CAP:.0%}")


class FlowUpgrade(BaseModel):
    block: str
    version: int
    newest: int
    changed: Text | None = Field(description="What the newest version does differently.")


class FlowCheck(BaseModel):
    ready: bool = Field(description="It can be tested.")
    problems: list[FlowProblem]
    unused: list[str] = Field(description="Blocks that do not reach Holdings.")
    rules: dict[str, Any] | None = Field(
        description="The version 1 rule spec it runs as, or null while it cannot be tested."
    )
    meaning: str | None = Field(
        description="A code of what the strategy does. Layout, order, ids and texts do not "
        "change it."
    )
    off: list[str] = Field(
        default_factory=list,
        description="Blocks that are switched off. The strategy runs as if they were not there.",
    )
    optional: list[str] = Field(
        default_factory=list,
        description="Blocks a `set_off` edit can switch off and the strategy still works.",
    )
    needs: FlowNeedsView | None = Field(
        default=None, description="What it needs, or null while it cannot be tested."
    )
    scale: Text | None = Field(
        default=None, description="The scale of the score it gives a shared portfolio."
    )
    upgrades: list[FlowUpgrade] = Field(
        default_factory=list,
        description="Blocks with a newer version of their maths. They keep the one they were "
        "built on until an `upgrade_block` edit.",
    )

    @classmethod
    def of(cls, result: Check) -> Self:
        whole = result.document if not result.refused else None
        needs = needs_of(result)
        return cls(
            ready=result.ready,
            problems=[FlowProblem.of(p) for p in result.problems],
            unused=list(result.unused),
            rules=result.rules.model_dump(mode="json") if result.rules is not None else None,
            meaning=meaning_of(whole) if whole is not None else None,
            off=list(result.off),
            optional=list(result.optional),
            needs=None if needs is None else FlowNeedsView.model_validate(asdict(needs)),
            scale=Text.of(SCALE) if result.rules is not None else None,
            upgrades=[
                FlowUpgrade(
                    block=u.block,
                    version=u.version,
                    newest=u.newest,
                    changed=Text.of(u.changed) if u.changed is not None else None,
                )
                for u in (upgrades_of(whole) if whole is not None else [])
            ],
        )


class FlowCheckRequest(BaseModel):
    document: dict[str, Any]


class FlowNote(BaseModel):
    block: str
    text: Text
    made_on: str | None
    known_until: str | None = Field(
        default=None, description="The last day a trained model behind the block may already know."
    )


class _Flow(BaseModel):
    document: FlowDocument
    check: FlowCheck
    notes: list[FlowNote] = Field(description="Show these with the block and beside every result.")
    clock: Text = Field(
        description="When it decides and when it trades, the same in a test and the daily run."
    )


class DraftFlow(_Flow):
    """A draft as blocks."""

    draft_id: str
    revision: str = Field(description="Send it with the next change.")
    format: DraftFormat = Field(
        description="`rules` until the first change, then `blocks` for good."
    )
    view: dict[str, BlockView] = Field(description="Where each block sits. Never a rule.")
    came_from: Literal["file", "member"] | None = Field(
        default=None,
        description="Whose words its name, notes and hypothesis are when they are not its "
        "owner's: from a `file`, or from another `member`.",
    )
    left_out: list[str] = Field(
        description="Parts of an unfinished version 1 draft that no block can hold. They stay in "
        "the draft until the first change."
    )


class SavedFlow(DraftFlow):
    undo: list[dict[str, Any]] = Field(description="Edits that take this change back.")


class StrategyFlow(_Flow):
    """A registered rule strategy as blocks, to read only."""

    strategy_id: str


class FlowEditRequest(BaseModel):
    revision: str = Field(
        min_length=1, max_length=64, description="The revision the edits were made on."
    )
    edits: Annotated[list[FlowEdit], Field(min_length=1, max_length=MAX_EDITS)]


# ---- errors --------------------------------------------------------------------


class FlowError(ValidationError):
    """Blocks with problems. Each is in ``errors``, in both languages."""

    title = "The strategy has problems"
    code = "flow_refused"

    def __init__(self, problems: Iterable[Problem]) -> None:
        self.problems = list(problems)
        named = [f"{p.message.en} {p.fix.text.en}" for p in self.problems[:_NAMED]]
        more = len(self.problems) - len(named)
        if more:
            named.append(f"And {more} more.")
        super().__init__(" ".join(named))

    def problem_extensions(self) -> dict[str, object]:
        return {"errors": [FlowProblem.of(p).model_dump(mode="json") for p in self.problems]}


class FlowUnfinishedError(FlowError):
    """A test of a strategy that is not finished."""

    title = "The strategy is not finished"
    code = "flow_unfinished"


class DraftChangedError(ConflictError):
    """The draft is not what the caller last read."""

    title = "The draft changed"
    code = "draft_changed"

    def __init__(self, revision: str) -> None:
        super().__init__("This draft was changed somewhere else. Open it again and repeat.")
        self.revision = revision

    def problem_extensions(self) -> dict[str, object]:
        return {"revision": self.revision}


class RulesWouldLoseBlocksError(ConflictError):
    """A rule spec sent to a draft whose blocks it cannot hold."""

    title = "The rules cannot hold these blocks"
    code = "draft_is_blocks"


# ---- service -------------------------------------------------------------------


class StudioFlow:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def _fills(self) -> Literal["next_open", "close"]:
        """How the paper portfolios of the daily run fill (P21)."""
        return self._ctx.settings.production.paper_fills

    # ---- without a draft -------------------------------------------------------

    def catalogue(self, search: str = "") -> BlockCatalogue:
        """Every block, or the blocks of the Add list that match ``search``
        in English or Greek, best match first."""
        blocks = search_blocks(search) if search.strip() else list(block_registry().values())
        questions = {b.question.id: b.question for b in block_registry().values()}
        shown = {b.question.id for b in blocks}
        return BlockCatalogue(
            blocks=[_block(b) for b in blocks],
            questions=[
                CatalogueQuestion(id=q.id, text=Text.of(q.words))
                for q in questions.values()
                if q.id in shown
            ],
            lanes=[CatalogueLane(id=i, name=Text.of(w)) for i, w in LANE_WORDS.items()],
            types=[
                CatalogueType(
                    id=i, name=Text.of(w.name), gives=Text.of(w.gives), needs=Text.of(w.needs)
                )
                for i, w in TYPE_WORDS.items()
            ],
            states=[CatalogueState(id=i, name=Text.of(w)) for i, w in STATE_WORDS.items()],
            limits=LIMITS,
        )

    def find(self, ideas: Sequence[str]) -> FoundBlocks:
        """The blocks for each part of an idea, and what no block can do."""
        found = [find_blocks(i) for i in ideas]
        kinds = {b.kind: b for f in found for b in f.blocks}
        return FoundBlocks(
            ideas=[
                IdeaBlocks(
                    idea=f.idea,
                    kinds=[b.kind for b in f.blocks],
                    missing=[MissingThing(id=m.id, name=Text.of(m.name)) for m in f.missing],
                )
                for f in found
            ],
            blocks=[compact(b) for b in kinds.values()],
            every_block=every_block(),
        )

    def schema(self) -> dict[str, Any]:
        return document_schema()

    def check(self, document: dict[str, Any]) -> FlowCheck:
        return FlowCheck.of(check(document))

    def of_strategy(self, strategy_id: str) -> StrategyFlow:
        """The rules a strategy was registered with, as blocks. Nothing about
        the strategy is written (REQ-FLOW-MIG-3)."""
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT class_path, params_json, created_at FROM strategies WHERE id = ?",
                [strategy_id],
            )
        if not rows:
            raise NotFoundError(f"no strategy with id {strategy_id!r}")
        spec = json.loads(rows[0]["params_json"] or "{}").get("spec")
        if rows[0]["class_path"] != RULE_STRATEGY_CLASS_PATH or spec is None:
            raise ValidationError("This strategy is not made of rules, so it has no blocks.")
        document = open_rules(spec, made_on=_day(rows[0]["created_at"])).document
        return StrategyFlow(strategy_id=strategy_id, **_flow(document, self._fills()))

    # ---- a draft ---------------------------------------------------------------

    def get(self, draft_id: str, principal: Principal | None = None) -> DraftFlow:
        with self._ctx.state() as state:
            row = rule_row(state, draft_id, principal)
        return DraftFlow(**_draft_flow(row, self._fills()))

    def document(
        self, draft_id: str, principal: Principal | None = None, *, state: Any = None
    ) -> tuple[str, FlowDocument]:
        """The draft's revision and document, without the checks :meth:`get`
        adds: the preview worker checks what it shows (REQ-FLOW-LIVE-7). Read
        through ``state`` when the caller has one open."""
        with nullcontext(state) if state is not None else self._ctx.state() as opened:
            row = rule_row(opened, draft_id, principal)
        return revision_of(row), open_row(row)[0].document

    def edit(
        self, draft_id: str, request: FlowEditRequest, principal: Principal | None = None
    ) -> SavedFlow:
        """Apply all of the edits or none, and store the result."""
        only_suggests(principal)
        with self._ctx.state() as state, state.transaction():
            row = rule_row(state, draft_id, principal)
            revision = revision_of(row)
            if request.revision != revision:
                raise DraftChangedError(revision)
            before = open_row(row)[0]
            applied = apply_to(before, request.edits)
            named = stored_list(applied.state.document)
            if named is not None and named != stored_list(before.document):
                self._check_list(named, None if principal is None else principal.user_id)
            changed = applied.state.document != before.document
            _store(state, draft_id, applied, document=changed or row["flow_json"] is not None)
            if changed:  # a change of layout alone is not a new version
                who = principal.actor if principal is not None else None
                record_revision(state, draft_id, "edited", actor=actor_of(who, row["owner_id"]))
            row = rule_row(state, draft_id, principal)
        return SavedFlow(**_draft_flow(row, self._fills()), undo=applied.undo)

    # ---- for the rest of the Studio --------------------------------------------

    def rules(self, draft_id: str) -> RuleSpec | None:
        """The rules a draft made of blocks runs as. ``None`` for a draft that
        is still version 1 rules. Problems are :class:`FlowUnfinishedError`."""
        with self._ctx.state() as state:
            row = rule_row(state, draft_id, None)
        if row["flow_json"] is None:
            return None
        result = check(open_row(row)[0].document.as_json())
        if result.rules is None:
            raise FlowUnfinishedError(p for p in result.problems if p.weight != "warning")
        return _on_record(result)

    def _check_list(self, universe_id: str, user_id: str | None) -> None:
        """A stored list one may not read answers like one that does not exist."""
        UniverseAccess(self._ctx).check_usable(user_id, universe_id)

    def new(
        self, document: dict[str, Any], *, name: str, owner_id: str | None = None
    ) -> dict[str, str]:
        """Columns of a new draft made from ``document``."""
        result = check({**document, "name": name})
        if result.document is None or result.refused:
            raise FlowError(result.refused)
        named = stored_list(result.document)
        if named is not None:
            self._check_list(named, owner_id)
        # As edits on an empty document, so Stonks dates a typed list itself.
        empty = FlowState(FlowDocument())
        applied = apply_to(empty, parse_edits(diff(empty, FlowState(result.document))))
        return _columns(applied)

    def replace(
        self, state: Any, row: Any, *, name: str | None, spec: dict[str, Any] | None
    ) -> None:
        """A name or version 1 rules written to a draft made of blocks, by a
        client that knows no blocks. They become edits, so there is still one
        document and one way to change it."""
        before = open_row(row)[0]
        edits: list[dict[str, Any]] = []
        if spec is not None:
            edits += _rules_as_edits(before, spec)
        if name is not None:
            edits.append({"op": "set_text", "name": name})
        if edits:
            _store(state, row["id"], apply_to(before, parse_edits(edits)), document=True)


def rules_as_blocks(state: Any, row: Any, *, name: str | None, spec: dict[str, Any]) -> bool:
    """A whole version 1 spec written to a draft that was never changed as
    blocks: it becomes edits of the same document, so every editor and route
    writes one thing (REQ-FLOW-DOC-1). ``False`` when blocks cannot hold the
    spec whole, as with an unfinished one, and nothing is stored."""
    before = open_row(row)[0]
    opened = open_rules(spec, roles=roles_of(before.document))
    if opened.left_out or not check(opened.document.as_json()).ready:
        return False
    texts = {"name": name or before.document.name}
    after = FlowState(opened.document.model_copy(update=texts))
    edits = parse_edits(diff(FlowState(before.document), after))
    _store(state, row["id"], apply_to(before, edits), document=True)
    return True


def same_rules(row: Any, spec: dict[str, Any]) -> bool:
    """Whether a draft made of blocks already runs as ``spec``, however it is
    written. The draft's own name counts, not the one inside the rules, and
    neither does the record of the blocks the rules came from."""
    if not is_blocks(row):
        return False
    try:
        sent = validate_spec(spec).model_dump(mode="json")
    except RuleSpecError:
        return False
    record = ("blocks", "off")
    return _rest(sent, record) == _rest(json.loads(row["spec_json"] or "{}"), record)


def stored_list(document: FlowDocument) -> str | None:
    """The stored universe the document names, or ``None``."""
    found = next(
        (b.set.get("universe") for b in document.blocks if b.kind == NamesStored.kind), None
    )
    return found if isinstance(found, str) and found else None


def _on_record(result: Check) -> RuleSpec:
    """The rules with the versions of the blocks they came from and the kinds
    that were off, so what a strategy trades says what was tested
    (REQ-FLOW-TEST-5, REQ-FLOW-WIRE-6)."""
    assert result.rules is not None and result.document is not None
    on = result.document.switched_on().blocks
    return result.rules.model_copy(
        update={
            "blocks": _versions(on),
            "off": sorted(b.kind for b in result.document.blocks if b.off),
        }
    )


def _versions(blocks: Iterable[Any]) -> dict[str, int]:
    """Kind to version. A kind used in two versions names the newest plainly
    and each older one as ``kind@version``."""
    used: dict[str, set[int]] = {}
    for b in blocks:
        used.setdefault(b.kind, set()).add(b.v)
    out: dict[str, int] = {}
    for kind in sorted(used):
        newest = max(used[kind])
        out[kind] = newest
        out |= {f"{kind}@{v}": v for v in sorted(used[kind]) if v != newest}
    return out


def off_names(kinds: Iterable[Any]) -> list[Text]:
    """The names of blocks that are off, for Put on trial and Follow."""
    found = [block_registry().get(str(k)) for k in kinds]
    return [Text.of(b.name) for b in found if b is not None]


def is_blocks(row: Any) -> bool:
    return row["flow_json"] is not None


def revision_of(row: Any) -> str:
    """A code of everything an editor can change in a draft."""
    parts = [row["name"], row["spec_json"], row["flow_json"], row["view_json"]]
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:16]


# ---- helpers -------------------------------------------------------------------


def rule_row(state: Any, draft_id: str, principal: Principal | None) -> Any:
    """The draft's row: another person's is not found, before anything in it
    is read (REQ-FLOW-SAFE-2)."""
    missing = f"no draft with id {draft_id!r}"
    rows = state.sql("SELECT * FROM strategy_drafts WHERE id = ?", [draft_id])
    if not rows:
        raise NotFoundError(missing)
    check_owner(rows[0]["owner_id"], principal, missing)
    if rows[0]["kind"] != "rule":
        raise ValidationError("A strategy written in Python has no blocks.")
    return rows[0]


def open_row(row: Any) -> tuple[FlowState, tuple[str, ...]]:
    """The draft's document and layout, and what no block could hold. A
    draft has one name, its own, whatever the stored rules call it."""
    left_out: tuple[str, ...] = ()
    if row["flow_json"] is not None:
        document = FlowDocument.model_validate(json.loads(row["flow_json"]))
    else:
        opened = open_rules(json.loads(row["spec_json"] or "{}"), made_on=_day(row["updated_at"]))
        document, left_out = opened.document, opened.left_out
    document = document.model_copy(update={"name": row["name"]})
    ids = {b.id for b in document.blocks}
    raw = json.loads(row["view_json"] or "{}")
    view = {i: BlockView.model_validate(v) for i, v in raw.items() if i in ids}
    return FlowState(document, view), left_out


def document_of(row: Any) -> FlowDocument:
    """The document of a rule draft's row, whichever way it is stored."""
    return open_row(row)[0].document


def apply_to(before: FlowState, edits: list[FlowEdit], *, today: str | None = None) -> Applied:
    """All of ``edits`` on ``before``, or :class:`FlowError` with every
    problem. The one way a strategy document changes, whoever asks."""
    for edit in edits:
        if edit.op == "set_text" and edit.name is not None:
            edit.name = edit.name.strip()
            if not edit.name:
                raise ValidationError("name must not be blank")
    try:
        return apply_edits(before, edits, today=today or datetime.now(UTC).date().isoformat())
    except FlowRefused as exc:
        raise FlowError(exc.problems) from None


def _columns(applied: Applied) -> dict[str, str]:
    rules = applied.check.rules
    return {
        "name": applied.state.document.name,
        "spec_json": _dumps(rules.model_dump(mode="json") if rules is not None else {}),
        "flow_json": json.dumps(applied.state.document.as_json()),
        "view_json": _view_json(applied),
    }


def _view_json(applied: Applied) -> str:
    return _dumps(
        {i: v.model_dump(mode="json", exclude_defaults=True) for i, v in applied.state.view.items()}
    )


def _store(state: Any, draft_id: str, applied: Applied, *, document: bool) -> None:
    """Write the change. ``document=False`` is a change of layout alone: the
    version 1 rules stay the draft (REQ-FLOW-MIG-1)."""
    values = _columns(applied) if document else {"view_json": _view_json(applied)}
    values["updated_at"] = datetime.now(UTC).isoformat()
    # Every saved change adds one revision, as a saved form does (REQ-FLOW-VER-2).
    state.execute(
        f"UPDATE strategy_drafts SET {', '.join(f'{c} = ?' for c in values)},"
        " revision = revision + 1 WHERE id = ?",
        [*values.values(), draft_id],
    )


def _rules_as_edits(before: FlowState, spec: dict[str, Any]) -> list[dict[str, Any]]:
    """The edits that turn the blocks into ``spec``. Refused when that would
    drop a block or a part of the spec nobody asked to drop."""
    result = check(before.document.as_json())
    now = result.rules.model_dump(mode="json") if result.rules is not None else None
    texts = ("description", "hypothesis")
    if now is not None and _rest(spec, texts) == _rest(now, texts):
        return [{"op": "set_text", **{k: spec[k] for k in texts if isinstance(spec.get(k), str)}}]
    opened = open_rules(spec, roles=roles_of(before.document))
    if opened.left_out:
        raise ValidationError(f"these parts are not version 1 rules: {', '.join(opened.left_out)}")
    if now is None or result.left_out:
        raise RulesWouldLoseBlocksError(
            "This draft has blocks that version 1 rules cannot hold. Change it as blocks."
        )
    after = opened.document.model_copy(update={"name": before.document.name})
    return diff(FlowState(before.document), FlowState(after))


def _rest(spec: Mapping[str, Any], texts: tuple[str, ...]) -> dict[str, Any]:
    return {k: v for k, v in spec.items() if k not in (*texts, "name")}


def roles_of(document: FlowDocument) -> dict[str, str]:
    """The ids of the blocks every version 1 strategy has."""
    out = next((b for b in document.blocks if b.kind == "targets"), None)
    size = document.block(out.inputs.get("weights", "")) if out else None
    hold = document.block(size.inputs.get("picks", "")) if size else None
    found = {
        "out": out.id if out else None,
        "size": size.id if size else None,
        "hold": hold.id if hold else None,
        **{r: hold.inputs.get(r) if hold else None for r in ("names", "buy", "sell")},
    }
    return {role: block_id for role, block_id in found.items() if block_id}


def _draft_flow(row: Any, fills: Literal["next_open", "close"] = "next_open") -> dict[str, Any]:
    state, left_out = open_row(row)
    return {
        "draft_id": row["id"],
        "revision": revision_of(row),
        "format": "blocks" if is_blocks(row) else "rules",
        "view": state.view,
        "came_from": row["came_from"],
        "left_out": list(left_out),
        **_flow(state.document, fills),
    }


def _flow(document: FlowDocument, fills: Literal["next_open", "close"]) -> dict[str, Any]:
    return {
        "document": document,
        "clock": Text.of(clock_words(document.decides.interval, fills)),
        "check": FlowCheck.of(check(document.as_json())),
        "notes": [
            FlowNote(
                block=n.block,
                text=Text.of(n.text),
                made_on=n.made_on,
                known_until=n.known_until,
            )
            for n in notes_of(document)
        ],
    }


def _block(block: Block) -> CatalogueBlock:
    settings = []
    for name, fact in setting_facts(block).items():
        words = block.settings[name]
        choices = fact.pop("choices")
        settings.append(
            CatalogueSetting(
                name=name,
                label=Text.of(words.label),
                help=Text.of(words.help) if words.help is not None else None,
                unit=words.unit,
                stamped=words.stamped,
                can_try=words.can_try,
                choices=None
                if choices is None
                else [
                    CatalogueChoice(id=c, name=Text.of(words.choices[c]))
                    for c in choices
                    if block.offers(name, c)
                ],
                **fact,
            )
        )
    return CatalogueBlock(
        kind=block.kind,
        version=block.version,
        lane=block.lane,
        question=block.question.id,
        name=Text.of(block.name),
        trade_name=Text.of(block.trade_name),
        sentence=Text.of(block.sentence),
        offered=block.offered,
        outputs=list(block.outputs),
        inputs=[
            CatalogueInput(
                name=i.name,
                takes=i.takes,
                label=Text.of(i.label),
                required=i.required,
                suggested=suggested(i, block.kind),
            )
            for i in block.inputs
        ],
        named_inputs=block.named_inputs,
        named_suggested=suggested(named) if (named := block.input("~")) is not None else [],
        start=dict(block.start),
        settings=settings,
        asset_class=block.only_for,
        hindsight=Text.of(block.hindsight) if block.hindsight is not None else None,
    )


def _dumps(value: Any) -> str:
    return json.dumps(value, sort_keys=True)


def _day(stamp: str | None) -> str | None:
    return stamp[:10] if stamp else None
