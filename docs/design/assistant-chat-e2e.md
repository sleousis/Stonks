# Assistant chat: end to end scenarios (ACHAT-E2E)

The Claude Code style chat ([assistant-chat.md](assistant-chat.md)) is proven by these scenarios. Each one runs in a real browser (Playwright, headless Chromium) against the seeded e2e stack and the scripted fake model, on `desktop` (1280 x 800) and `phone` (390 x 844) unless it says otherwise.

## How a scenario is played

- The fake model is `tests/e2e/fake_assistant.py`. A message that carries `[[script:NAME]]` plays `e2e-scripts/NAME.json` from the stack root. The test writes that file first with `write_script(stack.root, NAME, steps)`.
- A script is a list of steps. One step is one model call of the turn, in order. Keys:
  - `first_byte`: seconds before the first chunk. With `cold: true` the model says it is not loaded meanwhile, so the server sends `loading_model`.
  - `think`: reasoning pieces, sent `pause` seconds apart (default 0.04 s).
  - `tools`: calls `{name, args, delay, fail, early}`. `early` names the call before the done line. `delay` holds the tool that many seconds. `fail` makes it fail with that reason.
  - `text` or `paragraphs` (that many paragraphs of numbered markdown). `reply: "auto"` answers the last tool result (declined, refused or read).
  - `stall: {after, seconds}`: no chunk for `seconds` after word `after`.
  - `error`: a model error, or `low_memory` for the slot's low memory refusal. `error_times: n` fails only the first n tries.
- The older `[[scenario:NAME]]` scripts (`plain`, `long`, `cold_load`, `interleaved_thinking`, `silent_stream`, `plan`, `tool_progress`) still work.
- Nothing sleeps. Every wait is a Playwright `expect` on a role, a name or visible text.
- A behaviour the console does not have yet is marked `xfail` with the reason. It turns green, not red, when it is built.

Short forms below: **Box** is the composer (`textbox` "Message the assistant"). **Status** is the live status line at the tail of the answer. **Ending** is the line under a finished answer. **Announcer** is the polite live region (`stk-announcer [role=status]`).

## 1. The full turn

**ACHAT-E2E-01 Enter sends, Shift+Enter adds a line.** Given an empty chat. When the person types "line one", presses Shift+Enter, types "line two" and presses Enter. Then the Box held "line one\nline two" before Enter, the sent bubble shows both lines, and the Box is empty and focused. On a phone Enter is a newline and the Send button sends. Script: `text` "Noted."

**ACHAT-E2E-02 Waiting for the first word.** Given a script with `first_byte: 6`. When the person sends. Then Status reads "Sending", then within 4 s "Waiting for the model", and the answer has no text. After the first byte the text streams and Status leaves. Status never reads "Still waiting for the first word" before 10 s.

**ACHAT-E2E-03 Live thinking folds to "Thought for".** Given a script with 30 `think` pieces 0.1 s apart, then text. When the person sends. Then a thinking block shows "Thinking · {d}" with its tail hidden from readers (`aria-hidden`). When text starts the block becomes a button "Thought for {d}" with `aria-expanded=false`. Enter on it opens the whole reasoning.

**ACHAT-E2E-04 Streamed answer and counters.** Given `paragraphs: 6`. When the person sends. Then the answer grows while `aria-busy` is true, Status shows an elapsed figure that moves and "Esc to stop" (fine pointer only), and the Ending reads "Answered in {d}" after it ends.

**ACHAT-E2E-05 Thinking and tools in order.** Given `[[scenario:interleaved_thinking]]`. When the person sends. Then the answer's parts read, top to bottom: thinking, the "List your portfolios" row, thinking, text.

## 2. Tools

**ACHAT-E2E-06 One tool.** Given a step with `list_portfolios`, then `reply: auto`. Then one row "List your portfolios" ends `done` with a neutral check and a result line, and "Show details" opens the arguments.

**ACHAT-E2E-07 A sequence of tools.** Given step 1 `list_portfolios`, step 2 `list_watchlists`, step 3 text. Then the two rows show in that order, both `done`, before the text.

**ACHAT-E2E-08 Parallel tools.** Given one step with `list_portfolios`, `list_watchlists` and `list_price_alerts`. Then three rows show in call order and all end `done`.

**ACHAT-E2E-09 A slow tool shows its elapsed time.** Given `list_portfolios` with `delay: 5`. Then while it runs the row is `running` with the result line "Running", its elapsed figure changes, and Status shows the tool's label. It ends `done`.

**ACHAT-E2E-10 A failing tool.** Given `list_portfolios` with `fail: "Data store busy"`, then `reply: auto`. Then the row ends `failed` with "Failed: Data store busy", the Announcer says "Tool failed: List your portfolios" and the answer still comes.

**ACHAT-E2E-11 A change needs a confirm: approve.** Given a new chat (it starts in Ask before changes) and three steps: `enable_tool_category {category: alerts}`, then `create_price_alert {ticker: AAA.US, condition: crosses_above, level: 500}`, then `reply: auto`. The category is turned on in its own step, because a tool turned on counts from the next model call. Then a confirm card "Create a price alert?" shows with "Create alert" and "Cancel", and the answer reads "Waiting for your confirm". When the person presses "Create alert", the row ends `done` and the chat lists the change.

