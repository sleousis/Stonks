"""Export, the remote-model check, metrics, shared cases and the default
model of the agentic chat (design 6.10, 6.11; CHAT-PRIV-1, CHAT-OBS-5,
CHAT-OBS-6, CHAT-OBS-8). A mixin of
:class:`~stonks.app.assistant_chat.AssistantChatService`."""

from __future__ import annotations

import functools
import ipaddress
import json
import re
import secrets
import socket
import tempfile
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from stonks.accounts.audit import AuditLog
from stonks.app.assistant_views import (
    AssistantMetricsView,
    CaseDetailView,
    CaseMessageView,
    CaseView,
    ChatError,
    EvalCandidateView,
    MetricsRowView,
    PersonUsageView,
    RemoteModelView,
)
from stonks.assistant import chat_retention
from stonks.assistant import skills as skills_mod
from stonks.assistant.chat_store import now_iso
from stonks.assistant.first_words import first_words
from stonks.assistant.guard import FREEZE_AUDIT_ACTION
from stonks.assistant.privacy import scrub
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal

#: Shared cases the admin list shows, newest first.
MAX_CASES = 500
#: Bytes of the export zip kept in memory and sent per chunk.
EXPORT_CHUNK_BYTES = 1024 * 1024
#: Days the admin metrics cover.
METRICS_DAYS = 30
BASELINE_FILE = Path(__file__).resolve().parents[1] / "assistant" / "eval_baseline.json"

_ACCOUNT = re.compile(r"\b([A-Z]{0,3}\d{2,})(\d{4})\b")
#: An IBAN: country, check digits, then 11 to 30 letters or digits, written
#: in one piece or in groups of four.
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b")
#: Digits an IBAN's account part holds at least (keeps words like AB12 CDEF out).
_IBAN_MIN_DIGITS = 8


def _mask_iban(match: re.Match[str]) -> str:
    compact = match.group(0).replace(" ", "")
    if sum(c.isdigit() for c in compact[4:]) < _IBAN_MIN_DIGITS:
        return match.group(0)
    return "*" * (len(compact) - 4) + compact[-4:]


def mask_accounts(text: str) -> str:
    """IBANs and account-like numbers (six or more digits) keep their last
    four (CHAT-PRIV-12)."""
    return _ACCOUNT.sub(lambda m: "*" * len(m.group(1)) + m.group(2), _IBAN.sub(_mask_iban, text))


def _masked(value: Any) -> Any:
    """``value`` (plain JSON) with its account numbers and IBANs masked."""
    return json.loads(mask_accounts(json.dumps(value)))


@functools.lru_cache(maxsize=32)
def _private(host: str) -> bool:
    """Loopback or private LAN (RFC 1918, fc00::/7), by literal or by name."""
    if host in ("localhost", "host.docker.internal") or host.endswith(
        (".local", ".lan", ".internal", ".home.arpa", ".localhost")
    ):
        return True
    if host and "." not in host and ":" not in host:
        return True  # a single-label name: a Compose service or a LAN host
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, None)
        except (OSError, UnicodeError):
            return False
        addresses = [ipaddress.ip_address(str(i[4][0]).split("%")[0]) for i in infos]
    return bool(addresses) and all(a.is_loopback or a.is_private for a in addresses)


def remote_host(base_url: str | None, model: str) -> str | None:
    """The host to accept before chat data leaves this network, or None
    when the model runs locally (CHAT-PRIV-1)."""
    if not base_url:
        return None
    host = urlparse(base_url).hostname or ""
    cloud = model.endswith(("-cloud", ":cloud"))
    if cloud:
        return host or "cloud"
    return None if _private(host) else host


