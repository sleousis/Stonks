"""A strategy as one file: export and import (REQ-FLOW-SHARE-1, -3,
REQ-FLOW-HONEST-15).

A file holds the document of blocks and nothing else about the person: no
layout, no versions, no results, no account data. The notes stay out unless
the person asks for them, and a private universe goes only as "private list,
43 names". A line signed by this server says how often the strategy was
checked, so the count follows it. Anybody can read the line and nobody can
change it.

An import reads the document and that line. Everything else in the file is
ignored, every code is worked out again, and the result is a new draft of
the person who imports it, unfinished where a private list was.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from stonks.accounts.audit import AuditLog
from stonks.app.draft_history import actor_of
from stonks.app.errors import NotFoundError, SaidError
from stonks.app.fair_tests import FairTests, Past
from stonks.app.studio_flow import Text, stored_list
from stonks.app.universe_access import UniverseAccess
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK, today
from stonks.security.signing import LineSigner
from stonks.strategies.flow import FlowDocument, meaning_of
from stonks.strategies.flow.blocks.names_stored import NamesStored
from stonks.strategies.flow.words import Words
from stonks.universes.store import UniverseStore

if TYPE_CHECKING:  # pragma: no cover
    from stonks.app.studio import Draft, StudioService

FILE_FORMAT = "stonks.strategy"
FILE_VERSION = 1
#: Largest file an import reads. A strategy of 100 blocks takes about 30 kB.
MAX_FILE_BYTES = 512 * 1024
_PURPOSE = "strategy-file"

_PRIVATE = Words("private list, {n} stocks", "ιδιωτική λίστα, {n} τίτλοι")
_PRIVATE_ONE = Words("private list, 1 stock", "ιδιωτική λίστα, 1 τίτλος")
_PRIVATE_PLAIN = Words("private list", "ιδιωτική λίστα")
_NOT_A_FILE = Words(
    "This is not a strategy file from Stonks.", "Αυτό δεν είναι αρχείο στρατηγικής του Stonks."
)
_NEWER = Words(
    "This file was made by a newer Stonks. Update this one first.",
    "Το αρχείο έγινε με νεότερη έκδοση του Stonks. Ενημερώστε πρώτα αυτήν εδώ.",
)
_TOO_BIG = Words(
    "This file is too big to be a strategy. The most is {n} kB.",
    "Το αρχείο είναι πολύ μεγάλο για στρατηγική. Το όριο είναι {n} kB.",
)


class PrivateList(BaseModel):
    """A universe only its owner may see."""

    block: str
    text: Text = Field(description="All that leaves with a file: “private list, 43 names”.")
    n_names: int


class ExportPreview(BaseModel):
    """``GET /api/studio/drafts/{id}/export``: what would go along."""

    name: str
    typed_names: list[str] = Field(description="Every stock the person typed.")
    private_lists: list[PrivateList]
    notes: str = Field(description="Left out unless the person asks for them.")
    hypothesis: str
    n_checks: int = Field(description="How often it was checked: the file says so.")
    signed: bool = Field(
        description="False on a server without a signing key: the next person then reads “Earlier "
        "checks unknown”."
    )


class ExportRequest(BaseModel):
    notes: bool = Field(default=False, description="Put the notes in the file too.")


class StrategyFile(BaseModel):
    format: Literal["stonks.strategy"] = FILE_FORMAT
    version: Literal[1] = FILE_VERSION
    document: dict[str, Any]
    private_lists: list[PrivateList]
    checks: str | None = Field(
        description="A line this server signed: how often the strategy was checked. Null without "
        "a signing key."
    )


class ImportRequest(BaseModel):
    file: dict[str, Any] = Field(description="The content of a strategy file.")


class ImportedDraft(BaseModel):
    draft_id: str
    name: str
    earlier_checks: int = Field(description="Checks it brought along from another person.")
    earlier_unknown: bool = Field(description="Say “Earlier checks unknown”.")
    missing_lists: list[PrivateList] = Field(
        description="Lists that did not travel: choose stocks for these blocks."
    )


@dataclass(frozen=True)
class _Outgoing:
    document: dict[str, Any]
    private: list[PrivateList]


class StudioFiles:
    def __init__(self, studio: StudioService) -> None:
        self._studio = studio
        self._ctx = studio._ctx  # pyright: ignore[reportPrivateUsage]

    # ---- out ------------------------------------------------------------------------

    def preview(self, draft_id: str, principal: Principal | None = None) -> ExportPreview:
        _, document = self._studio.flow.document(draft_id, principal)
        going = self._outgoing(document, notes=True)
        checks = self._studio.checks(draft_id, principal)
        return ExportPreview(
            name=document.name,
            typed_names=typed_names(document),
            private_lists=going.private,
            notes=document.description,
            hypothesis=document.hypothesis,
            n_checks=checks.n_checks + checks.earlier_checks,
            signed=LineSigner.from_env(purpose=_PURPOSE) is not None and not checks.earlier_unknown,
        )

    def export(
        self, draft_id: str, body: ExportRequest, principal: Principal | None = None
    ) -> StrategyFile:
        _, document = self._studio.flow.document(draft_id, principal)
        going = self._outgoing(document, notes=body.notes)
        with self._ctx.state() as state, state.transaction():
            past = FairTests(self._ctx.settings, state).past_of(draft_id)
            owner = state.sql("SELECT owner_id FROM strategy_drafts WHERE id = ?", [draft_id])
            AuditLog(state).record(
                actor_of(None if principal is None else principal.actor, owner[0]["owner_id"]),
                "studio.draft.exported",
                "strategy_draft",
                draft_id,
                details={"kind": "rule", "with_notes": body.notes},
            )
        signer = LineSigner.from_env(purpose=_PURPOSE)
        line = None
        if signer is not None and past is not None:
            line = signer.sign(
                {
                    "strategy": past.lineage_id,
                    "checks": past.n_checks,
                    "seen_until": past.seen_until.isoformat() if past.seen_until else None,
                    # bound to these rules, so the line fits no other file
                    "rules": _bound_to(going.document),
                    "on": today(SYSTEM_CLOCK).isoformat(),
                }
            )
        return StrategyFile(document=going.document, private_lists=going.private, checks=line)

    def _outgoing(self, document: FlowDocument, *, notes: bool) -> _Outgoing:
        raw = document.as_json()
        if not notes:
            raw.pop("description", None)
        private: list[PrivateList] = []
        hidden = self.private_list(document)
        if hidden is not None:
            for b in raw["blocks"]:
                if b["kind"] == NamesStored.kind:
                    b["set"] = {k: v for k, v in b.get("set", {}).items() if k != "universe"}
                    private.append(hidden.model_copy(update={"block": b["id"]}))
        return _Outgoing(raw, private)

    def private_list(self, document: FlowDocument) -> PrivateList | None:
        """The stored list the document names, when not everybody may see it."""
        named = stored_list(document)
        if named is None or not UniverseAccess(self._ctx).is_private(named):
            return None
        with self._ctx.lake() as lake:
            n = len(lake.members_as_of(named, today(SYSTEM_CLOCK)))
        block = next(b.id for b in document.blocks if b.kind == NamesStored.kind)
        return PrivateList(block=block, text=Text.of(_private(n)), n_names=n)

    # ---- in -------------------------------------------------------------------------

    def bring_in(
        self, body: ImportRequest, *, owner_id: str | None = None, actor: str | None = None
    ) -> ImportedDraft:
        """A new draft from a file. The file's own words about results, codes
        and versions are never read (REQ-FLOW-SHARE-1)."""
        from stonks.app.studio import DraftCreate

        file = body.file
        if len(json.dumps(file)) > MAX_FILE_BYTES:
            raise _said(_TOO_BIG.fill(n=MAX_FILE_BYTES // 1024))
        document = file.get("document")
        if file.get("format") != FILE_FORMAT or not isinstance(document, dict):
            raise _said(_NOT_A_FILE)
        if file.get("version") != FILE_VERSION:
            raise _said(_NEWER if _newer(file.get("version")) else _NOT_A_FILE)
        as_sent = document
        document = json.loads(json.dumps(document))
        missing = self._forget_lists(document, file.get("private_lists"), owner_id)
        name = str(document.get("name") or "").strip()[:100] or "Imported strategy"
        draft: Draft = self._studio.create_draft(
            DraftCreate(name=name, flow=document), owner_id=owner_id, actor=actor, imported=True
        )
        # read once the document was accepted, so it has no loop to follow
        past = _proven(file.get("checks"), as_sent)
        with self._ctx.state() as state:
            fair = FairTests(self._ctx.settings, state)
            fair.carry_over(draft.id, past)
            checks = fair.checks(draft.id)
        return ImportedDraft(
            draft_id=draft.id,
            name=draft.name,
            earlier_checks=checks.earlier_checks,
            earlier_unknown=checks.earlier_unknown,
            missing_lists=missing,
        )

    def _forget_lists(
        self, document: dict[str, Any], told: Any, owner_id: str | None
    ) -> list[PrivateList]:
        """Take a list this person cannot use out of the document, so the
        block asks for one. A list that is not there and one that is somebody
        else's look the same (REQ-FLOW-SAFE-4)."""
        counts = {
            str(p.get("block")): p.get("n_names")
            for p in (told if isinstance(told, list) else [])
            if isinstance(p, dict)
        }
        blocks = document.get("blocks")
        missing: list[PrivateList] = []
        for b in blocks if isinstance(blocks, list) else []:
            if not isinstance(b, dict) or b.get("kind") != NamesStored.kind:
                continue
            held = b.get("set")
            settings = held if isinstance(held, dict) else {}
            named = settings.get("universe")
            if isinstance(named, str) and named:
                try:
                    UniverseAccess(self._ctx).check_usable(owner_id, named)
                    continue
                except NotFoundError:
                    b["set"] = {k: v for k, v in settings.items() if k != "universe"}
            n = counts.get(str(b.get("id")))
            n = n if isinstance(n, int) and 0 <= n < 10**6 else 0
            missing.append(
                PrivateList(
                    block=str(b.get("id")),
                    text=Text.of(_private(n) if n else _PRIVATE_PLAIN),
                    n_names=n,
                )
            )
        return missing


