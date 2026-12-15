# Assistant chat: state inventory

Every chat surface against every state (CHAT-STATE-8). Each cell names the test that shows the state, or says why the state does not apply to that surface. `tests/unit/assistant/test_chat_state_inventory.py` reads this page and fails when a surface or a state is missing, or when a cited test is gone.

How to read a cell: `path` "words from the test's name". `n/a:` gives the reason a state cannot happen on that surface.

Widgets are drawn from a finished tool result. While the tool runs, the tool card shows the loading state. When the figures age, the transcript's stale line covers every widget in the chat. When the network drops, the page's offline line covers them.

## Chat list

| State | What shows | Test |
|---|---|---|
| empty | "No chats yet" with New chat | `web/src/app/pages/assistant/shell/chat-list.spec.ts` "CHAT-STATE-2: an empty list says so with New chat" |
| loading | Six skeleton rows | `web/src/app/pages/assistant/shell/chat-list.spec.ts` "CHAT-LIST-10: loading shows six skeleton rows" |
| partial | The first page, with Show more chats | `web/src/app/pages/assistant/shell/chat-list.spec.ts` "CHAT-LIST-10: more pages load on Show more chats" |
| error | One sentence and Retry, the rows on screen kept | `web/src/app/pages/assistant/shell/chat-list.spec.ts` "an error shows Retry and keeps the list" |
| success | Rows under their recency group, search filters them | `web/src/app/pages/assistant/shell/chat-list.spec.ts` "CHAT-LIST-12: rows sit under their recency group" |
| stale | Does not apply | n/a: the list holds titles and times only, no figures that age |
| offline | The page's offline line, and the list stays readable | `web/src/app/shell/shell.spec.ts` "a page marked worksOffline stays, with its own offline state" |
| disabled | The model is offline: the list still works and the starters say why | `web/src/app/pages/assistant/assistant.page.spec.ts` "CHAT-FAIL-2: with the model offline the starters say why, and the list still works" |

## Transcript

| State | What shows | Test |
|---|---|---|
| empty | The empty chat: the notice once and the starters | `web/src/app/pages/assistant/chat/chat-view.spec.ts` "opens the chat and shows the empty state slot" |
| loading | The top loader for older messages | `web/src/app/pages/assistant/chat/transcript.spec.ts` "CHAT-STATE-5: older pages load from the top" |
| partial | A stopped answer keeps its text, with Stopped and Retry | `web/src/app/pages/assistant/chat/message-answer.spec.ts` "CHAT-QUEUE-4: a stopped answer keeps its partial text with Stopped and Retry" |
| error | A load error inline with Retry, a failed turn shows its error | `web/src/app/pages/assistant/chat/chat-view.spec.ts` "CHAT-FAIL: a load error shows inline with Retry, never a blank page" and `web/src/app/pages/assistant/chat/chat-session.spec.ts` "CHAT-STREAM-4: a turn stored as failed shows its error" |
| success | The answer streams in, and a draft, alert or run started is confirmed and announced | `tests/e2e/test_chat_core.py` "test_send_stream_and_stop" and `web/src/app/pages/assistant/chat/announcer.spec.ts` "CHAT-STATE-7: a draft, an alert or a run started is announced" |
| stale | "Figures in this chat are from 5 Dec" with Refresh figures | `web/src/app/pages/assistant/chat/stale-line.spec.ts` "CHAT-STATE-4: shows the date and Refresh figures" and `tests/integration/app/multiuser/test_assistant_chat_states.py` "test_refresh_figures_asks_again_with_current_data" |
| offline | A message sent offline is held and sent once when back | `web/src/app/pages/assistant/chat/chat-session.spec.ts` "CHAT-CONV-24: offline holds the message and sends it once" |
| disabled | The assistant is not set up: the brand mark and no composer | `web/src/app/pages/assistant/assistant.page.spec.ts` "CHAT-STATE-1: with no model set up it shows the brand mark and no composer" |

## Composer

