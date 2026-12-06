# Assistant chat: design

How the agentic chat is built. The user guide is [../assistant.md](../assistant.md).

## Parts

```mermaid
flowchart TB
  UI[Console chat] -- POST /messages 202 --> API[api/routers/assistant_chat.py]
  UI -- GET /events SSE --> API
  API --> S[app/assistant_chat.py service]
  S --> R[assistant/runtime: runner, scheduler, event log]
  R --> L[assistant/chat_loop.py ChatTurn]
  L --> M[ChatModel: OllamaChatModel or OpenAI-compatible]
  L --> B[ToolBridge: in-process MCP tools as the person]
  L --> W[assistant/widgets shapers]
  R --> DB[(state.sqlite: chats, turns, events, queue)]
```

| Part | File | Job |
|---|---|---|
| Service | `app/assistant_chat.py` plus `_more`, `_admin`, `_build` | Routes call it. Ownership, limits, views. |
| Runner | `assistant/runtime/runner.py` | Runs turns in an anyio task group started by the API lifespan. Stop cancels a turn's scope. |
| Scheduler | `assistant/runtime/scheduler.py` | One model slot. Chat turns before briefings before titles. |
| Event log | `assistant/runtime/eventlog.py` | Every event is stored with a sequence number, then fanned out. |
| Turn | `assistant/chat_loop.py` | Model calls, tool calls, guards, cards, timeouts. |
| Model | `assistant/ollama.py`, `assistant/model.py` | Native Ollama `/api/chat`, or any OpenAI-compatible server. |
| Widgets | `assistant/widgets/` | One module per kind. A tool result becomes `{kind, data}`. |
| Skills | `assistant/skills.py` | Built-ins and people's own, every version kept. |
| Attachments | `assistant/attachments.py` | Files outside served paths, images re-encoded. |
| Suggested orders | `assistant/suggested.py` | A draft as a card, built from the stored row. |

## Events

The stream is AG-UI over SSE. Each frame is `id: <seq>` and `data: <json>`.
Stonks events are `CUSTOM` with a `stonks.` name. A client that reconnects
sends `Last-Event-ID` and gets what it missed. If those events expired it
gets `stonks.reset` with `buffer_expired` and reloads the chat; a deleted
chat gets `stonks.reset` with `deleted`. A heartbeat goes out every 15 s.

Text deltas are coalesced (50 ms or 2 KB) before they are stored. A
subscriber that falls 1000 events behind is dropped and reconnects.

Golden frames for the console tests are in `tests/fixtures/assistant/agui`.

## A turn

1. `POST /conversations/{id}/messages` stores the message and answers 202.
   If a turn runs, the message joins the queue (`message` is null).
2. The runner takes the model slot and runs `ChatTurn`.
3. Each model call has a connect, first-token and idle timeout, and the
   turn has a deadline. A timeout ends the turn with a plain error code.
4. A tool call goes through the guards: loop (the same call three times),
   offered tools only, schema, research only, confirm. Writes run shielded,
   so Stop never cuts one in half.
5. A card (confirm) or a question (`ask_user`) ends the run as `paused`.
   The answer starts a resume turn.
6. The end writes the message meta and an `outcome` event.

## Message meta

Assistant messages keep what a reload needs under `meta`:

| Key | What |
|---|---|
| `tools` | Each tool call: label, status, time, badge |
| `widgets` | The widgets shown |
| `suggestedOrders` | Order cards, with their latest status |
| `ending` | How the turn ended |
| `error` | `{code, message}` when it failed |
| `outcome` | What changed and how many orders were suggested |
| `info` | Model, tokens per second, total tokens, prompt version |
| `changes`, `notChecked` | Writes made, and reads that failed |

## Context

`num_ctx` is 32k by default and never lower on native Ollama. History is
fitted to 80 percent of it, dropping whole old turns. A long tool result is
shortened by structure (lists cut with a `truncated` marker, JSON kept
valid), and the full result is kept for "Show all". `summarize` replaces
the oldest half with a summary in the prompt; the originals stay readable.

## Safety

- Tool text from outside Stonks (news, filings) is wrapped as untrusted.
  After it, only read tools are offered for the rest of the turn.
- A skill or your instructions reach the model as your words, never as
  system rules. A skill can only narrow the tools.
- `ask_user` refuses questions that ask for passwords, codes or keys.
- Suggested orders are re-checked on approval: a voided draft answers 409
  `draft_voided`, a price that moved past the band answers 409
  `price_moved` with `moved_pct`.
- A model host outside loopback or the LAN needs an admin's acceptance.

## Seams

- `ChatModel`: add a provider as one class. `provider = "auto"` picks
  native Ollama when `/api/version` answers.
- Widgets: add a module to `assistant/widgets/` with `KIND`, `TOOLS` and
  `shape()`. No list to edit.
- Skills: built-ins live in `assistant/skills.py`; people's own in SQLite.

## Admin

- `GET /admin/metrics`: per model and prompt version over 30 days, with
  thumbs-down rate and unverified share next to speed.
- Shared cases: a thumbs-down with "share for review" freezes the answer.
  Promote strips personal data and writes it to `evals_cases/`.
- `POST /admin/default-model` changes the model only when
  `assistant/eval_baseline.json` has an eval for it that is not worse than
  the current one. `stonks assistant eval --record` writes an entry.