def load_baseline(path: Path = BASELINE_FILE) -> list[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [e for e in data if isinstance(e, dict)] if isinstance(data, list) else []


def _latest(entries: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The newest entry of one model. A matrix run records two at the same
    time, thinking off and on (CHAT-THINK-11): the lower rates count, so
    neither setting can hide behind the other."""
    if not entries:
        return None
    at = max(str(e.get("run_at", "")) for e in entries)
    same = [e for e in entries if str(e.get("run_at", "")) == at]
    lowest = {
        key: min(float(e.get(key, 0)) for e in same) for key in ("pass_rate", "tool_call_validity")
    }
    return {**same[0], **lowest}


def _not_lower(mine: dict[str, Any], ref: dict[str, Any]) -> str | None:
    """None when ``mine`` scores no lower than ``ref`` on both rates, else the rate."""
    for key in ("pass_rate", "tool_call_validity"):
        if float(mine.get(key, 0)) < float(ref.get(key, 0)):
            return key.replace("_", " ")
    return None


def eval_candidates(entries: list[dict[str, Any]], current: str) -> list[dict[str, Any]]:
    """Every model with a recorded eval, best first (CHAT-OBS-8): its latest
    entry, and whether it passes, that is scores no lower than the current
    default's latest entry. Among the passing ones the first is the one to
    pick: the highest pass rate, then tool-call validity."""
    by_model: dict[str, list[dict[str, Any]]] = {}
    for e in entries:
        if e.get("source") == "fake" or not e.get("model"):
            continue  # the fake checks the safety code, not a model
        by_model.setdefault(str(e["model"]), []).append(e)
    ref = _latest(by_model.get(current, []))
    out: list[dict[str, Any]] = []
    for model, mine in by_model.items():
        latest = _latest(mine)
        assert latest is not None
        out.append(
            {
                "model": model,
                "pass_rate": float(latest.get("pass_rate", 0)),
                "tool_call_validity": float(latest.get("tool_call_validity", 0)),
                "run_at": str(latest.get("run_at", "")),
                "digest": latest.get("digest"),
                "passes": ref is None or _not_lower(latest, ref) is None,
                "current": model == current,
            }
        )
    out.sort(key=lambda c: (not c["passes"], -c["pass_rate"], -c["tool_call_validity"]))
    return out


def baseline_allows(entries: list[dict[str, Any]], model: str, previous: str) -> str | None:
    """None when ``model`` may become the default, else why not (CHAT-OBS-8):
    it needs an eval entry whose rates are not lower than the current one's,
    and no other passing model may have a higher pass rate."""
    mine = [e for e in entries if e.get("model") == model]
    if not mine:
        return f"No eval is recorded for {model}. Run: stonks assistant eval --base-url URL --model {model} --record"
    best = _latest(mine)
    assert best is not None
    ref = _latest([e for e in entries if e.get("model") == previous])
    if ref is not None:
        lower = _not_lower(best, ref)
        if lower is not None:
            return f"{model} scores lower than {previous} on {lower}."
    rivals = [
        c
        for c in eval_candidates(entries, previous)
        if c["passes"] and c["model"] != model and c["pass_rate"] > float(best.get("pass_rate", 0))
    ]
    if rivals:
        top = rivals[0]
        return f"{top['model']} passes with a higher pass rate than {model}: pick that one."
    return None


def eval_status(
    entries: list[dict[str, Any]], model: str, digest: str | None
) -> tuple[bool, str | None, float | None]:
    """``(verified, last run time, pass rate)`` of ``model`` (CHAT-OBS-9).

    Verified needs a recorded eval of this very model, with this digest when
    the server reports one, that scores no lower than the model's previous
    eval. A new digest after ``ollama pull`` is unverified until it is
    evaluated. The time and rate are those of the model's latest eval of
    any digest, so the status shows when it was last checked."""
    mine = [e for e in entries if e.get("model") == model and e.get("source") != "fake"]
    latest = _latest(mine)
    if latest is None:
        return False, None, None
    run_at = str(latest.get("run_at") or "") or None
    rate = float(latest.get("pass_rate", 0))
    same = [e for e in mine if digest is None or e.get("digest") == digest]
    this = _latest(same)
    if this is None:
        return False, run_at, rate
    before = _latest([e for e in mine if str(e.get("run_at", "")) < str(this.get("run_at", ""))])
    verified = before is None or _not_lower(this, before) is None
    return verified, run_at, rate


class ChatAdminMixin:
    if TYPE_CHECKING:
        # The host is AssistantChatService: its attributes, typed loosely here.
        def __getattr__(self, name: str) -> Any: ...

    # ---- export -----------------------------------------------------------------------------

    def _conversation_dump(self, conversation_id: str) -> dict[str, Any]:
        conv = self.store.conversation(conversation_id)
        assert conv is not None
        messages = [
            {
                "id": m.id,
                "parentId": m.parent_id,
                "role": m.role,
                "content": mask_accounts(m.content),
                "createdAt": m.created_at,
                "toolCalls": [
                    {"id": c.id, "name": c.name, "arguments": _masked(c.arguments)}
                    for c in m.tool_calls
                ],
                "attachments": list(m.attachments),
            }
            for m in self.store.all_messages(conversation_id)
        ]
        title = mask_accounts(conv.title) if conv.title else conv.title
        return {"id": conv.id, "title": title, "messages": messages}

    @staticmethod
    def _markdown(dump: dict[str, Any]) -> str:
        lines = [f"# {dump['title'] or 'Chat'}", ""]
        for m in dump["messages"]:
            if m["role"] not in ("user", "assistant") or not m["content"].strip():
                continue
            who = "You" if m["role"] == "user" else "Assistant"
            lines += [f"**{who}** ({m['createdAt']})", "", m["content"], ""]
        return "\n".join(lines)

    def export(
        self,
        principal: Principal,
        conversation_id: str,
        fmt: str,
    ) -> tuple[bytes, str, str]:
        self._owned(principal, conversation_id, live=False)
        dump = self._conversation_dump(conversation_id)
        if fmt == "json":
            return (
                json.dumps(dump, indent=2).encode(),
                "application/json",
                f"{conversation_id}.json",
            )
        return self._markdown(dump).encode(), "text/markdown", f"{conversation_id}.md"

    def export_all(self, principal: Principal) -> Iterator[bytes]:
        """Every chat, skill and attachment as one zip, one chat at a time."""
        require(principal, Permission.READ)
        uid = principal.user_id
        with self._ctx.state() as state:
            ids = [
                r["id"]
                for r in state.sql(
                    "SELECT id FROM assistant_conversations WHERE owner_id = ?"
                    " AND temporary = 0 ORDER BY created_at",
                    [uid],
                )
            ]
            # a temporary chat and its files are never exported (CHAT-PRIV-9)
            skip = {
                f
                for r in state.sql(
                    "SELECT id FROM assistant_conversations WHERE owner_id = ? AND temporary = 1",
                    [uid],
                )
                for f in chat_retention.chat_files(state, str(r["id"]))
            }
        # The zip goes to a spooled temp file and streams out in chunks: up to
        # the whole attachment quota per person never sits in memory at once.
        with tempfile.SpooledTemporaryFile(max_size=EXPORT_CHUNK_BYTES) as buffer:
            with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                for cid in ids:
                    dump = self._conversation_dump(cid)
                    archive.writestr(f"chats/{cid}.json", json.dumps(dump, indent=2))
                    archive.writestr(f"chats/{cid}.md", self._markdown(dump))
                for skill in self.skill_store.list(uid):
                    if not skill.read_only:
                        archive.writestr(f"skills/{skill.name}.md", skills_mod.to_markdown(skill))
                store = self.attachments
                with self._ctx.state() as state:
                    rows = state.sql(
                        "SELECT id, name, rel_path FROM assistant_attachments WHERE owner_id = ?",
                        [uid],
                    )
                for r in rows:
                    if r["id"] in skip:
                        continue
                    try:
                        # write() copies the file in blocks, never the whole file at once
                        archive.write(
                            store.path(r["rel_path"]), arcname=f"attachments/{r['id']}-{r['name']}"
                        )
                    except OSError:
                        continue  # a missing file leaves a gap, not a failed export
                archive.writestr("prefs.json", json.dumps(self.store.prefs(uid), indent=2))
                memories = [
                    {"id": m.id, "text": m.text, "createdAt": m.created_at}
                    for m in self.store.memories(uid)
                ]
                archive.writestr("memories.json", json.dumps(memories, indent=2))
            buffer.seek(0)
            while chunk := buffer.read(EXPORT_CHUNK_BYTES):
                yield chunk

    # ---- remote model ---------------------------------------------------------------------

    def remote_model(self) -> RemoteModelView | None:
        host = remote_host(self.config.base_url, self.config.model_name)
        if host is None:
            return None
        with self._ctx.state() as state:
            rows = state.sql("SELECT 1 FROM assistant_admin_acceptances WHERE host = ?", [host])
        return RemoteModelView(host=host, accepted=bool(rows))

    def check_remote(self) -> None:
        remote = self.remote_model()
        if remote is not None and not remote.accepted:
            raise ChatError(
                f"The model runs outside this network ({remote.host}). An admin must accept"
                " it first.",
                code="remote_model",
                status=409,
                extensions={"host": remote.host},
            )

    def accept_remote_model(self, principal: Principal, host: str) -> None:
        require(principal, Permission.SETTINGS_MANAGE)
        current = remote_host(self.config.base_url, self.config.model_name)
        if current is None or host != current:
            raise ChatError("That is not the configured model host.", code="invalid", status=422)
        with self._ctx.state() as state:
            state.execute(
                "INSERT OR REPLACE INTO assistant_admin_acceptances (host, accepted_by,"
                " accepted_at) VALUES (?, ?, ?)",
                [host, principal.actor, now_iso()],
            )

    # ---- metrics ----------------------------------------------------------------------------

    def metrics(self, principal: Principal) -> AssistantMetricsView:
        """Per model and prompt version over the last 30 days (CHAT-OBS-5)."""
        require(principal, Permission.SETTINGS_MANAGE)
        since = (datetime.now(UTC) - timedelta(days=METRICS_DAYS)).isoformat(timespec="seconds")
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT t.model, t.prompt_version, COUNT(*) AS turns,"
                " AVG(t.unverified_share) AS unverified, AVG(t.tokens_per_second) AS tps,"
                " AVG(CASE WHEN t.status = 'failed' THEN 1.0 ELSE 0.0 END) AS failed,"
                " SUM(CASE WHEN m.feedback = 'down' THEN 1 ELSE 0 END) AS downs,"
                " SUM(CASE WHEN m.feedback IS NOT NULL THEN 1 ELSE 0 END) AS rated"
                " FROM assistant_turns t LEFT JOIN assistant_messages m"
                " ON m.turn_id = t.id AND m.role = 'assistant' AND m.feedback IS NOT NULL"
                " WHERE t.started_at >= ? GROUP BY t.model, t.prompt_version"
                " ORDER BY turns DESC",
                [since],
            )
            ttft = {
                (r["model"], r["prompt_version"]): r["ttft_ms"]
                for r in state.sql(
                    "SELECT model, prompt_version, ttft_ms FROM ("
                    " SELECT model, prompt_version, ttft_ms, ROW_NUMBER() OVER (PARTITION BY"
                    " model, prompt_version ORDER BY ttft_ms) AS n, COUNT(*) OVER (PARTITION BY"
                    " model, prompt_version) AS c FROM assistant_turns WHERE ttft_ms IS NOT NULL"
                    " AND started_at >= ?) WHERE n = (c + 1) / 2",
                    [since],
                )
            }
            times: dict[tuple[Any, Any], list[tuple[Any, Any]]] = {}
            for r in state.sql(
                "SELECT model, prompt_version, ttft_ms, load_ms FROM assistant_turns"
                " WHERE ttft_ms IS NOT NULL AND started_at >= ?",
                [since],
            ):
                key = (r["model"], r["prompt_version"])
                times.setdefault(key, []).append((r["ttft_ms"], r["load_ms"]))
            warm = {key: first_words(turns) for key, turns in times.items()}
            people = self._usage_by_person(state, since)
            AuditLog(state).record_admin_read(principal.actor, "assistant_usage")
        none = first_words([])
        return AssistantMetricsView(
            people=people,
            rows=[
                MetricsRowView(
                    model=r["model"],
                    prompt_version=r["prompt_version"],
                    turns=int(r["turns"]),
                    thumbs_down_rate=(r["downs"] / r["rated"]) if r["rated"] else None,
                    unverified_share=r["unverified"],
                    ttft_p50_ms=ttft.get((r["model"], r["prompt_version"])),
                    warm_answers=(w := warm.get((r["model"], r["prompt_version"]), none)).answers,
                    warm_ttft_p50_ms=w.p50_ms,
                    warm_ttft_p95_ms=w.p95_ms,
                    warm_on_goal=w.on_goal,
                    tokens_per_second=r["tps"],
                    failed_share=r["failed"],
                )
                for r in rows
            ],
        )

    @staticmethod
    def _usage_by_person(state: Any, since: str) -> list[PersonUsageView]:
        """Counts per person from the append-only audit rows, which outlive
        a purged chat, and the shared cases (CHAT-PRIV-10). No text."""
        rows = state.sql(
            "SELECT u.id, u.display_name,"
            " (SELECT COUNT(*) FROM assistant_tool_audit a WHERE a.user_id = u.id"
            "  AND a.created_at >= ?) AS calls,"
            " (SELECT COUNT(*) FROM assistant_tool_audit a WHERE a.user_id = u.id"
            "  AND a.created_at >= ? AND a.write = 1 AND a.status = 'done') AS writes,"
            " (SELECT COUNT(*) FROM assistant_tool_audit a WHERE a.user_id = u.id"
            "  AND a.created_at >= ? AND a.status = 'not_run') AS refused,"
            " (SELECT COUNT(*) FROM assistant_tool_audit a WHERE a.user_id = u.id"
            "  AND a.created_at >= ? AND a.injection_flag = 1) AS flags,"
            " (SELECT COUNT(*) FROM audit_log l WHERE l.target_kind = 'user'"
            "  AND l.target_id = u.id AND l.action = ? AND l.created_at >= ?) AS freezes,"
            " (SELECT COUNT(*) FROM assistant_cases c WHERE c.user_id = u.id"
            "  AND c.created_at >= ?) AS shared"
            " FROM users u WHERE u.kind = 'human'",
            [since, since, since, since, FREEZE_AUDIT_ACTION, since, since],
        )
        out = [
            PersonUsageView(
                user_id=str(r["id"]),
                name=str(r["display_name"]),
                tool_calls=int(r["calls"]),
                writes=int(r["writes"]),
                refused=int(r["refused"]),
                injection_flags=int(r["flags"]),
                freezes=int(r["freezes"]),
                shared_cases=int(r["shared"]),
            )
            for r in rows
        ]
        used = [p for p in out if p.tool_calls or p.freezes or p.shared_cases]
        return sorted(used, key=lambda p: (-p.tool_calls, p.name.lower()))

    # ---- shared cases ------------------------------------------------------------------------

    def share_case(self, user_id: str, message_id: int) -> str:
        """Freeze an answer, its path and its tool results for review (CHAT-OBS-6)."""
        message = self.store.message(message_id)
        assert message is not None
        path = self.store.path(message.conversation_id, message_id)
        turn = self.store.turn(message.turn_id, user_id) if message.turn_id else None
        conv = self.store.conversation(message.conversation_id)
        conv_skill = conv.skill_id if conv is not None else None
        frozen = {
            "messages": [
                {
                    "role": m.role,
                    "content": scrub(m.content),
                    "toolCalls": [{"name": c.name, "arguments": c.arguments} for c in m.tool_calls],
                }
                for m in path
            ],
            "model": getattr(turn, "model", None) or self.config.model_name,
            "promptVersion": getattr(turn, "prompt_version", None),
            "skill": [
                (turn.extra.get("skill_id") if turn is not None else None) or conv_skill,
                turn.extra.get("skill_version") if turn is not None else None,
            ],
        }
        case_id = f"case_{secrets.token_hex(8)}"
        with self._ctx.state() as state:
            state.execute(
                "INSERT INTO assistant_cases (id, user_id, message_id, frozen_json, status,"
                " created_at) VALUES (?, ?, ?, ?, 'new', ?)",
                [case_id, user_id, message_id, json.dumps(frozen), now_iso()],
            )
        return case_id

    @staticmethod
    def _case_view(r: Any) -> CaseView:
        return CaseView(
            id=r["id"],
            message_id=r["message_id"],
            status=r["status"],
            created_at=datetime.fromisoformat(r["created_at"]),
        )

    def cases(self, principal: Principal) -> list[CaseView]:
        require(principal, Permission.SETTINGS_MANAGE)
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT id, message_id, status, created_at FROM assistant_cases"
                " ORDER BY created_at DESC LIMIT ?",
                [MAX_CASES],
            )
        return [self._case_view(r) for r in rows]

    def case(self, principal: Principal, case_id: str) -> CaseDetailView:
        """One shared answer to review before promoting it (CHAT-OBS-6)."""
        require(principal, Permission.SETTINGS_MANAGE)
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT id, message_id, status, created_at, frozen_json FROM assistant_cases"
                " WHERE id = ?",
                [case_id],
            )
        if not rows:
            raise ChatError("No such case.", code="not_found", status=404)
        frozen = json.loads(rows[0]["frozen_json"] or "{}")
        skill = list(frozen.get("skill") or [None, None]) + [None, None]
        base = self._case_view(rows[0])
        return CaseDetailView(
            **base.model_dump(),
            messages=[
                CaseMessageView(
                    role=str(m.get("role", "")),
                    content=mask_accounts(str(m.get("content", ""))),
                    tool_calls=[str(c.get("name", "")) for c in m.get("toolCalls") or []],
                )
                for m in frozen.get("messages") or []
            ],
            model=frozen.get("model"),
            prompt_version=frozen.get("promptVersion"),
            skill_id=skill[0],
            skill_version=skill[1],
        )

    def eval_candidates(self, principal: Principal) -> list[EvalCandidateView]:
        """Models with a recorded eval, the one to pick first (CHAT-OBS-8)."""
        require(principal, Permission.SETTINGS_MANAGE)
        current = self.config.model_name
        return [
            EvalCandidateView(
                model=c["model"],
                pass_rate=c["pass_rate"],
                tool_call_validity=c["tool_call_validity"],
                run_at=c["run_at"],
                passes=c["passes"],
                current=c["current"],
            )
            for c in eval_candidates(load_baseline(), current)
        ]

    def promote_case(self, principal: Principal, case_id: str) -> CaseView:
        """Strip who sent it and write it to the eval cases folder."""
        require(principal, Permission.SETTINGS_MANAGE)
        with self._ctx.state() as state:
            rows = state.sql("SELECT * FROM assistant_cases WHERE id = ?", [case_id])
            if not rows:
                raise ChatError("No such case.", code="not_found", status=404)
            frozen = json.loads(rows[0]["frozen_json"])
            folder = Path(self._ctx.settings.state.path).parent / "assistant" / "evals_cases"
            folder.mkdir(parents=True, exist_ok=True)
            stripped = {
                **frozen,
                "messages": [
                    {**m, "content": mask_accounts(m["content"])} for m in frozen["messages"]
                ],
            }
            (folder / f"{case_id}.json").write_text(
                json.dumps(stripped, indent=2), encoding="utf-8"
            )
            state.execute(
                "UPDATE assistant_cases SET status = 'promoted', user_id = '', frozen_json = ?"
                " WHERE id = ?",
                [json.dumps(stripped), case_id],
            )
            row = state.sql(
                "SELECT id, message_id, status, created_at FROM assistant_cases WHERE id = ?",
                [case_id],
            )[0]
        return self._case_view(row)

    # ---- default model ------------------------------------------------------------------------

    def _default_model_file(self) -> Path:
        return Path(self._ctx.settings.state.path).parent / "assistant" / "default_model.json"

    def chosen_model(self) -> str | None:
        """The model an admin chose through the eval gate, if any."""
        path = self._default_model_file()
        try:
            stamp = path.stat().st_mtime_ns
        except OSError:
            return None
        cached = getattr(self, "_chosen_cache", None)
        if cached is not None and cached[0] == stamp:
            return cached[1]
        try:
            value: str | None = str(json.loads(path.read_text(encoding="utf-8"))["model"])
        except (OSError, ValueError, KeyError, TypeError):
            value = None
        self._chosen_cache = (stamp, value)  # pyright: ignore[reportAttributeAccessIssue]
        return value

    def set_default_model(self, principal: Principal, model: str) -> None:
        require(principal, Permission.SETTINGS_MANAGE)
        problem = baseline_allows(load_baseline(), model, self.config.model_name)
        if problem:
            raise ChatError(problem, code="eval_gate", status=409)
        target = self._default_model_file()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps({"model": model, "by": principal.actor, "at": now_iso()}), encoding="utf-8"
        )

    # ---- purge ------------------------------------------------------------------------------------

    def purge(self, *, now: datetime | None = None) -> int:
        """Delete chats past Recently deleted, and old chats past retention
        (the person's own, else the server's), with a tombstone each. Then the
        files no chat uses and old reported answers (docs/retention.md)."""
        now = now or datetime.now(UTC)
        cfg = self.config
        with self._ctx.state() as state:
            ids = chat_retention.due_chats(state, cfg, now)
        purged = 0
        for cid, owner in ids:
            with self._ctx.state() as state:
                busy = state.sql(
                    "SELECT 1 FROM assistant_turns WHERE conversation_id = ?"
                    " AND status = 'running' LIMIT 1",
                    [cid],
                )
            if busy:
                continue  # never under a running turn
            self._purge_one(cid, owner, now)
            purged += 1
        with self._ctx.state() as state:
            files = chat_retention.due_files(state, cfg, now)
            chat_retention.purge_cases(state, cfg, now)
        for file_id, owner in files:
            self.attachments.delete(owner, file_id)
        return purged

    def purge_temporary(self, *, now: datetime | None = None) -> int:
        """Erase every temporary chat idle past the reattach window
        (CHAT-PRIV-9), with a tombstone each. Its audit rows stay."""
        now = now or datetime.now(UTC)
        with self._ctx.state() as state:
            ids = chat_retention.due_temporary(state, self.config, now)
        for cid, owner in ids:
            self._purge_one(cid, owner, now)
        return len(ids)

    def purge_now(self, principal: Principal, conversation_id: str) -> None:
        """Delete forever now (CHAT-LIST-14): purge one of your chats in
        Recently deleted at once. The tombstone is written as for the
        scheduled purge."""
        conv = self._owned(principal, conversation_id, live=False)
        if conv.deleted_at is None:
            raise ChatError(
                "Only a chat in Recently deleted can be deleted forever. Delete it first.",
                code="not_deleted",
                status=409,
            )
        with self._ctx.state() as state:
            busy = state.sql(
                "SELECT 1 FROM assistant_turns WHERE conversation_id = ?"
                " AND status = 'running' LIMIT 1",
                [conv.id],
            )
        if busy:
            raise ChatError(
                "This chat is still stopping. Try again in a moment.", code="busy", status=409
            )
        self._purge_one(conv.id, conv.owner_id, datetime.now(UTC))

    def _purge_one(self, cid: str, owner: str, now: datetime) -> None:
        with self._ctx.state() as state:
            files = chat_retention.chat_files(state, cid)
            counts = {
                "messages": state.sql(
                    "SELECT COUNT(*) FROM assistant_messages WHERE conversation_id = ?", [cid]
                )[0][0],
                "attachments": len(files),
            }
        for f in files:
            self.attachments.delete(owner, f)
        with self._ctx.state() as state, state.transaction():
            state.execute(
                "INSERT OR REPLACE INTO assistant_purges (conversation_id, owner_id, purged_at,"
                " counts_json) VALUES (?, ?, ?, ?)",
                [cid, owner, now.isoformat(timespec="seconds"), json.dumps(counts)],
            )
            state.execute("DELETE FROM assistant_conversations WHERE id = ?", [cid])
        self.events.close_conversation(cid)
