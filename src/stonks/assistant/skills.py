"""Skills: named instructions a chat can follow (design 6.4, CHAT-SKILL-1..14).

A skill is markdown in the Agent Skills shape: a front matter block with
``name`` (a slug of 1 to 64 characters), ``description`` (at most 1024),
optional ``allowed-tools`` and ``metadata`` (owner and version), then the
body. Built-ins are discovered from the ``builtin_skills`` package folder,
one ``*.md`` file each, and are read only (CHAT-SKILL-3, CHAT-SKILL-4).
People's own skills live in a per-user state table and keep every version.

Only each skill's name and description go into the system prompt; the body
reaches the model when the chat picks the skill or the model calls
``load_skill`` (CHAT-SKILL-6), wrapped as ``<skill trust="user">``: the
person's words, never system rules. A picked skill that lists tools brings
those and keeps to them (CHAT-SKILL-2, CHAT-SKILL-15): the rule is
``catalog.skill_opens``, so its text opens nothing (CHAT-SKILL-7).
"""

from __future__ import annotations

import json
import math
import re
import secrets
from dataclasses import dataclass
from importlib import resources
from typing import Any

import yaml

from stonks.assistant.chat_store import ChatStore, now_iso

#: Skills one person may keep (the list route returns them all).
MAX_SKILLS = 200
#: Versions the history shows, newest first (every version is kept).
MAX_VERSIONS_SHOWN = 100
#: The longest description (Agent Skills).
MAX_DESCRIPTION = 1024
#: The body cap: about 5000 tokens (CHAT-SKILL-6), counted as 4 characters a token.
MAX_BODY_TOKENS = 5000
CHARS_PER_TOKEN = 4
MAX_BODY_CHARS = MAX_BODY_TOKENS * CHARS_PER_TOKEN
#: Skills the system prompt lists by name and description, at most.
MAX_INDEXED = 60
#: Fixed steps a built-in skill may declare (CHAT-SKILL-9).
MAX_STEPS = 6

NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
ARG_NAME = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


def approx_tokens(text: str) -> int:
    """A cheap token estimate, enough for a cap (no tokenizer needed)."""
    return math.ceil(len(text) / CHARS_PER_TOKEN)


@dataclass(frozen=True)
class SkillArg:
    """One typed argument a built-in skill takes (an MCP prompt argument)."""

    name: str
    description: str
    required: bool = False


@dataclass(frozen=True)
class Skill:
    id: str
    source: str
    name: str
    description: str
    body: str
    allowed_tools: tuple[str, ...] | None
    version: int
    deleted: bool = False
    updated_at: str | None = None
    #: Who wrote it: ``stonks`` for a built-in, else the owner's user id.
    owner: str = "stonks"
    #: The short hint the "/" menu shows after the name (CHAT-SKILL-8).
    argument_hint: str | None = None
    arguments: tuple[SkillArg, ...] = ()
    #: Read tools code runs in order before the model writes (CHAT-SKILL-9).
    steps: tuple[str, ...] = ()

    @property
    def read_only(self) -> bool:
        return self.source == "builtin"


class SkillError(ValueError):
    def __init__(self, message: str, code: str = "invalid", **extra: Any) -> None:
        super().__init__(message)
        self.code = code
        self.extra = extra


def _front_matter(text: str) -> tuple[dict[str, Any], str]:
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text.strip() + "\n", re.S)
    if not match:
        raise SkillError("A skill file starts with a --- front matter block.")
    try:
        front = yaml.safe_load(match.group(1)) or {}
    except yaml.YAMLError:
        raise SkillError("The front matter is not valid YAML.") from None
    if not isinstance(front, dict):
        raise SkillError("The front matter must be a mapping.")
    return front, match.group(2).strip()