**ACHAT-E2E-12 Decline.** Same script. When the person presses "Cancel". Then the answer reads "Understood. I left trading as it is." and no change is listed.

**ACHAT-E2E-13 Esc on a focused confirm card declines.** Same script, desktop. When focus is on the card and the person presses Esc. Then it answers No (option 3). `xfail`: the card does not take keys yet (`confirmKeys()` is not used by `confirm-card.ts`).

**ACHAT-E2E-14 A pending change is never claimed done.** Same script, before any answer. Then no text in the answer says "created", the change list is empty, the row is not `done`, and no outcome line says "Created".

**ACHAT-E2E-15 "Don't ask again for this tool".** Same script. Then the card offers "2 Yes, and don't ask again for Create a price alert in this chat". `xfail`: the card shows Confirm and Cancel only.

**ACHAT-E2E-16 The plan card.** Given `[[scenario:plan]]`. Then the dock shows "Plan · 2 of 3", where the scenario stops, with "Write the summary" as the active row.

**ACHAT-E2E-17 Same tool three times folds.** Given one step with `search_instruments` for "AAA", "BBB" and "CCC". Then the rows fold at once to the button "Search tickers 3 times" with `aria-expanded` false. Pressing it opens the three rows.

## 3. Interrupt and recovery

**ACHAT-E2E-18 Esc stops.** Given `paragraphs: 60` (desktop). When text shows and the person presses Esc in the Box. Then the Announcer says "Stopping", the Ending reads "Stopped · What should it do instead?", the partial text stays, there is exactly one Stop control during the run, and focus is in the Box.

**ACHAT-E2E-19 Esc Esc opens Rewind, and an edit makes a branch.** Given a finished turn (desktop). When the person presses Esc Esc in the empty idle Box. Then a dialog "Go back to" lists the sent message. When they pick it and "Restore conversation", edit the text and press "Send edit", the message shows "Version 2 of 2" and "Previous version" goes back to 1 of 2.

**ACHAT-E2E-20 Retry after a failure.** Given `error: "connection refused"` with `error_times: 1`. Then the Ending says the model cannot be reached and offers Retry. When the person presses Retry, the answer comes.

**ACHAT-E2E-21 A cold model load.** Given `[[scenario:cold_load]]`. Then Status reads "Loading e2e-keyword into memory" before the first word, then the greeting streams.

**ACHAT-E2E-22 Low memory says so plainly.** Given `error: "low_memory"`. Then the Ending reads "The model could not load because the server is low on memory. Try again in a few minutes." and offers Retry. The page stays usable.

**ACHAT-E2E-23 A server error on send.** Given the messages endpoint answers 500 once. When the person sends. Then the bubble is marked "Not sent." and the text is not lost. A second send goes through.

**ACHAT-E2E-24 A network drop resumes from Last-Event-ID.** Given `paragraphs: 40` (desktop). When text shows, the test breaks the open event stream in the page (a fetch wrapper errors it with a network error, since going offline does not cut an open stream). Then the stream opens again with a `Last-Event-ID` header (or `after=`), and the finished answer has each paragraph once.

**ACHAT-E2E-25 A quiet stream reads the stored chat.** Given `[[scenario:silent_stream]]` (no frames, no heartbeat for 40 s after the answer). Then the page reads the stored chat (after 5 s of quiet, or with "Checking the server" at 20 s), and the answer shows as finished within 25 s without a reload and without "Reconnecting".

**ACHAT-E2E-26 A brand new chat's first send.** Given a new chat. When the person sends. Then the address becomes `/assistant/cnv_...`, the answer streams on the same page and the list row reads "E2E chat".

**ACHAT-E2E-27 A second tab sees the running turn.** Given `paragraphs: 40` running in tab 1. When tab 2 opens the same chat. Then tab 2 shows the partial text and a real phase (never "Waiting for the model"), and both tabs end with the same answer.

**ACHAT-E2E-28 Reload mid-turn.** Given thinking then `paragraphs: 30`. When the person reloads while text streams. Then the partial text and thinking show again at once, Status shows the true phase, and the turn finishes.

## 4. Queue

**ACHAT-E2E-29 Send while running queues.** Given `paragraphs: 20` running. When the person sends "Second question". Then the region "Queued messages" lists it, and it runs after the first answer.

**ACHAT-E2E-30 Edit and remove a queued message.** Given two queued messages. When the person presses "Edit queued message 1", changes it and saves, then "Remove queued message 2". The edit opens right after queueing, before the server confirms the row, and stays open when the server row replaces the local one. When the person presses the Stop button, the queue waits with "Send now". When they press it, the one edited row runs next. (Esc would hand the queue back to the box instead.)

**ACHAT-E2E-31 The queue keeps its order.** Given three queued messages. Then they run in the order sent.

**ACHAT-E2E-32 Up takes the queue back.** Given a queued message and an empty Box (desktop). When the person presses Up. Then the queue empties and the Box holds the queued text.

## 5. Composer and keys (desktop unless said)

