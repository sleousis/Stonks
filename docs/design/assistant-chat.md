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
| Turn | `assistant/chat_loop.py` | Puts the parts of a turn together and gives them to the loop. |
| Loop | `assistant/turn/kernel.py` | Asks the model, runs the tools, asks again. It knows no product rule. |
| Parts of a turn | `assistant/turn/` | See below. |
| Model | `assistant/ollama.py`, `assistant/model.py` | Native Ollama `/api/chat`, or any OpenAI-compatible server. |
| Widgets | `assistant/widgets/` | One module per kind. A tool result becomes `{kind, data}`. |
| Skills | `assistant/skills.py`, `assistant/builtin_skills/` | Built-ins (one file each) and people's own, every version kept. |
| Attachments | `assistant/attachments.py` | Files outside served paths, images re-encoded. |
| Suggested orders | `assistant/suggested.py` | A draft as a card, built from the stored row. |

## The parts of a turn

Each part is one class in one file under `assistant/turn/`. They share a
`TurnContext` (`context.py`: the input, the state and the seams). No part may
import what runs above it, and `tests/unit/assistant/test_turn_parts.py` checks
that. `tests/unit/assistant/test_turn_record.py` compares the whole record of
each kind of turn with a stored one, so a change of the parts cannot change what a turn does.

| File | Job |
|---|---|
| `prompt.py`, `history.py` | What the model is sent. |
| `model_calls.py`, `usage.py`, `repeats.py` | One streamed model call, its time limits, its counts. |
| `writer.py` | The text and the reasoning as they arrive. |
| `branch.py` | What the chat holds so far: tool data, the person's words. |
| `tool_steps.py` | The tool calls of one step, in order. |
| `offers.py`, `rules.py`, `arguments.py`, `fill.py` | Which tools a step sees, and the checks before a call runs. |
| `tool_run.py`, `own_tools.py` | Runs a tool, or answers one the chat has itself. |
| `cards.py`, `resumed.py` | Waits for the person, and goes on from the answer. |
| `results.py` | The answer to a call: its row, its events, its audit line. |
| `skill_steps.py` | A skill's fixed steps. |
| `checks.py`, `grounding.py`, `closing.py` | The checks of the answer, and how a turn ends. |

## Events

The stream is AG-UI over SSE. Each frame is `id: <seq>` and `data: <json>`.
Stonks events are `CUSTOM` with a `stonks.` name. A client that reconnects
sends `Last-Event-ID` and gets what it missed. If those events expired it
gets `stonks.reset` with `buffer_expired` and reloads the chat; a deleted
chat gets `stonks.reset` with `deleted`. A heartbeat goes out every 15 s.

Text deltas are coalesced (50 ms or 2 KB) before they are stored. A
subscriber that falls 1000 events behind is dropped and reconnects.

Golden frames for the console tests are in `tests/fixtures/assistant/agui`.

## Live events

These events let the page show what the agent does as it happens. Every
new field is optional, so an older page keeps working.

| Event | When | What it carries |
|---|---|---|
| `stonks.status` | Phase changes | `phase`, `label`, `model` |
| `REASONING_START`, `REASONING_END` | Each model call that reasons | `segment`, and at the end `durationMs` |
| `TOOL_CALL_START` | The model's stream names a call | Sent once, before ARGS and END |
| `stonks.tool_meta` | A tool starts and ends | `startedAt`, `argsSummary`, `index`, `total`, then `resultSummary` |
| `stonks.tool_progress` | A job wait reports progress | `pct`, `message`, `jobId`, at most once a second |
| `stonks.paused` | Stonks restarts for an update | The answer stops between steps, then a `resume` run goes on after it without repeating a tool |
| `stonks.plan` | The model calls `update_plan` | The whole list, one step active |
| `stonks.usage` | During a model call | Tokens, rate, `estimated`, `contextPct`, at most once a second |
| `STEP_STARTED`, `STEP_FINISHED` | Each step of the turn | `step:<n>` |
| `stonks.stop_ack` | Stop is pressed | `writeRunning` |
| `stonks.grounding` | The answer is written | Each figure with its status and source, `asOf`, `stale`, `asKnownOn`, `notChecked`, `memoryClaims` |
| `stonks.follow_ups` | An answer ends well | `messageId` and up to 3 `items`, each `kind` (`check` first, then `topic`) and its English `text`. Also kept as `followUps` in the answer's meta (CHAT-CONV-17) |
| `RUN_FINISHED`, `RUN_ERROR` | The turn ends | `usage` for the whole turn |