| State | What shows | Test |
|---|---|---|
| empty | "Type a message first." only after trying to send an empty box | `web/src/app/pages/assistant/chat/composer.spec.ts` "shows only after trying to send an empty box" |
| loading | An upload still running: Send works with a note | `web/src/app/pages/assistant/chat/composer.spec.ts` "CHAT-FAIL-27: sending while an upload runs is allowed with a note" |
| partial | Near the limit a counter shows, a long paste becomes a chip | `web/src/app/pages/assistant/chat/composer.spec.ts` "CHAT-CONV-6: a counter shows from 80% of the limit" |
| error | A failed send marks the bubble Not sent and keeps the text for Retry | `web/src/app/pages/assistant/chat/chat-session.spec.ts` "CHAT-CONV-19: a failed send marks the bubble Not sent" |
| success | Enter sends and clears the box | `web/src/app/pages/assistant/chat/composer.spec.ts` "CHAT-CONV-2: Enter in the box sends and clears it" |
| stale | Does not apply | n/a: the composer holds the person's own text, no figures that age |
| offline | Offline is a note beside an enabled Send | `web/src/app/pages/assistant/chat/send-reason.spec.ts` "CHAT-CONV-22: uploads, offline and another chat are notes beside an enabled Send" |
| disabled | A dimmed Send stays reachable and says why | `web/src/app/pages/assistant/chat/composer.spec.ts` "CHAT-CONV-22: a dimmed Send stays reachable and its reason describes the button" |

## Tool card

| State | What shows | Test |
|---|---|---|
| empty | The reason and the next step, never a blank or a zero | `web/src/app/pages/assistant/chat/widgets/empty-result.spec.ts` "CHAT-STATE-6: an empty result shows the reason and the next step" |
| loading | Running, with its progress | `web/src/app/pages/assistant/chat/tools/tool-row.spec.ts` "F10: a running row has no Stop button" |
| partial | A trimmed result says so and loads the full result | `web/src/app/pages/assistant/chat/tools/tool-row.spec.ts` "CHAT-TOOL-4: a trimmed result says so and loads the full result" |
| error | Failed, timed out and not run say why in a line | `web/src/app/pages/assistant/chat/tools/tool-row.spec.ts` "CHAT-TOOL: failed, timed out and not-run rows say why in a line" |
| success | The label, the arguments in short and the duration | `web/src/app/pages/assistant/chat/tools/tool-row.spec.ts` "CHAT-TOOL-1: a row shows the label, the arguments in short and the duration" |
| stale | Does not apply | n/a: a card records one read at one time, and the transcript's stale line speaks for the whole chat |
| offline | Does not apply | n/a: tools run on the server, and the card keeps the last state the stream sent until the page is back |
| disabled | Does not apply | n/a: a card is a record with Details only, and a tool the mode forbids is never called |

## Price chart widget

| State | What shows | Test |
|---|---|---|
| empty | The empty result widget in its place | `web/src/app/pages/assistant/chat/widgets/empty-result.spec.ts` "CHAT-STATE-6: an empty result shows the reason and the next step" |
| loading | Does not apply | n/a: drawn from a finished result, the tool card shows the run |
| partial | Long results say how many show | `web/src/app/pages/assistant/chat/widgets/widget-host.spec.ts` "long results say how many show" |
| error | Data that does not fit falls back to text, never blank | `web/src/app/pages/assistant/chat/widgets/widget-host.spec.ts` "CHAT-GENUI-3: an unknown kind or data that does not fit falls back to markdown, never blank" |
| success | The chart with a name and Show as table | `web/src/app/pages/assistant/chat/widgets/price-chart-widget.spec.ts` "CHAT-GENUI-20: Show as table holds the same data" |
| stale | Does not apply | n/a: the transcript's stale line covers every widget in the chat |
| offline | Does not apply | n/a: a drawn chart needs no network, and the page's offline line covers it |
| disabled | Does not apply | n/a: the chart has no action to turn off |

## Table widget

Positions, P&L and every other list result.

| State | What shows | Test |
|---|---|---|
| empty | The empty result widget in its place | `web/src/app/pages/assistant/chat/widgets/empty-result.spec.ts` "CHAT-STATE-6: with no subject the line reads" |
| loading | Does not apply | n/a: drawn from a finished result, the tool card shows the run |
| partial | Long results say how many show | `web/src/app/pages/assistant/chat/widgets/widget-host.spec.ts` "long results say how many show" |
| error | Data that does not fit falls back to text, never blank | `web/src/app/pages/assistant/chat/widgets/widget-host.spec.ts` "CHAT-GENUI-3: an unknown kind or data that does not fit falls back to markdown, never blank" |
| success | Columns named in words, weight as a percent | `web/src/app/pages/assistant/chat/widgets/widget-host.spec.ts` "CHAT-GENUI-2: a positions table names its columns in words" |
| stale | Does not apply | n/a: the transcript's stale line covers every widget in the chat |
| offline | Does not apply | n/a: a drawn table needs no network, and the page's offline line covers it |
| disabled | Does not apply | n/a: Open in Stonks is the only action, and an unsafe path is dropped, not disabled |