def _private(n: int) -> Words:
    return _PRIVATE_ONE if n == 1 else _PRIVATE.fill(n=n)


def typed_names(document: FlowDocument) -> list[str]:
    """Every ticker a person typed into the strategy, once."""
    found: list[str] = []
    for b in document.blocks:
        tickers = b.set.get("tickers")
        if isinstance(tickers, list):
            found += [str(t) for t in tickers]
    return list(dict.fromkeys(found))


def list_size(ctx: Any, universe_id: str) -> tuple[str, int]:
    """A stored list's name and how many names it holds today."""
    with ctx.lake() as lake:
        store = UniverseStore(lake)
        name = store.get(universe_id).name if store.exists(universe_id) else None
        n = len(lake.members_as_of(universe_id, today(SYSTEM_CLOCK)))
    return name or universe_id, n


def _bound_to(document: dict[str, Any]) -> str | None:
    """A code of the rules in a file. Texts and layout do not change it."""
    try:
        return meaning_of(FlowDocument.model_validate(document))
    except ValueError:
        return None


def _proven(line: Any, document: dict[str, Any]) -> Past | None:
    signer = LineSigner.from_env(purpose=_PURPOSE)
    told = None if signer is None else signer.read(line)
    if told is None or told.get("rules") is None or told["rules"] != _bound_to(document):
        return None
    try:
        seen = told["seen_until"]
        return Past(
            str(told["strategy"]),
            max(0, int(told["checks"])),
            date.fromisoformat(seen) if seen else None,
        )
    except (KeyError, TypeError, ValueError):
        return None


def _newer(version: Any) -> bool:
    return isinstance(version, int) and version > FILE_VERSION


def _said(words: Words) -> SaidError:
    return SaidError(words.en, words.el)