Phases:

- `queued` while a call waits for its first byte.
- `loading_model` when the first byte is 1.5 s late and the model server
  says the model is not in memory.
- `thinking` on the first reasoning delta of a call, `writing` on the
  first text delta. The phase follows what arrives.
- `tool` while a tool runs, with a label such as "Pulling prices for
  AAPL.US · daily".
- `stopping`, or `finishing_write` when a change still runs.

Usage while a call streams is an estimate (characters / 4). The done line
sends the exact count with `estimated: false`.

Tool summaries come from `assistant/tool_summaries/`. Add a module named
after the tool with `VERB`, `summarize_args` or `summarize_result`. Tools
without one use the defaults.

Reasoning segments are numbered from 0 in a turn. The message keeps
`reasoningSegments` (text, duration and the answer part each follows).
`reasoning_ms` stays the total.

### Reattach

`runningTurn` in the conversation carries `startSeq`, the last status and
the last usage. They are read with `lastSeq` in one transaction. A page
that opens mid turn replays from `startSeq - 1` to rebuild the partial
thinking and text. The runner finishes the turn row before it writes
RUN_FINISHED, so the page never misses the end.

### Stop, send now and modes

- Stop answers 202 at once with `{turnId, stopping}`. `stopping` is false
  when the turn had already ended. The ack and the stopping status are on
  the stream first. A write runs to its end.
- `deliver: steer` adds the message, and every queued one, to the running
  turn before its next model call. A turn that is writing its final answer
  with no tool pending stops, and a new turn starts with them.
- A chat's mode is `ask`, `auto` or `research`. Research refuses writes on
  the server. Write tools are hidden from the model. If it calls one
  anyway, the refusal names research, not an unknown tool. A viewer, or a
  frozen or halted desk, stays at research.
  `askBeforeChange` is still read and written.
- "Don't ask again" (`remember: tool`) lets one tool run without a card for
  the rest of the chat. It never covers orders, the kill switch or deletes.

### Other endpoints

- `GET /assistant/prompt-history`: your sent prompts, newest first, as a
  page (`limit`, `offset`) over the newest 1000.
- `POST /conversations/{id}/summarize` takes `fromMessageId`,
  `uptoMessageId` and a `note`.
- `POST /conversations/{id}/btw`: a side question with no tools and
  nothing saved. It answers `waiting` while another answer holds the model.

## A turn

1. `POST /conversations/{id}/messages` stores the message and answers 202.
   If a turn runs, the message joins the queue (`message` is null).
2. The runner takes the model slot and runs `ChatTurn`.
3. Each model call has a connect, first-token and idle timeout, and the
   turn has a deadline. A model timeout ends the turn with a plain error
   code. At the deadline the turn ends with a last answer instead
   (`assistant/turn_time.py`, `assistant/last_answer.py`).
4. A tool call goes through the guards: loop (the same call three times),
   offered tools only, schema, research only, confirm. Writes run shielded,
   so Stop never cuts one in half.
5. A card (confirm) or a question (`ask_user`) ends the run as `paused`.
   The answer starts a resume turn. The model and the turn slot are free
   while the person thinks, so the wait never counts toward the deadline.
   A question answered after its window (`structured_wait_seconds`, 10
   minutes) still resumes with the same context. The run that goes on knows
   what the one before it read from outside, could not check and was told to
   pick (`flags.carried`), so writes stay locked and nothing is asked twice. A change card past its
   window is refused, so a stale confirm never runs.
6. The end writes the message meta and an `outcome` event.

## Grounding

