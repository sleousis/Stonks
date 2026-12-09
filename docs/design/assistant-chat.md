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

## Keys and the composer

The message box follows Claude Code's keys where a browser allows them.
Every key goes through one pure function, `composerKeyAction` in
`web/src/app/pages/assistant/chat/composer-keys.ts`, so each row has a test.
Page keys (thinking, show all steps, plan, model, mode) are in
`shell/shortcuts.ts`. The shortcut sheet lists both from `SHORTCUT_SHEET`.

| Claude Code | Windows and Linux | Mac | What it does |
|---|---|---|---|
| Enter | Enter | Enter | Send. While an answer runs it queues. |
| Shift+Enter | Shift+Enter, Alt+Enter, Ctrl+J, `\` then Enter | Shift+Enter, Ctrl+J, `\` then Enter | New line |
| Ctrl+Enter | Ctrl+Enter | Cmd+Enter | Send now: joins the running answer (`deliver: steer`) |
| Esc | Esc | Esc | Close a list or sheet, cancel an edit, then stop. Queued messages stay. |
| Esc Esc | Esc Esc within 500 ms | same | Clear the box (Up brings it back), or open Rewind when empty |
| Ctrl+C | Ctrl+C with nothing selected | Ctrl+C | Clear the box (Up brings it back). With text selected it copies. |
| Up, Down | Up, Down | Up, Down, Ctrl+P, Ctrl+N | Take queued messages back, then walk what you sent |
| Ctrl+R | Alt+R | Ctrl+R | Search what you asked |
| Ctrl+S | Alt+S | Ctrl+S | Stash the box, or bring it back |
| Ctrl+G | Alt+G | Ctrl+G | Expand the box |
| Shift+Tab | Shift+Tab (empty box), Alt+M | Shift+Tab (empty box), Ctrl+M | Change the mode |
| Alt+T | Alt+T | Ctrl+Shift+T | Thinking on or off |
| Ctrl+O | Alt+O | Ctrl+O | Show all steps |
| Ctrl+T | Alt+Shift+T | Ctrl+T | Show or hide the plan |
| Alt+P | Alt+P | Ctrl+Shift+P | Change the model |
| `/`, `@`, `?` | same | same | Commands and skills, items, the shortcut sheet |

Rules that hold for every key:

- Letters are read from the physical key (`e.code`), so a layout never
  changes a shortcut.
- AltGr (or Ctrl+Alt, as Windows reports it) and IME composition never
  trigger a key, so Polish, Greek and Japanese typing keep working.
- On a Mac chat keys use Ctrl, because Option types characters. Ctrl+T,
  Ctrl+O and Ctrl+S then replace the text box's own Mac keys.
- Off a Mac chat keys use Alt and stop the browser default, so Firefox's
  menu bar does not open. Ctrl+T, Ctrl+W, Ctrl+N, Ctrl+L and Cmd keys stay
  the browser's.

### Modes

`ask` (Ask before changes), `auto` (Changes without asking) and
`research` (Research only). The pill under the box and Shift+Tab cycle
them in that order and skip steps your role or a halt locks. A viewer
cannot pick `auto`. A halted or paused desk stays at `research`. The
server enforces `research`. A server that does not know `mode` yet gets
the older `askBeforeChange` switch for `ask` and `auto`.

### Slash commands, mentions and history

The palette (`chat/command-palette.ts`) is an inline list above the box,
never a dialog. `chat/commands.ts` holds one entry per command and the
`ChatCommandBus` that hands a pick to its owner: the page (sheets, the
chat list, copy) or the composer (mode, thinking, rewind, side questions,
history). Names match from the start or from a word start, ignoring `-`,
`_` and `:`. A typo shows no highlight and Enter sends it as text. An
unknown `/word` sent alone is refused in place.

`@` opens the mention picker (`chat/mention-picker.ts`) over
`GET /mentions`, grouped as Instruments, Portfolios, Strategies, Lab runs,
Universes, Screens, Watchlists, Factors and Chats. A pick becomes a chip
and is sent as a context reference.

Prompt history (`chat/prompt-history.ts`) is a ring of 200 per person in
the browser, merged with `GET /assistant/prompt-history` when the server
has it. Esc Esc keeps the last 10 cleared drafts for the session.

Rewind (`shell/rewind-sheet.ts`) lists your sent messages. Restore
conversation opens an edit in place, so the old branch stays reachable.
Summarize from or up to a message calls `POST /summarize` with the range.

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
