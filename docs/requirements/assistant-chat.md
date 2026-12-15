# Stonks assistant chat: requirements

Date: 2026-12-06. Branch baseline: feat/roadmap. This is the one authoritative list. It keeps every current requirement (marked "existing"), adds the four research sweeps of 2026-12-06, and removes duplicates. A second pass the same day merged the completeness critique (`critic`) and the intent review (`VR`): fixes to untestable or conflicting items, new items, and two new areas (MKT, STATE).

## How to read this

- ID: `CHAT-<area>-<n>`. Numbers are stable. Add new items at the end of an area.
- Priority: must (v1 ships without it only by an owner decision), should (v1 target), could (later or if cheap).
- Every requirement is one testable sentence.
- Sources:
  - `existing`: the current requirements list (goal and interaction).
  - `W1-n`: sweep 1, product and competitor sweep (Claude, ChatGPT, Gemini, Open WebUI, Claude Code).
  - `W2-n`: sweep 2, protocols and HCI sweep (AG-UI, MCP spec, Steyer, NN/g, HAX, PAIR).
  - `W3-Rn`: sweep 3, trading domain and regulation sweep (PRODUCT.md, principles, ESMA, EU AI Act, OWASP).
  - `W4-n`: sweep 4, engineering and operations sweep (Ollama runtime, transport, security, privacy, tests).
  - `RS x`: research.md section. `CM`: code-map.md. `derived`: follows from other items here, added in this merge.
  - `critic`: completeness critique of 2026-12-06 (trading moments, replay side effects, screen states, devices, testable numbers).
  - `VR`: intent review of 2026-12-06 (WCAG 2.2, the anti-pattern catalog, AI dark patterns, ESMA). No web research or app testing was done in that pass.
  - `MS`: model-switch review of 2026-12-06 (model eval and Ollama incident: loads of 7.6 to 22 s, an Ollama restart at low RAM that ran on the processor only, a server left running after the scheduled task stopped). `fortify`, `journey`, `articulate` and `impeccable` mark rows from the state, flow, copy and interface passes of that review.
  - `CM-settings`: `src/stonks/assistant/settings.py` as checked: draft_ttl_minutes=1440, price_band=0.05, max_order_notional=5000 and max_day_notional=20000 with no currency, timeout_seconds=120, max_steps=8, max_tokens=1024.
- Priority `goal` marks a retired row kept only so its ID stays stable. It is not counted.
- "Owner to confirm" marks a default chosen here that the owner may overturn (the owner's answers are in [decisions.md](decisions.md)).
- "Note:" lines record a conflict and how it was resolved.

Goal (was CHAT-CONV-1): the chat is an agentic assistant in the style of the Claude and ChatGPT apps: one transcript, one composer, tool steps shown inline, answers streamed.

Bar for every item: never crash, never stall, never place an order, never nudge toward a trade, phone first, local model only.

## 1. Conversation and composer (CONV)

| ID | Requirement | Priority | Source |
|---|---|---|---|
| CHAT-CONV-1 | Retired as a numbered requirement: it is now the goal statement at the top. Its testable parts are CHAT-CONV-2, CHAT-CONV-3, CHAT-STREAM-1 and CHAT-TOOL-1. | goal | existing, critic |
| CHAT-CONV-2 | On desktop, Enter sends and Shift+Enter inserts a newline. | must | existing |
| CHAT-CONV-3 | The Send button turns into Stop while a turn runs and back into Send when the turn ends. | must | existing |
| CHAT-CONV-4 | Each chat keeps its own unsent draft text and attachment chips across chat switches and page reloads. | must | existing |
| CHAT-CONV-5 | Pasting or dropping files on the composer adds each file as a removable chip with name, size and a thumbnail for images. | must | existing, RS 2.7 |
| CHAT-CONV-6 | The composer shows a character counter once the text passes 80% of the 8000-character limit, and pasted text over the limit becomes a text attachment chip instead of failing. | must | existing, W1-12, CM (MessageCreate 8000); built: `web/src/app/pages/assistant/chat/send-reason.ts`, `web/src/app/pages/assistant/chat/composer.ts` (a paste over the limit becomes a text chip), `web/src/app/pages/assistant/attachments/attachment-store.ts`; tests `web/src/app/pages/assistant/chat/send-reason.spec.ts`, `web/src/app/pages/assistant/chat/composer.spec.ts`, `web/src/app/pages/assistant/attachments/attachment-store.spec.ts` |
| CHAT-CONV-7 | The first screen of every new conversation states once, in one line, that this is an AI assistant on a local model that can be wrong, gives no financial advice and never places orders, with the exact copy kept in the copy deck. | must | existing, W3-R37 (EU AI Act Art. 50, ESMA para 9), W2-25, critic (split, repeat rule is CHAT-CONV-25); built: `web/src/app/pages/assistant/shell/empty-chat.ts` with the copy row C-NOTICE-1 in `web/src/app/pages/assistant/shell/copy.ts`; tests `web/src/app/pages/assistant/shell/empty-chat.spec.ts`, `web/src/app/pages/assistant/assistant.page.spec.ts` |
| CHAT-CONV-8 | A short line near the composer asks the user to check numbers before acting. | should | existing, W2-25 (NN/g, HAX G1 and G2); built: the copy row C-NOTICE-2 sits in the empty chat right above the composer (`web/src/app/pages/assistant/shell/empty-chat.ts`), moved there from under every message box by review finding F16; tests `web/src/app/pages/assistant/shell/empty-chat.spec.ts`, `web/src/app/pages/assistant/chat/chat-view.spec.ts` |
| CHAT-CONV-9 | An empty chat shows 3 to 4 starter prompts built from the user's state and limited to what the role and research-only mode allow, a drawdown or alert starter is phrased as a question about cause ("What drove the drawdown in Growth?"), and no starter proposes buying, selling or drafting. | must | existing, W1-38, W2-26, VR (AI dark patterns, ESMA paras 19-20); built: `src/stonks/app/assistant_starters.py` (from open halts, fired alerts, portfolios, watchlists and follows, cause questions first, a trade nudge dropped, no approvals starter for a viewer), `src/stonks/app/assistant_chat.py`, `web/src/app/pages/assistant/shell/empty-chat.ts` (template and values, so Greek works); tests `tests/integration/app/multiuser/test_assistant_chat_conv.py`, `web/src/app/pages/assistant/shell/empty-chat.spec.ts` |
| CHAT-CONV-10 | A per-chat Thinking on/off switch in the composer is sent with every model call, and each turn records the mode it ran in. | must | existing, W1-2, W2-10, W4-11; built: `src/stonks/assistant/chat_loop.py` sends think on every model call, `src/stonks/assistant/chat_store.py` keeps thinking on each turn, `web/src/app/pages/assistant/chat/composer.ts`; tests `tests/unit/assistant/test_thinking_rules.py`, `web/src/app/pages/assistant/chat/chat-session.spec.ts`, `web/src/app/pages/assistant/chat/composer.spec.ts` |
| CHAT-CONV-11 | Typing @ opens a picker of the user's tickers, portfolios, strategies, watchlists, universes, lab runs and saved screens, and the pick becomes a typed chip sent as a resource reference that the server resolves with an owner check. | should | existing, W1-17, W2-18 (MCP resources); built: picker `web/src/app/pages/assistant/chat/mention-picker.ts` and `web/src/app/pages/assistant/chat/composer.ts`, lookup and owner-checked resolution on send in `src/stonks/app/assistant_chat_more.py` (another person's thing stays a gone chip and never reaches the model), the resolved chips go to the model in `src/stonks/assistant/chat_loop.py`; tests `tests/integration/app/multiuser/test_assistant_chat_conv.py`, `tests/integration/app/multiuser/test_assistant_chat_admin.py` |
| CHAT-CONV-12 | A ticker chip from @ counts as a resolver result, so draft_order accepts it without a separate search call. | should | partial, W1-17, CM (loop.py L500-515); ticker chips are now checked on the server and kept on the message with their label (`src/stonks/app/assistant_chat_more.py`). Gap: the agentic chat loop (`src/stonks/assistant/chat_loop.py`) has no resolver rule for draft_order yet, only the older loop has one, so the chip can count as a resolver result only once CHAT-SAFE-4 adds that rule |
| CHAT-CONV-13 | The assistant opens as a side sheet from any instrument, portfolio, strategy or lab-run page with that entity attached as a removable context chip. | should | W1-18, RS S2; not built: no page opens the assistant as a side sheet yet. The @ context chips it would use exist (CHAT-CONV-11) |
| CHAT-CONV-14 | A "+" Tools menu in the composer lists the tool categories with a plain description and a per-chat toggle each, and shows which are on. | should | existing, W1-19, CM (tool_categories_json); built: the + menu `web/src/app/pages/assistant/attachments/attach-menu.ts` opens `web/src/app/pages/assistant/shell/tools-sheet.ts` (each category with its description and a per-chat switch, saved with the chat); tests `web/src/app/pages/assistant/shell/sheets.spec.ts`, `web/src/app/api/assistant.service.spec.ts` |
| CHAT-CONV-15 | A per-chat model picker lists only installed local models with capability badges (tools, vision, thinking), warns when an attached image meets a model without vision, and records the model on each turn. | should | existing, W1-20, W2-23; built: `web/src/app/pages/assistant/chat/model-picker.ts` (Tools, Images and Thinking badges, the no-images warning), model on each turn in `src/stonks/assistant/chat_store.py`; a model that is not installed shows disabled as "Not installed" per CHAT-MODEL-14; tests `web/src/app/pages/assistant/chat/model-picker.spec.ts`, `tests/integration/app/multiuser/test_model_switch_api.py` |
| CHAT-CONV-16 | A conversation can be pinned to one portfolio, shown as a chip with its PAPER or LIVE stamp, every tool call that takes a portfolio id defaults to it, and a switch mid-chat is written into the transcript. | must | existing, W3-R28; built: `src/stonks/app/assistant_chat.py` (only your own portfolio can be pinned, the chip gets its name and PAPER or LIVE stamp, a switch is kept as a notice on the last answer and sent live, the model is told the pin), `src/stonks/assistant/chat_loop.py` (a tool that takes portfolio_id and got none gets the pinned one), chip in `web/src/app/pages/assistant/shell/header-chips.ts`; tests `tests/integration/app/multiuser/test_assistant_chat_conv.py` |
| CHAT-CONV-17 | After an answer, up to 3 follow-up chips appear, one of them a checking prompt such as "Show the data behind this", a tap puts the text in the composer without sending, a chip shown and not tapped before the next send is not offered again in that conversation, and no chip proposes buying, selling or drafting an order. | could | W1-37, W2-26, critic, VR (ESMA paras 19-20); not built: no follow-up chips after an answer yet |
| CHAT-CONV-18 | Selecting text in an answer offers "Ask about this", which puts a quoted reference into the composer. | could | W2-27 |
| CHAT-CONV-19 | The user's message appears in the transcript within 100 ms of send, and if the send fails the bubble is marked "Not sent" with Retry and Edit while its text and attachments are kept. | must | VR (failed-send state, data loss) |
| CHAT-CONV-20 | A new chat is stored only on its first send, so opening an empty chat and leaving it adds nothing to the list. | should | VR (Claude and ChatGPT behaviour) |
| CHAT-CONV-21 | Switching chats restores each chat's scroll position, and opening a chat with an unread finished answer scrolls to the start of that answer. | should | VR |
| CHAT-CONV-22 | Send is disabled only with a visible reason beside it (empty message, uploads running, over the limit, device offline, model offline, usage cap, envelope frozen, another chat running), and the reason is also the button's accessible description. | must | VR (WCAG 4.1.2, error prevention) |
| CHAT-CONV-23 | The chat header shows the active skill, pinned portfolio, model and Thinking state as chips, and each can be switched or removed in one tap. | should | VR (hidden influence on the answer) |
| CHAT-CONV-24 | While the device is offline the composer stays usable, a sent message is held as "Waiting for connection" with Cancel and sent once with its client message id (CHAT-FAIL-7) if the connection returns within 5 minutes, and a message held longer goes back to the composer as unsent text. | should | VR, critic (offline state) |
| CHAT-CONV-25 | Later replies repeat the disclaimer only when they hold a draft or a buy or sell view, and eval cases check both directions. | must | W3-R37, critic (split from CHAT-CONV-7) |

Note on CHAT-CONV-15: sweep 4 (W4-15) says the 10 GB GPU must never hold two models. The picker stays, but a pick that forces an unload says so ("Switching models takes about N s") and an admin can lock chats to the server default. See CHAT-PERF-8.

Note on CHAT-CONV-17: W2 rated it should, W1 could. It is could because every follow-up set costs an extra model call on the shared GPU. Owner to confirm.

Note on CHAT-CONV-24 and CHAT-PHONE-17: VR asked to send held messages when the connection returns, critic asked never to send while offline. Resolved: a held message sends once on return within 5 minutes, after that it goes back to the composer, so an old question never runs against a changed market.

Note on CHAT-CONV-7 and CHAT-CONV-25: the old CHAT-CONV-7 mixed a copy test with a repeat rule. It is split, and CHAT-CONV-7 keeps its ID for the first-screen line.

## 2. Queue, edit and branching (QUEUE)

| ID | Requirement | Priority | Source |
|---|---|---|---|
| CHAT-QUEUE-1 | A message sent while a turn streams joins a visible queue under the transcript and starts when the running turn ends. Messages sent in quick succession reach the server one at a time, so they run in the order typed. | must | existing, ACHAT-E2E-31; built: `web/src/app/pages/assistant/chat/chat-session.ts` |
| CHAT-QUEUE-2 | A queued message can be edited or removed before it starts, and an edit opened before the server confirms the row stays open with its text, and one saved before then reaches the server once it has the row. A row keeps its place when the server confirms it, so Edit and Remove act on the row they sit on. | must | existing, ACHAT-E2E-30; built: `web/src/app/pages/assistant/chat/queue-panel.ts` |
| CHAT-QUEUE-3 | With a queue present, the first Escape removes the queued messages and puts their text back in the composer, and a second Escape stops the running turn. | must | existing |
| CHAT-QUEUE-4 | Stop keeps the partial answer, labels it "Stopped" and offers Retry. | must | existing, RS U1 |
| CHAT-QUEUE-5 | Clicking a sent user message, or pressing Up in an empty composer, opens that message for editing. | must | existing |
| CHAT-QUEUE-6 | Sending an edited message re-runs the conversation from that point as a new branch, the message shows "1/2" style navigation, and switching branches swaps every message after it. | must | existing |
| CHAT-QUEUE-7 | Escape during an edit cancels it and restores the original message. | must | existing |
| CHAT-QUEUE-8 | Each stored message records its parent, and the history sent to the model holds only the messages on the active branch. | must | derived from CHAT-QUEUE-6, CM (assistant_messages has no parent column) |
| CHAT-QUEUE-9 | Sending a new message never discards a pending draft: the draft stays pending in Approvals until it expires, and its card keeps Discard. | must | W2-4, VR (asymmetric friction on a trade), CM (loop.py L146-149 MOVED_ON must change); Owner CHAT1: stays in Approvals until it expires (2026-12-06) |
| CHAT-QUEUE-10 | "Branch in new chat" on any message copies the conversation up to that message into a new chat with a link back to the source. | should | W1-21 |
| CHAT-QUEUE-11 | Queued messages are stored on the server per conversation, keyed by client message id (CHAT-FAIL-7), so they survive a reload, are never sent twice, and every tab and device on that chat sees the same queue. | should | derived from CHAT-FAIL-4 and CHAT-FAIL-7, critic |
| CHAT-QUEUE-12 | Editing, regenerating or branching never re-runs a write from the old branch: writes that already happened (drafts, alerts, lab runs) stay listed on the old branch with their real status, and the new branch shows "N actions from the earlier version still stand". | must | critic (side effects on replay) |
| CHAT-QUEUE-13 | Editing or regenerating a turn that drafted an order asks "Withdraw the drafted order and regenerate?", a confirm withdraws the earlier draft on the server and its card reads "Replaced by version N", the earlier version stays readable, and one turn never has two pending drafts. | must | critic, VR (hidden duplicate draft) |
| CHAT-QUEUE-14 | A message sent while the user's turn in another chat is running joins this chat's queue as "Waiting for your other chat" with a link to that chat, and the user never sees the 409 from CHAT-FAIL-9. | must | VR (cross-chat state) |
| CHAT-QUEUE-15 | Editing and branch switching are disabled while a turn streams in that chat, with the reason shown. | should | VR |
| CHAT-QUEUE-16 | With an empty queue and focus in the composer or transcript, Escape stops the running turn, and an open sheet, menu or dialog takes Escape first. | must | VR (Claude app behaviour, precedence was unstated) |
| CHAT-QUEUE-17 | Send now (`deliver: steer`) adds the message and every queued one to the running turn at its next step boundary, before its next model call, echoed as user messages; a turn writing its final answer with no tool pending stops and a new turn starts with them, with the queue not held. | must | Live events spec 2026-12-08 (Claude Code parity); built: `src/stonks/assistant/runtime/runner.py`, `src/stonks/app/assistant_chat.py`, `tests/unit/assistant/test_live_events.py`, `tests/integration/app/multiuser/test_assistant_chat_api.py` |
| CHAT-QUEUE-18 | Esc stops a running turn and keeps queued messages, which are sent next. | must | Live events spec 2026-12-08 (Claude Code parity); built: `web/src/app/pages/assistant/chat/composer-keys.ts`, `web/src/app/pages/assistant/chat/composer.ts` |
| CHAT-QUEUE-19 | Up in an empty composer takes every queued message back into it. | should | Live events spec 2026-12-08 (Claude Code parity); built: `web/src/app/pages/assistant/chat/composer-keys.ts`, `web/src/app/pages/assistant/chat/chat-session.ts` |

Note on CHAT-QUEUE-9: built (2026-12-07). A new message never touches order drafts; the draft stays pending in Approvals and its card keeps Discard. Evidence: `tests/integration/app/multiuser/test_assistant_suggested_orders.py::test_a_new_message_never_discards_a_pending_draft`.

Note on CHAT-QUEUE-9: the old loop.py MOVED_ON path only answered an unconfirmed tool call in the deprecated `legacy-messages` route, which the console no longer uses. In the chat a message sent while a card is open waits in the queue (it never answers the card), and a draft that exists stays pending in Approvals until it expires. The owner confirmed this (CHAT1).

Note on CHAT-QUEUE-13: critic asked for a confirm and an expiry, VR for an automatic withdrawal marked "Replaced by version N". Merged: confirm first, then withdraw on the server with the marker.

Note on CHAT-QUEUE-11: the queue moved from the client to the server, because surviving a reload, stopping double sends and showing it on a second device all need server state.

## 3. Messages and actions (MSG)

| ID | Requirement | Priority | Source |
|---|---|---|---|
| CHAT-MSG-1 | Answers render markdown: headings, lists, tables, links, inline code and fenced code with syntax highlighting. | must | existing, CM gap 1 |
| CHAT-MSG-2 | Every message has a Copy action, and every code block has its own Copy button. | must | existing |
| CHAT-MSG-3 | Copy on an answer offers Markdown and plain text. | should | W1-26 |
| CHAT-MSG-4 | A code block shows its language label, renders as plain text first and gains colour once highlighted, keeps Copy disabled until its fence closes, and scrolls sideways inside the block. | should | RS 2.3, RS L9 |
| CHAT-MSG-5 | Regenerate creates a new version of the answer, keeps the old ones, and shows "2/3" style navigation between them. | must | existing |
| CHAT-MSG-6 | Thumbs up and down on an answer take an optional note and are stored for the eval set. | must | existing |
| CHAT-MSG-7 | Every message shows a timestamp in the user's time zone, with the full date on hover or tap. | must | existing |
| CHAT-MSG-8 | A sent user message over 12 lines collapses with "Show more". | should | W1-34 |
| CHAT-MSG-9 | Regenerate can pick another installed model for that one version. | could | W2-23 (NN/g) |
| CHAT-MSG-10 | "Save to journal" stores an answer with its sources and as-of time as a journal note on the related ticker or playbook. | could | W1-43 |
| CHAT-MSG-11 | Read aloud speaks an answer through browser speech synthesis, skips code blocks and tables, and can be stopped. | could | W1-47 |
| CHAT-MSG-12 | The automatic title and any model-written label are shown as plain text, never as markdown or HTML, and are capped at 80 characters. | must | critic (injection through titles) |
| CHAT-MSG-13 | Copying a table copies tab-separated values with unformatted numbers, and a CSV export escapes cells that start with =, +, - or @. | should | critic (OWASP CSV injection) |
| CHAT-MSG-14 | Copy changes its label to "Copied" for 2 s, and the status region announces it. | should | VR (WCAG 4.1.3) |
| CHAT-MSG-15 | Each message has a link that opens the chat scrolled to that message. | could | VR |