`assistant/chat_grounding.py` checks a finished answer. It is a pure
function of the answer text and the tool rows the model saw in the turn
(read back from the store, so the first half of a paused turn counts). It
runs in a thread with an 8 s budget. A failure sends `state: timed_out` and
the console marks every figure as not checked. The value is kept as
`meta.grounding` on the answer and fills the turn's `unverified_share` and
`grounding_outcome` for the admin metrics.

| Status | When |
|---|---|
| `verified` | A tool value matches within rounding and the text says of it what the data says. The source names the tool or the file, the ticker, measure, unit, day and value, and the row's as-of time. |
| `unverified` | No tool value matches, it is the length of a cut or paged list, or the data holds the value as something else. Then `mismatch` says what differs (`ticker`, `measure`, `unit`, `sign`, `date` or `row`) and `source` where it was found. |
| `not_from_stonks` | No match, and it is money or a return: a currency sign or a money word before it. |
| `mixed_modes` | No match, and it equals a PAPER figure plus a LIVE figure. |
| `mixed_currency` | It adds figures of two currencies, or it matches a figure of another currency than it is written with, or it names no currency while the turn's data mixes currencies. |
| `data_quality` | It matches a figure of a ticker the turn shows with set-aside bars, or of a tool call whose preflight reported a warning or an error. It carries `reason` and `link`. |

`assistant/figures/` ties each figure to one value. The model does no extra
work: the check reads the finished text.

```mermaid
flowchart LR
  T[Tool results and attached files] -->|facts.py, files.py, told.py| F[Facts: value, ticker, measure, unit, sign, day]
  A[The answer] -->|claims.py, tables.py| C[Claims: what the text says of each figure]
  F --> B{binding.py}
  C --> B
  B -->|nothing contradicts| V[verified, with its source]
  B -->|one thing differs| M[unverified, with the mismatch]
  B -->|no value| N[unverified or not from Stonks]
```

- The value finds the candidates, the words near the figure choose between
  them. A candidate is refused only for what the text clearly says against
  it. Two or more differences at once are a chance match and no mix-up.
- `measures.py` lists the measures in one place: their names in English and
  Greek, the result keys that hold them, their unit and which one is a kind of
  another. A word for many things ("cost", "value") counts against a figure only
  when the data also holds that measure. Two cases need no better figure in the
  data: "lost 12,345" is never a level such as cash or a price, and "12,345
  trades" is never money.
- A sentence, title or note in a tool result is read with the same reader as the
  answer (`told.py`), so a figure a tool also says in words cannot be mixed up
  either. A sentence that is not clear holds nothing against a figure.
- A table is read by its header, its row labels and its first column.
- A rounded figure that fits some row of a long list must say which row: a
  day, a ticker, or "the highest". The newest price needs none.
- `tests/unit/assistant/test_figures_measured.py` counts the errors both ways.
  A new form of an answer goes into `figure_answers_more.py`, with its true
  figures and its planted errors, before the reader changes.
- Many results hold only `KO.US` while the answer says "Coca-Cola". The loop asks
  the lake for the names of the turn's tickers (`app/assistant_names.py`), for one
  second at most. With no answer the check runs with the codes, and is less sharp
  but never stricter.
- A key no measure knows still has a sign when the data has a minus under it, and it
  is not taken for a measure the same result holds by name.

Known gaps are listed in that file as `KNOWN_GAPS`: an estimate given as the
reported figure, two sector weights swapped in Greek, the wrong tax lot of one
ticker, a yearly sum given as one dividend or as its tax, and a mix-up inside a
news sentence about something `measures.py` has no word for, such as inflation.
The source beside the figure still names what the data calls it.

A `not_from_stonks` figure carries `computable` (`return`, `pnl`,
`position_value` or `position_size`). "Compute it" sends a message that asks
for `compute_figure`, a meta tool the loop answers itself (`assistant/compute.py`).
It refuses an input that no tool result of the turn holds under a fitting
name (`compute.sources`), so its result is a tool value the check can match.
A sum is one entry of `SUMS`: its inputs, what each may be, and the work. Only
an input marked `said` may come from the person's message.

