"""Changes the assistant suggests and the trader accepts (REQ-FLOW-AI-1, -2).

A suggestion is a list of the same typed edits a person's editor sends,
checked by the same function (:func:`stonks.strategies.flow.edits.apply_edits`)
and kept beside the draft. The draft itself stays as it is until its owner
accepts, in a signed-in browser. The accepted edits then go through
:meth:`stonks.app.studio_flow.StudioFlow.edit` as one change on the revision
they were made on, with one list of edits that takes them back.

A suggestion for a new idea has no draft yet: accepting it makes one.

When the idea needs something no block can do, the suggestion names it and
holds no edits, so nothing simpler can slip into its place. The person's own
words are read for such things too, in case the model did not say so.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import BaseModel, Field

from stonks.accounts.audit import AuditLog
from stonks.app.draft_history import actor_of
from stonks.app.errors import ConflictError, NotFoundError, SaidError
from stonks.app.ownership import check_owner
from stonks.app.serialize import UtcDatetime
from stonks.app.studio_flow import (
    DraftChangedError,
    FlowCheck,
    FlowEditRequest,
    SavedFlow,
    Text,
    apply_to,
    open_row,
    revision_of,
    rule_row,
)
from stonks.auth import Permission, require
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK
from stonks.strategies.flow import FlowDocument, FlowEdit, FlowState, Words, check
from stonks.strategies.flow.changes import ChangeKind, changes, names_of, value_of
from stonks.strategies.flow.document import BlockView
from stonks.strategies.flow.edits import MAX_EDITS, parse_edits
from stonks.strategies.flow.missing import MISSING, asked_for
from stonks.strategies.flow.registry import get_block

if TYPE_CHECKING:  # pragma: no cover
    from stonks.app.studio import StudioService

ProposalStatus = Literal["open", "accepted", "rejected", "replaced"]

#: Open suggestions of one person. The oldest ones give way.
MOST_OPEN = 20
MAX_SAID = 600

_NEW_NAME = Words("New strategy", "Νέα στρατηγική")
_NO_BLOCK = Words(
    "No block can do this: {what}. Say so and suggest nothing in its place.",
    "Κανένα μπλοκ δεν μπορεί να το κάνει: {what}. Πείτε το και μην προτείνετε κάτι άλλο στη θέση "
    "του.",
)
_BOTH = Words(
    "A suggestion that names something missing holds no edits.",
    "Μια πρόταση που λέει τι λείπει δεν έχει αλλαγές.",
)
_NOTHING = Words("This suggestion changes nothing.", "Αυτή η πρόταση δεν αλλάζει κάτι.")
_DECIDED = Words(
    "This suggestion was already decided or replaced by a newer one.",
    "Αυτή η πρόταση έχει ήδη απαντηθεί ή αντικαταστάθηκε από νεότερη.",
)


class ChosenValue(BaseModel):
    """A value the person did not give, so the assistant picked one."""

    block: str = Field(max_length=64, description="Id of the block after the change.")
    setting: str | None = Field(
        default=None, max_length=64, description="Its setting. Left out: the whole block."
    )


class ProposeRequest(BaseModel):
    draft_id: str | None = Field(
        default=None, max_length=64, description="The draft to change. Left out: a new idea."
    )
    revision: str | None = Field(
        default=None, max_length=64, description="The revision of the draft the edits are made on."
    )
    name: str | None = Field(default=None, max_length=100, description="Name of a new idea.")
    said_back: str = Field(
        min_length=1, max_length=MAX_SAID, description="The idea in plain words, as understood."
    )
    edits: Annotated[list[FlowEdit], Field(max_length=MAX_EDITS)] = Field(default_factory=list)
    chosen: list[ChosenValue] = Field(default_factory=list, max_length=20)
    missing: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(
        default_factory=list, max_length=10, description="What the idea needs and no block can do."
    )
    asked: str = Field(
        default="", max_length=8_000, description="The person's own words, set by the chat."
    )


class ProposedChange(BaseModel):
    kind: ChangeKind
    text: Text
    block: str | None = Field(description="The block it is about, null for the whole strategy.")


class ChosenView(BaseModel):
    block: str
    setting: str | None
    text: Text


class FlowProposal(BaseModel):
    """A suggested change with the strategy before and after it."""

    id: str
    draft_id: str | None = Field(description="Null for a new idea.")
    status: ProposalStatus
    name: str
    said_back: str
    before: FlowDocument
    after: FlowDocument
    view: dict[str, BlockView] = Field(description="Where the blocks sit after the change.")
    changes: list[ProposedChange]
    chosen: list[ChosenView] = Field(description="Values the assistant picked itself.")
    missing: list[Text] = Field(
        description="What no block can do. Not empty: there is nothing to accept."
    )
    check: FlowCheck
    out_of_date: bool = Field(description="The draft changed since: ask for a new suggestion.")
    created_at: UtcDatetime
    decided_at: UtcDatetime | None
    result_draft: str | None = Field(description="The draft an accepted suggestion went into.")


class AcceptedProposal(BaseModel):
    draft_id: str
    created: bool = Field(description="It was a new idea, so a draft was made.")
    flow: SavedFlow | None = Field(
        description="The draft after the change, with the edits that take it back. Null for a new "
        "draft."
    )


class StudioProposals:
    def __init__(self, studio: StudioService) -> None:
        self._studio = studio
        self._ctx = studio._ctx  # pyright: ignore[reportPrivateUsage]

    # ---- suggesting -----------------------------------------------------------------

    def propose(self, body: ProposeRequest, principal: Principal) -> FlowProposal:
        """Keep a suggestion. Edits that are not valid are refused with every
        problem, as a person's are, and nothing of the draft changes."""
        require(principal, Permission.LAB_RUN)
        if body.missing and body.edits:
            raise SaidError(_BOTH.en, _BOTH.el)
        with self._ctx.state() as state, state.transaction():
            before, name = self._base(state, body, principal)
            applied = apply_to(before, body.edits) if body.edits else None
            if applied is not None:
                same = applied.state.document == before.document
                if same and applied.state.view == before.view:
                    applied = None
            after = before if applied is None else applied.state
            if not body.missing:
                named = "" if body.draft_id is None else name
                self._refuse_simpler(body.asked, named, after.document)
            if applied is None and not body.missing:
                raise SaidError(_NOTHING.en, _NOTHING.el)
            known = {b.id for b in after.document.blocks}
            proposal_id = f"prop_{uuid.uuid4().hex[:12]}"
            if body.draft_id is not None:  # the newest suggestion is the one to answer
                state.execute(
                    "UPDATE flow_proposals SET status = 'replaced', decided_at = ?"
                    " WHERE draft_id = ? AND owner_id = ? AND status = 'open'",
                    [_now(), body.draft_id, principal.user_id],
                )
            state.execute(
                "INSERT INTO flow_proposals (id, owner_id, draft_id, revision, name, said_back,"
                " before_json, edits_json, chosen_json, missing_json, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    proposal_id,
                    principal.user_id,
                    body.draft_id,
                    body.revision,
                    after.document.name or name,
                    body.said_back.strip(),
                    _dump_state(before),
                    json.dumps(
                        [e.model_dump(mode="json", by_alias=True) for e in body.edits]
                        if applied is not None
                        else []
                    ),
                    json.dumps([c.model_dump() for c in body.chosen if c.block in known]),
                    json.dumps([_missing_words(m) for m in body.missing]),
                    _now(),
                ],
            )
            self._make_room(state, principal.user_id)
            row = self._row(state, proposal_id, principal)
            return self._view(state, row)

    def _refuse_simpler(self, asked: str, name: str, after: FlowDocument) -> None:
        """``name`` of the draft is no request: "Dividend growth" asks for
        no dividends. A Pairs block that sells short does what "short" asks."""
        if name.strip():
            whole = rf"(?<!\w){re.escape(name.strip())}(?!\w)"
            asked = re.sub(whole, " ", asked, flags=re.IGNORECASE)
        shorts = any(b.kind == "decide.pairs" and b.set.get("also_short") for b in after.blocks)
        found = [m for m in asked_for(asked) if not (shorts and m.id == "short")]
        if found:
            what = Words(", ".join(m.name.en for m in found), ", ".join(m.name.el for m in found))
            said = _NO_BLOCK.fill(what=what)
            raise SaidError(said.en, said.el)

    def _base(
        self, state: Any, body: ProposeRequest, principal: Principal
    ) -> tuple[FlowState, str]:
        """What the edits change: the draft as it is, or an empty strategy."""
        if body.draft_id is None:
            name = (body.name or "").strip() or _NEW_NAME.en
            return FlowState(FlowDocument(name=name)), name
        row = rule_row(state, body.draft_id, principal)
        # the owner alone decides, so nobody suggests into another person's draft
        check_owner(row["owner_id"], _just(principal), f"no draft with id {body.draft_id!r}")
        now = revision_of(row)
        if body.edits and body.revision != now:
            raise DraftChangedError(now)
        return open_row(row)[0], row["name"]

    def _make_room(self, state: Any, owner_id: str) -> None:
        state.execute(
            "UPDATE flow_proposals SET status = 'replaced', decided_at = ? WHERE id IN"
            " (SELECT id FROM flow_proposals WHERE owner_id = ? AND status = 'open'"
            "   ORDER BY created_at DESC, rowid DESC LIMIT -1 OFFSET ?)",
            [_now(), owner_id, MOST_OPEN],
        )

    # ---- reading --------------------------------------------------------------------

    def get(self, proposal_id: str, principal: Principal) -> FlowProposal:
        with self._ctx.state() as state:
            return self._view(state, self._row(state, proposal_id, principal))

    def open_for(self, draft_id: str, principal: Principal) -> list[FlowProposal]:
        """The suggestions for a draft that still wait, newest first."""
        with self._ctx.state() as state:
            rule_row(state, draft_id, principal)
            rows = state.sql(
                "SELECT * FROM flow_proposals WHERE draft_id = ? AND owner_id = ?"
                " AND status = 'open' ORDER BY created_at DESC, rowid DESC",
                [draft_id, principal.user_id],
            )
            return [self._view(state, r) for r in rows]

    def _row(self, state: Any, proposal_id: str, principal: Principal) -> Any:
        missing = f"no suggestion with id {proposal_id!r}"
        rows = state.sql("SELECT * FROM flow_proposals WHERE id = ?", [proposal_id])
        if not rows or rows[0]["owner_id"] != principal.user_id:  # admins included
            raise NotFoundError(missing)
        return rows[0]

    def _view(self, state: Any, row: Any) -> FlowProposal:
        before = _load_state(row["before_json"])
        edits = parse_edits(json.loads(row["edits_json"]))
        after = apply_to(before, edits, today=row["created_at"][:10]).state if edits else before
        stale = False
        if row["draft_id"] is not None and row["status"] == "open" and row["revision"]:
            found = state.sql("SELECT * FROM strategy_drafts WHERE id = ?", [row["draft_id"]])
            stale = not found or revision_of(found[0]) != row["revision"]
        return FlowProposal(
            id=row["id"],
            draft_id=row["draft_id"],
            status=row["status"],
            name=row["name"],
            said_back=row["said_back"],
            before=before.document,
            after=after.document,
            view=after.view,
            changes=[
                ProposedChange(kind=c.kind, text=Text.of(c.text), block=c.block)
                for c in changes(before.document, after.document)
            ],
            chosen=_chosen(after.document, json.loads(row["chosen_json"])),
            missing=[Text(**m) for m in json.loads(row["missing_json"])],
            check=FlowCheck.of(check(after.document.as_json())),
            out_of_date=stale,
            created_at=datetime.fromisoformat(row["created_at"]),
            decided_at=datetime.fromisoformat(row["decided_at"]) if row["decided_at"] else None,
            result_draft=row["result_draft"],
        )

    # ---- deciding -------------------------------------------------------------------

    def accept(self, proposal_id: str, principal: Principal) -> AcceptedProposal:
        """The person's yes: all of the edits as one change, or none."""
        from stonks.app.studio import DraftCreate

        with self._ctx.state() as state:
            row = self._row(state, proposal_id, principal)
        edits = parse_edits(json.loads(row["edits_json"]))
        if not edits:
            raise SaidError(_NOTHING.en, _NOTHING.el)
        self._decide(row, "accepted")
        try:
            if row["draft_id"] is not None:
                saved = self._studio.flow.edit(
                    row["draft_id"],
                    FlowEditRequest(revision=row["revision"] or "-", edits=edits),
                    principal,
                )
                draft_id, flow = row["draft_id"], saved
            else:
                before = _load_state(row["before_json"])
                made = apply_to(before, edits, today=row["created_at"][:10]).state.document
                draft = self._studio.create_draft(
                    DraftCreate(name=made.name.strip() or _NEW_NAME.en, flow=made.as_json()),
                    owner_id=principal.user_id,
                    actor=principal.actor,
                )
                draft_id, flow = draft.id, None
        except BaseException:  # the yes changed nothing, so it can be given again
            with self._ctx.state() as state:
                state.execute(
                    "UPDATE flow_proposals SET status = 'open', decided_at = NULL WHERE id = ?",
                    [proposal_id],
                )
            raise
        with self._ctx.state() as state, state.transaction():
            state.execute(
                "UPDATE flow_proposals SET result_draft = ? WHERE id = ?", [draft_id, proposal_id]
            )
            AuditLog(state).record(
                actor_of(principal.actor, principal.user_id),
                "studio.proposal.accepted",
                "strategy_draft",
                draft_id,
                details={"proposal": proposal_id, "edits": len(edits)},
            )
        return AcceptedProposal(draft_id=draft_id, created=flow is None, flow=flow)

    def reject(self, proposal_id: str, principal: Principal) -> FlowProposal:
        with self._ctx.state() as state:
            row = self._row(state, proposal_id, principal)
        self._decide(row, "rejected")
        return self.get(proposal_id, principal)

    def _decide(self, row: Any, status: ProposalStatus) -> None:
        """One answer per suggestion, however many tabs are open."""
        with self._ctx.state() as state:
            changed = state.execute(
                "UPDATE flow_proposals SET status = ?, decided_at = ?"
                " WHERE id = ? AND status = 'open'",
                [status, _now(), row["id"]],
            ).rowcount
        if not changed:
            raise ConflictError(_DECIDED.en)