## Run card widget

| State | What shows | Test |
|---|---|---|
| empty | Does not apply | n/a: a run card exists only for a job that started |
| loading | Trials done out of budget, best score and Cancel | `web/src/app/pages/assistant/chat/widgets/run-card-widget.spec.ts` "CHAT-GENUI-12: a running job shows trials done out of budget" |
| partial | A run still going shows the trials so far | `web/src/app/pages/assistant/chat/widgets/run-card-widget.spec.ts` "CHAT-GENUI-12: a running job shows trials done out of budget, best score" |
| error | A failed cancel says so and the card keeps working | `web/src/app/pages/assistant/chat/widgets/run-card-widget.spec.ts` "CHAT-TOOL-20: a failed cancel says so and the card keeps working" |
| success | The verdict, deflated Sharpe or PBO and the trial count | `web/src/app/pages/assistant/chat/widgets/run-card-widget.spec.ts` "CHAT-GENUI-13: a finished card always shows the verdict" |
| stale | A run that finished after the card was made loads its verdict | `web/src/app/pages/assistant/chat/widgets/run-card-widget.spec.ts` "CHAT-GENUI-13: a lab run that finished after the card was made loads its verdict" |
| offline | Does not apply | n/a: the card keeps its last state, and the page's offline line covers it |
| disabled | Does not apply | n/a: Cancel goes away once the run ends, it is never shown turned off |

## Empty result widget

| State | What shows | Test |
|---|---|---|
| empty | The reason and the next step, in the reader's language | `web/src/app/pages/assistant/chat/widgets/empty-result.spec.ts` "CHAT-STATE-6: an empty result shows the reason and the next step" and `tests/unit/assistant/test_chat_state_copy.py` "test_every_empty_next_step_is_marked_in_the_console_and_has_greek" |
| loading | Does not apply | n/a: drawn from a finished result, the tool card shows the run |
| partial | Does not apply | n/a: an empty result has no rows to cut short |
| error | Does not apply | n/a: a failed read is a failed tool card, never an empty result |
| success | Does not apply | n/a: this widget is itself the empty state of a read that worked |
| stale | Does not apply | n/a: the transcript's stale line covers every widget in the chat |
| offline | Does not apply | n/a: the widget needs no network, and the page's offline line covers it |
| disabled | Does not apply | n/a: the next step is a link with nothing to turn off |

## Draft card

The suggested order card.

| State | What shows | Test |
|---|---|---|
| empty | Does not apply | n/a: a card exists only for a draft the assistant made |
| loading | Does not apply | n/a: the card shows once the draft is stored, the tool card shows the run before it |
| partial | Does not apply | n/a: a draft is stored whole or not at all |
| error | Failed risk checks as red lines linked to their steps | `web/src/app/pages/assistant/chat/widgets/suggested-order-card.spec.ts` "CHAT-GENUI-9: failed risk checks are red lines" |
| success | Review in Approvals as the only primary action | `web/src/app/pages/assistant/chat/widgets/suggested-order-card.spec.ts` "CHAT-GENUI-1: the only primary action is Review in Approvals" and `tests/e2e/test_chat_journeys.py` "test_drafted_order_needs_approval" |
| stale | A moved price offers Re-check price beside an equal Discard | `web/src/app/pages/assistant/chat/widgets/suggested-order-card.spec.ts` "CHAT-GENUI-10: a moved price offers Re-check price" |
| offline | Does not apply | n/a: the card keeps its last state, and approval happens in Approvals, which has its own offline state |
| disabled | An expired card says when, and Review turns into Re-check price | `web/src/app/pages/assistant/chat/widgets/suggested-order-card.spec.ts` "CHAT-GENUI-8: an expired card says when it expired" and `web/src/app/pages/assistant/chat/widgets/suggested-order-card.spec.ts` "CHAT-GENUI-10: after expiry Review in Approvals turns into Re-check price" |