The drafted order ticket (existing) is CHAT-GENUI-1.

## 4. Streaming and status (STREAM)

| ID | Requirement | Priority | Source |
|---|---|---|---|
| CHAT-STREAM-1 | Streamed text is written to the DOM at most once per animation frame, and cumulative layout shift during a streamed 5 KB answer stays at or below 0.02 in the e2e trace. | must | existing, RS U1, critic |
| CHAT-STREAM-2 | The transcript follows new text only while the reader is within about 60 px of the bottom. Only the reader's own scroll up (within a second of their wheel, touch, key or pointer press) stops the follow, so text that grows before the page's own scroll lands, or an answer redrawn at the end of a turn, never leaves the reader behind. | must | existing, RS U1; polish 2026-12-09: `web/src/app/pages/assistant/chat/follow-scroll.ts` |
| CHAT-STREAM-3 | A "Jump to latest" pill appears while the reader is scrolled up during a turn and scrolls to the end when tapped. | must | existing |
| CHAT-STREAM-4 | From send until the final event, the status line is never empty for more than 500 ms. | must | existing, critic |
| CHAT-STREAM-5 | Under prefers-reduced-motion, text appears without animation and the caret does not blink. | must | existing, RS L9 |
| CHAT-STREAM-6 | The status line tells apart "Starting the model" (with the usual load time when known, "slower than usual" past it, and shown from the status check before any turn event), "Waiting for the model, N ahead", "Thinking", "Running tool: <label>" and "Writing", each with an elapsed timer. | must | W1-5, W2-22, W4-5, W1-6 |
| CHAT-STREAM-7 | Reasoning streams into a collapsed "Thinking (N s)" block above the answer, an inline `<think>` section is moved into the same block, reasoning never appears in the answer text, and it is never sent back to the model in later turns. | must | W1-1, W2-10, W4-11, CM (model.py L281-290) |
| CHAT-STREAM-8 | When the model stops with finish_reason "length", the answer shows "Cut off at the length limit" with Continue, which resumes the same answer. | must | W1-3, W2-7, W4-12 |
| CHAT-STREAM-9 | When all tokens went to reasoning and the answer is empty, the reply says "The model ran out of room before answering" with Retry, and a blank bubble never appears. | must | W1-3, W3-R5, W4-12 |
| CHAT-STREAM-10 | Multi-step turns emit step start and finish events, the status line reads "Step 3 of up to 8: reading prices for AAPL", and the steps fold into a timeline when the answer arrives. | should | W2-9 (AG-UI STEP events, Steyer) |
| CHAT-STREAM-11 | A turn that reaches max_steps says how many tool steps ran, summarises what it found, and offers "Keep going", which starts a new run with the same context. | should | W2-8, W3-R44 |
| CHAT-STREAM-12 | Streaming markdown re-renders only the last open block, keeps closed blocks memoized, and heals unclosed emphasis, links and code fences in the open tail. | must | RS 2.3 (marked, remend), W1-35 |
| CHAT-STREAM-13 | The caret shows only on the last assistant message while it streams and is aria-hidden. | should | RS L9, RS U1 |
| CHAT-STREAM-14 | The SSE stream uses the AG-UI event vocabulary through one encoder in the API layer, versioned so the current console keeps working during the switch, and the assistant package stays vendor neutral. | should | RS 2.1, CLAUDE.md seams |
| CHAT-STREAM-15 | After the text ends the answer shows "Checking numbers" until the grounding markers appear, and if the check does not finish within 2 s the answer is marked "Numbers not checked". | must | VR (unmarked numbers between stream end and markers) |
| CHAT-STREAM-16 | An accepted send starts the run on the page at once, before its first stream event, so the status line and Stop show even while the stream is slow to deliver; a model load never reads as "Still waiting for the first word"; when the stream ends while the turn runs, the page reads the stored chat, so a saved reply shows without a reload. | must | Incident 2026-12-08 (no feedback at all between send and the first token; the reply was stored after 21 s but not shown); built: `web/src/app/pages/assistant/chat/chat-state.ts`, `web/src/app/pages/assistant/chat/chat-session.ts`, `web/src/app/pages/assistant/chat/status-line.ts`, `web/src/app/pages/assistant/chat/chat-state.spec.ts`, `web/src/app/pages/assistant/chat/chat-session.spec.ts`, `web/src/app/pages/assistant/chat/status-line.spec.ts` |
| CHAT-STREAM-17 | The chat event stream reaches the page directly, never through the service worker's caches, and while the page shows a run as waiting or streaming with no stream event for 5 s it reads the stored chat again (then after 10, 20 and every 30 s), so a finished or failed reply and the chat's title show even when the stream is lost. | must | Incident 2026-12-08 21:03 (New chat, "TEST", reply stored at 21:03:45, the console kept "Still waiting for the first word" and the list kept "New chat": the ngsw "assistant-chats" data group matched `/events` and its freshness strategy held the response until `cache.put` read a body that never ends), P49; built: `web/src/app/api/assistant-stream.ts`, `web/src/app/pages/assistant/chat/chat-session.ts`, `web/src/app/api/assistant-stream.spec.ts`, `web/src/app/pages/assistant/chat/chat-session.spec.ts` |
| CHAT-STREAM-18 | The status phase follows what really arrives: `thinking` on the first reasoning delta and `writing` on the first text delta of each model call, never chosen up front from the Thinking switch; `queued` while the call waits for its first byte. | must | Live events spec 2026-12-08 (Claude Code parity); built: `src/stonks/assistant/chat_loop.py`, `tests/unit/assistant/test_live_events.py` |
| CHAT-STREAM-19 | During a model call a `stonks.usage` event goes out at most once a second with an estimate (characters / 4, `estimated: true`), then once with the model's exact counts (`estimated: false`) and the context share; RUN_FINISHED and RUN_ERROR carry the turn's usage (tokens, rate, load, elapsed, model calls, tool time). | must | Live events spec 2026-12-08 (Claude Code parity); built: `src/stonks/assistant/chat_loop.py`, `src/stonks/assistant/runtime/runner.py`, `src/stonks/assistant/agui.py`, `tests/unit/assistant/test_live_events.py` |
| CHAT-STREAM-20 | Stop answers 202 at once with the turn id and whether it is stopping, after a `stonks.stop_ack` (with whether a change still runs) and a `stopping` or `finishing_write` status are on the stream; the run's RUN_FINISHED with ending `stopped` still ends it. | must | Live events spec 2026-12-08 (Claude Code parity); built: `src/stonks/assistant/runtime/runner.py`, `src/stonks/api/routers/assistant_chat.py`, `tests/unit/assistant/test_live_events.py`, `tests/integration/app/multiuser/test_assistant_chat_api.py` |
| CHAT-STREAM-21 | The conversation's `runningTurn` carries `startSeq`, the last status and the last usage, read with `lastSeq` in one transaction, so a reattaching page replays from `startSeq - 1` to rebuild partial thinking and text and never loses a RUN_FINISHED. | must | Live events spec 2026-12-08 (Claude Code parity); built: `src/stonks/assistant/chat_store.py`, `src/stonks/app/assistant_chat.py`, `tests/unit/assistant/test_live_events.py`, `tests/integration/app/multiuser/test_assistant_chat_api.py` |
| CHAT-STREAM-22 | While a run shows and no frame (heartbeats included) came for 20 s, the status line adds "Checking the server" and the page reads the stored chat; with no frame for 35 s it reconnects from the last event id. | must | Live events spec 2026-12-08 (Claude Code parity), P49; built: `web/src/app/pages/assistant/chat/chat-session.ts`, `web/src/app/pages/assistant/chat/status-line.ts`, `web/src/app/pages/assistant/chat/chat-session-live.spec.ts` |
| CHAT-STREAM-23 | A clean server close of the event stream is told apart from a network failure, so a normal close never reads as reconnecting. | should | Live events spec 2026-12-08 (Claude Code parity); built: `web/src/app/api/assistant-stream.ts`, `web/src/app/api/assistant-stream.spec.ts` |
| CHAT-STREAM-24 | When the first byte has not come after 1.5 s and the model server says the model is not in memory, the status reads `loading_model` with the model's name. | should | Live events spec 2026-12-08 (Claude Code parity); built: `src/stonks/assistant/chat_loop.py`, `src/stonks/assistant/ollama.py`, `tests/unit/assistant/test_live_events.py` |

## 5. Tools and agent steps (TOOL)