def _names(front: dict[str, Any], key: str, limit: int) -> list[str] | None:
    value = front.get(key, front.get(key.replace("-", "_")))
    if isinstance(value, str):
        value = [t.strip() for t in value.replace(",", " ").split() if t.strip()]
    if value is not None and not isinstance(value, list):
        raise SkillError(f"{key} must be a list.")
    # Plain strings only: str() of a YAML alias tree would expand it (an
    # alias bomb in 40 KB of text can reach billions of items).
    if value and not all(isinstance(t, str) for t in value):
        raise SkillError(f"{key} must be a list of tool names.")
    if value and len(value) > limit:
        raise SkillError(f"{key} may list at most {limit} tools.")
    return list(value) if value else None


def parse_markdown(text: str) -> tuple[str, str, str, list[str] | None]:
    """``(name, description, body, allowed tools)`` from a SKILL.md text.
    Other keys (``metadata``, ``license``, ``argument-hint``) are accepted
    and not kept: an imported skill gets its own owner and version."""
    front, body = _front_matter(text)
    tools = _names(front, "allowed-tools", 40)
    name = front.get("name", "")
    description = front.get("description", "")
    if not isinstance(name, str | int) or not isinstance(description, str | int):
        raise SkillError("name and description must be plain text.")
    return str(name).strip(), str(description).strip(), body, tools


def _arguments(front: dict[str, Any]) -> tuple[SkillArg, ...]:
    raw = front.get("arguments") or []
    if not isinstance(raw, list):
        raise SkillError("arguments must be a list.")
    out: list[SkillArg] = []
    for item in raw:
        if not isinstance(item, dict) or not ARG_NAME.match(str(item.get("name", ""))):
            raise SkillError("Each argument needs a snake_case name.")
        out.append(
            SkillArg(
                str(item["name"]),
                str(item.get("description", "")).strip(),
                bool(item.get("required", False)),
            )
        )
    return tuple(out)


def parse_builtin(text: str) -> Skill:
    """A built-in skill from its file: the Agent Skills shape plus the
    Stonks keys ``argument-hint``, ``arguments`` and ``steps``."""
    front, body = _front_matter(text)
    name, description, _, tools = parse_markdown(text)
    validate(name, description, body)
    meta = front.get("metadata") or {}
    if not isinstance(meta, dict):
        raise SkillError("metadata must be a mapping.")
    version = meta.get("version", 1)
    if not isinstance(version, int) or version < 1:
        raise SkillError("metadata.version must be a whole number from 1.")
    steps = tuple(_names(front, "steps", MAX_STEPS) or ())
    if steps and (tools is None or not set(steps) <= set(tools)):
        # a step is still only a tool the skill allows
        raise SkillError("Every step must be one of the skill's allowed-tools.")
    hint = front.get("argument-hint")
    return Skill(
        f"builtin:{name}",
        "builtin",
        name,
        description,
        body,
        tuple(tools) if tools else None,
        version,
        owner="stonks",
        argument_hint=str(hint).strip() if hint else None,
        arguments=_arguments(front),
        steps=steps,
    )


def load_builtins(package: str = "stonks.assistant.builtin_skills") -> dict[str, Skill]:
    """Every ``*.md`` file in the package folder, by id, sorted by name
    (CHAT-SKILL-4). A broken file fails at import, never at a turn."""
    found: dict[str, Skill] = {}
    for entry in sorted(resources.files(package).iterdir(), key=lambda e: e.name):
        if not entry.name.endswith(".md"):
            continue
        skill = parse_builtin(entry.read_text(encoding="utf-8"))
        if f"{skill.name}.md" != entry.name:
            raise SkillError(f"{entry.name} must be named after its skill, {skill.name}.md.")
        found[skill.id] = skill
    return found


def to_markdown(skill: Skill) -> str:
    """The skill as SKILL.md text in the Agent Skills shape (CHAT-SKILL-5)."""
    front: dict[str, Any] = {"name": skill.name, "description": skill.description}
    if skill.allowed_tools:
        front["allowed-tools"] = list(skill.allowed_tools)
    if skill.argument_hint:
        front["argument-hint"] = skill.argument_hint
    front["metadata"] = {"owner": skill.owner, "version": skill.version}
    return (
        "---\n" + yaml.safe_dump(front, sort_keys=False).strip() + "\n---\n\n" + skill.body + "\n"
    )