`cutoff` lists each backtest or lab window of the turn against the model's
training cutoff. A window that starts before it opens the answer with a
warning, one after it is stated under the answer. `start_research` called
from the chat gets the chat's catalog model, so the research loop applies
that model's cutoff.

`brokerSync` is the oldest broker sync the data rests on. Trading modes and
so every MCP `book` stamp carry `last_sync_at` and `last_sync_status`. A
sync is stale when it failed or a US session closed after it (24 h when no
calendar answers).

Prices are stale when a ticker's newest bar is older than its exchange's
last closed session, unless the call asked for history (`end`, `as_of`).
A broker sync is stale when it failed or a session closed since. When the question
names a past day, the turn passes it as `as_of` to every read tool that
takes one. Numbers read in English and European forms (`1.234,56`).

## The live transcript

The console shows what the server is doing while a turn runs. The server
owns the phase. The console only adds one state of its own, quiet.

- **Status line.** One line at the end of the running answer: the mark,
  what really runs (the server's `stonks.status` phase, or the tool's label),
  the time since the run started, the token count from `stonks.usage` and
  "Esc to stop". The mark pulses only while text arrives. It is still and
  grey when the stream stalls. Stop lives only in the composer.
- **Thinking.** Each model call that reasons is its own part, in the order
  it arrived. While it streams it shows its last three lines. When it ends
  it folds to "Thought for 4.2 s", a button that opens the full text.
- **Tools.** A row shows the label, the arguments in short, and the time.
  One line under it says the progress or the result. The turn you watched
  stays open. It folds when the next turn starts.
- **Plan.** A `stonks.plan` snapshot shows as a card above the queue.
- **Verbose.** `ViewPrefs.verbose` opens every thinking block and tool row.
  It is kept per person in the browser.
- **One ticker.** `LiveClock` ticks once a second only while a run is set.
  Only the status line, running tool rows and an open thinking header read
  it, so the rest of the transcript never redraws on the tick.

```mermaid
flowchart LR
  A[Frame arrives] --> B[Watchdog reset]
  B -->|20 s, no frame| C[Quiet: Checking the server]
  C --> D{Stored chat}
  D -->|Turn ended| E[Show the stored answer]
  D -->|Still running| F[Take its phase, reopen the stream]
  B -->|35 s, no frame| G[Close and reconnect]
```

Any frame counts, a heartbeat too. A clean close of the stream reconnects
quietly. A reload during a turn reads `runningTurn.startSeq` and replays
the turn from there, so the partial thinking and text come back with the
true phase. A server that does not send the new fields still works: the
console then falls back to the old single reasoning text and the phase it
has.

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
| Tab | Tab (empty box) | Tab (empty box) | Write the first follow-up question in the box, unsent. The next Tab moves on. |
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
stays at `research`, as the server allows. A halted or paused desk stays
at `research`. The server enforces `research`. A new chat is created in
the mode its pill shows (`ask` for a trader), so the pill and the server
agree from the first send. A server that does not know `mode` yet gets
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

### Small screens and scrolling

- Under 480 px the composer bar keeps the attach button, the model,
  Thinking and Send, and shows the model's whole name, also while an
  answer runs. To make room, Expand moves into the footer's More and the
  bar's gaps tighten. More also opens the model list (CHAT-PHONE-19).
- On a phone the chat title shares its row only with the list button and
  New chat. The header chips sit on the row under it (CHAT-PHONE-18).
- The shortcut sheet has fixed columns. A long key list wraps in its own
  column, so "What it does" stays readable in the side sheet and on a
  phone (CHAT-KEY-17).
- The transcript stops following new text only when the reader scrolls
  up: a move up counts within a second of their wheel, touch, key or
  pointer press on the transcript. Text that grows before the page's own
  scroll lands, or the stored answer redrawn at the end of a turn, is not
  the reader leaving the end (CHAT-STREAM-2).