def _just(principal: Principal) -> Principal:
    """The same person without an admin's reach into other people's drafts."""
    from dataclasses import replace

    from stonks.accounts import Role

    return replace(principal, role=Role.TRADER) if principal.role is Role.ADMIN else principal


def _missing_words(said: str) -> dict[str, str]:
    """The server's words for a thing it knows, else what the model wrote."""
    known = next((m for m in MISSING if m.id == said.strip()), None)
    if known is not None:
        return {"en": known.name.en, "el": known.name.el}
    return {"en": said.strip(), "el": said.strip()}


def _chosen(document: FlowDocument, raw: Sequence[dict[str, Any]]) -> list[ChosenView]:
    names = names_of(document)
    out: list[ChosenView] = []
    for item in raw:
        block = document.block(item["block"])
        kind = get_block(block.kind, block.v) if block is not None else None
        if block is None or kind is None:
            continue
        said = names[block.id]
        setting = kind.settings.get(item["setting"] or "")
        if setting is not None:
            holds = value_of(kind, item["setting"], block.set)
            said = Words(
                f"{said.en}: {setting.label.en}, {holds.en}",
                f"{said.el}: {setting.label.el}, {holds.el}",
            )
        out.append(
            ChosenView(
                block=block.id,
                setting=item["setting"] if setting is not None else None,
                text=Text.of(said),
            )
        )
    return out


def _dump_state(state: FlowState) -> str:
    view = {i: v.model_dump(mode="json", exclude_defaults=True) for i, v in state.view.items()}
    return json.dumps({"document": state.document.as_json(), "view": view})


def _load_state(text: str) -> FlowState:
    raw = json.loads(text)
    return FlowState(
        FlowDocument.model_validate(raw["document"]),
        {i: BlockView.model_validate(v) for i, v in raw["view"].items()},
    )


def _now() -> str:
    return SYSTEM_CLOCK.now().isoformat()