**ACHAT-E2E-33 Prompt history.** Up brings back the last sent prompt, Down returns to the empty draft.

**ACHAT-E2E-34 Reverse search.** Alt+R opens the combobox "Search what you asked". Typing filters. Enter puts the match in the Box.

**ACHAT-E2E-35 The / palette.** "/" opens the listbox "Commands and skills" with no dialog. "/expo" highlights "/export". Esc closes it and keeps the text.

**ACHAT-E2E-36 @ mentions.** "@AAA" opens the listbox "Items to add" with AAA.US under Instruments. Enter adds it to the Box.

**ACHAT-E2E-37 Shift+Tab cycles the mode.** In an empty Box the footer pill goes from "Ask before changes" to "Changes without asking", and the Announcer says "Mode: Changes without asking".

**ACHAT-E2E-38 ? opens the shortcut sheet.** In an empty Box "?" opens the dialog "Keyboard shortcuts". Esc closes it and focus returns to the Box.

**ACHAT-E2E-39 Ctrl+C clears the draft.** With nothing selected, Ctrl+C clears the Box and the Announcer says "Draft cleared. Press Up to bring it back." Up brings it back.

**ACHAT-E2E-40 Focus comes back.** After a turn ends and after Esc stops a turn, focus is in the Box. ACHAT-E2E-38 covers a sheet closing.

**ACHAT-E2E-41 Paste an image.** A pasted PNG becomes a chip in "Attached files" named "Image 1" (desktop and phone).

## 6. Chat list

**ACHAT-E2E-42 The title after the first turn.** A new chat's row reads "E2E chat" once the first answer ends.

**ACHAT-E2E-43 Unread.** A turn that ends while another chat is open marks its row unread. `xfail`: the list marks a running chat ("Answering") but has no unread mark.

**ACHAT-E2E-44 Search.** "Search chats" filters rows by title.

**ACHAT-E2E-45 Archive.** "Archive" in a row's menu moves it under "Archived", and it can be brought back.

**ACHAT-E2E-46 Delete and Undo.** "Delete" shows "Chat deleted." with Undo, and Undo brings the row back.

**ACHAT-E2E-47 Switching chats mid-turn.** Given `paragraphs: 30` running in chat A. When the person opens chat B. Then A's row reads "Answering", B's page shows no Status of A, and when A is opened again its answer is whole.

## 7. Accessibility

**ACHAT-E2E-48 Polite announcements, once each.** Given a turn with one tool. Then the Announcer says, in order and once each, "Assistant is answering", the tool label and "Answer ready". It never says the thinking text or a token count.

**ACHAT-E2E-49 A keyboard-only turn.** With no mouse: Tab reaches the Box, Enter sends, Tab reaches the tool row's disclosure, Enter opens it.

**ACHAT-E2E-50 Focus order.** From the Box, Tab moves forward through the composer's own controls to Send, and Shift+Tab with text moves focus back (it does not change the mode).

**ACHAT-E2E-51 Reduced motion.** With `prefers-reduced-motion: reduce`, no element runs a finite animation during a turn with thinking and a tool.

**ACHAT-E2E-52 Contrast and axe.** axe finds no violation on the running, thinking, tool, confirm and stopped states.

## 8. Phone

**ACHAT-E2E-53 Phone at 390 x 844.** A turn with thinking, a tool and a stop: no sideways scroll at any state, the Send and Stop button and the mode pill are at least 44 px, and Stop is a tap.

## 9. Permissions

**ACHAT-E2E-54 A viewer is research only.** A viewer's footer pill reads "Research only" and cannot change. A scripted `create_price_alert` is not run and no confirm card shows.

**ACHAT-E2E-55 Research only mode refuses writes.** A trader's chat set to research (`PATCH mode=research`). A scripted `create_price_alert` row reads "Not run" with a reason that names research only (any case), "Not run" shows once, and no card shows.

**ACHAT-E2E-56 Own data only.** Another trader opening the first trader's chat address gets "not found", and its API read is 404.

## 10. Greek

**ACHAT-E2E-57 The live chat in Greek.** With the account language Greek: the Box is "Μήνυμα στον βοηθό", Status during thinking reads "Σκέφτεται", the fold reads "Σκέφτηκε για", the Announcer says "Ο βοηθός απαντά", and the stopped Ending reads "Σταμάτησε · Τι να κάνει αντί γι' αυτό;".

**ACHAT-E2E-58 Tool names in Greek.** The tool row label is Greek ("Read your portfolio" in Greek). `xfail`: tool labels come from the server catalog in English.

## Where they run

| File | Scenarios |
|---|---|
| `tests/e2e/test_achat_turn.py` | 01 to 05, 18 to 28 |
| `tests/e2e/test_achat_tools.py` | 06 to 17 |
| `tests/e2e/test_achat_composer.py` | 29 to 41 |
| `tests/e2e/test_achat_list_a11y.py` | 42 to 58 |
| `tests/e2e/test_achat_fake.py` | the fake's scripts, without a browser |

CI picks them up through `tools/ci_shards.py`, which splits every `tests/e2e/test_*.py` file across the e2e shards.