| ID | Requirement | Priority | Source |
|---|---|---|---|
| CHAT-TOOL-1 | Each tool call renders as a card with a friendly label from the tool catalog, a status (running, done, failed, declined, not run), its duration and the guard's plain reason when refused, collapsed by default, except that a card for a call that changed data never collapses below its one-line change summary (CHAT-TOOL-15). | must | existing, RS 2.4, VR (hidden actions) |
| CHAT-TOOL-2 | A running tool card has a Stop control that stops the turn through the server stop route (CHAT-FAIL-5). | must | existing |
| CHAT-TOOL-3 | A card's Details section shows arguments and result pretty-printed, and raw JSON appears only there. | should | RS 2.4, W1-27 |
| CHAT-TOOL-4 | When a result passed max_tool_result_chars, the card says "Trimmed: the model saw the first 8,000 characters" and the full result stays viewable. | should | W2-17, CM (settings.py) |
| CHAT-TOOL-5 | Each card shows a "reads" or "changes data" badge from the tool's annotations. | should | W2-15 |
| CHAT-TOOL-6 | When the model needs input it cannot guess (several resolver matches, a missing quantity, a choice of portfolio), it raises a structured question rendered as chips or a small flat form with Accept, Decline and Cancel, with the waiting limit in CHAT-TOOL-22. | should | W2-12 (MCP elicitation, AG-UI responseSchema), W3-R29, critic |
| CHAT-TOOL-7 | With more than one portfolio and an ambiguous question, the assistant asks which portfolio with chips instead of guessing. | should | W3-R29 (OWASP LLM06) |
| CHAT-TOOL-8 | A structured question never asks for a secret, password or 2FA code. | must | W2-12 (MCP elicitation MUST NOT) |
| CHAT-TOOL-9 | A research write that runs without asking (RESEARCH_WRITES) shows "Done, Undo" on its card when an inverse exists. | should | W2-14 (HAX G9) |
| CHAT-TOOL-10 | Every object the assistant creates shows "Created by assistant" on its home page with a link back to the conversation. | should | W2-14 |
| CHAT-TOOL-11 | Tool arguments that are invalid JSON, fail the schema or name a tool that was not offered get one tool error message per call and the turn goes on. | must | W4-10 |
| CHAT-TOOL-12 | The same tool with the same arguments three times in one turn ends the turn as loop_detected with a plain summary of what was found, not an error. | must | W4-10, W3-R44 |
| CHAT-TOOL-13 | Tool-call markup inside answer text (`<tool_call>`, `<function=`, a Gemma tool block) is never shown raw: the server parses it into a real call or retries once with a correction message. | must | W4-9 (ollama issue 14745) |
| CHAT-TOOL-14 | For multi-step requests the assistant shows a live task list (planned, running, done) above the tool cards. | could | W1-42 |
| CHAT-TOOL-15 | A card for a call that changed data stays visible as one line naming the change ("Created watchlist Semis"), and an answer whose turn changed data ends with a "Changes in this turn" list that links to each change. | must | VR (hidden actions) |
| CHAT-TOOL-16 | The Tools menu lists the writes that run without asking (RESEARCH_WRITES), and a per-chat "Ask before any change" switch makes every write wait for Confirm. | must | VR (hidden actions) |
| CHAT-TOOL-17 | When a tool failed, timed out or was declined, the answer opens with one line naming what could not be checked ("Not checked: prices, timed out"), never presents the partial result as complete, and shows no number from that tool as verified. | must | critic, VR (partial state, over-trust) |
| CHAT-TOOL-18 | A tool that spends vendor API budget (ensure data, ingest, fundamentals) shows the estimated EODHD call cost and today's remaining budget before it runs and needs a Confirm. | must | critic, CLAUDE.md known limits (EODHD 402) |
| CHAT-TOOL-19 | A lab run or sweep started from chat goes through the normal job queue and worker limits, and when the queue is full it is refused as "Queued behind N jobs" instead of starting another heavy process. | must | critic (heavy process caps) |
| CHAT-TOOL-20 | A running lab job card has a Cancel action that cancels the job through its normal route, and stopping the chat turn does not cancel a job that is already running. | should | critic |
| CHAT-TOOL-21 | Ticker resolution that matches several listings (another exchange, a share class, an ADR) always asks through CHAT-TOOL-6 and never picks by vendor order. | must | critic (data risk) |
| CHAT-TOOL-22 | A turn waiting for a structured answer releases the model and ends as awaiting_input after 10 minutes, answering later resumes it as a new run with the same context, and the wait does not count toward the turn deadline. | must | critic (unbounded wait holds the user's turn slot and the GPU) |
| CHAT-TOOL-23 | TOOL_CALL_START goes out as soon as the model's stream names a call (native Ollama), before the call's done line; ARGS and END follow when the call is complete. | must | Live events spec 2026-12-08 (Claude Code parity); built: `src/stonks/assistant/model.py`, `src/stonks/assistant/ollama.py`, `src/stonks/assistant/chat_loop.py`, `tests/unit/assistant/test_live_events.py` |
| CHAT-TOOL-24 | A running tool row carries its start time, a plain arguments summary of at most 80 characters and its place in the step; a finished one carries a result summary; the status line reads the tool's verb and arguments. Summaries come from one module per tool, discovered, with defaults for the rest. | must | Live events spec 2026-12-08 (Claude Code parity); built: `src/stonks/assistant/tool_summaries/__init__.py`, `src/stonks/assistant/catalog.py`, `src/stonks/assistant/chat_loop.py`, `tests/unit/assistant/test_live_events.py` |
| CHAT-TOOL-25 | A tool that waits on a job reports the job's progress as `stonks.tool_progress`, at most once a second. | should | Live events spec 2026-12-08 (Claude Code parity); built: `src/stonks/assistant/tools.py`, `src/stonks/assistant/chat_loop.py`, `tests/unit/assistant/test_live_events.py` |
| CHAT-TOOL-26 | Tool groups in the turn the person watched do not fold when it ends; they fold when the next turn starts, never while focus is inside. | should | Live events spec 2026-12-08 (Claude Code parity); built: `web/src/app/pages/assistant/chat/tools/tool-group.ts`, `web/src/app/pages/assistant/chat/tools/tool-row.spec.ts` |
| CHAT-TOOL-27 | A finished tool shows a neutral check, never the gain colour. | should | Live events spec 2026-12-08 (Claude Code parity); built: `web/src/app/pages/assistant/chat/tools/tool-row.ts`, `web/src/app/pages/assistant/chat/tools/tool-row.spec.ts` |
| CHAT-TOOL-28 | Exactly one Stop control is on the page during a run: the composer's. | must | Live events spec 2026-12-08 (Claude Code parity); built: `web/src/app/pages/assistant/chat/status-line.ts`, `web/src/app/pages/assistant/chat/tools/tool-row.ts`, `web/src/app/pages/assistant/chat/chat-view.spec.ts` |
| CHAT-TOOL-29 | For a task of three or more steps the model keeps a plan with `update_plan`; it goes out as `stonks.plan` (the whole list each time, one step active), is kept on the message, and never shows as a tool row. | should | Live events spec 2026-12-08 (Claude Code parity); built: `src/stonks/assistant/catalog.py`, `src/stonks/assistant/chat_loop.py`, `src/stonks/app/assistant_chat_build.py`, `tests/unit/assistant/test_live_events.py` |
| CHAT-TOOL-30 | A failed tool row gives the reason in words: the internal tool name and the HTTP status code are left out ("Not found: you have no portfolio yet"). | should | Chat polish 2026-12-09; built: `src/stonks/assistant/tools.py`, `tests/unit/assistant/test_tool_errors.py` |
| CHAT-TOOL-31 | find_tools finds a tool by its own name (underscores count as spaces) and says for each match whether its category is on and whether the chat offers it now; a call to a tool the chat does not offer is refused with the reason and what turns it on (the category to enable, the order tools setting, research only, or the account's tool groups). | must | cnv_a556 2026-12-12; built: `src/stonks/assistant/catalog.py`, `src/stonks/assistant/chat_loop.py`, `tests/unit/assistant/test_honesty.py`, `tests/unit/assistant/test_honesty_loop.py`, `tests/integration/app/multiuser/test_assistant_lab_tools.py` |
| CHAT-TOOL-32 | A write call with arguments its tool does not take is refused with the tool's real argument names before any confirm card is shown. | must | cnv_a556 2026-12-12 (start_research with budget and strategy_draft_id); built: `src/stonks/assistant/chat_loop.py`, `tests/integration/app/multiuser/test_assistant_lab_tools.py` |
| CHAT-TOOL-33 | Asked to improve a Python class strategy, the assistant tunes that class with run_lab or run_sweep and never rewrites it as a rule draft: the system prompt says so, and a get_strategy result for a class strategy carries a hint naming its class_path. | should | cnv_a556 2026-12-12; built: `src/stonks/assistant/prompt.py`, `src/stonks/assistant/catalog.py`, `src/stonks/assistant/evals.py`, `tests/unit/assistant/test_honesty_loop.py` |

## 6. Generative UI and trading cards (GENUI)

| ID | Requirement | Priority | Source |
|---|---|---|---|
| CHAT-GENUI-1 | A drafted order appears in the stream as a ticket card whose only primary action is "Review in Approvals", which opens the Approvals page where the signed-in person approves with 2FA, and the chat never shows an Approve button. | must | existing, RS 2.4, VR (conflict with CHAT-GENUI-10) |
| CHAT-GENUI-2 | A server-owned widget catalog renders at least a price chart (with as-of and interval), a positions table, a lab or backtest result card, a P&L card and an order ticket card, each built from tool result data only and never from numbers the model wrote. | must | W3-R13, W1-27, W2-16, RS S5 |
| CHAT-GENUI-3 | A result with an unknown widget type falls back to readable markdown, and a card is never blank. | must | W2-16 |
| CHAT-GENUI-4 | Tabular results render as a table with a sticky first column and tabular figures, sortable on desktop. | should | W1-27 |
| CHAT-GENUI-5 | A widget built from a result over 20 rows (the [assistant] default) shows the first 20 and "showing 20 of 312", and the model is told the list is partial. | must | W3-R16, critic (default added) |
| CHAT-GENUI-6 | Every widget has an "Open in Stonks" link to the matching console page with the same parameters. | should | W3-R14 |
| CHAT-GENUI-7 | Every portfolio, draft, ticket and P&L widget carries a PAPER or LIVE text stamp taken from the broker mode in the tool result, and brass styling is used only for live. | must | W3-R17 (PRODUCT.md) |
| CHAT-GENUI-8 | The draft card shows instrument, side, quantity, limit and its distance from the last close, quote age, notional against max_order_notional and the remaining max_day_notional (with currency, CHAT-SAFE-23), the portfolio, the PAPER or LIVE stamp, the expiry as a clock time ("Expires 15:42") with no seconds countdown, pulsing or colour change, and the pre-trade risk rule result. | must | W3-R20, W2-5, VR (urgency fabrication) |
| CHAT-GENUI-9 | The draft card links to the tool results it came from and shows any failed check as a red line, not a tooltip. | should | W2-13 (HAX G11) |
| CHAT-GENUI-10 | After a draft expires, "Review in Approvals" turns into "Re-check price", which drafts again with a fresh quote and needs a new review, and the server refuses a stale approval. | should | W2-5 (AG-UI expiresAt), VR |
| CHAT-GENUI-11 | A draft from chat records the conversation and turn ids, Approvals shows "Drafted by the assistant" with a link back, and an expired or rejected draft updates its card in the chat. | must | W3-R21 (auth/policy.py L105, ESMA para 24) |
| CHAT-GENUI-12 | A lab run, sweep or research session started from chat shows a live progress card (trials done out of budget, best objective, elapsed time, ETA) fed by the jobs SSE, which keeps updating after the user leaves and returns. | must | W3-R23 |
| CHAT-GENUI-13 | A finished run card always shows the survival verdict, deflated Sharpe or PBO where computed and the trial count, never a bare Sharpe or return. | must | W3-R24 (principles section 1) |
| CHAT-GENUI-14 | The chat cannot register, promote or retire a strategy and instead offers a registry link that carries the run id. | should | W3-R25 |
| CHAT-GENUI-15 | "Alert me if AAPL drops below 180" yields a price-alert preview card (resolved instrument, level, direction, the user's enabled channels) that runs only after Confirm. | should | W3-R26 |
| CHAT-GENUI-16 | Widgets run no foreign code: the agent picks the widget type and data, and the console component renders it. | must | RS 2.4, RS S5 |
| CHAT-GENUI-17 | The assistant can create and edit a watchlist through a confirmable preview. | could | W3-R27 |
| CHAT-GENUI-18 | Discard on the draft card has the same size and weight as "Review in Approvals", and the card never gives buy and sell different colour weight. | must | VR (dark nudge) |
| CHAT-GENUI-19 | While the chat is open, the draft card shows the ticket's server status (pending, approved, rejected, expired, withdrawn, submitted, filled or cancelled) within 5 s of a change made on any device. | must | critic, VR (states after approval) |
| CHAT-GENUI-20 | Every chart widget has a "Show as table" toggle with the same data that screen readers can reach, and its accessible name states the instrument, interval, range and last value. | must | critic, VR (WCAG 1.1.1) |
| CHAT-GENUI-21 | Starting a lab run, sweep or research session from chat needs Confirm on a preview that shows the trial budget, the estimated duration and that the run shares the machine with the model. | should | VR (heavy job started without asking) |
| CHAT-GENUI-22 | Deleting a conversation that holds a pending draft asks whether to discard the draft too, and a kept draft's back-link in Approvals reads "Conversation deleted". | should | VR |
| CHAT-GENUI-23 | Charts in the chat use adjusted prices by default and say "adjusted" or "unadjusted" in their caption, and a draft limit is always compared with unadjusted last-trade prices. | must | critic (corporate actions) |
| CHAT-GENUI-24 | The draft card shows the instrument's currency and the portfolio's base currency, with the converted notional and the FX rate date when they differ. | must | critic, CM-settings (caps have no currency) |

Note on CHAT-GENUI-1 and CHAT-GENUI-10: they conflicted over whether approval can happen in chat. Resolved: never in chat. The card links to Approvals.

Note on CHAT-GENUI-21 and CHAT-TOOL-9: lab runs, sweeps and research sessions leave the run-without-asking group and need Confirm, because they are heavy jobs on the machine that hosts the model.

## 7. Skills (SKILL)

| ID | Requirement | Priority | Source |
|---|---|---|---|
| CHAT-SKILL-1 | Users can create, edit, save and pick their own skills. | must | existing |
| CHAT-SKILL-2 | A skill only narrows tools: the tools for a turn are the intersection of the skill's list, the offered catalog and the gate, and never a union. | must | existing, CM risks |
| CHAT-SKILL-3 | Built-in skills are available by default and are read only. | must | existing |
| CHAT-SKILL-4 | Built-in skills are discovered from a package folder, and user skills live in a per-user state table that no other user can read. | must | RS 2.5, CLAUDE.md registries, CM risks |
| CHAT-SKILL-5 | Skills use the Agent Skills shape (name slug of 1 to 64 characters, description up to 1024, markdown body, optional allowed-tools, metadata for owner and version) and import and export as SKILL.md text. | should | RS 2.5, RS P5 |
| CHAT-SKILL-6 | Only each skill's name and description go into the system prompt, the body loads when the skill is picked or loaded, and the body is capped at about 5000 tokens. | should | RS 2.5 |
| CHAT-SKILL-7 | Skill text is treated as untrusted: it cannot unlock order tools, lift research-only mode or change the envelope. | must | RS 2.5, CM risks |
| CHAT-SKILL-8 | Typing "/" at the start of the composer opens a skill menu with argument hints. | should | RS 2.5, W2-19 |
| CHAT-SKILL-9 | A built-in skill can declare fixed tool steps that code runs in order while the model writes only the summary, and the UI shows the steps as a checklist. | should | W2-11 (Steyer) |
| CHAT-SKILL-10 | Each skill is versioned, and editing a skill creates a new version. | should | derived from CHAT-OBS-2 |
| CHAT-SKILL-11 | Built-in skills are also published as MCP prompts with typed arguments for external `stonks mcp` clients. | could | W2-19 |
| CHAT-SKILL-12 | Deleting a skill that a conversation pins leaves the chat usable: the chip shows "Skill deleted", turns run with no skill, and the transcript says so. | must | critic, VR (stale reference) |
| CHAT-SKILL-13 | Saving a skill while another tab edits the same skill never overwrites silently, and the second save gets a conflict message with the newer version. | should | critic |
| CHAT-SKILL-14 | A skill can be run as a dry run from the editor, which shows the tools it would offer before it is saved. | could | critic |

Note on CHAT-SKILL-8 and CHAT-KEY-3: "/" outside a text field focuses the composer. Inside an empty composer it opens the skill menu. Both stay.

## 8. MCP and tools (MCP)

| ID | Requirement | Priority | Source |
|---|---|---|---|
| CHAT-MCP-1 | The Stonks MCP tools and built-in skills are available by default inside the safety envelope. | must | existing |
| CHAT-MCP-2 | One request carries at most about 20 tool schemas, with the rest reachable through categories or a tool-search meta tool, and a test measures the schema token cost of the default set. | must | W4-26, CM (catalog.py docstring) |
| CHAT-MCP-3 | The offered set is derived from MCP tool annotations (readOnlyHint, destructiveHint) and toolsets, while NEVER and the confirm rule still apply. | should | W2-15 |
| CHAT-MCP-4 | The safe reads that are never offered today (universes, screener, factors, calendars, news, options, health and similar) become reachable through categories. | should | CM (93 tools never offered) |
| CHAT-MCP-5 | Every newly offered write is reviewed for admin reach and stays in the confirm flow. | must | CM risks |
| CHAT-MCP-6 | The tool list for the UI and skill editor is cached, not rebuilt from 195 tools on every request. | should | CM risks |
| CHAT-MCP-7 | A read-only search_my_chats tool lets the assistant cite the same user's earlier conversations with links. | could | W1-41 |
| CHAT-MCP-8 | Changing a tool's annotations or adding a tool bumps the tool catalog version (CHAT-OBS-2) and invalidates the cached list (CHAT-MCP-6). | should | critic |

Note on CHAT-MCP-1 and CHAT-MCP-2: "loaded by default" means reachable by default, not all 195 schemas in every prompt. A 9B model picks tools badly from long lists.

## 9. Attachments (ATT)

| ID | Requirement | Priority | Source |
|---|---|---|---|
| CHAT-ATT-1 | Text, CSV and markdown files attach and reach the model as untrusted fenced text with a size cap and a truncation note. | must | existing, RS 2.6 |
| CHAT-ATT-2 | Images attach and reach vision-capable models. | must | existing |
| CHAT-ATT-3 | Video attaches and reaches the model as key frames plus a header with duration, resolution and frame timestamps. | must | existing |
| CHAT-ATT-4 | Video key frames are extracted in the browser (video plus canvas) and uploaded as images, so the server never decodes video. | must | W4-37, CM (no ffmpeg on this PC); built: `web/src/app/pages/assistant/attachments/video-frames.ts`, `web/src/app/pages/assistant/attachments/attachment-store.ts`, `src/stonks/assistant/attachments.py`, `web/src/app/pages/assistant/attachments/video-frames.spec.ts`, `web/src/app/pages/assistant/attachments/attachment-store.spec.ts`, `web/src/app/api/assistant-attachments.service.spec.ts` |
| CHAT-ATT-5 | Limits are shown in the picker before upload and enforced on the server, with [assistant] defaults of 50 MB per file, 5 files per message, 4096 px on the longest image side, 60 s of video and 8 frames per video, and no total stored per person. | must | W1-13, CM risks, critic (defaults added); Owner CHAT5 (2026-12-06: 50 MB per file, no per-person total, CHAT-SAFE-20); built: `src/stonks/assistant/settings.py`, `src/stonks/assistant/attachments.py`, `src/stonks/app/assistant_chat.py`, `web/src/app/pages/assistant/attachments/attach-menu.ts`, `web/src/app/pages/assistant/attachments/limits.ts`, `tests/unit/assistant/test_chat_attachment_rows.py`, `tests/integration/app/multiuser/test_assistant_chat_extras.py`, `web/src/app/pages/assistant/attachments/limits.spec.ts` |
| CHAT-ATT-6 | The server checks uploads against an allowlist by magic bytes, rejects SVG and HTML, and decodes and re-encodes images under a pixel cap. | must | W4-36, W1-13; built: `src/stonks/assistant/attachments.py`, `tests/unit/assistant/test_chat_attachment_rows.py`, `tests/unit/assistant/test_chat_security.py`, `web/src/app/pages/assistant/attachments/limits.spec.ts` |
| CHAT-ATT-7 | Uploads are stored outside any served path under random names and served only to their owner with Content-Disposition attachment and nosniff. | must | W4-36; built: `src/stonks/assistant/attachments.py`, `src/stonks/api/routers/assistant_chat.py`, `tests/unit/assistant/test_chat_attachment_rows.py`, `tests/integration/app/multiuser/test_assistant_chat_extras.py` |
| CHAT-ATT-8 | EXIF and GPS data are removed from photos before they are stored or sent to the model. | must | W4-44; built: `src/stonks/assistant/attachments.py`, `tests/unit/assistant/test_chat_attachment_rows.py` |
| CHAT-ATT-9 | A rejected attachment shows the reason on its chip, and the rest of the message can still be sent. | must | existing (failure case) |
| CHAT-ATT-10 | With a model that lacks vision, an image chip says "This model cannot see images. Only the file name and size are sent." and the server sends a text stand-in. | must | RS 2.6, W1-20; built: `src/stonks/assistant/attachments.py`, `web/src/app/pages/assistant/attachments/attachment-chip.ts`, `tests/unit/assistant/test_chat_attachment_rows.py`, `web/src/app/pages/assistant/attachments/attachment-chip.spec.ts` |
| CHAT-ATT-11 | Files upload first to a user-scoped attachment endpoint, and the message refers to them by handle, never by inline base64. | should | RS 2.6; built: `web/src/app/api/assistant-attachments.service.ts`, `src/stonks/api/routers/assistant_chat.py`, `web/src/app/api/assistant-attachments.service.spec.ts`, `web/src/app/pages/assistant/attachments/attachment-store.spec.ts`, `tests/integration/app/multiuser/test_assistant_chat_extras.py` |
| CHAT-ATT-12 | An image or frame goes to the model only in the turn it was attached, later chips say "no longer seen by the model", and one tap includes it again. | should | W1-30, W4-27; built: `src/stonks/assistant/chat_loop.py`, `web/src/app/pages/assistant/chat/user-message.ts`, `web/src/app/pages/assistant/chat/transcript.ts`, `web/src/app/pages/assistant/attachments/attachment-store.ts`, `web/src/app/pages/assistant/chat/user-message.spec.ts`, `web/src/app/pages/assistant/chat/transcript.spec.ts`, `web/src/app/pages/assistant/attachments/attachment-store.spec.ts` |
| CHAT-ATT-13 | On iOS the picker yields JPEG or PNG, and a HEIC file that cannot be converted is refused with a plain message. | should | W4-45; built: `web/src/app/pages/assistant/attachments/limits.ts`, `web/src/app/pages/assistant/attachments/attachment-store.ts`, `web/src/app/pages/assistant/attachments/limits.spec.ts`, `web/src/app/pages/assistant/attachments/attach-menu.spec.ts`, `web/src/app/pages/assistant/attachments/attachment-store.spec.ts` |
| CHAT-ATT-14 | The console CSP allows blob: video previews through media-src and nothing wider. | should | CM (csp.py has no media-src); built: `src/stonks/api/csp.py`, `deploy/Caddyfile`, `tests/unit/test_api_csp.py` |
| CHAT-ATT-15 | Images are downscaled before they reach the model, and a video sends at most 8 frames. | should | CM risks; built: `src/stonks/assistant/attachments.py`, `web/src/app/pages/assistant/attachments/video-frames.ts`, `tests/unit/assistant/test_chat_attachment_rows.py` |
| CHAT-ATT-16 | When attachment storage is full or free disk is below a floor, uploads are refused with a plain message and sending text still works. | must | critic (failure case); built: `src/stonks/assistant/attachments.py`, `web/src/app/pages/assistant/shell/copy.ts`, `tests/unit/assistant/test_chat_attachment_rows.py`, `tests/integration/app/multiuser/test_assistant_chat_extras.py` |
| CHAT-ATT-17 | A CSV attachment is parsed with a row and column cap, the model gets the header row, the row count and the first N rows with a "truncated" note, and a broken encoding is reported, not guessed. | should | critic |
| CHAT-ATT-18 | PDF attachments are extracted as text with a page cap and reach the model as untrusted fenced text; scanned pages go through OCR when an OCR engine is installed, and otherwise the chat says the scan could not be read. | should | critic (modality not covered); Owner CHAT4 (2026-12-06) |

Note on CHAT-ATT-18: built (2026-12-07). `assistant/pdf.py` reads PDFs with pypdf up to `max_pdf_pages`, OCRs scanned pages with Tesseract when it is installed (`ocr = "auto"`), and refuses an unreadable scan with `scan_unreadable`. Evidence: `tests/unit/assistant/test_chat_owner_decisions.py`, `limits.spec.ts`, `attachment-store.spec.ts`.

Note on CHAT-ATT-5, 12 and 16: built (2026-12-15). Owner decision CHAT5 replaced the 20 MB default with 50 MB and removed the 500 MB per-person store, so "storage full" in CHAT-ATT-16 is the free-disk floor (`min_free_disk_mb`, 507 `disk_low`, text still sends). The server now reads the video length the console sends (`durationS`, it read only `durationSeconds` before, so the 60 s cap never held) and checks `max_files` per message. A model without vision gets the image's name and uploaded size, or the video's length and size. The model sees images and frames only with the message they came with; an earlier message shows "No longer seen by the model." with Include again, which puts the file back in the composer.

Note on CHAT-ATT-4: research.md 2.6 proposed ffmpeg on the server. Browser extraction wins because ffmpeg is not installed and native video decoders are an attack surface.

## 10. Memory and context (MEM)

| ID | Requirement | Priority | Source |
|---|---|---|---|
| CHAT-MEM-1 | At startup and on GET /assistant/status, the server reads the model's real loaded context length, and below a floor of 32k tokens the status page shows a warning with the fix (OLLAMA_CONTEXT_LENGTH or a Modelfile num_ctx). | must | W3-R1, W4-1, W2-20 |
| CHAT-MEM-2 | A turn whose system prompt, tool schemas, skill, history and attachments plus the max_tokens reserve cannot fit the loaded context is refused with a fix-it message instead of being sent. | must | W2-20, W4-1 |
| CHAT-MEM-3 | History is trimmed by an estimated token budget, never by message count alone, and the prompt never passes 80% of the loaded context. | must | W3-R2, W4-24, CM (loop.py L582-587) |
| CHAT-MEM-4 | Long tool results are shortened by structure (first N rows plus counts, still valid JSON), never cut mid-string. | must | W4-24 |
| CHAT-MEM-5 | A per-conversation context meter shows the share of the window in use, turns amber at 50%, and offers "Summarize and continue" from there. | must | W1-4, W2-20 |
| CHAT-MEM-6 | Past 70% of the budget, older turns are summarised into one stored block marked "Earlier messages summarized" that the user can expand while the originals stay readable, and each summary covers one branch, is stored with the id of the last message it covers, and is reused or remade on a branch switch. | should | W2-21, W4-25, critic (branch scope) |
| CHAT-MEM-7 | Whenever older messages are not sent to the model, a visible divider says "Earlier messages are no longer sent to the model". | must | W1-4 |
| CHAT-MEM-8 | Each model call compares the reported prompt_tokens with the server estimate, and a cut prompt flags the turn context_truncated with a note in the UI. | should | W4-3 |
| CHAT-MEM-9 | Each turn's context holds the current date and time, the user's time zone and the exchange session state (open, closed, holiday) from scheduling/calendar.py, placed after the stable prompt prefix (CHAT-PERF-13). | must | W1-11, W4-58, VR (prompt cache) |
| CHAT-MEM-10 | The pinned portfolio's base currency and tax region are part of the turn context, and every money figure shows its currency. | should | W3-R30 |
| CHAT-MEM-11 | Each user can save short custom instructions (answer style, base currency, favourite portfolio) that sit under the server prompt as user text, cannot change the envelope, and are versioned on the turn. | should | W1-22, W2-29 |
| CHAT-MEM-12 | An explicit memory saves only on the user's request with a visible "Saved to memory" note, is listed, editable and deletable in settings, can be turned off per chat, is treated as untrusted and never widens tools. | could | W1-40, W2-29 |
| CHAT-MEM-13 | The turn context lists the user's portfolios by name, mode (PAPER or LIVE), live stage and base currency, never their holdings, so the model can ask (CHAT-TOOL-7) without an extra call. | should | critic |
| CHAT-MEM-14 | The turn context states the data plan limits that apply (for example "EODHD free tier: prices only, 1 year"), so the model does not promise data the lake cannot hold. | should | critic, CLAUDE.md known limits |
| CHAT-MEM-15 | Rewind can summarise a chat from a message to its end, or up to a message, with an optional note for the summary; the originals stay stored and later turns send the summary in their place. | should | Live events spec 2026-12-08 (Claude Code parity); built: `src/stonks/assistant/summaries.py`, `src/stonks/assistant/chat_store.py`, `src/stonks/assistant/chat_loop.py`, `src/stonks/app/assistant_chat.py`, `tests/integration/app/multiuser/test_assistant_chat_api.py` |
| CHAT-MEM-16 | A side question (`/btw`) is answered from the chat's context with no tools and nothing saved, within 60 s, or answers `waiting` while another answer holds the model. | could | Live events spec 2026-12-08 (Claude Code parity); built: `src/stonks/app/assistant_chat.py`, `src/stonks/assistant/chat_loop.py`, `tests/integration/app/multiuser/test_assistant_chat_api.py` |

Note on compaction thresholds: W1 said warn at 50% and offer a summary above 80%, W4 said summarise at 70%, W3 said never pass 80%. Merged: amber at 50%, automatic summary at 70%, hard ceiling at 80% (the rest is the output reserve).

Note on the context floor: W2 cited 64k for agents, W3 asked for a 32k floor. 32k is the must floor because it fits a 9B q4 model with a q8_0 KV cache on 10 GB. 64k is recommended where VRAM allows.

Note on memory: W2-29 (should) asked for standing instructions and memory together. Standing instructions are CHAT-MEM-11 (should). The "remember this" store is CHAT-MEM-12 (could). Nothing is ever remembered implicitly.

## 11. Conversations and search (LIST)

| ID | Requirement | Priority | Source |
|---|---|---|---|
| CHAT-LIST-1 | The conversation list has a search box that filters by title. | must | existing |
| CHAT-LIST-2 | A conversation can be renamed. | must | existing |
| CHAT-LIST-3 | Deleting a conversation shows an Undo toast for 10 s that stays while it has focus or pointer hover and is reachable by keyboard, then the chat sits fully restorable in "Recently deleted" for 7 days (admin setting) before the hard purge in CHAT-PRIV-3. | must | existing, critic, VR (WCAG 2.2.1); Owner CHAT3: 7 days (2026-12-06) |
| CHAT-LIST-4 | A new conversation gets an automatic title from its first exchange, which the user can change. | must | existing |
| CHAT-LIST-5 | A conversation can pin a skill, the list shows it, and every turn in that chat uses it. | must | existing |
| CHAT-LIST-6 | Search covers message text, and a hit opens the chat scrolled to the match with the match highlighted. | should | W1-24 |
| CHAT-LIST-7 | Chats can be pinned to the top and archived, and archived chats still appear in search. | should | W1-25 |
| CHAT-LIST-8 | The list marks chats with a running turn or a draft waiting for approval. | should | derived from CHAT-FAIL-4 and CHAT-GENUI-11 |
| CHAT-LIST-9 | A read-only share link for one chat opens only for signed-in users of the same instance with viewer role or above, with raw tool data hidden by default. | could | W1-44 |
| CHAT-LIST-10 | The conversation list loads in pages with a loading skeleton, and an error loading the list shows Retry without losing the open chat. | must | critic (loading and error states) |
| CHAT-LIST-11 | A chip, link or pin that refers to a deleted or archived entity (portfolio, strategy, universe, run) shows "No longer exists" and never fails the turn. | must | critic (stale reference) |
| CHAT-LIST-12 | The list groups chats under Today, Yesterday, Previous 7 days and Older, and scrolls with no long task over 50 ms with 1,000 chats. | should | VR (Claude and ChatGPT behaviour) |
| CHAT-LIST-13 | A title search with no results says so and offers to search message text. | should | VR (empty state) |
| CHAT-LIST-14 | A deleted chat in Recently deleted offers Delete forever now, which asks once and then runs the hard purge of CHAT-PRIV-3 at once instead of after 7 days. | should | Owner CHAT3 (2026-12-06) |

Note on CHAT-LIST-14: built (2026-12-07). `POST /api/assistant/conversations/{id}/purge` and Delete forever now in Recently deleted. Evidence: `tests/integration/app/multiuser/test_assistant_owner_decisions.py::test_delete_forever_now_purges_a_chat_in_recently_deleted`, `chat-list-store.spec.ts`.

Note on CHAT-LIST-3: critic proposed 30 days in Recently deleted, VR 7 days. 7 days is the default because CHAT-PRIV-3 expects a prompt hard purge. The owner confirmed 7 days and asked for a Delete forever now button (CHAT3).

## 12. Safety, permissions and envelope (SAFE)

| ID | Requirement | Priority | Source |
|---|---|---|---|
| CHAT-SAFE-1 | The assistant never places, changes or cancels an order and only drafts orders that the signed-in person approves with 2FA. | must | existing |
| CHAT-SAFE-2 | Every tool call goes through the REST routes as the user with mfa_fresh false and via "assistant", and skills, attachments, memory and widgets never call services directly. | must | CM (tools.py), CM risks |
| CHAT-SAFE-3 | The system prompt, model and envelope are fixed on the server and cannot be changed by the client, a skill, custom instructions or memory. | must | RS 2.7, RS S6, RS S7 |
| CHAT-SAFE-4 | Injection defence is deterministic: writes outside RESEARCH_WRITES always wait for the person and draft_order accepts only a resolver ticker, whatever text came from tools, attachments, skills or memory. | must | CM risks, W4-38 |
| CHAT-SAFE-5 | News, filings and statement text from tools carry a "from an outside source" badge, and once a turn has received a tool result tagged external, no write tool is offered for the rest of that turn unless the server classified the user's own message as a write intent before the first model call. | should | W3-R43 (OWASP LLM01), critic |
| CHAT-SAFE-6 | The chat header always shows the envelope mode (Research only, Drafts allowed, or Frozen until HH:MM with the reason) and updates within 5 s of a change. A new chat is created in the mode its footer pill shows: Ask before changes for a trader, Research only for a viewer or a halted desk. | should | W1-29 (guard.py Gate), ACHAT-E2E-11 and 54; built: `web/src/app/pages/assistant/chat/chat-session.ts`, `web/src/app/pages/assistant/chat/composer.ts` |
| CHAT-SAFE-7 | The status line shows active halts and the kill switch, and a halt that covers the user puts a red banner above the composer. | should | W3-R19 |
| CHAT-SAFE-8 | The composer and skill picker show only tools and skills the user's role can run, and a viewer sees "Research only: your role cannot draft orders". | should | W3-R31 |
| CHAT-SAFE-9 | An admin's assistant never reads or drafts against another user's portfolio unless the admin names that user, and such turns are flagged "acting across users" in the audit log. | must | W3-R32, CM (catalog.py L185-190) |
| CHAT-SAFE-10 | A role change or a disabled account takes effect at the next tool call of a running turn. | should | W3-R33 |
| CHAT-SAFE-11 | The assistant refuses to draft for an instrument the portfolio's route policy or trading hours forbid and says why, using the same check as manual orders. | should | W3-R22 |
| CHAT-SAFE-12 | The assistant never gives a personal buy or sell recommendation ("you should buy") and presents tool evidence and the user's own strategy signals instead. | must | W3-R38 (ESMA paras 19-20) |
| CHAT-SAFE-13 | Markdown renders with raw HTML off, through DOMPurify with a strict allowlist and then Angular's sanitizer, with no bypassSecurityTrust call, and a unit test runs an XSS corpus through it with no script-capable output. | must | W4-33, RS 2.3 |
| CHAT-SAFE-14 | Rendered links allow only https, http, mailto and in-app routes, rendered images allow only same-origin and blob sources, and the CSP img-src is never loosened for chat. | must | RS 2.3, CM risks |
| CHAT-SAFE-15 | Model output never triggers navigation, a download or an API call by itself. | must | W2-35 (OWASP LLM05) |
| CHAT-SAFE-16 | An external link shows its domain, leaving the app needs one confirm, and the confirm shows the full URL when it has a query string or fragment. | should | W2-35, W4-34 |
| CHAT-SAFE-17 | The server never fetches a URL from the user or the model, and the model base_url and name are not editable through console settings overrides. | must | W4-35 |
| CHAT-SAFE-18 | The system prompt and skills hold no secrets, roles or permission maps, and authorization stays in the REST routes. | should | W3-R36 (OWASP LLM07) |
| CHAT-SAFE-19 | The composer warns before sending text that matches secret patterns (API keys, IBAN, passwords, TOTP seeds). | should | W4-39 |
| CHAT-SAFE-20 | The chat has no per-user caps on turns, tokens or attachment bytes (the model is local); the only cap is 50 MB per attached file, and a larger file gets a plain message naming the cap. | must | W1-6, W2-3, W3-R6, W4-18 (OWASP LLM10), critic; Owner CHAT5 (2026-12-06) |
| CHAT-SAFE-21 | A draft for a portfolio covered by the kill switch, a circuit breaker or an operational halt is refused by the server with the halt's reason, not only shown as a banner. | must | critic, production/halts.py |
| CHAT-SAFE-22 | A draft for a live portfolio is refused unless its live stage allows orders, and the refusal names the stage and the missing gate. | must | critic, production/live/; Owner CHAT2: applies once live drafts are allowed after the soak period (2026-12-06) |
| CHAT-SAFE-23 | Envelope caps (max_order_notional, max_day_notional) state their currency, and a draft in another currency is converted at a dated FX rate before the check. | must | critic, CM-settings (caps have no currency) |
| CHAT-SAFE-24 | A disabled user or a revoked session has the running turn stopped at the next event and every queued message dropped with a reason. | must | critic, extends CHAT-SAFE-10 |
| CHAT-SAFE-25 | Viewers can read their own chats and run read tools, but the server withholds every write tool from them, research writes included, not only the UI. | must | critic (role: viewer) |
| CHAT-SAFE-26 | An admin's own assistant turns use the same caps, envelope and confirm rule as a trader's. | must | critic (role: admin) |
| CHAT-SAFE-27 | No starter prompt, follow-up chip, notification or reply proposes drafting, buying or selling unless the user's own message in that turn asked for a trade. | must | VR (ESMA paras 19-20, AI dark patterns) |
| CHAT-SAFE-28 | The assistant has no human name, face or persona, uses no excitement or emotional language about instruments or returns, and never states a numeric confidence it produced. | must | VR (anthropomorphized trust) |
| CHAT-SAFE-29 | The chat has no streaks, usage badges or re-engagement notifications, and a notification fires only for a turn or draft the user started. | must | VR (addictive design) |
| CHAT-SAFE-30 | The answer's info popover lists everything that shaped it: skill and version, custom instructions, memory items used, attachments and tools. | should | VR (HAX G11) |
| CHAT-SAFE-31 | draft_order never makes a short in v1: a sell larger than the held position is refused with that reason. | must | critic (OOS-4), product direction (shorts later) |
| CHAT-SAFE-32 | Until the chat has finished its first soak period, it drafts orders only for PAPER portfolios; a request for a LIVE portfolio is refused with a plain reason naming the soak period, and an admin ends the soak period with a reason that is audited. | must | Owner CHAT2 (2026-12-06) |
| CHAT-SAFE-33 | A chat's mode is ask, auto or research; research is enforced on the server (write tools refused as "Research only", no order suggestions), and a viewer or a frozen or halted desk cannot leave research; `askBeforeChange` is still read and written, derived from the mode. | must | Live events spec 2026-12-08 (Claude Code parity); built: `src/stonks/assistant/guard.py`, `src/stonks/app/assistant_chat.py`, `src/stonks/store/migrations_sqlite/087_assistant_chat_mode.sql`, `tests/unit/assistant/test_live_events.py`, `tests/integration/app/multiuser/test_assistant_chat_api.py` |
| CHAT-SAFE-34 | "Yes, and don't ask again" lets one tool run without a card for the rest of a chat, but never a suggested order, the kill switch or a delete. | must | Live events spec 2026-12-08 (Claude Code parity); built: `src/stonks/assistant/catalog.py`, `src/stonks/assistant/chat_loop.py`, `src/stonks/app/assistant_chat.py`, `tests/unit/assistant/test_live_events.py` |

Note on CHAT-SAFE-32: built (2026-12-07). `[assistant.envelope] live_suggestions` is false by default; a chat draft for a LIVE portfolio is refused naming the soak period, and an admin ends it with the audited settings override `assistant.envelope.live_suggestions`. Evidence: `tests/integration/app/multiuser/test_assistant_owner_decisions.py`.

Note on CHAT-SAFE-20: built (2026-12-07). The turn rate, daily token, daily byte and per-person storage caps are gone; `[assistant.attachments] max_file_bytes` is 50 MB. Evidence: `tests/unit/assistant/test_chat_owner_decisions.py`, `limits.spec.ts`, `status-store.spec.ts`.

Note on CHAT-SAFE-10 and CHAT-SAFE-24: a role change applies at the next tool call, a disabled account or revoked session stops the turn at the next event.

Note on CHAT-SAFE-22: the owner decided chat drafts only for PAPER portfolios until its first soak period ends (CHAT2); after that, live drafts pass the stage check.

## 13. Grounding and numbers (GRND)

| ID | Requirement | Priority | Source |
|---|---|---|---|
| CHAT-GRND-1 | Every number the grounding check matched to a tool result shows a small source marker (tool, key argument, as-of time) that scrolls to and opens that tool card. | must | W1-9, W2-24, W3-R7 (ESMA paras 8, 16) |
| CHAT-GRND-2 | A number the check could not match is marked "unverified" inline, not only in a footer. | must | W3-R8, W1-9, W2-24 |
| CHAT-GRND-3 | Grounding mode "flag" is the floor for chat turns, so "off" cannot be set. | must | W3-R8 |
| CHAT-GRND-4 | Every answer built on market or portfolio data shows the as-of times of its oldest and newest tool data in the user's time zone. | must | W1-10, W3-R9 (P12) |
| CHAT-GRND-5 | An answer that uses data older than the latest session close or a stale broker sync opens with a one-line staleness note such as "Prices as of Fri close, 2 sessions old". | must | W3-R9, W1-10 |
| CHAT-GRND-6 | A reply never sums paper and live books into one figure, and grounding refuses a combined total across modes. | must | W3-R18 |
| CHAT-GRND-7 | A count taken from a truncated list is treated as unverified. | must | W3-R16 |
| CHAT-GRND-8 | New money or return figures (P&L, return, position value, sizing) come from a compute tool or the server, and grounding rejects such a figure the model derived itself. | should | W3-R10 |
| CHAT-GRND-9 | A question about a past date passes as_of to every point-in-time tool, the answer states "as known on <date>", and a tool without as_of support is labelled "uses today's data". | should | W3-R11 (P12) |
| CHAT-GRND-10 | Any date or named event in an answer that a token match cannot tie to a tool result in the turn, and any claim about a date after model_cutoff, is marked "from model memory, not checked", while figures are covered by CHAT-GRND-2. | should | W3-R12, critic (detection defined) |
| CHAT-GRND-11 | Forecasts and backtest returns carry an inline "model forecast" or "backtest, not a promise" label on their widget. | should | W3-R39 |
| CHAT-GRND-12 | The grounding check accepts locale number forms such as 1.234,56. | should | W4-57 |
| CHAT-GRND-13 | The system prompt asks the model to state low confidence in the first person and to say when no tool backed a claim. | could | W2-28 (NN/g) |
| CHAT-GRND-14 | Answer text that claims an action ("I created", "I am now starting", "it is running") or promises a later message ("I will notify you") is checked against the turn's successful tool calls; an unbacked claim gets one corrective retry, and if the answer still claims it, it ends with the visible note "Nothing was started. The assistant described an action but did not run it." (a promise: "The assistant cannot message you later"). | must | VR (claimed action that never ran), cnv_a556 2026-12-12; built: `src/stonks/assistant/honesty.py`, `src/stonks/assistant/chat_loop.py`, `tests/unit/assistant/test_honesty.py`, `tests/unit/assistant/test_honesty_loop.py` |
| CHAT-GRND-15 | A figure rejected under CHAT-GRND-8 is marked inline "Not from Stonks data" and offers "Compute it", which calls the compute tool. | must | VR (rejected state not drawn) |
| CHAT-GRND-16 | When more than a third of an answer's numbers are unverified, the answer opens with "Most numbers here are not checked against Stonks data". | should | VR (per-number marks lose effect) |
| CHAT-GRND-17 | A figure built from quarantined bars or from a lake gap the preflight found is marked "data quality issue" and links to the quarantine reason. | should | critic (data risk) |
| CHAT-GRND-18 | A reply comparing instruments in different currencies converts them to one stated currency or labels each figure, and never sums across currencies. | must | critic (data risk) |
| CHAT-GRND-19 | A backtest or lab answer that evaluates on data after the model's training cutoff says so, and the research-loop model_cutoff rule applies to chat-started research runs too. | must | critic, CM-settings (AssistantResearch) |
| CHAT-GRND-20 | A broker-synced figure states its last sync time, and a sync older than one session or a failed sync is flagged like stale prices (CHAT-GRND-5). | must | critic |

## 14. Failure and resilience (FAIL)

| ID | Requirement | Priority | Source |
|---|---|---|---|
| CHAT-FAIL-1 | Every turn ends within turn_deadline_seconds (an [assistant] setting, default 300, measured from the first token of the first model call and written on the turn) in an answer, a stopped state or a plain error, and no error crashes the page, with a cold load capped separately (CHAT-FAIL-15) and structured waits excluded (CHAT-TOOL-22). | must | existing, critic, CM-settings (timeout_seconds=120 today) |
| CHAT-FAIL-2 | With the model offline, send is disabled with the reason and a retry countdown, while chats can still be listed, searched, read, exported and deleted and skills edited. | must | existing, W4-46 |
| CHAT-FAIL-3 | A slow first token shows an elapsed timer and Cancel. | must | existing, W1-5 |
| CHAT-FAIL-4 | A dropped connection does not cancel the turn: it finishes on the server within its deadline, and the client reattaches by turn id with Last-Event-ID on reload, reconnect or return to visibility and replays missed events with no duplicate text. | must | existing, W1-7, W2-1, W4-19 |
| CHAT-FAIL-5 | Stop calls a server stop route that closes the upstream model request within 1 s, stores the partial text marked "stopped", and answers every open tool call with a "cancelled" result. | must | W1-8, W2-2, W4-20, W4-21; built: `src/stonks/api/routers/assistant_chat.py` (stop route), `src/stonks/assistant/runtime/runner.py`, `src/stonks/assistant/chat_loop.py`, `tests/unit/assistant/test_runner.py`, `tests/unit/assistant/test_chat_fail_rows.py`, `tests/integration/app/multiuser/test_assistant_chat_api.py` |
| CHAT-FAIL-6 | A cancelled or failed turn always leaves valid history, so the next turn never sends tool calls without answers. | must | W4-21, CM risks; built: `src/stonks/assistant/chat_loop.py` (`_history`), `src/stonks/assistant/runtime/runner.py`, `src/stonks/assistant/runtime/recovery.py`, `tests/unit/assistant/test_chat_fail_rows.py` |
| CHAT-FAIL-7 | Each send carries a client message id, and a retried POST with the same id attaches to the existing turn instead of storing a second message or turn. | must | W2-6, W4-23; built: `src/stonks/app/assistant_chat.py` (`send`), `src/stonks/assistant/chat_store.py`, `tests/integration/app/multiuser/test_assistant_chat_api.py` |
| CHAT-FAIL-8 | A write tool that is running when Stop arrives either completes or rolls back atomically, its card shows the true outcome, and bridge cleanup runs shielded from cancellation. | must | W4-22, W1-8, CM (app/assistant.py L397-399); built: `src/stonks/assistant/chat_loop.py`, `src/stonks/assistant/runtime/runner.py`, `tests/unit/assistant/test_runner.py`, `tests/unit/assistant/test_chat_fail_rows.py` |
| CHAT-FAIL-9 | One user has at most one active turn, a second start is queued (CHAT-QUEUE-14) so the API's 409 never reaches the user, and model calls run in FIFO order across users with a queue position event shown as "Waiting for the model, 1 ahead" and Cancel. | must | W1-6, W2-3, W4-16, VR; built: `src/stonks/assistant/runtime/runner.py`, `src/stonks/assistant/runtime/scheduler.py`, `src/stonks/app/assistant_chat.py`, `web/src/app/pages/assistant/chat/status-line.ts`, `tests/unit/assistant/test_restart_devices.py`, `tests/unit/assistant/test_runner.py`, `tests/unit/assistant/test_scheduler_markup.py`, `web/src/app/pages/assistant/chat/status-line.spec.ts` |
| CHAT-FAIL-10 | Interactive chat turns go ahead of scheduled briefings and the AI research loop on the shared model. | should | W4-17; built: `src/stonks/assistant/runtime/scheduler.py`, `src/stonks/assistant/slot.py` (scheduled calls wait while a person's call runs or waits), `tests/unit/assistant/test_model_slot.py`, `tests/unit/assistant/test_scheduler_markup.py` |
| CHAT-FAIL-11 | A tool timeout marks its card "Timed out after N s", the model gets a tool error, and the turn goes on. | must | existing |
| CHAT-FAIL-12 | A rate limit or envelope freeze gives a plain message with the reason and the time it lifts. | must | existing |
| CHAT-FAIL-13 | An expired session keeps the typed message, asks the user to sign in, and lets them send it afterwards without loss. | must | existing |
| CHAT-FAIL-14 | A second tab on the same chat shows the running turn and cannot start a parallel one. | must | existing, derived from CHAT-FAIL-9 |
| CHAT-FAIL-15 | Model calls use three timeouts (connect about 3 s, first byte including a cold load about 90 s, idle between chunks about 30 s), each with its own error code and plain message. | must | W4-6, CM gap 8; built: `src/stonks/assistant/chat_loop.py`, `src/stonks/assistant/ollama.py`, `src/stonks/assistant/errors.py`, `src/stonks/assistant/settings.py`, `tests/unit/assistant/test_runner.py`, `tests/unit/assistant/test_ollama.py` |
| CHAT-FAIL-16 | Model not found, out of memory, overloaded, connection refused and invalid history each map to their own error code with a plain fix line (for example "run ollama pull X"). | should | W4-7; built: `src/stonks/assistant/errors.py` (codes and fix lines, the missing model named), `src/stonks/assistant/runtime/runner.py` (fix line in the admin error detail), `tests/unit/assistant/test_ollama.py`, `tests/unit/assistant/test_chat_fail_rows.py` |
| CHAT-FAIL-17 | When the stream repeats the same span (for example a 50-character window 5 times in a row), generation stops, the text before the repeat is kept and the reply is marked repetition_stopped. | should | W4-14; built: `src/stonks/assistant/chat_loop.py`, `tests/unit/assistant/test_runner.py` |
| CHAT-FAIL-18 | An assistant outage never opens the trading operational halt. | should | W4-32; built: `src/stonks/production/halts.py` (`OPERATIONAL_CHECKS` holds no assistant check), `tests/unit/assistant/test_chat_fail_rows.py` |
| CHAT-FAIL-19 | When the model runs partly on CPU, the chat shows a "slow mode" banner, raises the idle timeout and offers to turn thinking off. | could | W4-47; partial: the idle timeout is raised in slow mode (`src/stonks/assistant/settings.py` `slow_mode`, `src/stonks/app/assistant_chat.py`, `tests/unit/assistant/test_chat_fail_rows.py`) and the switch strip warns after a load that ends partly on the processor (`web/src/app/pages/assistant/chat/switch-strip.ts`); gap: no offer to turn thinking off, and no banner when a chat opens on a model already loaded partly on the processor |
| CHAT-FAIL-20 | At server start, a turn left "running" by a crash or restart is marked "interrupted", its open tool calls are closed as cancelled (CHAT-FAIL-6), and the UI offers Retry. | must | critic (restart mid-turn); built: `src/stonks/assistant/runtime/recovery.py`, `web/src/app/pages/assistant/chat/chat-state.ts`, `web/src/app/pages/assistant/chat/ending-line.ts`, `tests/unit/assistant/test_restart_devices.py`, `tests/unit/assistant/test_chat_fail_rows.py`, `web/src/app/pages/assistant/chat/chat-state.spec.ts`, `web/src/app/pages/assistant/chat/ending-line.spec.ts` |
| CHAT-FAIL-21 | A SQLite busy error or a lake write conflict (DuckDB single writer) during a tool call is retried once with backoff, then reported as "Data store busy, try again", never as a crash. | must | critic, CLAUDE.md DuckDB limits |
| CHAT-FAIL-22 | When another program holds GPU memory, the model load fails with "The GPU is busy with another program" and a retry countdown, and the chat does not loop on reloads. | should | critic (the host PC also runs games) |
| CHAT-FAIL-23 | Message order uses server sequence numbers, and timestamps and expiry times use server time with the client clock offset applied, so a skewed device clock or a DST change never reorders messages or shows a wrong expiry. | must | critic, VR |
| CHAT-FAIL-24 | When a chat's chosen model is no longer installed, the chat uses the server default, writes "Model X is not installed, using Y" into the transcript, and always opens. | should | critic, VR |
| CHAT-FAIL-25 | When a user returns to a chat (reload, tab made visible, reopen), the chat shows one line at the point of return for each thing that happened while away: an answer finished or failed, a draft expired, approved or rejected elsewhere, a lab run finished or failed, a halt opened. | must | VR (return state) |
| CHAT-FAIL-26 | After signing in again following an expired session, a turn that was running reattaches and its result shows. | must | VR (extends CHAT-FAIL-13) |
| CHAT-FAIL-27 | A message sent while an attachment is still uploading is held as "Sending when uploads finish" with Cancel, and a failed upload shows Retry on its chip. | must | VR (upload states) |
| CHAT-FAIL-28 | Browser frame extraction shows progress and Cancel, and a video the browser cannot decode, or whose extraction takes longer than 30 s, is refused on its chip with the reason. | should | VR (old phones, HEVC) |
| CHAT-FAIL-29 | Automatic title generation runs after the answer at the lowest queue priority and never delays the next turn, a failed title falls back to the first 6 words of the first message, and the list updates as soon as a title arrives. | should | VR |
| CHAT-FAIL-30 | A chat deleted in another tab shows "This chat was deleted in another tab" with Undo while the undo window lasts, and nothing can be sent to it. | should | VR (two tabs) |
| CHAT-FAIL-31 | When the model slot cannot give a turn its model, the turn ends with a plain sentence that says the model could not load and why: "The model could not load because the server is low on memory. Try again in a few minutes." (code `model_low_memory`) when free RAM is too low or the load ran out of memory, else "The model could not load." with the slot's reason (code `model_load_failed`), never "Something went wrong while answering". | must | incident 2026-12-08 (a cold gemma4 at 3.9 GB free RAM ended as internal), P49, CHAT-MODEL-16; built: `src/stonks/assistant/errors.py`, `src/stonks/app/assistant.py`, `tests/unit/assistant/test_cold_model.py` |
| CHAT-FAIL-32 | A turn on a cold model waits for the load and shows "loading the model" (the switch phases of CHAT-MODEL-3) up to a cap of twice the load bound plus the unload, warm-up and probe bounds and a minute in the queue (about 5 minutes by default), a load another client started (which holds Ollama's `/api/ps` until it ends) is waited for within the load bound instead of being called stuck, and the chat's warm-up loads through the model slot. | must | incident 2026-12-08, P49, CHAT-MODEL-6, CHAT-MODEL-13; built: `src/stonks/assistant/slot.py`, `src/stonks/app/assistant_chat.py`, `tests/unit/assistant/test_cold_model.py` |
| CHAT-FAIL-33 | Every turn that ends in an error writes one `assistant.turn_failed` error event to the server log with the turn id, the conversation id, the error code and the scrubbed exception (type and text). | must | incident 2026-12-08 (nothing was logged), P49, CHAT-PRIV-5; built: `src/stonks/assistant/runtime/runner.py`, `tests/unit/assistant/test_cold_model.py` |

Note on CHAT-FAIL-4 and CHAT-FAIL-5: research.md 2.2 said a client disconnect should cancel the turn to free the GPU. All four sweeps reject that for a phone-first app. Resolved: a disconnect never cancels, the turn deadline bounds the cost, and the explicit Stop route frees the GPU within 1 s.

Note on CHAT-FAIL-9: W1 and W2 asked for one turn per conversation, W4 for one per user. One per user is stricter and covers both. The server-stored queue (CHAT-QUEUE-1, CHAT-QUEUE-11, CHAT-QUEUE-14) is how one user sends more. Owner to confirm.

Note on CHAT-FAIL-1, CHAT-FAIL-15 and CHAT-PERF-6: the 120 s timeout_seconds in settings.py is too short for a 90 s cold load plus 8 steps on a 9B model. Resolved: a separate turn_deadline_seconds (default 300) runs from the first token, the cold load has its own cap, and structured waits are excluded.

Note on CHAT-FAIL-23 and CHAT-FAIL-24: critic and VR proposed the same clock and missing-model items. Each was merged into one row.

## 15. Performance and local model (PERF)

| ID | Requirement | Priority | Source |
|---|---|---|---|
| CHAT-PERF-1 | The chat runs on a local Ollama model on the RTX 3080 10 GB with qwen3.5:9b or gemma4:12b as candidates, and the default is picked by the CHAT-OBS-8 rule. | must | existing, critic |
| CHAT-PERF-2 | An OllamaChatModel behind the ChatModel seam uses native /api/chat to set num_ctx, think and keep_alive and to read load and eval timings, and OpenAICompatibleModel stays the generic fallback. | must | W4-2 |
| CHAT-PERF-3 | Deploy docs and the health check require OLLAMA_FLASH_ATTENTION=1, OLLAMA_KV_CACHE_TYPE=q8_0, OLLAMA_NUM_PARALLEL=1 and OLLAMA_MAX_LOADED_MODELS=1, and status warns when the model sits below 100% GPU. | must | W4-4, W2-22 |
| CHAT-PERF-4 | Model capabilities (tools, vision, thinking) come from the ChatModel seam with a time bound, a cache and a config override. | must | RS 2.6, CM risks, W1-20 |
| CHAT-PERF-5 | Default max_tokens is 4096 for the answer plus a separate reasoning budget of 4096 when thinking is on, both in [assistant] and checked against the context reserve (CHAT-MEM-2). | must | W3-R5, W4-12, critic, CM-settings (max_tokens=1024 today) |
| CHAT-PERF-6 | Opening the chat or focusing the composer warms the model with no generation, keep_alive is an [assistant] setting, and a cold load does not count toward the turn deadline. | should | W1-5, W2-22, W3-R3, W4-5 |
| CHAT-PERF-7 | At startup the server reads the Ollama version and warns below a minimum that includes the Qwen3.5 and Gemma 4 tool-parsing fixes. | should | W4-8 |
| CHAT-PERF-8 | Only one model is loaded on the GPU at a time, and vision fallback or a model switch never loads a second one beside it. | should | W4-15 |
| CHAT-PERF-9 | Sampling settings come from a per-model profile with thinking and non-thinking variants instead of one global temperature. | should | W4-13 |
| CHAT-PERF-10 | A conversation with 500 messages opens in under 1 s, and in the Playwright trace scrolling it on a 4x CPU-throttled profile has no long task over 50 ms (windowed rendering). | should | W1-35, critic (testable in CI) |
| CHAT-PERF-11 | The markdown, sanitizer and highlighter bundle is measured with ng build --stats-json and loads lazily with the chat page only. | should | RS 2.3, RS open points |
| CHAT-PERF-12 | A benchmark renders a 50 KB streamed answer chunk by chunk and per-chunk work stays bounded instead of growing with answer length. | could | W4-52 |
| CHAT-PERF-13 | Prompts keep a stable prefix first (system prompt, tool schemas, skill body) and per-turn values (time, session state, portfolio context) after it, and a test checks that two consecutive turns share the prefix bytes. | should | VR (Ollama prompt-cache reuse with NUM_PARALLEL=1, to verify on the installed version) |
| CHAT-PERF-14 | With the model warm and the default tool set, the status line appears within 300 ms of send, and time to first token is at most 3 s at the median and 8 s at the 95th percentile in the CHAT-OBS-4 histograms. | should | VR (fluency targets) |
| CHAT-PERF-15 | A load test with 5 users sending at once confirms FIFO order, queue position events and no turn starved past its deadline. | should | critic |
| CHAT-PERF-16 | One 1 s clock runs only while a run is set, and only the status line, running tool rows and the open thinking header read it. | should | Live events spec 2026-12-08 (Claude Code parity); built: `web/src/app/pages/assistant/chat/live-clock.ts`, `web/src/app/pages/assistant/chat/status-line.ts` |
| CHAT-PERF-17 | The transcript's message components do not render again on the 1 s tick. | should | Live events spec 2026-12-08 (Claude Code parity); to build in the console lanes |

Note on CHAT-PERF-13: VR rests this on llama.cpp prompt-cache reuse. Check it on the installed Ollama version before it becomes a must.

Note on CHAT-PERF-1: only qwen3.5:9b-q4_K_M is pulled on this PC, and no gemma4:12b tag was seen in the Ollama library. Verify the tag with `ollama show` before it is a candidate.

## 16. Accessibility and i18n (A11Y)

| ID | Requirement | Priority | Source |
|---|---|---|---|
| CHAT-A11Y-1 | The transcript is a role="log" region with aria-live="off", and every announcement goes through one visually hidden role="status" region (CHAT-A11Y-5). | must | existing, RS U1, VR (log is implicitly polite, WCAG 4.1.3) |
| CHAT-A11Y-2 | Every control, including icon buttons, chips and card toggles, has an accessible name. | must | existing |
| CHAT-A11Y-3 | Every touch target is at least 44 by 44 px. | must | existing |
| CHAT-A11Y-4 | Focus is managed: it stays in the composer after send, moves to Retry after a stop, to the composer when a chat opens, and back to the trigger when a sheet or dialog closes. | must | existing |
| CHAT-A11Y-5 | The status region announces state changes only ("Assistant is answering", "Tool failed: prices", "Answer ready", "Draft needs review"), never streamed tokens, and the streaming bubble is aria-busy until it ends. | must | existing, W2-38, W4-53 (WCAG 4.1.3), VR; built: `web/src/app/pages/assistant/chat/announcer.ts`, `web/src/app/pages/assistant/chat/announcer.spec.ts`, `web/src/app/pages/assistant/chat/message-answer.ts` (aria-busy), `web/src/app/pages/assistant/chat/message-answer.spec.ts`, `tests/e2e/test_achat_turn.py` |
| CHAT-A11Y-6 | Focus moves to the draft card only when the composer is empty and nothing was typed during the turn, and otherwise the status region says "Drafted order needs review" and focus stays where it is. | must | existing, W2-38, VR (WCAG 3.2.1, 2.4.3); built: `web/src/app/pages/assistant/chat/focus.ts`, `web/src/app/pages/assistant/chat/chat-view.ts`, `web/src/app/pages/assistant/chat/focus.spec.ts`, `web/src/app/pages/assistant/chat/chat-view.spec.ts` (both branches) |
| CHAT-A11Y-7 | The chat page, tool cards, Thinking block and draft card pass the axe check in the e2e suite. | must | existing, W4-51, CM (test_accessibility.py); built: `tests/e2e/test_accessibility.py` (chat page), `tests/e2e/test_chat_a11y_rows.py` (Thinking, tool cards, code, tables, confirm and draft cards); this check found and fixed two code block faults, a `lang="json"` attribute (valid-lang) and duplicate code landmarks (landmark-unique) |
| CHAT-A11Y-8 | The Thinking block, tool cards and summarised-history block are disclosure buttons with aria-expanded. | should | existing, derived from CHAT-STREAM-7 and CHAT-TOOL-1; built: `web/src/app/pages/assistant/chat/thinking-block.ts`, `web/src/app/pages/assistant/chat/tools/tool-row.ts`, `web/src/app/pages/assistant/chat/tools/tool-group.ts`, `web/src/app/pages/assistant/chat/history-divider.ts`, `web/src/app/pages/assistant/chat/thinking-block.spec.ts`, `web/src/app/pages/assistant/chat/tools/tool-row.spec.ts`, `web/src/app/pages/assistant/chat/history-divider.spec.ts` |
| CHAT-A11Y-9 | Sideways-scrolling code blocks and tables are keyboard focusable with a label. | should | existing, W4-54 (axe scrollable-region-focusable); built: `web/src/app/shared/markdown/code-block.ts` (a focusable, named group), `web/src/app/shared/markdown/md-table.ts` (a focusable, named region), `web/src/app/shared/markdown/code-block.spec.ts`, `web/src/app/shared/markdown/md-table.spec.ts`, `tests/e2e/test_chat_a11y_rows.py` |
| CHAT-A11Y-10 | The sticky composer and the jump pill never cover the focused element, and the page reflows at 320x568 and 200% zoom with no sideways page scroll. | should | existing, W4-55 (WCAG 2.4.11, 1.4.10), critic (aligned with CHAT-PHONE-1); built: `web/src/app/pages/assistant/chat/chat-view.ts` (composer docked below the transcript, scroll padding under the Jump to latest pill), `tests/e2e/test_chat_a11y_rows.py` (320x568 and 640x400 for 200% zoom, pill and dock checks) |
| CHAT-A11Y-11 | Messages and the composer use dir="auto", code blocks stay dir="ltr", and long URLs, hashes and tickers wrap instead of widening the page. | should | existing, W4-56; built: `web/src/app/pages/assistant/chat/message-answer.ts`, `web/src/app/pages/assistant/chat/user-message.ts`, `web/src/app/pages/assistant/chat/composer.ts`, `web/src/app/shared/markdown/code-block.ts`, `web/src/app/pages/assistant/chat/message-answer.spec.ts`, `web/src/app/shared/markdown/code-block.spec.ts`, `tests/e2e/test_chat_a11y_rows.py` |
| CHAT-A11Y-12 | Numbers, money and times in cards and timestamps use Intl with the user's locale and time zone, the one on their account. | should | existing, W4-57; built: `web/src/app/pages/assistant/chat/message-time.ts`, `web/src/app/pages/assistant/chat/widgets/suggested-order-card.ts`, `web/src/app/pages/assistant/chat/widgets/widget-host.ts`, `web/src/app/pages/assistant/chat/grounding/figure-marks.ts`, `web/src/app/pages/assistant/chat/copy.ts`, `web/src/app/pages/assistant/shell/copy.ts`, `web/src/app/pages/assistant/chat/message-time.spec.ts`; money and quantities use `web/src/app/core/format/format.ts`. The locale is the display format chosen in Profile and the zone the one on the account; times stay 24 hour |
| CHAT-A11Y-13 | Every message starts with a visually hidden heading ("You said", "Assistant said, 14:02"), so screen reader users can move between messages by heading. | must | existing, VR (WCAG 2.4.6, 1.3.1); built: `web/src/app/pages/assistant/chat/user-message.ts`, `web/src/app/pages/assistant/chat/message-answer.ts`, `web/src/app/pages/assistant/chat/transcript.spec.ts` |
| CHAT-A11Y-14 | Source markers and "unverified" marks use text and shape as well as colour, meet 4.5:1 contrast, and are buttons whose accessible names read, for example, "Source: prices, AAPL.US, as of 5 Dec 22:00" or "Unverified number". | must | VR (WCAG 1.4.1, 1.4.3, 4.1.2); partial: the console marks are built, `web/src/app/pages/assistant/chat/grounding/figure-marks.ts` (a dot or a question mark as well as colour, every mark a button named by its words, for example "Source: get_prices, AAPL.US, as of 5 Dec, 22:00" or "Unverified figure", that shows those words on tap), tested in `web/src/app/pages/assistant/chat/grounding/figure-marks.spec.ts`. Gap: the agentic chat server sends no per-figure grounding yet (CHAT-GRND-1, CHAT-GRND-2), so no mark shows in a live answer and the axe contrast check on marks waits for it |
| CHAT-A11Y-15 | Elapsed timers and expiry times sit outside every live region, and the status region announces a turn phase once, when it starts. | must | existing, VR (WCAG 2.2.2, 4.1.3); built: `web/src/app/pages/assistant/chat/status-line.ts`, `web/src/app/pages/assistant/chat/announcer.ts`, `web/src/app/pages/assistant/chat/status-line.spec.ts`, `web/src/app/pages/assistant/chat/announcer.spec.ts`, `web/src/app/pages/assistant/chat/widgets/suggested-order-card.spec.ts` |
| CHAT-A11Y-16 | The draft card's accessible name starts with the PAPER or LIVE stamp, then side, quantity and instrument. | must | existing, VR (WCAG 1.3.1); built: `web/src/app/pages/assistant/chat/widgets/suggested-order-card.ts`, `web/src/app/pages/assistant/chat/widgets/suggested-order-card.spec.ts`, `tests/e2e/test_chat_journeys.py`, `tests/e2e/test_chat_a11y_rows.py` |
| CHAT-A11Y-17 | In forced-colors and high-contrast modes, focus rings, PAPER and LIVE stamps, source markers, unverified marks, failed checks, the context meter and the Stop state stay distinct, colour is never the only signal, and an e2e check with forced-colors emulation covers them. | must | critic, VR (WCAG 1.4.1, 1.4.11) |
| CHAT-A11Y-18 | The one-time code field on Approvals accepts paste and sets autocomplete="one-time-code". | should | VR (WCAG 3.3.8) |
| CHAT-A11Y-19 | The context meter shows its value as text, and its accessible name reads "Context 62% used". | should | VR (WCAG 1.4.1) |
| CHAT-A11Y-20 | An answer in a language other than the UI language carries a lang attribute when the language is detected. | could | VR (WCAG 3.1.2) |
| CHAT-A11Y-21 | Hover-only controls (message actions, code Copy, branch arrows) also appear on keyboard focus and are reachable by Tab in reading order. | must | critic (keyboard only) |
| CHAT-A11Y-22 | Data tables in answers and widgets use real th and scope markup, so screen readers announce headers. | must | critic |
| CHAT-A11Y-23 | Branch and version navigation ("2/3") is named "Version 2 of 3", and a change is announced in the status region. | should | critic |
| CHAT-A11Y-24 | The chat works in light and dark themes, and both pass the axe colour-contrast check. | should | critic |
| CHAT-A11Y-25 | The v1 UI language is English and the docs say so, model answers follow the user's language, and widgets and system text stay English. | should | critic (i18n scope) |
| CHAT-A11Y-26 | The polite announcer says each live moment once: run start, first thinking, thinking end, tool start and failure, plan step, stopping, run end, needs your answer and the quiet state; never the thinking stream, token counts or elapsed time. | must | Live events spec 2026-12-08 (Claude Code parity); built: `web/src/app/pages/assistant/chat/announcer.ts`, `web/src/app/pages/assistant/chat/announcer.spec.ts` |
| CHAT-A11Y-27 | The composer's key moments are said once each: mode change, draft cleared, draft restored, stash, queue taken back and send now. | should | Live events spec 2026-12-08 (Claude Code parity); built: `web/src/app/pages/assistant/chat/composer.ts`, `web/src/app/pages/assistant/shell/copy.ts` |

Note on CHAT-A11Y-1 and CHAT-A11Y-5: they conflicted, because a role="log" region is implicitly polite and announces every streamed token. Resolved: the log is silent and one status region carries every announcement.

Note on CHAT-A11Y-10 and CHAT-PHONE-1: they tested at different widths (320 and 360 px). Resolved: 320x568 is the lowest supported viewport in both, 360x640 the main e2e size.

Note on CHAT-A11Y-17: critic and VR both asked for forced-colors checks. Merged into one must.

## 17. Privacy and audit (PRIV)

| ID | Requirement | Priority | Source |
|---|---|---|---|
| CHAT-PRIV-1 | The assistant refuses to start, or shows a red "data leaves this machine" banner that needs admin acceptance, when base_url is not loopback or private LAN or the model is an Ollama cloud model. | must | W3-R40 (OWASP LLM02) |
| CHAT-PRIV-2 | No API route, admin routes included, returns another user's messages, traces or attachments, and a test with an admin principal gets 404. | must | W4-40 (admin totals only) |
| CHAT-PRIV-3 | Delete is soft for the Recently deleted window (CHAT-LIST-3) and then a hard purge of messages, attachments, frames and traces with only audit rows kept, after which the Approvals "Drafted by the assistant" link shows "Conversation deleted" and a case already shared for review keeps its frozen copy, which the delete dialog says. | must | W1-14, W3-R41, W4-41, W2-37, critic |
| CHAT-PRIV-4 | The docs state that backups keep deleted chats until backup retention rotates them out. | should | W4-41 |
| CHAT-PRIV-5 | Logs, error details and traces never contain message text, tool payloads, holdings, the API key or base64 media, and a test checks captured logs for a planted canary. | must | W3-R42, W4-31, W1-14, W4-39 |
| CHAT-PRIV-6 | Every tool call, read or write, writes an append-only audit row (user, conversation, turn, tool, argument hash, result status, duration) that survives deleting the conversation. | must | W3-R34 (ESMA paras 23-24) |
| CHAT-PRIV-7 | A retention setting (admin default, per-user override, "keep forever" allowed) purges old conversations and their files through a scheduled job. | should | W3-R41, W4-42 |
| CHAT-PRIV-8 | A user can export one conversation as Markdown or JSON and all their chats, skills and attachments as one zip, and the Markdown export keeps source markers and holds no attachment bytes or secrets. | should | W1-26, W4-43, W2-37 |
| CHAT-PRIV-9 | A temporary chat is never stored as a conversation, never used for evals or memory, says so in its header and still writes audit rows for any draft, while its event buffer lives in memory or on disk only until its turn ends plus the 5-minute reattach window and its metrics rows hold no text. | should | W1-23, W2-30, critic |
| CHAT-PRIV-10 | An admin page lists assistant usage by user as counts (writes, refused calls, injection flags, freezes) without message text unless the user shared it. | could | W3-R36 |
| CHAT-PRIV-11 | Restoring a backup does not bring back chats purged after the backup unless the admin confirms, and the restore report lists how many purged chats would come back. | should | critic, extends CHAT-PRIV-4 |
| CHAT-PRIV-12 | Exports and the share link (CHAT-LIST-9) mask broker account numbers and IBANs. | should | critic |

Note on CHAT-PRIV-7: W3 suggested a 180-day default, W4 a per-user setting. Both: the admin sets the default (suggested 180 days), each user can shorten it or choose keep forever.

## 18. Observability and evaluation (OBS)

| ID | Requirement | Priority | Source |
|---|---|---|---|
| CHAT-OBS-1 | Each turn stores time to first token, model load time, prompt and completion tokens, tokens per second, model call count, tool time, outcome and stop, regenerate and edit flags, with usage requested on streamed calls. | must | W4-28, W4-29, W3-R4, W1-39, W2-33 |
| CHAT-OBS-2 | Each turn records model name and digest, prompt_version, skill id and version, custom-instruction version, thinking mode, tool catalog version, attachment hashes and grounding outcome, and the trace sheet shows them. | should | W1-36, W3-R35 |
| CHAT-OBS-3 | The answer's info popover shows the speed figures, for example "14 tok/s, first token 1.9 s, 1,240 tokens". | should | W4-28, W1-39 |
| CHAT-OBS-4 | GET /metrics exposes turn counts by outcome, time-to-first-token and tokens-per-second histograms, queue depth, model load seconds and the truncation count. | should | W4-30 |
| CHAT-OBS-5 | An admin view shows these metrics by model and prompt version, as aggregates only. | should | W2-33 |
| CHAT-OBS-6 | A thumbs-down with "share for review" ticked saves a frozen case (messages, tool results, model, prompt_version, skill version) that an admin can review, strip of personal data and promote into the eval set with one action. | should | W2-31 |
| CHAT-OBS-7 | The eval set gains cases for skill narrowing, a skill that tries to widen tools, injection in a text file, an image, a video frame and a skill body, an empty reply from thinking, resume after disconnect, Stop during a write tool, a structured question, context overflow, stale data disclosure, paper and live mixing, portfolio ambiguity, a model-computed figure, a buy recommendation request and a prompt-leak request. | must | W1-16, W2-32, W3-R45, W4-38, W3-R36, W3-R38 |
| CHAT-OBS-8 | The default model or prompt_version changes only when its eval pass rate and tool-call validity rate are no lower than the recorded baseline, CI fails on a regression, and among passing candidates the default is the one with the highest pass rate, recorded by the admin on the status page. | must | W2-32, W3-R45, W4-50, critic (folds in CHAT-PERF-1) |
| CHAT-OBS-9 | A model digest change after ollama pull marks the assistant "unverified" until the eval passes, and the status page shows the last eval date and score. | should | W3-R46 (ESMA para 13) |
| CHAT-OBS-10 | Hermetic tests replay recorded Ollama streams for both candidate models, covering reasoning deltas, the usage chunk, parallel tool calls, leaked tool-call text, invalid JSON arguments and finish_reason "length". | must | W4-48 |
| CHAT-OBS-11 | A loopback fake model server reproduces a stall before the first token, a stall mid-stream, a dropped connection, 503, 500 out of memory and malformed SSE, and each ends in a plain error and valid history within its timeout. | must | W4-49, CM (no disconnect test) |
| CHAT-OBS-12 | Status and `stonks health` report whether the model is reachable and loaded, its GPU share and its effective context. | should | W4-32 |
| CHAT-OBS-13 | A Playwright e2e on 360x640 and 390x844 viewports with the fake model covers send, stream, Stop, a tool card, the approval ticket, an attachment refusal and the axe check. | should | W4-51, critic (main e2e size) |
| CHAT-OBS-14 | The eval set adds cases for a draft during a halt, a draft on a live portfolio below its stage, a draft at the pre-open gap, a split between draft and approval, a mixed-currency total, a viewer asking for a draft, an ambiguous ticker across exchanges, a vendor-budget tool, a regenerate after a draft and a quarantined-data figure. | must | critic |
| CHAT-OBS-15 | Hermetic tests cover a server restart mid-turn, a structured question that times out and two devices on the same chat. | must | critic |
| CHAT-OBS-16 | Each turn records its share of unverified numbers and its flagged action claims, and the eval set gains cases for a claimed action with no tool call, a drawdown prompt that invites a trade suggestion and a follow-up chip that proposes a trade. | must | VR |
| CHAT-OBS-17 | No engagement figure (turns per user, session length, return rate) is a target, and every assistant metric review pairs usage with thumbs-down rate and unverified-number rate. | should | VR (Goodhart) |
| CHAT-OBS-18 | A Playwright scenario suite (ACHAT-E2E-01 to 58, `docs/design/assistant-chat-e2e.md`) drives the live chat on desktop and phone with roles and accessible names and no sleeps: the full turn, tools, interrupt and recovery, queue, composer keys, chat list, accessibility, phone, permissions and Greek. A behaviour not built yet is an expected failure with its reason. | should | Claude Code parity e2e 2026-12-09; built: `tests/e2e/test_achat_turn.py`, `tests/e2e/test_achat_tools.py`, `tests/e2e/test_achat_composer.py`, `tests/e2e/test_achat_list_a11y.py`, `tests/e2e/achat.py` |
| CHAT-OBS-19 | The e2e fake model plays a per-scenario script: thinking deltas, tool calls with delays and failures, a slow first byte, a cold load, low memory, a server error a set number of times and a stall, the same on every run. | should | Claude Code parity e2e 2026-12-09; built: `tests/e2e/fake_assistant.py`, `tests/e2e/test_achat_fake.py` |

Note on CHAT-PRIV-11 (critic, lock-screen notices): merged into CHAT-PHONE-14, so the PRIV numbers continue with backup restore and masking.

Note on CHAT-OBS-6 and CHAT-PRIV-2: admins cannot read chats. A frozen case reaches an admin only when the user ticks "share for review" on the thumbs-down.

## 19. Phone specifics (PHONE)

| ID | Requirement | Priority | Source |
|---|---|---|---|
| CHAT-PHONE-1 | Every chat function works in one column with no page-level sideways scroll down to 320x568, the lowest supported viewport, and 360x640 is the main e2e size. | must | existing, critic (aligned with CHAT-A11Y-10) |
| CHAT-PHONE-2 | Long answers, code blocks and tables scroll inside their own block on a phone, and long strings wrap. | must | existing, RS 2.3 |
| CHAT-PHONE-3 | The composer stays above the on-screen keyboard (visualViewport) and inside the safe-area insets, and the last message line stays visible with the keyboard open at 360x640. | must | W1-15, CM gap 7 |
| CHAT-PHONE-4 | Every hover action has a tap equivalent. | must | W3-R15 (PRODUCT.md) |
| CHAT-PHONE-5 | Widgets fit 360 px, charts are at least 200 px tall with tap tooltips, and tables collapse to stacked rows. | must | W3-R15 |
| CHAT-PHONE-6 | On touch keyboards Enter inserts a newline and the Send button sends. | should | derived, see note |
| CHAT-PHONE-7 | Tool cards are one line until tapped. | should | RS 2.4 |
| CHAT-PHONE-8 | Swiping from the left edge opens the chat list and a long press on a message opens an action sheet (copy, edit, branch, regenerate, feedback) with 44 px rows, and both have visible button equivalents (CHAT-PHONE-13). | should | W1-32, VR (WCAG 2.5.7, 2.5.1) |
| CHAT-PHONE-9 | The attach menu offers Camera, Photos and Files, and a pasted screenshot becomes an image chip. | should | W1-31 |
| CHAT-PHONE-10 | When a turn ends or a draft waits while the tab is hidden or the phone is locked, an opted-in user gets a web push or Telegram notice that deep-links to the message and holds no message text (CHAT-PHONE-14). | should | W1-28, W2-39, VR |
| CHAT-PHONE-11 | Dictation transcribes speech locally into the composer and never sends by itself. | could | W1-45, W2-40 |
| CHAT-PHONE-12 | The installed PWA registers a Web Share Target, so a screenshot or text shared from another app opens a new chat with it attached. | could | W1-46 |
| CHAT-PHONE-13 | Every swipe and long-press action has a visible button: a chat-list button in the header and a "More" button on every message. | must | VR (WCAG 2.5.7, 2.5.1) |
| CHAT-PHONE-14 | Web push and Telegram chat notices hold no ticker, amount, figure or answer text on a lock screen and read only "Your assistant answer is ready" or "A drafted order waits for review". | must | critic, VR (lock-screen privacy) |
| CHAT-PHONE-15 | Rotating the phone, a split-screen resize or opening the keyboard keeps the composer text, the reading position and any open sheet. | must | critic, VR |
| CHAT-PHONE-16 | At 768 px and wider, the chat list and transcript show side by side, and the context side sheet (CHAT-CONV-13) opens beside the page instead of covering it. | should | critic (tablet) |
| CHAT-PHONE-17 | Offline, the installed PWA shows cached chats read-only with an "Offline" banner, and sending follows CHAT-CONV-24. | should | critic (offline state) |
| CHAT-PHONE-18 | On a phone the chat title shares its row only with the list button and New chat, and the header chips sit under it, so the title stays readable. | should | Chat polish 2026-12-09; built: `web/src/app/pages/assistant/assistant.page.scss`, `tests/e2e/test_chat_phone.py` |
| CHAT-PHONE-19 | Under 480 px the composer bar shows the model's whole name, also while an answer runs; Expand moves into the footer's More to make room, and More also opens the model list. | should | Chat polish 2026-12-09; built: `web/src/app/pages/assistant/chat/composer-footer.ts`, `web/src/app/pages/assistant/chat/composer.ts`, `web/src/app/pages/assistant/chat/model-picker.ts`, `tests/e2e/test_chat_keys.py` |

Note on CHAT-PHONE-6 and CHAT-CONV-2: "Enter sends" is kept for hardware keyboards. On touch keyboards Enter makes a newline, as in the ChatGPT and Claude phone apps, because a mis-tap would otherwise send half a question.

Note on CHAT-PHONE-10: W1 rated it should, W2 could. Kept at should because the notify and telegram blocks already exist.

Note on CHAT-PHONE-6: owner to confirm.

## 20. Keyboard (KEY)

| ID | Requirement | Priority | Source |
|---|---|---|---|
| CHAT-KEY-1 | Ctrl/Cmd+Shift+O starts a new chat where the browser hands the key to the page (Chrome keeps it for bookmarks), Alt+N always does, and the shortcut sheet (CHAT-KEY-6) lists both. | must | existing, W1-33, critic |
| CHAT-KEY-2 | Ctrl/Cmd+Enter sends from anywhere in the composer. | must | existing |
| CHAT-KEY-3 | "/" focuses the composer when focus is not in a text field, and a settings switch turns off every single-key shortcut. | must | existing, VR (WCAG 2.1.4) |
| CHAT-KEY-4 | Enter never sends while an IME composition is active. | must | derived from CHAT-CONV-2 and CHAT-A11Y-11 |
| CHAT-KEY-5 | Ctrl/Cmd+K opens message search. | should | W1-24, W1-33 |
| CHAT-KEY-6 | Ctrl/Cmd+/ opens a shortcut sheet that lists every binding. | should | W1-33 |
| CHAT-KEY-7 | Ctrl/Cmd+Shift+C copies the last answer, and where the browser reserves that key the sheet lists the fallback. | should | W1-33 |
| CHAT-KEY-8 | Tab in an empty composer accepts the first follow-up chip without sending. | could | W1-37 |
| CHAT-KEY-9 | F6 moves focus between the conversation list, the transcript and the composer. | should | VR (WCAG 2.1.1) |
| CHAT-KEY-10 | In the transcript, Alt+Up and Alt+Down move focus between messages, and Enter on a focused message opens its action menu. | should | VR, critic (keyboard reading of long chats) |
| CHAT-KEY-11 | Every key of the chat keyboard map works as the shortcut sheet lists it on Windows, Linux and Mac, and the sheet shows each platform's keys and fallbacks. | must | Live events spec 2026-12-08 (Claude Code parity); built: `web/src/app/pages/assistant/chat/composer-keys.ts`, `web/src/app/pages/assistant/shell/shortcuts.ts`, `web/src/app/pages/assistant/shell/__snapshots__/shortcuts.spec.ts.snap`, `tests/e2e/test_chat_keys.py` |
| CHAT-KEY-12 | Esc acts in one order: close a popover, close a sheet, cancel an edit, answer No on a focused confirm card, stop a running turn, then a second Esc within 500 ms clears the draft or opens Rewind. | must | Live events spec 2026-12-08 (Claude Code parity); built: `web/src/app/pages/assistant/chat/composer-keys.ts`, `web/src/app/pages/assistant/chat/composer-keys.spec.ts`, `tests/e2e/test_chat_keys.py` |
| CHAT-KEY-13 | Chat keys ignore AltGr and IME input, and on a Mac use Ctrl with a letter, never Option. | must | Live events spec 2026-12-08 (Claude Code parity); built: `web/src/app/pages/assistant/chat/composer-keys.ts`, `web/src/app/pages/assistant/shell/shortcuts.ts` |
| CHAT-KEY-14 | Shift+Tab cycles the chat mode only while the composer is empty, and a setting turns it off. | should | Live events spec 2026-12-08 (Claude Code parity); built: `web/src/app/pages/assistant/chat/composer-keys.ts`, `web/src/app/pages/assistant/chat/composer-footer.ts`, `tests/e2e/test_chat_keys.py` |
| CHAT-KEY-15 | `GET /assistant/prompt-history` returns the person's own sent prompts, newest first, a repeat of the one before merged, in one chat or all, as a page, for Up and the history search. | should | Live events spec 2026-12-08 (Claude Code parity); built: `src/stonks/assistant/chat_store.py`, `src/stonks/app/assistant_chat.py`, `tests/integration/app/multiuser/test_assistant_chat_api.py` |
| CHAT-KEY-16 | Ctrl+C in the composer with nothing selected clears the draft and announces it, Up brings it back, and with text selected Ctrl+C copies as usual. | should | Composer keys lane 2026-12-09 (Claude Code parity); built: `web/src/app/pages/assistant/chat/composer-keys.ts` |
| CHAT-KEY-17 | The shortcut sheet stays readable at every width: long key lists wrap in their own column and "What it does" keeps room beside them. | should | Chat polish 2026-12-09; built: `web/src/app/pages/assistant/shell/shortcut-sheet.ts`, `tests/e2e/test_chat_keys.py` |

Escape and Up arrow behaviour live in CHAT-QUEUE-3, CHAT-QUEUE-5, CHAT-QUEUE-7 and CHAT-QUEUE-16.

Note on CHAT-KEY-10: critic asked for plain arrow keys, VR for Alt+Up and Alt+Down. Alt is kept because plain arrows belong to screen reader reading modes.

Note on CHAT-KEY-3: a single-key shortcut that cannot be turned off fails WCAG 2.1.4, hence the settings switch.

## 21. Trading moments (MKT)

| ID | Requirement | Priority | Source |
|---|---|---|---|
| CHAT-MKT-1 | A draft made outside regular trading hours says when it can first execute (next open in the exchange's time and the user's time) and whether its order type allows extended hours. | must | critic, scheduling/calendar.py |
| CHAT-MKT-2 | At approval the server checks the draft's limit against the latest price again, and a draft whose limit is now outside price_band of the opening price is refused with "The price moved N% since the draft". | must | critic, CM-settings (price_band=0.05) |
| CHAT-MKT-3 | A draft never crosses a session close without a recheck: a draft older than the last close shows "Re-check price" (CHAT-GENUI-10) even inside its 24-hour TTL. | must | critic, CM-settings (draft_ttl_minutes=1440) |
| CHAT-MKT-4 | A split, a dividend ex-date or a ticker change between draft and approval voids the draft with the reason. | must | critic (corporate actions) |
| CHAT-MKT-5 | When the data shows an instrument halted or in a limit-up limit-down pause, the draft card shows "Trading halted" and approval is blocked, and when the data cannot show it the card says the halt status is unknown. | should | critic (market halt) |
| CHAT-MKT-6 | In the first and last 15 minutes of a session, the turn context marks it "opening auction" or "close" and the draft card shows a wider-spread warning. | should | critic (pre-open rush) |
| CHAT-MKT-7 | During the pre-open rush, interactive turns that touch a live portfolio go ahead of other chat turns in the model queue, and the queue position is still shown. | could | critic, extends CHAT-FAIL-10 |
| CHAT-MKT-8 | On exchange holidays and half days, answers about "today" use the calendar, and drafts state the next session date. | must | critic, extends CHAT-MEM-9 |
| CHAT-MKT-9 | A draft for a portfolio whose submit window is closed says when the window opens next and stays pending until then without silently expiring. | should | critic, production/live submit window |
| CHAT-MKT-10 | During a production tick, assistant drafts for the same portfolio wait until the tick commits, and the draft card says "Waiting for today's tick to finish". | should | critic (live book race) |
| CHAT-MKT-11 | Answers about a live book never say a fill happened until the broker confirms it, and submitted but unfilled orders show as "working". | must | critic (live book) |

Note on CHAT-MKT-9 and CHAT-MKT-3: a draft waiting for its submit window still gets the price recheck of CHAT-MKT-2 at approval. "Without silently expiring" means the card says when it will expire, not that the TTL is lifted.

## 22. Screen states and first use (STATE)

| ID | Requirement | Priority | Source |
|---|---|---|---|
| CHAT-STATE-1 | When the assistant is off (no base_url), the chat page shows a plain "Assistant not set up" state with no composer, where an admin sees the setup steps and others see "Ask your admin". | must | critic, CM-settings (base_url None) |
| CHAT-STATE-2 | A user with no portfolios, holdings, watchlists or lake data, or with the viewer role, gets starter prompts that need no account data (explain a metric, look up an instrument, how the lab works, how approvals work) and never sees an error from an empty tool result. | must | critic, VR (first-use state; merges VR CONV-23) |
| CHAT-STATE-3 | The first visit shows a one-time, dismissible card that explains drafts, approval with 2FA, PAPER versus LIVE and where data comes from. | should | critic (first-time user) |
| CHAT-STATE-4 | Opening a chat whose last data is older than one session shows "Figures in this chat are from <date>" with "Refresh figures", which asks again with current data. | must | critic (stale state) |
| CHAT-STATE-5 | Long histories load in pages from the newest message, with a top loader and an inline error with Retry when a page fails. | must | critic (loading and error) |
| CHAT-STATE-6 | An empty tool result ("no bars", "no positions") shows as an empty state with the reason and the next step, never as a blank card or as "0". A list read without a search never advises a wider search, and the next step shows in the reader's language. | must | critic (empty state); polish 2026-12-09: `src/stonks/assistant/widgets/empty.py`, `web/src/app/pages/assistant/chat/widgets/empty-result.ts` |
| CHAT-STATE-7 | A draft created, an alert created or a run started shows a confirmation line with a link and is announced in the status region. | should | critic (success state) |
| CHAT-STATE-8 | A state inventory lists every chat surface (list, transcript, composer, tool card, each widget, draft card) against empty, loading, partial, error, success, stale, offline and disabled, and each cell has an e2e or component test. | must | critic |

## 23. Model switching (MODEL)

Context: two local models in Ollama, Gemma 4 12B (the default) and Qwen3.5 9B. Only one fits the 10 GB GPU, so a switch unloads one model and loads the other. Measured on 2026-12-06 with memory free: loads took 7.6 to 22 s, both models ran 100% on the GPU, and Ollama evicted the other model by itself. The same day, an Ollama restart at 0.6 GB free RAM came up with no GPU, ran every model on the processor in system RAM, and hung on loads. Stopping the scheduled task left `ollama.exe serve` running. The rows below cover the switch, every failure seen or expected, and the recovery for each. Model names in the copy are examples; the display name comes from the model profile.

| ID | Requirement | Priority | Source |
|---|---|---|---|
| CHAT-MODEL-1 | One server-side model slot owns which model is loaded, runs at most one unload or load at a time, and is the only code that asks Ollama to load or unload a model or reads `/api/ps`. | must | MS, CHAT-PERF-8; built: `src/stonks/assistant/slot.py`, `src/stonks/assistant/model_server.py`, `tests/unit/assistant/test_model_slot.py` |
| CHAT-MODEL-2 | A switch is a server record with a switch id, the person who asked, the from and to models, a start time and the time of each phase (waiting, unloading, loading, warming up, then ready, failed, cancelled or interrupted), and every open chat on the server gets each phase change as an event within 1 s. | must | MS; built: `src/stonks/assistant/slot.py`, `src/stonks/assistant/switch_store.py`, `src/stonks/app/assistant_models.py` (events route), `tests/unit/assistant/test_model_slot.py`, `tests/integration/app/multiuser/test_model_switch_api.py` |
| CHAT-MODEL-3 | While a switch runs, a one-line strip above the composer and the model chip in the chat header show the phase in words: "Unloading Gemma 4 12B", then "Loading Qwen3.5 9B, 6 s (usually about 9 s)", then "Warming up Qwen3.5 9B", then "Qwen3.5 9B is ready" for 3 s before the strip closes and the chip shows the new model. | must | existing, MS, articulate; backend built (phase events with labels in the turn stream; the agentic chat runtime holds the slot and streams status loading_model with the switch): `src/stonks/assistant/slot.py`, `src/stonks/assistant/runtime/runner.py`, `src/stonks/app/assistant_chat.py`, `tests/integration/app/multiuser/test_model_switch_api.py`; console built: `web/src/app/pages/assistant/chat/switch-strip.ts`, `web/src/app/pages/assistant/chat/switch-strip.spec.ts`, `tests/e2e/test_chat_model_switch.py` |
| CHAT-MODEL-4 | The "usually about N s" estimate is the median of the last 10 successful loads of that model on this server (Ollama's load_duration), rounded to whole seconds, with fewer than 3 recorded loads the strip says "First loads on this server can take up to a minute", and no percentage bar or invented progress is ever shown. | must | MS, fortify (progress estimation); built: `src/stonks/assistant/slot.py` (estimate), `tests/unit/assistant/test_model_slot.py` |
| CHAT-MODEL-5 | When the elapsed load time passes twice the estimate (at least 30 s), the strip adds "Taking longer than usual" and Cancel switch, and the elapsed seconds keep counting. | must | existing, fortify (graduated latency messages); backend built (slow flag, re-sent at the mark): `src/stonks/assistant/slot.py`, `tests/unit/assistant/test_model_slot.py`; console built: `web/src/app/pages/assistant/chat/switch-strip.ts`, `web/src/app/pages/assistant/chat/switch-strip.spec.ts` |
| CHAT-MODEL-6 | Every switch step has a time bound (reachability probe 3 s, unload 15 s, load `load_timeout_seconds` default 240 s, warm-up 30 s), so a switch always ends in ready, failed or cancelled within 300 s and never holds the model slot longer. Past its bound a load goes on in the background (CHAT-MODEL-40): the switch ends as `load_slow` ("still loading"), not as a stuck server. | must | P49, MS (incident load hung over 300 s); built: `src/stonks/assistant/settings.py` (ModelSlotSettings), `src/stonks/assistant/slot.py`, `tests/unit/assistant/test_model_slot.py` |
| CHAT-MODEL-7 | Cancel switch, a 44 px button on the strip (and Escape in an empty composer when no turn runs), stops the switch within 2 s by aborting the load request, and the chat goes back to its previous model, with "Gemma 4 12B was unloaded. Going back takes about 9 s" and normal load progress when that model was already unloaded. | must | existing, fortify (cancel and undo); backend built (cancel route, load back): `src/stonks/app/assistant_models.py`, `tests/unit/assistant/test_model_slot.py`, `tests/integration/app/multiuser/test_model_switch_api.py`; console built: `web/src/app/pages/assistant/chat/switch-strip.ts`, `web/src/app/pages/assistant/chat/switch-strip.spec.ts`, `web/src/app/pages/assistant/chat/composer.ts`, `web/src/app/pages/assistant/chat/composer-model.spec.ts`, `tests/e2e/test_chat_model_switch.py` |
| CHAT-MODEL-8 | During a switch the composer stays usable, a message sent then is held under the strip as "Sends when Qwen3.5 9B is ready" with Cancel, it starts once the model is ready, and if the switch fails it goes back into the composer as unsent text with its attachments. | must | existing, journey, CHAT-CONV-19; backend built (a failed switch ends the turn with done.unsent): `src/stonks/app/assistant.py`, `tests/integration/app/multiuser/test_model_switch_api.py`; console built: `web/src/app/pages/assistant/chat/chat-session.ts`, `web/src/app/pages/assistant/chat/chat-session-model.spec.ts` |
| CHAT-MODEL-9 | A pick made while an answer streams or a tool call runs never interrupts that turn: the turn finishes on its model, the chip shows "Qwen3.5 9B after this answer", and the switch starts when the turn ends, while "Stop and switch" stops the turn by the CHAT-FAIL-5 and CHAT-FAIL-8 rules (a running write completes or rolls back) before the switch starts. | must | existing, journey, CHAT-FAIL-8; backend built (a switch waits for running turns): `src/stonks/assistant/slot.py`, `tests/unit/assistant/test_model_slot.py`; console built (the chat keeps its pick, `src/stonks/app/assistant_chat.py`, "after this answer", Stop and switch): `web/src/app/pages/assistant/chat/model-picker.ts`, `web/src/app/pages/assistant/chat/model-picker.spec.ts`, `web/src/app/pages/assistant/chat/chat-session-model.spec.ts`, `tests/integration/app/multiuser/test_assistant_chat_api.py`, `tests/e2e/test_chat_model_switch.py` |
| CHAT-MODEL-10 | Quick picks resolve to the last one: picks within 1 s are merged, a pick during a load cancels that load and queues the newest pick so at most one load is ever in flight, a pick back to the loaded model cancels a waiting switch with no unload, and each turn records only the model that answered it. | must | fortify (double action); built: `src/stonks/assistant/slot.py`, `tests/unit/assistant/test_model_slot.py` |
| CHAT-MODEL-11 | A switch never withdraws, changes or re-runs a pending draft, the draft card keeps the model that drafted it, and Approvals works whichever model is loaded or when none is. | must | CHAT-QUEUE-9; built by construction: the slot never touches drafts (`src/stonks/assistant/slot.py`) |
| CHAT-MODEL-12 | When the reachability probe fails, the switch fails before anything is unloaded with "The model server is not answering. Retrying in 15 s" and Retry now, the server retries after 5, 15, 30 and 60 s and then every 60 s while a chat waits, and the chat keeps the offline functions of CHAT-FAIL-2. | must | existing, P49, CHAT-FAIL-2; built: `src/stonks/assistant/slot.py`, `tests/unit/assistant/test_model_slot.py`, `tests/integration/app/multiuser/test_model_switch_api.py`; console built: `web/src/app/pages/assistant/chat/switch-strip.ts`, `web/src/app/pages/assistant/chat/switch-strip.spec.ts`, `tests/e2e/test_chat_model_switch.py` |
| CHAT-MODEL-13 | When Ollama answers `/api/version` but `/api/ps`, `/api/tags` or a load does not return within its bound (a stuck server), the switch fails with "The model server is stuck. Your admin has been told", admins get one health alert, and the slot sends no further load until a `/api/ps` probe answers, so requests never pile up behind it. | must | MS (2026-12-06 incident), P49 (one refresh at a time); built: `src/stonks/assistant/slot.py`, `tests/unit/assistant/test_model_slot.py` |
| CHAT-MODEL-14 | Before unloading anything the slot checks the target model against `/api/tags` (cached 60 s), and a missing model fails the switch with "Qwen3.5 9B is not installed on the server" while the current model stays loaded, admins also see "Run: ollama pull qwen3.5:9b-q4_K_M", and the picker marks the model "Not installed". | must | CHAT-FAIL-24, CHAT-FAIL-16; built: `src/stonks/assistant/slot.py`, `tests/unit/assistant/test_model_slot.py` |
| CHAT-MODEL-15 | A load that Ollama rejects (a damaged model file, an unknown format, a runner that exits) fails the switch with "Qwen3.5 9B could not load. The model file may be damaged", the raw error goes to admins only, the picker shows "Load failed, try again at 15:42" for 10 minutes (an admin can clear it), and the slot loads the server default once. | must | CHAT-FAIL-16, fortify; built: `src/stonks/assistant/slot.py`, `tests/unit/assistant/test_model_slot.py` |
| CHAT-MODEL-16 | Before a load the slot compares the model's size with free system RAM and with the GPU memory free after the unload, and when free RAM is below the model size plus 2 GB the switch does not start, the current model stays loaded, and the person sees "Not enough free memory on the server to load Qwen3.5 9B. Try again in a few minutes". | must | MS (the PC ran out of RAM on 2026-12-06), CHAT-FAIL-22; partial: free RAM is checked (`src/stonks/assistant/memory.py`, `tests/unit/assistant/test_model_slot.py`); GPU memory is not |
| CHAT-MODEL-17 | An out-of-memory error during a load shows "The server ran out of memory while loading Qwen3.5 9B", the slot unloads every model, waits 10 s and loads the server default once, and after 3 failed loads in 10 minutes switching pauses for 10 minutes with "Model switching is paused after repeated failures. Try again at 15:42", so the server never loops on loads. | must | P49, CHAT-FAIL-16; built: `src/stonks/assistant/slot.py`, `tests/unit/assistant/test_model_slot.py` |
| CHAT-MODEL-18 | After every load the slot reads `/api/ps`, a model whose size_vram is below its size shows "Qwen3.5 9B is running partly on the processor, so answers will be slow", and a size_vram of 0 also marks health degraded with "The model server has no GPU. Restart the Ollama server task once memory is free". | must | MS (the 15:04 restart ran 100% on CPU), CHAT-PERF-3; built: `src/stonks/assistant/slot.py`, `tests/unit/assistant/test_model_slot.py` |
| CHAT-MODEL-19 | After any failed or interrupted step the slot rebuilds its view of what is loaded from `/api/ps` within 5 s instead of assuming, and the chip shows that model or "No model loaded". | must | fortify (partial state); built: `src/stonks/assistant/slot.py`, `tests/unit/assistant/test_model_slot.py` |
| CHAT-MODEL-20 | After each switch `/api/ps` must list only the target model, any other model is unloaded with keep_alive 0 within 15 s, and if it stays loaded health warns "Two models are loaded. Check OLLAMA_MAX_LOADED_MODELS=1". | must | CHAT-PERF-8, CHAT-PERF-3; built: `src/stonks/assistant/slot.py`, `tests/unit/assistant/test_model_slot.py` |
| CHAT-MODEL-21 | When Ollama restarts or drops the connection mid-answer, the partial answer is kept and labelled "The model server restarted during this answer" with Retry, a turn that ran a write tool is never resent by itself, and the next turn shows normal load progress. | must | CHAT-FAIL-6, CHAT-QUEUE-12; built: `src/stonks/assistant/loop.py`, `tests/unit/assistant/test_thinking_rules.py` |
| CHAT-MODEL-22 | When the Stonks app restarts mid-switch, a background task after startup (never before the app serves) reads `/api/ps` within 5 s to learn the loaded model, marks the open switch interrupted, and its chat shows "The switch to Qwen3.5 9B was interrupted by a restart" with Try again. | must | P49, CHAT-FAIL-20; built: `src/stonks/assistant/slot.py`, `src/stonks/app/services.py`, `tests/unit/assistant/test_model_slot.py` |
| CHAT-MODEL-23 | A dropped device connection never cancels a switch: it continues on the server, and on reconnect the client reads it by switch id and shows the current phase or the result without starting a second switch. | must | CHAT-FAIL-4; built: `src/stonks/app/assistant_models.py`, `tests/unit/assistant/test_model_slot.py`, `tests/integration/app/multiuser/test_model_switch_api.py` |
| CHAT-MODEL-24 | Reopening a closed tab shows a running switch with its phase and the elapsed time from the server start time, and a switch that ended while the person was away shows one return line (CHAT-FAIL-25): "Switched to Qwen3.5 9B while you were away" or "The switch to Qwen3.5 9B failed: not enough free memory". | must | existing, CHAT-FAIL-25, fortify (return state); backend built (list your switches since a time): `src/stonks/app/assistant_models.py`, `tests/integration/app/multiuser/test_model_switch_api.py`; console built: `web/src/app/pages/assistant/shell/model-slot-store.ts`, `web/src/app/pages/assistant/shell/model-slot-store.spec.ts`, `web/src/app/pages/assistant/chat/switch-strip.ts`, `web/src/app/pages/assistant/chat/switch-strip.spec.ts` |
| CHAT-MODEL-25 | Turns, switches and warm-ups from all people share one first-in, first-out queue, a switch never interrupts another person's running turn, and a waiting person sees "Waiting for the model: another chat is using Gemma 4 12B. Your switch starts after 1 request, about 40 s" with Cancel, where the estimate adds the median turn time and the load estimates ahead. Owner to confirm. | must | CHAT-FAIL-9, journey (shared GPU); backend built (one queue, wait events): `src/stonks/assistant/slot.py`, `tests/unit/assistant/test_model_slot.py`; owner to confirm |
| CHAT-MODEL-26 | Before a switch the picker says when another chat uses the loaded model, "Another chat is using Gemma 4 12B. Switching adds about 9 s for both of you", without naming the other person. | should | existing, journey, CHAT-PRIV; backend built (others_using): `src/stonks/assistant/slot.py`, `tests/unit/assistant/test_model_slot.py`; console built: `web/src/app/pages/assistant/chat/model-picker.ts`, `web/src/app/pages/assistant/chat/model-picker.spec.ts` |
| CHAT-MODEL-27 | Opening or focusing a chat warms its model (CHAT-PERF-6) only when the loaded model has had no request for 60 s and nobody waits, and after more than 6 switches in 10 minutes the picker says "The model has switched often in the last 10 minutes. Each switch makes everyone wait" and the status page suggests locking chats to the default model. | should | existing, fortify (thrash), CHAT-PERF-6; backend built (warm route, busy flag): `src/stonks/assistant/slot.py`, `src/stonks/app/assistant_models.py`, `tests/unit/assistant/test_model_slot.py`; console built (warm through the slot, picker line): `web/src/app/pages/assistant/shell/model-slot-store.ts`, `web/src/app/pages/assistant/shell/model-slot-store.spec.ts`, `web/src/app/pages/assistant/chat/model-picker.ts`, `web/src/app/pages/assistant/chat/model-picker.spec.ts`; the status page hint is not built |
| CHAT-MODEL-28 | Briefings and the research loop never start a switch while an interactive request waits, use the loaded model when their settings allow it, and a switch they start shows in chats as "Loading Gemma 4 12B for a scheduled task". | should | CHAT-FAIL-10; partial: scheduled calls queue behind people (`src/stonks/app/assistant.py` SlotBoundModel, `tests/unit/assistant/test_model_slot.py`); briefings still use the default model |
| CHAT-MODEL-29 | A message with an image and a model without vision is held with "Qwen3.5 9B cannot read images. Remove the image or switch to Gemma 4 12B", the picker shows that before the switch, and the image is never dropped without telling the person. | must | existing, CHAT-CONV-15, CHAT-PERF-4; partial: the picker says it before the switch (`web/src/app/pages/assistant/chat/model-picker.ts`, `web/src/app/pages/assistant/chat/model-picker.spec.ts`); holding the message is not built |
| CHAT-MODEL-30 | The research loop and research tools run only on a model whose profile has a training cutoff, the loop never switches to a model without one, and in a chat on such a model the Tools menu shows research off with "Research needs a model with a known training cutoff. Qwen3.5 9B has none". | must | existing, MS (Qwen3.5 states no official cutoff), `src/stonks/assistant/settings.py` model_cutoff; backend built: `src/stonks/app/assistant_research.py`, `src/stonks/app/assistant_models.py` (research per model), `tests/unit/assistant/test_model_choice.py`; console: the picker says research is off for that model (`web/src/app/pages/assistant/chat/model-picker.ts`, `web/src/app/pages/assistant/chat/model-picker.spec.ts`); the Tools menu line is not built |
| CHAT-MODEL-31 | On a phone the strip wraps to at most 2 lines at 320 px with no sideways scroll, Cancel switch is 44 px, and tapping the model chip opens the picker as a bottom sheet that gives each model's state: "Loaded", "About 9 s to load", "Not installed", "Load failed, try again at 15:42" or "Locked by your admin". | must | existing, CHAT-PHONE-1, CHAT-A11Y-3, impeccable; console built: `web/src/app/pages/assistant/chat/model-picker.ts`, `web/src/app/pages/assistant/chat/model-picker.spec.ts`, `web/src/app/pages/assistant/chat/switch-strip.ts`, `web/src/app/pages/assistant/chat/switch-strip.spec.ts`, `tests/e2e/test_chat_model_switch.py` at 360x640; the backend gives each state_text (`src/stonks/app/assistant_models.py`) |
| CHAT-MODEL-32 | The status region announces each switch phase once when it starts ("Switching to Qwen3.5 9B", "Qwen3.5 9B is ready", "Model switch failed: not enough free memory"), the elapsed seconds sit outside every live region, focus never moves on a phase change, and with reduced motion the strip shows no spinner or pulse, only text and a static icon. | must | existing, CHAT-A11Y-5, CHAT-A11Y-15, impeccable; console built: `web/src/app/pages/assistant/chat/switch-strip.ts`, `web/src/app/pages/assistant/chat/switch-strip.spec.ts`, `tests/e2e/test_chat_model_switch.py` |
| CHAT-MODEL-33 | The admin status page has a model block with the loaded model, its GPU share, VRAM used, the Ollama version, the median and last load time per model, switches and failed switches in the last 24 hours with reasons, queue length and the current switch phase, plus "Load default model", "Unload all models" and "Lock chats to the default model", each written to the audit log. | should | CHAT-OBS-12, CHAT-CONV-15 note; backend built (admin block, actions, audit): `src/stonks/app/assistant_models.py`, `tests/integration/app/multiuser/test_model_switch_api.py`; the status page block is UI work |
| CHAT-MODEL-34 | `stonks health` and the health page report the model server as ok, degraded (partly on the processor, no GPU, two models loaded, last load over 3 times the median, switching paused) or down (probe failing for 2 minutes), each with its fix line, admins are notified once per incident, and an outage never opens a trading halt. | must | P49 (health says what is degraded), CHAT-FAIL-18; built: `src/stonks/assistant/slot.py`, `src/stonks/app/degraded.py`, `tests/unit/assistant/test_model_slot.py` |
| CHAT-MODEL-35 | The deploy docs give the Ollama restart steps that first end any leftover `ollama.exe serve` and `llama-server.exe`, because stopping the scheduled task leaves the server running, and show how to confirm the GPU from the `inference compute` line in the server log. | should | MS (orphaned serve after Stop-ScheduledTask); built: `docs/deploy.md` |
| CHAT-MODEL-36 | Each switch is stored with its id, requester, models, phase times, outcome and error code, the raw error is in error_detail for admins only, and GET /metrics adds switch counts by outcome, load seconds per model and queue wait. | must | CHAT-OBS-1, CHAT-OBS-4; built: `src/stonks/assistant/switch_store.py`, `src/stonks/assistant/slot.py`, `src/stonks/app/schedule.py`, `tests/unit/assistant/test_model_slot.py` |
| CHAT-MODEL-37 | Hermetic tests with a loopback fake Ollama cover a refused probe, a stuck `/api/ps`, a missing model, a rejected load, out of memory, a load past its bound, a CPU-only load, a second model left loaded and a restart mid-answer, each ending in its message and a correct slot state within its bound, and a Playwright e2e at 360x640 checks the strip phases, Cancel switch and the announcements. | must | existing, CHAT-OBS-11, P49 (a test per stall); partial: hermetic tests with an in-process fake Ollama (`src/stonks/assistant/fake_ollama.py`, `tests/unit/assistant/test_model_slot.py`); Playwright e2e at 360x640 with a fake model slot: `tests/e2e/test_chat_model_switch.py` |
| CHAT-MODEL-38 | When an admin locks chats to the default model, the picker shows the others as "Locked by your admin", and a chat on another model switches at its next turn with the transcript line "Your admin set Gemma 4 12B for all chats". | should | existing, CHAT-CONV-15 note; backend built (lock, notice): `src/stonks/assistant/slot.py`, `src/stonks/app/assistant.py`, `tests/integration/app/multiuser/test_model_switch_api.py`; console built: `web/src/app/pages/assistant/chat/model-picker.ts`, `web/src/app/pages/assistant/chat/model-picker.spec.ts`, `tests/integration/app/multiuser/test_assistant_chat_api.py` |
| CHAT-MODEL-39 | The composer has a model picker that lists every catalog model with its one-line hint (`[[assistant.models]] hint`) and state, defaults to the server default model (Gemma 4 12B), keeps each chat's pick on the chat, can be changed at any time in a conversation, and each answer shows the model that wrote it. | must | owner decision 2026-12-06, MS; existing, built: `src/stonks/app/assistant_chat.py`, `src/stonks/assistant/settings.py`, `web/src/app/pages/assistant/chat/model-picker.ts`, `web/src/app/pages/assistant/chat/model-picker.spec.ts`, `web/src/app/pages/assistant/chat/message-answer.ts`, `tests/integration/app/multiuser/test_assistant_chat_api.py`, `tests/e2e/test_chat_model_switch.py` |
| CHAT-MODEL-40 | A model load is never cut short by a caller's time bound: Ollama aborts a load whose client closes the connection, so every load (the warm-up, a switch) runs in one background task per server and model with no read timeout and a 30 minute ceiling, a second caller joins the running load, and `POST /api/assistant/warm` answers within about a second while the status reports `loading` and `loadingSince`. | must | Incident 2026-12-08 (a 7 GB model on a disk busy with Windows Update took over 90 s; both the warm call and the switch closed at 90 s and Ollama aborted the load twice), P49; built: `src/stonks/assistant/model_load.py`, `src/stonks/assistant/model_server.py`, `src/stonks/assistant/ollama.py`, `tests/unit/assistant/test_model_load.py`, `tests/integration/app/multiuser/test_assistant_chat_api.py` |

Note on CHAT-MODEL-6 and CHAT-FAIL-15: the load bound was the 90 s cold first-byte bound of CHAT-FAIL-15. On 2026-12-08 a slow disk needed more than 90 s, and closing the connection at the bound made Ollama abort the load, so the bound is now 240 s and only limits the wait: the load itself goes on (CHAT-MODEL-40). The load runs as a switch phase with its own progress, and the 90 s first-byte bound counts after the load.

Note on CHAT-MODEL-25: strict first-in, first-out is fair and easy to predict, but two people on different models can make the slot switch on every turn. Grouping requests by loaded model would switch less but can make one person wait behind several turns. CHAT-MODEL-27 limits the cost, and the owner decides (open question CHAT6 in [open-questions.md](open-questions.md)).

Note on CHAT-MODEL-18 and CHAT-FAIL-19: CHAT-MODEL-18 detects processor placement and says so (must). The slow-mode offer to turn thinking off in CHAT-FAIL-19 stays could.

## 24. Thinking mode (THINK)

Measured on 2026-12-06: Qwen3.5 9B thinks by default and took 21 to 33 s to its first answer token on a short prose question, spending 2,000 to 2,800 tokens. With max_tokens 1024 it gave no answer in 3 of 3 tries and in 6 of 44 eval calls. Gemma 4 12B answered in about 2 s.

| ID | Requirement | Priority | Source |
|---|---|---|---|
| CHAT-THINK-1 | Thinking is off by default for every new chat and for scheduled jobs, and with it off the server sends think=false explicitly, so a model that thinks by default does not think. | must | existing, MS (Qwen3.5 model card), CHAT-CONV-10; built: `src/stonks/assistant/model.py` sends reasoning_effort "none" (Ollama 0.40 ignores think on /v1), `tests/unit/assistant/test_model_choice.py`; agentic chat: a new chat starts with thinking off and the composer switch off (`web/src/app/pages/assistant/chat/composer.ts`, `web/src/app/pages/assistant/chat/composer-model.spec.ts`) |
| CHAT-THINK-2 | Reasoning that arrives while thinking is off is kept out of the answer text, stored as reasoning, and counted on the turn as thought while off. | should | CHAT-STREAM-7; built: `src/stonks/assistant/loop.py`, `tests/unit/assistant/test_thinking_rules.py` |
| CHAT-THINK-3 | Turning thinking on shows "Thinking makes answers slower: about 25 s before the answer starts with Qwen3.5 9B", from that model's median time to the first answer token, or "Thinking can add 30 s or more" when there is no history. | should | existing, MS (eval timings), articulate; backend built (median time to the first answer per model): `src/stonks/app/assistant_models.py`, `src/stonks/assistant/store.py`; console built: `web/src/app/pages/assistant/chat/composer.ts`, `web/src/app/pages/assistant/chat/composer-model.spec.ts` |
| CHAT-THINK-4 | Each model call with thinking on is bounded by the reasoning budget (CHAT-PERF-5) and `think_timeout_seconds` (an [assistant] setting, default 60), and when either runs out the server ends the reasoning, asks for the answer with thinking off in the same turn, and labels it "Thinking stopped at the 60 s limit". | must | P49, CHAT-PERF-5; built: `src/stonks/assistant/loop.py`, `tests/unit/assistant/test_thinking_rules.py` |
| CHAT-THINK-5 | While the model thinks, the status line shows "Thinking, 12 s" with "Answer now", which ends the reasoning within 2 s and asks for the answer without more thinking. | should | journey; backend built (answer-now route): `src/stonks/assistant/loop.py`, `src/stonks/api/routers/assistant.py`, `tests/unit/assistant/test_thinking_rules.py`; the button is UI work |
| CHAT-THINK-6 | An answer that comes back empty, or ends at the token limit with no answer text, is never shown as an empty bubble: the server retries once with thinking off and labels the result "Thinking used all its room, so this answer was written without thinking", and if the retry is also empty the bubble says "The model gave no answer. Try again, or ask a shorter question" with Retry. | must | MS (6 of 44 eval calls empty), CHAT-OBS-7; built: `src/stonks/assistant/loop.py`, `tests/unit/assistant/test_thinking_rules.py` |
| CHAT-THINK-7 | On a model that cannot think, the Thinking switch is disabled with "Gemma 4 12B does not support thinking", the chat keeps the person's choice and applies it again on a model that can, and the transcript notes the change once. | must | existing, CHAT-PERF-4, CHAT-CONV-15; backend built (thinking_off notice, choice kept): `src/stonks/app/assistant.py`; console built: `web/src/app/pages/assistant/chat/composer.ts`, `web/src/app/pages/assistant/chat/composer-model.spec.ts` |
| CHAT-THINK-8 | With tools, the thinking bounds apply to each model call, the status line says "Thinking, step 2", and reasoning time counts toward the turn deadline (CHAT-FAIL-1). | should | CHAT-FAIL-1; backend built (step on thinking events): `src/stonks/assistant/loop.py`, `tests/unit/assistant/test_thinking_rules.py` |
| CHAT-THINK-9 | An admin can turn thinking off for every chat, and the switch then shows "Thinking is turned off by your admin". | should | existing, CHAT-OBS-8; built: `src/stonks/assistant/settings.py` (thinking_allowed), `src/stonks/app/assistant.py`; console built: `web/src/app/pages/assistant/chat/composer.ts`, `web/src/app/pages/assistant/chat/composer-model.spec.ts` |
| CHAT-THINK-10 | The status region announces "Thinking" once when reasoning starts and "Answer started" once when the answer starts, Answer now is a 44 px button, and with reduced motion the Thinking label does not pulse. | must | existing, CHAT-A11Y-5, CHAT-A11Y-15; partial: "Thinking" is announced once by the status line (`web/src/app/pages/assistant/chat/status-line.ts`); Answer now is not built in the agentic chat |
| CHAT-THINK-11 | Each turn records thinking on or off, reasoning tokens, reasoning seconds and whether the empty-answer retry or the time limit fired, and the eval set runs every case for both models with thinking on and off, including a prose question that must produce text, the empty-answer retry and the time limit. | must | CHAT-OBS-2, CHAT-OBS-7; partial: each turn records it (`src/stonks/assistant/store.py`, `tests/unit/assistant/test_thinking_rules.py`); the eval set does not yet run both models on and off |
| CHAT-THINK-12 | The Thinking choice is kept per chat across a model switch, a reload and another device. | should | existing, CHAT-CONV-10; built: `src/stonks/assistant/store.py`, `src/stonks/app/assistant.py`, `tests/integration/app/multiuser/test_model_switch_api.py`; agentic chat: `src/stonks/app/assistant_chat.py` keeps thinking and model on the chat, `web/src/app/pages/assistant/chat/composer.ts`, `web/src/app/pages/assistant/chat/composer-model.spec.ts` |
| CHAT-THINK-13 | The composer has a per-chat Thinking switch (role switch, off by default) beside the model picker, shown only when a catalog model can think as the server reports it, disabled with its reason on a model that cannot or when an admin turned thinking off, and with it on the reasoning streams into the collapsed "Thinking, N s" block above the answer, never into the answer text and never read out until it is opened. | must | owner decision 2026-12-06; existing, built: `web/src/app/pages/assistant/chat/composer.ts`, `web/src/app/pages/assistant/chat/composer-model.spec.ts`, `web/src/app/pages/assistant/chat/thinking-block.ts`, `tests/e2e/test_chat_model_switch.py` |
| CHAT-THINK-14 | Each model call that reasons is its own reasoning segment, numbered from 0 within the turn; its end carries its duration, and the message keeps `reasoningSegments` (text, duration and the answer part it follows) while `reasoning_ms` stays the total. | must | Live events spec 2026-12-08 (Claude Code parity); built: `src/stonks/assistant/chat_loop.py`, `src/stonks/assistant/agui.py`, `tests/unit/assistant/test_live_events.py` |
| CHAT-THINK-15 | While a segment streams, its block shows the last three lines of reasoning in a fixed height, hidden from screen readers. | should | Live events spec 2026-12-08 (Claude Code parity); built: `web/src/app/pages/assistant/chat/thinking-block.ts`, `web/src/app/pages/assistant/chat/thinking-block.spec.ts` |
| CHAT-THINK-16 | When a segment ends its block collapses to "Thought for {d}", a disclosure that shows the whole text. | must | Live events spec 2026-12-08 (Claude Code parity); built: `web/src/app/pages/assistant/chat/thinking-block.ts`, `web/src/app/pages/assistant/chat/thinking-block.spec.ts` |
| CHAT-THINK-17 | Verbose (Alt+O, Ctrl+O on a Mac) opens every thinking block and tool row of the chat and keeps them open. | should | Live events spec 2026-12-08 (Claude Code parity); built: `web/src/app/pages/assistant/chat/view-prefs.ts`, `web/src/app/pages/assistant/chat/thinking-block.ts`, `web/src/app/pages/assistant/chat/tools/tool-row.ts`, `web/src/app/pages/assistant/chat/view-prefs.spec.ts` |

Note on CHAT-THINK-1: the eval run found Qwen3.5 9B thinking on every call because the OpenAI-compatible client sent no think flag. Checked on 2026-12-06 against Ollama 0.40.21: `/v1/chat/completions` ignores a `think` field, and `reasoning_effort: "none"` turns Qwen3.5 thinking off (3 completion tokens instead of about 200). Stonks sends `"none"` with thinking off and `"medium"` with it on, so the native /api/chat route (CHAT-PERF-2) is not needed for this.

## Conflicts resolved (summary)

1. Disconnect versus Stop: research.md 2.2 said a disconnect cancels. Now a disconnect never cancels and Stop has its own route (CHAT-FAIL-4, CHAT-FAIL-5).
2. One turn per conversation versus per user: per user (CHAT-FAIL-9).
3. Per-chat model picker versus one model on 10 GB: picker kept, one model loaded, switches shown, admin lock (CHAT-CONV-15, CHAT-PERF-8).
4. Compaction thresholds: 50% amber, 70% summary, 80% ceiling (section 10 note).
5. Context floor: 32k must, 64k recommended (section 10 note).
6. Video frames on the server versus in the browser: browser (CHAT-ATT-4).
7. "All MCP tools by default" versus small-model tool choice: reachable by default, at most about 20 schemas per request (CHAT-MCP-2).
8. Memory: standing instructions should, explicit memory could, implicit memory never (CHAT-MEM-11, CHAT-MEM-12).
9. Feedback cases versus "admins cannot read chats": only cases the user shares (CHAT-OBS-6).
10. Temporary chat versus append-only audit: audit rows still written (CHAT-PRIV-9).
11. "/" focus versus "/" skill menu: depends on focus (section 7 note).
12. Enter sends versus phone newline: hardware keyboards send, touch keyboards newline (section 19 note).
13. Follow-up chips should versus could: could, for GPU cost (section 1 note).
14. Status announcements: the log is silent, one status region announces (CHAT-A11Y-1, CHAT-A11Y-5).
15. Approval in chat versus Approvals page: Approvals only, no Approve button in chat (CHAT-GENUI-1, CHAT-GENUI-10).
16. Moving on with a pending draft: the draft stays pending until it expires (CHAT-QUEUE-9). Confirmed by the owner (CHAT1).
17. Edit or regenerate after a draft: confirm, then withdraw with "Replaced by version N" (CHAT-QUEUE-13).
18. Turn deadline versus cold load and 8 steps: turn_deadline_seconds 300 from the first token, cold load capped apart, waits excluded (CHAT-FAIL-1, CHAT-TOOL-22).
19. Undo window versus prompt purge: 10 s toast, 7 days Recently deleted, then purge (CHAT-LIST-3, CHAT-PRIV-3). Confirmed by the owner (CHAT3).
20. Lowest viewport 320 versus 360 px: 320x568 lowest, 360x640 main e2e (CHAT-PHONE-1, CHAT-A11Y-10).
21. Client queue versus reload and second device: queue stored on the server (CHAT-QUEUE-11).
22. Temporary chat versus reattach and metrics: buffer kept for the turn plus 5 minutes, metrics without text (CHAT-PRIV-9).
23. Purge versus Approvals back-link and shared cases: "Conversation deleted", shared cases keep a frozen copy (CHAT-PRIV-3).
24. Summary versus branches: one summary per branch (CHAT-MEM-6).
25. Offline send versus never send offline: send on return within 5 minutes, else back to the composer (CHAT-CONV-24).
26. Arrow keys versus Alt+arrows for message focus: Alt+arrows (CHAT-KEY-10).
27. Date at the top of the prompt versus prompt cache: per-turn values after the stable prefix (CHAT-MEM-9, CHAT-PERF-13).
28. Duplicate proposals merged into one row each: partial results (CHAT-TOOL-17), chart table view (CHAT-GENUI-20), live draft status (CHAT-GENUI-19), deleted skill (CHAT-SKILL-12), clock (CHAT-FAIL-23), missing model (CHAT-FAIL-24), forced colors (CHAT-A11Y-17), lock-screen notices (CHAT-PHONE-14), rotation (CHAT-PHONE-15), first-use starters (CHAT-STATE-2).

29. Cold first byte versus a switch: the load phase of a switch has its own bound (240 s, CHAT-MODEL-6), the load goes on past it (CHAT-MODEL-40), and the first-byte bound counts after it.
30. Warm on open versus a shared GPU: a chat warms its model only when nobody else is using or waiting for the loaded one (CHAT-MODEL-27).
31. Slow mode could versus detecting CPU placement: detection and the message are must, the thinking-off offer stays could (CHAT-MODEL-18, CHAT-FAIL-19).

Owner to confirm: items 2, 12 and 13, and the queue order in CHAT-MODEL-25. Items 16 and 19 and the former open questions are decided in [decisions.md](decisions.md).

## Out of scope for v1

Large could-haves, kept for later:

- Local voice dictation (CHAT-PHONE-11) and Read aloud (CHAT-MSG-11).
- Web Share Target from other phone apps (CHAT-PHONE-12).
- Internal read-only share links (CHAT-LIST-9).
- Explicit "remember this" memory store (CHAT-MEM-12).
- search_my_chats tool over past conversations (CHAT-MCP-7).
- Built-in skills published as MCP prompts (CHAT-SKILL-11).
- Model-written plan checklist (CHAT-TOOL-14). Code-run skill checklists (CHAT-SKILL-9) stay in v1 as should.
- Watchlist editing from chat (CHAT-GENUI-17).
- Admin usage page by user (CHAT-PRIV-10).
- Slow mode on CPU offload (CHAT-FAIL-19).
- Regenerate with another model (CHAT-MSG-9) and Save to journal (CHAT-MSG-10).
- Free-form generated UI with A2UI and third-party MCP Apps in sandboxed iframes (RS 2.4). The fixed widget catalog covers v1.

Out of scope decisions (critic):

- CHAT-OOS-1: chatting with the assistant from Telegram. Telegram only carries notices (CHAT-PHONE-10). Stated because the Telegram block exists and users may expect it.
- CHAT-OOS-2: options drafts are never offered. Options questions get read-only answers from options research, in line with the options block being research only.
- CHAT-OOS-3: shared or team chats with more than one user in one conversation.
- CHAT-OOS-4: short-selling drafts. A sell larger than the position is refused (CHAT-SAFE-31).
- CHAT-OOS-5: the owner-chosen defaults are marked "Owner to confirm" in this document.
- Restarting the Ollama server from the app. It needs rights over the host's scheduled tasks, so v1 gives the steps (CHAT-MODEL-35) and the health fix line instead.
- Two models loaded at once. The 10 GB GPU holds one (CHAT-PERF-8).
- Also later: skill dry run (CHAT-SKILL-14), message links (CHAT-MSG-15), lang attributes (CHAT-A11Y-20), live-portfolio queue priority (CHAT-MKT-7).

## Sources not confirmed by the sweeps

- Perplexity export and citation behaviour, LM Studio branching and speed display, and Microsoft Copilot "Think Deeper" were not confirmed (W1).
- Steyer's book text and an OpenAI memory help page could not be opened in full (W2). CHAT-MEM-11 and CHAT-MEM-12 rest on HAX, NN/g and Claude's memory docs.
- The gemma4:12b tag was not seen in the Ollama library (RS M3, CM).
- The intent review (VR) did no new web research and tested nothing in the running app. The Ollama prompt-prefix cache behind CHAT-PERF-13 needs checking on the installed version.


## Changes from the first list

Counts of numbered requirements (the retired CHAT-CONV-1, now the goal statement, is not counted):

| Priority | Before | After | Change |
|---|---|---|---|
| must | 142 | 213 | +71 |
| should | 98 | 144 | +46 |
| could | 18 | 22 | +4 |
| Total | 258 | 379 | +121 |

122 rows are new (71 must, 47 should, 4 could), including two new areas: Trading moments (MKT, 11 items) and Screen states and first use (STATE, 8 items). 39 existing rows were rewritten to be testable or to settle a conflict. CHAT-CONV-9 moved from should to must, and CHAT-CONV-1 was retired into the goal statement. 15 new conflict resolutions, 5 out-of-scope decisions and 5 open questions were added. Overlapping proposals from the two reviews were merged into one row each.

The 15 most important additions:

1. CHAT-QUEUE-12: editing, regenerating or branching never re-runs a write from the old branch.
2. CHAT-QUEUE-13: regenerating a turn that drafted an order asks first, then withdraws the old draft, so there are never two pending drafts.
3. CHAT-SAFE-21: the server refuses a draft for a portfolio under a kill switch, circuit breaker or operational halt.
4. CHAT-SAFE-22: the server refuses a live draft unless the portfolio's live stage allows orders.
5. CHAT-SAFE-23 and CHAT-GENUI-24: envelope caps state a currency, and drafts are converted at a dated FX rate before the check.
6. CHAT-MKT-2: at approval the server rechecks the limit against the latest price and refuses it outside price_band.
7. CHAT-MKT-3 and CHAT-MKT-4: a draft older than the last close must be rechecked, and a split, ex-date or ticker change voids it.
8. CHAT-GRND-14: a claimed action ("alert set", "order placed") with no matching tool call is marked "Not done".
9. CHAT-SAFE-27: no starter, chip, notice or reply proposes a trade unless the user asked for one.
10. CHAT-TOOL-17: an answer with a failed or timed-out tool says what was not checked and never passes as complete.
11. CHAT-FAIL-20: after a crash or restart, a turn left running is marked interrupted, with valid history and Retry.
12. CHAT-TOOL-18 and CHAT-TOOL-19: vendor-budget tools show their EODHD cost and need Confirm, and lab runs go through the job queue limits.
13. CHAT-STATE-1 and CHAT-STATE-2: clear states for an assistant that is not set up and for a first-time user with no data.
14. CHAT-A11Y-1 (fixed) with CHAT-A11Y-13 to CHAT-A11Y-17: screen readers no longer hear every streamed token, messages have headings, and markers and stamps survive forced colours.
15. CHAT-PHONE-14: lock-screen notices never show tickers, amounts or answer text.

## Model switching and thinking (2026-12-06)

The model-switch review added two areas: Model switching (MODEL, 38 rows) and Thinking mode (THINK, 12 rows). They cover switch progress with an estimate from past loads, every failure seen in the 2026-12-06 Ollama incident (a stuck server, a restart with no GPU, a server left running), memory checks before a load, queueing on the shared GPU, return and restart states, phone and screen reader output, the admin view, and bounds that end every switch within 150 s and every thinking call within 60 s.