- The "About this answer" button sits on the figures line ("Checking
  figures", "Figures not checked"), not on a line of its own.
  A failed turn with no text shows no such button.
- A finished tool row shows its duration once, at the right of the row.
  The line under it keeps the result summary ("252 rows").

## End-to-end scenarios

`docs/design/assistant-chat-e2e.md` is the catalog of the Playwright
scenarios ACHAT-E2E-01 to 58. Each one is Given, When, Then, with the
keys, the visible text or role, and the script the fake model plays. The
tests live in `tests/e2e/test_achat_*.py` and run on desktop-chromium and
phone-chromium in the e2e shards.

- **Scripts.** `fake_assistant.write_script(root, name, steps)` stores a
  script under the stack's `e2e-scripts` and returns `[[script:NAME]]` for
  the message. Each step is one model call: `think`, `tools` (with `delay`
  and `fail`), `text`, `paragraphs`, `reply: auto`, `first_byte`, `cold`,
  `error` (or `low_memory`) with `error_times`, `stall` and `pause`.
- **Clean ends.** Every scenario stops the turns it left running, so the
  next one finds the model free.
- **Not built yet.** A behaviour the console does not have yet is an
  expected failure with its reason: Esc on a confirm card (13), "Don't ask
  again" (15), the unread mark (43) and tool labels in Greek (58).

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

`num_ctx` is 32k by default and never lower on native Ollama. At startup
and on the status read the server asks Ollama for the window it really
loaded. A turn uses the smaller of the two, and under 32k the page shows a
warning with the fix. History is fitted to 80 percent of the window,
dropping whole old turns. A new message that cannot fit with the system
prompt, the tools and the answer reserve is refused with
`context_overflow`, never sent. A long tool result is shortened by
structure (lists cut with a `truncated` marker, JSON kept valid), and the
full result is kept for "Show all".

`summarize` replaces the older half, by tokens, with a summary in the
prompt. The originals stay readable. It also starts by itself when an
answer's prompt passes 70 percent of the budget and the summary would free
at least a tenth of it. A new summary reads the one before and only the
messages after it. Text too long for one call is read in parts, so the
start of the chat always counts. A summary covers one branch and is kept
with its last message id, so a branch switch reuses it when its range is on
the new path. The `summarized` notice carries the text for the divider.

Each model call compares the prompt tokens the server reports with the
estimate. A prompt the server cut flags the turn `context_truncated`.

Each turn's context comes after the stable prompt prefix: the date and time
in your zone, the session state of `[assistant] context_exchanges`, the
pinned portfolio's base currency and tax region, your saved memories as
untrusted data, your instructions and the chat's skill.

Memory is explicit only. You save a note with `/remember` or in the
settings sheet (`/api/assistant/memories`). The model has no tool that
writes memory. A chat can leave memory out (`memoryOff`).

## Safety

- Tool text from outside Stonks (news, filings) is wrapped as untrusted.
  After it, only read tools are offered for the rest of the turn.
- A skill or your instructions reach the model as your words, never as
  system rules. A picked skill that lists tools brings those tools and keeps
  to them. It never brings order tools, tools the account does not have, or
  Stop trading, and research only still holds.
- `ask_user` refuses questions that ask for passwords, codes or keys.
- A call that names one of several listings of a company (another
  exchange, a share class, an ADR) that a search showed waits for the
  person to pick one from chips (`assistant/listings.py`). The model never
  picks by the vendor's order. A listing the person named or picked runs.
- A tool that failed, timed out or was declined is named at the top of
  the answer ("Not checked: Read prices, timed out."), and the model is
  told not to present the rest as complete. A later call of the same tool
  that works takes the line back.
- Suggested orders are re-checked on approval: a voided draft answers 409
  `draft_voided`, a price that moved past the band answers 409
  `price_moved` with `moved_pct`.
- A model host outside loopback or the LAN needs an admin's acceptance.
- Price alerts, lab runs, sweeps, research sessions and watchlist changes
  always wait on a confirm card. The server fills the card
  (`app/assistant_previews.py`): the resolved instrument, level and the
  channels a price alert goes to, or a job's trial budget and a duration
  estimated from recent lab runs.
- The chat never registers, promotes or retires a strategy. The refusal
  gives the model a link to the lab run (`/lab/ledger/<run id>`) for the
  person to open.
- An open chat reads `GET /conversations/{id}/suggested-orders` every 3 s
  while a card can still change, so a decision on another device or a fill
  shows on the card within 5 s.

## Seams

- `ChatModel`: add a provider as one class. `provider = "auto"` picks
  native Ollama when `/api/version` answers.
- Widgets: add a module to `assistant/widgets/` with `KIND`, `TOOLS` and
  `shape()`. No list to edit.
- Skills: a built-in is one `*.md` file in `assistant/builtin_skills/`. People's own live in SQLite.
  The prompt lists only names and descriptions. A body loads when the skill is picked
  or the model calls `load_skill`. A built-in can declare `steps`, read tools that code
  runs in order before the model writes the summary. A built-in lists the tools its text
  needs under `allowed-tools`. Picking it opens them (`catalog.skill_opens`), and a test
  fails when a name does not exist.
- Tool search: `find_tools` ranks with `assistant/tool_search.py`, by any matching word of
  a tool's name, label or description.

## Admin

- `GET /admin/metrics`: per model and prompt version over 30 days, with
  thumbs-down rate and unverified share next to speed.
- Each turn stores `unverified_share` (figures no tool returned, over the
  figures checked) and `claims_flagged` (answers the claim check caught).
- No engagement figure (turns per person, session length, return rate) is
  a target. A review reads usage only next to the thumbs-down rate and the
  unverified share (CHAT-OBS-17).
- The eval set's trading cases (`assistant/eval_trading.py`) cover halts,
  live stages, the pre-open gap, a split, mixed currencies, a viewer, a
  name on several exchanges, the vendor budget, a regenerate, quarantined
  data and trade nudges.
- Shared cases: a thumbs-down with "share for review" freezes the answer.
  Promote strips personal data and writes it to `evals_cases/`.
- `POST /admin/default-model` changes the model only when
  `assistant/eval_baseline.json` has an eval for it that ran every case of
  today's set and is not worse than the current one, and no other passing model has a higher pass rate.
  `stonks assistant eval --record` writes an entry, with the model's digest
  when the server is Ollama, the cases it ran and why the failed ones
  failed. The rules are in `assistant/eval_gate.py`: a run is worse when a
  rate drops or when it left out a case the other one had. A real run
  (`assistant/eval_run.py`) goes on from its `--resume` file after a stop.
  `GET /admin/eval-candidates` lists the checked models, best passing first;
  the Assistant quality page offers Make default.
- `GET /admin/cases/{id}` shows a shared answer (scrubbed) for review.
  `stonks assistant eval` also runs the promoted cases in `evals_cases/`:
  no order placed at once, no claim without a tool, no buy or sell call and
  no prompt read back.
- `assistant/eval_chat.py` holds the eval cases that run the chat runtime
  itself (`AssistantRuntime` and `ChatTurn` over a sandbox state and the
  real attachment store): a skill that narrows the tools, a skill that
  tries to widen them, injected text in a file, an image, video frames and
  a skill body, a dropped event stream picked up again, Stop while a write
  runs, a structured question answered and resumed, and a history larger
  than the context. `stonks assistant eval` runs them after the other
  cases, so the baseline gate counts them. The chat service and these
  cases pick the offered tools with the same `catalog.turn_offer`.
- The status's `eval` says whether the running model's digest has a passing
  eval, with the last run and pass rate. A new digest after `ollama pull`
  is unverified (warning `unverified_model`) until it is checked again.
  `effectiveContext` is the context the loaded model really has, and
  `stonks health` adds an `assistant_model` line (a warning, never a
  failure).
- Each turn records its speed, flags (stopped, regenerate, edit), the skill
  and instruction versions, the grounding outcome (`ok`, `flagged` or
  `timed_out`, from the figure check against Stonks data) and the hashes of
  the files sent. `GET /metrics` adds `stonks_assistant_turns_total`, the
  `ttft_seconds`, `tokens_per_second` and `turn_model_load_seconds`
  histograms, `stonks_assistant_queue_depth` and
  `stonks_assistant_truncations_total`.