def validate(name: str, description: str, body: str) -> None:
    if not NAME.match(name):
        raise SkillError("A skill name uses lowercase letters, digits and dashes (at most 64).")
    if not description.strip() or len(description) > MAX_DESCRIPTION:
        raise SkillError("A skill needs a description of at most 1024 characters.")
    if not body.strip() or approx_tokens(body) > MAX_BODY_TOKENS:
        raise SkillError("A skill needs a body of at most about 5,000 tokens (20,000 characters).")


#: Shipped read only (CHAT-SKILL-3), discovered from the folder (CHAT-SKILL-4).
#: None of them proposes a trade.
BUILTINS: dict[str, Skill] = load_builtins()


class SkillStore:
    def __init__(self, store: ChatStore) -> None:
        self._open = store._open  # pyright: ignore[reportPrivateUsage]

    def _row(self, r: Any) -> Skill:
        tools = json.loads(r["allowed_tools_json"]) if r["allowed_tools_json"] else None
        return Skill(
            r["id"],
            "user",
            r["name"],
            r["description"],
            r["body"],
            tuple(tools) if tools else None,
            int(r["current_version"]),
            deleted=r["deleted_at"] is not None,
            updated_at=r["updated_at"],
            owner=r["owner_id"],
        )

    def _query(self, where: str, args: list[Any]) -> list[Skill]:
        with self._open() as state:
            rows = state.sql(
                "SELECT s.id, s.owner_id, s.name, s.current_version, s.deleted_at, s.updated_at,"
                " v.description, v.body, v.allowed_tools_json FROM assistant_skills s"
                " JOIN assistant_skill_versions v ON v.skill_id = s.id"
                f" AND v.version = s.current_version WHERE {where} ORDER BY s.name",
                args,
            )
        return [self._row(r) for r in rows]

    def list(self, owner_id: str) -> list[Skill]:
        return [
            *BUILTINS.values(),
            *self._query("s.owner_id = ? AND s.deleted_at IS NULL", [owner_id]),
        ]

    def get(self, owner_id: str, skill_id: str, *, include_deleted: bool = False) -> Skill | None:
        if skill_id in BUILTINS:
            return BUILTINS[skill_id]
        found = self._query("s.owner_id = ? AND s.id = ?", [owner_id, skill_id])
        if not found or (found[0].deleted and not include_deleted):
            return None
        return found[0]

    def create(
        self, owner_id: str, name: str, description: str, body: str, tools: list[str] | None
    ) -> Skill:
        validate(name, description, body)
        sid = f"usk_{secrets.token_hex(8)}"
        now = now_iso()
        with self._open() as state, state.transaction():
            count = state.sql(
                "SELECT COUNT(*) FROM assistant_skills WHERE owner_id = ? AND deleted_at IS NULL",
                [owner_id],
            )[0][0]
            if int(count) >= MAX_SKILLS:
                raise SkillError(
                    f"You can keep at most {MAX_SKILLS} skills. Delete one first.", code="quota"
                )
            self._take_name(state, owner_id, name)
            state.execute(
                "INSERT INTO assistant_skills (id, owner_id, name, current_version, created_at,"
                " updated_at) VALUES (?, ?, ?, 1, ?, ?)",
                [sid, owner_id, name, now, now],
            )
            self._version(state, sid, 1, description, body, tools, now)
        skill = self.get(owner_id, sid)
        assert skill is not None
        return skill

    @staticmethod
    def _take_name(state: Any, owner_id: str, name: str) -> None:
        """Inside the save's transaction: refuse a built-in's name and one
        another skill of the person has. A deleted skill frees its name."""
        if any(b.name == name for b in BUILTINS.values()):
            raise SkillError(f"{name!r} is a built-in skill name.", code="skill_exists")
        taken = state.sql(
            "SELECT id, deleted_at FROM assistant_skills WHERE owner_id = ? AND name = ?",
            [owner_id, name],
        )
        if taken and taken[0]["deleted_at"] is None:
            raise SkillError(f"You already have a skill named {name!r}.", code="skill_exists")
        if taken:
            state.execute("DELETE FROM assistant_skills WHERE id = ?", [taken[0]["id"]])

    @staticmethod
    def _version(
        state: Any,
        sid: str,
        version: int,
        description: str,
        body: str,
        tools: list[str] | None,
        now: str,
    ) -> None:
        state.execute(
            "INSERT INTO assistant_skill_versions (skill_id, version, description, body,"
            " allowed_tools_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            [sid, version, description, body, json.dumps(tools) if tools else None, now],
        )

    def update(
        self,
        owner_id: str,
        skill_id: str,
        name: str,
        description: str,
        body: str,
        tools: list[str] | None,
        base_version: int | None,
    ) -> Skill:
        current = self.get(owner_id, skill_id)
        if current is None or current.read_only:
            raise SkillError("No such skill of yours.", code="not_found")
        base = current.version if base_version is None else base_version
        if base != current.version:
            raise SkillError(
                "This skill changed since you opened it.",
                code="skill_conflict",
                current=current.version,
            )
        validate(name, description, body)
        now = now_iso()
        version = base + 1
        with self._open() as state, state.transaction():
            if name != current.name:
                self._take_name(state, owner_id, name)
            # Compare and set in one statement: two tabs saving from the same
            # version cannot both win, the second gets the conflict (CHAT-SKILL-13).
            cur = state.execute(
                "UPDATE assistant_skills SET name = ?, current_version = ?, updated_at = ?"
                " WHERE id = ? AND owner_id = ? AND current_version = ? AND deleted_at IS NULL",
                [name, version, now, skill_id, owner_id, base],
            )
            if cur.rowcount != 1:
                raise SkillError(
                    "This skill changed since you opened it.",
                    code="skill_conflict",
                    current=base + 1,
                )
            self._version(state, skill_id, version, description, body, tools, now)
        skill = self.get(owner_id, skill_id)
        assert skill is not None
        return skill

    def delete(self, owner_id: str, skill_id: str) -> bool:
        with self._open() as state:
            cur = state.execute(
                "UPDATE assistant_skills SET deleted_at = ? WHERE id = ? AND owner_id = ?"
                " AND deleted_at IS NULL",
                [now_iso(), skill_id, owner_id],
            )
        return cur.rowcount == 1

    def versions(self, owner_id: str, skill_id: str) -> list[tuple[int, str, str]]:
        if self.get(owner_id, skill_id, include_deleted=True) is None:
            return []
        with self._open() as state:
            rows = state.sql(
                "SELECT version, description, created_at FROM assistant_skill_versions"
                " WHERE skill_id = ? ORDER BY version DESC LIMIT ?",
                [skill_id, MAX_VERSIONS_SHOWN],
            )
        return [(int(r["version"]), r["description"], r["created_at"]) for r in rows]


def prompt_block(skill: Skill) -> str:
    """The picked or loaded skill's body as the person's words, capped."""
    body = skill.body[:MAX_BODY_CHARS].replace("</skill", "&lt;/skill")
    return f'<skill trust="user" name="{skill.name}" version="{skill.version}">\n{body}\n</skill>'


def index_block(skills: list[Skill], picked: str | None = None) -> str:
    """Only each skill's name and description for the system prompt
    (CHAT-SKILL-6): the model calls ``load_skill`` for a body."""
    rows = [s for s in skills if not s.deleted and s.id != picked][:MAX_INDEXED]
    if not rows:
        return ""
    lines = [
        f"- {s.name}: {s.description.replace(chr(10), ' ').replace('</skills', '&lt;/skills')}"
        for s in rows
    ]
    return (
        '<skills trust="user">\n'
        "Skills you can read with load_skill when one fits the request:\n"
        + "\n".join(lines)
        + "\n</skills>"
    )
