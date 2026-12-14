# Stonks visual strategy building (Strategy Studio flows): requirements

Date: 2026-12-14. Branch baseline: main (1400613b7). Area code: FLOW. The design is [visual-studio.md](../design/visual-studio.md). The owner asked for visual strategy building in the Studio and asked Claude to decide. The choices are FLOW1 to FLOW17 in [decisions.md](decisions.md), and the owner can change any of them. Nothing here is built unless its status says so.

## How to read this

- ID: `REQ-FLOW-<SUB>-<n>`. Numbers are stable. Add new items at the end of a section.
- Priority: must (its stage does not ship without it), should (a target of its stage), could (later or if cheap).
- Status: existing, partial (says what is missing) or new.
- Every requirement is one testable sentence.
- A **flow** is the strategy document of blocks and connections. The console says "your strategy", never "flow graph".
- The **practice end** is the last day a flow's tests may read. The months after it are the **locked year**.
- A **look** is one performance result shown to a person or to the assistant. A **lineage** is a flow with all its copies, versions and imports.
- The **reference PC** is the owner's home PC, as in STRAT12. A missed speed number warns and does not block a release.
- Rows that already exist elsewhere are cited, not repeated: [strat.md](strat.md) section 3 (STUDIO), [lab.md](lab.md), [ux.md](ux.md), [port.md](port.md).
- Evidence starts with what the code does today. "None" means nothing was found in the Studio. Code paths were read on the baseline. No test or server was run for this file.
- Sources are pages read for this work. "Excerpt" means only a search excerpt was seen.
  - RI, blocks against a hybrid of blocks and graph, 113 people: https://www.cs.ubc.ca/~rtholmes/papers/iwc_2025_ritschel.pdf (opening pages)
  - BL, typed connections in Blockly: https://docs.blockly.com/guides/create-custom-blocks/inputs/connection-checks
  - FB, Foblex Flow canvas library: https://github.com/Foblex/f-flow and https://flow.foblex.com/docs/accessibility
  - CO, Composer: https://help.composer.trade/article/54-create-tutorial and https://help.composer.trade/article/67-backtest-basics (excerpt)
  - FX, fxDreema: https://fxdreema.com/documentation/builder/builder-basic-rules
  - OR, Orange: https://orangedatamining.com/home/visual-programming/
  - HO, Houdini: https://www.sidefx.com/docs/houdini/network/flags.html and https://www.sidefx.com/docs/houdini/network/badges.html
  - N8, n8n: https://docs.n8n.io/build/understand-workflows/understand-executions/understand-dirty-nodes (excerpt) and https://community.n8n.io/t/canvas-builders-for-conv-ai-look-amazing-in-the-demo-and-then-you-hit-40-nodes/312048
  - NR, Node-RED: https://nodered.org/docs/developing-flows/documenting-flows and https://discourse.nodered.org/t/using-github-to-track-changes-produced-in-flows-is-not-helpful/90399
  - UE, Unreal Blueprints: https://forums.unrealengine.com/t/spaghetti-what-can-we-do-about-it-messy-blueprints/13336
  - CU, ComfyUI subgraphs: https://forum.comfy.org/t/sub-graph-is-broken-beyond-belief-its-unusable-still-been-months-now/4346
  - DE, Deriv Bot quick strategies: https://deriv.com/help-centre-question/what-is-a-quick-strategy (excerpt)
  - QC, QuantConnect research guide: https://www.quantconnect.com/docs/v2/cloud-platform/backtesting/research-guide (excerpt)
  - BA, Bailey and others, luck after many tries: https://carmamaths.org/jon/backtest.pdf
  - ZG, Zgraggen and others, false insights from visual tools: https://dspace.mit.edu/handle/1721.1/137892 (abstract)
  - OL, Ollama structured outputs: https://docs.ollama.com/capabilities/structured-outputs
  - SM, small models and strict schemas: https://arxiv.org/abs/2605.26128

Bar for every item: never crash, never stall (P49), no look-ahead (P12), every look counted (P2), a phone can do it, real money never ambiguous.

## Delivery stages

Each stage is useful alone. The section tables give the rows, and this table gives each row its stage.

| Stage | Name | Rows | Must | Should | Could | Which rows (REQ-FLOW-) |
|---|---|---:|---:|---:|---:|---|
| 0 | Honest ground | 7 | 7 | 0 | 0 | HONEST 2 to 4, 7. TEST 3. SPEED 1. MIG 5 |
| 1 | One document | 56 | 45 | 11 | 0 | DOC 1 to 6. BLOCK 1. WIRE 1 to 3, 5. TIME 1 to 3, 5. MAP 1 to 2, 4, 6. STEP 1 to 4. A11Y 1, 3. TEST 2, 4 to 6. VER 1 to 2, 4 to 5. START 3 to 5. SHARE 1, 3. LIMIT 1. SPEED 5 to 6. SAFE 1 to 3. MIG 1 to 4. PHONE 1 to 2. LANG 1 to 3. API 1 to 3 |
| 2 | Live map | 39 | 26 | 13 | 0 | WIRE 4, 6. TIME 4. MAP 3, 5. A11Y 2. LIVE 1 to 10. HONEST 1, 5 to 6, 10 to 13. TEST 1. TRACE 1 to 5. VER 3. START 1. LIMIT 2. SPEED 2 to 4. PHONE 3. GOAL 1 to 3 |
| 3 | Any idea | 21 | 9 | 11 | 1 | BLOCK 2 to 9, 14. HONEST 8 to 9. TRACE 6. START 2. AI 1 to 5. SHARE 2. API 4. GOAL 5 |
| 4 | Whole books | 5 | 0 | 4 | 1 | BLOCK 10 to 13. GOAL 4 |
| 5 | Faster markets | 2 | 0 | 0 | 2 | BLOCK 15. TEST 7 |

## 1. The strategy document (DOC)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-DOC-1 | A rule strategy in the Studio is one versioned JSON document of blocks and connections, and the map, the step list, the sentence view, the API, MCP and the assistant all read and write that same document. | must | new | Today `src/stonks/strategies/rules/spec.py` is one document for one form. Design section 6 |
| REQ-FLOW-DOC-2 | The document is pure data with a strict schema, and no field is ever run as code. | must | partial | True for `RuleSpec` (REQ-STRAT-STUDIO-2), not built for flows. P43 |
| REQ-FLOW-DOC-3 | The server refuses a document with a loop, a duplicate block id, a missing connection target or more than one Targets block, and the message names the blocks involved. | must | new | No graph exists today. Design section 6 |
| REQ-FLOW-DOC-4 | Moving, colouring or collapsing a block, or listing the blocks in another order, changes neither the meaning hash, nor any result, nor the look count. | must | new | None. Layout is stored apart from the logic, unlike Node-RED (source NR), and ties break by block id, not position (source FX). Property test under P48 |
| REQ-FLOW-DOC-5 | Every problem the server finds names the block id and the field, in one plain sentence with one suggested fix, and all problems come back in one answer. | must | partial | `SpecIssue` in `src/stonks/strategies/rules/spec.py` has a path and a message, no fix (REQ-STRAT-STUDIO-4) |
| REQ-FLOW-DOC-6 | The reference tickers, data tables, history length, label horizon, forecast models and asset classes of a flow are worked out from its blocks, and a test fails for a block that reads data it does not declare. | must | new | `src/stonks/strategies/base.py` has these hooks per class. A wrong value breaks the embargo, the preflight and the snapshot. P9, P37 |

## 2. Blocks (BLOCK)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-BLOCK-1 | Adding one registered block module makes the block appear in the catalogue, the map, the step list, the sentence view, the API schema, MCP and the assistant with no other list edited. | must | new | P43, P44. Registries exist for factors, forecasters and constructors (`src/stonks/factors/registry.py`) |
| REQ-FLOW-BLOCK-2 | A Formula block takes a factor from the library or a typed formula, and one that reads the future or mixes unlike scales is refused with the same plain error as the factor library. | must | new | `src/stonks/factors/expression.py`, REQ-UNIV-FAC-3, REQ-UNIV-FAC-4 |
| REQ-FLOW-BLOCK-3 | A Score block scores all names of one day against each other, skips unknown values, and shows how many names it skipped. | must | new | `src/stonks/strategies/examples/_cross_section.py` does this in code strategies only. P32 |
| REQ-FLOW-BLOCK-4 | The regime gate of REQ-STRAT-STUDIO-21 is a block with one yes or no for the whole market, and it can only hold back new buys. | should | new | `src/stonks/strategies/regime.py`, REQ-STRAT-WRAP-4, P34 |
| REQ-FLOW-BLOCK-5 | A block can read a longer interval than the flow decides on, and it sees only bars of that interval that have already closed. | should | new | Code strategies can read another interval, RuleSpec has one. P12 |
| REQ-FLOW-BLOCK-6 | A Schedule block limits new decisions to a day, week or month rhythm on the exchange calendar, and stops still act on every bar. | should | new | None in rules. `src/stonks/scheduling/calendar.py` |
| REQ-FLOW-BLOCK-7 | A flow that feeds a score to a portfolio declares the scale of that score, and an unscaled price can never win a shared portfolio by its size alone. | must | new | `src/stonks/strategies/rule_based.py` ranks by `exp(asinh(x))` of the raw value. P32 |
| REQ-FLOW-BLOCK-8 | A flow that sizes its own positions hands target weights to `build_orders`, and the tick, the backtest and the intraday engine get the same orders from them. | must | new | The strategy protocol returns a score per ticker and has no target weights (`src/stonks/core/protocols.py`). REQ-PORT-CON-1 |
| REQ-FLOW-BLOCK-9 | When a portfolio follows several strategies, its own construction sets the share of money each flow gets, and the weights inside a flow are scaled to that share. | must | new | `src/stonks/portfolio/pipeline.py` has no such route. P31 |
| REQ-FLOW-BLOCK-10 | A Forecast block offers only installed forecasters, shows the model's training cutoff, and marks every result before that cutoff "This model may already know these years." | should | new | `src/stonks/features/forecasters/cutoff.py`. P12 |
| REQ-FLOW-BLOCK-11 | A Pairs block trades two names against each other and opens a short only when both the flow and the portfolio allow shorts. | should | new | Code strategies only today. REQ-PORT-CON-10, `docs/design/shorting.md` |
| REQ-FLOW-BLOCK-12 | A Sleeves block joins up to 5 sub-strategies into one set of targets using a registered portfolio constructor. | should | new | Constructors work only across strategies today (`src/stonks/portfolio/constructors.py`). P31 |
| REQ-FLOW-BLOCK-13 | A code strategy can be used as one closed block that runs in the sandbox, only while the server switch for code strategies is on. | could | new | REQ-STRAT-CODE-1, REQ-STRAT-CODE-7 |
| REQ-FLOW-BLOCK-14 | A trader can fold blocks into a named group, choose which settings show on its face, open it, reuse it in another flow and unpack it, with live values, errors and undo working inside it. | should | new | Ships only complete, because ComfyUI users complain loudly about half-built groups (source CU) |
| REQ-FLOW-BLOCK-15 | An options flow has its own output type and runs only as research, so it can never be connected to Targets. | could | new | `docs/design/options.md`. Options are research only today |

## 3. Connections (WIRE)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-WIRE-1 | Every connection carries one of seven types (Names, Prices, Number, Yes or no, Score, Picks, Targets), and a connection between types that do not fit cannot be made in any view, the API or MCP. | must | new | None. Source BL. Design section 8 |
| REQ-FLOW-WIRE-2 | A refused connection says why in one sentence and offers the block that would fix it, for example "A moving average is a number. Buy needs a yes or no. Add a comparison?" | must | new | None. Our addition to source BL |
| REQ-FLOW-WIRE-3 | A value for the whole market can feed a block that works per name, and the reverse is refused unless a block that combines names sits between them. | must | new | None. Design section 8 |
| REQ-FLOW-WIRE-4 | Adding to an open connection offers at most 6 blocks that fit it, most likely first, each with working defaults. | should | new | None. Source OR |
| REQ-FLOW-WIRE-5 | A block that does not reach Targets is shown greyed with "Not used", keeps its settings, and is named in the summary before a test. | should | new | None. The opposite of silent removal (source FX) |
| REQ-FLOW-WIRE-6 | A trader can switch off one optional block in one action, the flow runs as if it were not there, and the block is marked "Off" in every view and in the sentence. | should | new | None. Source HO. A test with a block off is a different meaning and counts as a look |

## 4. Time and missing data (TIME)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-TIME-1 | Every value carries the time it became known, and a block's output is known no earlier than the latest of its inputs. | must | partial | `src/stonks/store/pit.py` cuts reads per decision for strategies today, values carry no stamp. P12 |
| REQ-FLOW-TIME-2 | No block offers a negative shift, a centred window or a whole-history scale, and each registered block passes two automatic tests in the build: cutting off later data and scrambling later data both leave every earlier output unchanged. | must | new | `tests/unit/test_strategy_lookahead.py` covers whole strategies, not blocks. P12, P48 |
| REQ-FLOW-TIME-3 | A missing value stays unknown through the flow, is never turned into zero or no, and never causes a buy or a sell by itself. | must | partial | `src/stonks/strategies/rules/interpreter.py` uses three values for rules, not across blocks |
| REQ-FLOW-TIME-4 | A block with no value says which of five reasons applies: warming up, not published yet, stale, missing or not a member that day. | must | new | None. P14 |
| REQ-FLOW-TIME-5 | Every flow shows when it decides and when it trades, for example "Decides after the close, trades at the next open", and both match the backtest and the tick. | must | new | None in the Studio. Composer users were misled here (source CO). P21 |

## 5. The map (visual editor) (MAP)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-MAP-1 | On a screen at least 1024 px wide a flow opens on a map that runs left to right through five lanes (Names, Measure, Decide, Size, Targets), laid out on its own with no overlapping blocks. | must | new | None. Owner request 2026-12-14. Design section 4 |
| REQ-FLOW-MAP-2 | A trader can build a complete strategy on the map by tapping Add and choosing from fitting blocks, without dragging anything. | must | new | None. REQ-UX-A11Y-7 |
| REQ-FLOW-MAP-3 | A trader can drag a block from the catalogue, drag a connection between two blocks and drag a connection off, and while dragging every place that does not fit is dimmed. | must | new | None. Source FB |
| REQ-FLOW-MAP-4 | Selecting a block opens its settings beside the map on a wide screen and in a sheet on a narrow one, and the same form, with the same nested rows for all, any and not, serves the map and the step list. | must | new | `web/src/app/pages/studio/condition-editor.ts` has the nested rows for version 1. One notation per task (source RI) |
| REQ-FLOW-MAP-5 | Search, zoom, fit to screen and a small overview let a trader reach any block of a 100-block flow in at most 3 actions. | should | new | None. Complaints about large flows in sources N8 and UE |
| REQ-FLOW-MAP-6 | Undo and redo cover at least the last 100 edits across the map, the step list and the assistant, and one slider drag or one assistant proposal is one step. | must | new | No undo in `web/src/app/pages/studio/draft.page.ts` |

## 6. The step list and the sentences (STEP)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-STEP-1 | Every change that the map allows to the meaning of a flow can also be made in the step list, and a test walks the same list of edits through both. | must | new | `web/src/app/pages/studio/rule-builder.ts` is a form for version 1 only |
| REQ-FLOW-STEP-2 | The step list reads top to bottom in the order the strategy works, and each row shows the block's name, its sentence and its state, and its latest value once live values exist. | must | new | None |
| REQ-FLOW-STEP-3 | A whole flow reads as plain sentences that change with every edit, and tapping a sentence opens its block. | must | partial | `web/src/app/pages/studio/spec-words.ts` writes version 1 only |
| REQ-FLOW-STEP-4 | Switching between Map, Steps and In words keeps the selected block, the unsaved edits and the undo list, and the choice is remembered per person and device size. | should | new | None |

## 7. Keyboard and screen readers (A11Y)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-A11Y-1 | A person can build, connect, test and put on trial a three-condition strategy with the keyboard alone in the step list. | must | new | REQ-STRAT-UI-11 covers today's form |
| REQ-FLOW-A11Y-2 | A person can connect two blocks on the map with the keyboard alone, the fitting targets are announced with their count, and Escape cancels. | must | new | None. Source FB describes the gesture, we have not tested it |
| REQ-FLOW-A11Y-3 | A screen reader reads the flow as an ordered list with each block's name, inputs, state and value, and the drawn map is offered as that list. | must | new | None. WCAG 2.2 1.1.1, 1.3.1 |

## 8. Live values as you edit (LIVE)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-LIVE-1 | After each edit every block shows its own result for a few names over the last two practice years: a small line for numbers, marks for yes or no, a count for names and weights for targets. | must | new | None. Owner request 2026-12-14 ("test them out on the spot") |
| REQ-FLOW-LIVE-2 | While values are worked out again the old ones are greyed with "Updating" and the reason, and an old value is never shown as current. | must | new | None. Source N8 |
| REQ-FLOW-LIVE-3 | Live values show only signals, counts, holdings, turnover and coverage, and never a return, Sharpe, win rate, worst drop or equity curve. | must | new | None. P2. Design section 10 |
| REQ-FLOW-LIVE-4 | A live value equals the value the backtest and the tick use for the same name and bar, checked by a property test at every bar with splits, gaps and unknowns. | must | new | Recursive indicators warm up over a fixed window (`src/stonks/strategies/rules/indicators.py`), so a whole-series shortcut gives other numbers. P48 |
| REQ-FLOW-LIVE-5 | Results appear block by block as they finish, and an error in one block leaves every block that does not depend on it with its value. | should | new | None |
| REQ-FLOW-LIVE-6 | A new edit cancels the preview it replaces within 1 s, and a late answer for an older edit is never shown. | must | new | `src/stonks/api/deadline.py` leaves a timed-out route running |
| REQ-FLOW-LIVE-7 | Previews run in their own small lane with one running per person and a fixed memory cap, never wait behind a lab run, and never delay a tick, a ticket or a lake write. | must | new | The shared job pool has 2 places (REQ-LAB-PAR-6). P49 |
| REQ-FLOW-LIVE-8 | A preview never fetches vendor data on its own, says which names lack bars, and offers Fetch data as one clear action. | must | new | None. REQ-LAB-RUN-11, REQ-LAB-UI-10 |
| REQ-FLOW-LIVE-9 | The server picks the preview names with a fixed seed from the members known at the time, names that later left included, and the trader may add up to 5 of their own, marked "You chose these". | must | new | None. P14 |
| REQ-FLOW-LIVE-10 | When the server cannot run a preview within 3 s the editor stays fully usable and says "Values are waiting for a free moment". | must | new | None. REQ-QUAL-RES-2, P49 |

## 9. Honest testing (HONEST)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-HONEST-1 | A performance figure appears only after the trader taps See how it did, never by itself after an edit. | must | new | None. P2. Design section 10 |
| REQ-FLOW-HONEST-2 | The server counts one look for each distinct set of flow meaning, window, names and costs whose performance it showed, and opening the same result again adds none. | must | partial | `src/stonks/store/migrations_sqlite/115_compare_runs.sql` counts every backtest and lab run of a draft, for display only. P2 |
| REQ-FLOW-HONEST-3 | The look count follows a flow through copy, rename, restore, export and import, and deleting the flow keeps the count without its content. | must | new | `draft_runs` rows are deleted with their draft today. P2 |
| REQ-FLOW-HONEST-4 | The deflated Sharpe of a flow's lab run uses the looks and lab trials of its own lineage, each once, and not the count of everyone's rule drafts. | must | new | `n_trials_draft` in `src/stonks/lab/trials.py` says the class count "says nothing about a draft". P2, REQ-LAB-LEDG-4 |
| REQ-FLOW-HONEST-5 | The Test panel always shows the number of looks, the number of free settings and the practice end date beside any performance figure. | must | new | None. REQ-LAB-LEDG-8. Source QC |
| REQ-FLOW-HONEST-6 | A run that tries many settings says how many looks it will cost before it starts, and looks already shown count when it is cancelled. | should | new | None. P2, REQ-STRAT-STUDIO-20 |
| REQ-FLOW-HONEST-7 | Every quick test, backtest, lab run, preview and chart of a flow, or of a strategy registered from it, ends at the flow's practice end until the locked year is opened, on the console, API, MCP and assistant alike, and the practice end is fixed at creation at least 12 months back. | must | new | Backtests skip the lockbox today (`src/stonks/app/lab_lockbox.py`). REQ-LAB-DATA-12, P7 |
| REQ-FLOW-HONEST-8 | Opening the locked year asks for a frozen version, a hypothesis and a finished Standard lab run, happens once per lineage, follows the opening right of REQ-LAB-DATA-12, and records who and why. | must | new | An opening is per strategy class today, which all rule drafts share. Who may open it is FLOW18 in [open-questions.md](open-questions.md). Owner LAB2 |
| REQ-FLOW-HONEST-9 | The locked year answers first in words, as worse than expected, in line with the forecast saved before opening, or too little to tell, and later edits are marked "Made after you looked". | should | new | None. P7, P8 |
| REQ-FLOW-HONEST-10 | A result with under 30 finished trades or under 1 year shows "Too few trades to judge" in place of yearly return, Sharpe and win rate. | must | new | None. P8, P11. The 30 is our number to tune |
| REQ-FLOW-HONEST-11 | Every flow result leads with one sentence that says how it compares with luck after this many looks, with the reason, and never gives a percent chance that it is luck. | must | new | `src/stonks/stats/sharpe.py` has the formula. P2, P3. Source BA |
| REQ-FLOW-HONEST-12 | Every flow performance figure stands next to buy and hold and the equal-weight universe for the same window, with costs on. | must | new | REQ-STRAT-STUDIO-24 is partial for drafts. P15, P18 |
| REQ-FLOW-HONEST-13 | At 20 and at 45 looks one calm line suggests a simpler flow, a written reason or the lab, and nothing is blocked. | should | new | None. Both numbers are defaults to tune. Source BA |

## 10. Quick test, backtest, lab and trial (TEST)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-TEST-1 | A quick test runs the real backtest engine over up to 20 names and 5 years ending at the practice end, is labelled "Quick test", and never satisfies a lab, trial or go-live check. | must | new | None. Never `src/stonks/lab/vectorized.py`, which is approximate. P18, P21 |
| REQ-FLOW-TEST-2 | A flow's full backtest, lab run and Put on trial use the same routes, jobs, checks and gates as today's rule drafts. | must | partial | REQ-STRAT-STUDIO-7 to -13 and REQ-LAB-XAREA-4 cover rule drafts, flows are not built |
| REQ-FLOW-TEST-3 | Before a person follows a rule strategy in a portfolio whose construction ignores the strategy's own stops and sizing, the follow step says so in one sentence and names both settings. | must | new | `src/stonks/portfolio/pipeline.py` calls the strategy's `decide` only for `single_winner`. Needed until REQ-FLOW-BLOCK-8 is built |
| REQ-FLOW-TEST-4 | No block can loosen or switch off a portfolio limit, a risk rule, a halt, the paper period or a go-live check, and a test tries each one. | must | new | None. P28, P40, Owner S10 |
| REQ-FLOW-TEST-5 | A flow put on trial trades the exact version that was tested, with its block versions, whatever happens to the draft later. | must | partial | REQ-STRAT-STUDIO-11 holds for rule drafts, block versions do not exist |
| REQ-FLOW-TEST-6 | A flow that decides on intraday bars says before Put on trial that the daily tick will not trade it at that pace, and offers the daily version. | should | new | None. The intraday engine is off by default (`docs/design/intraday.md`) |
| REQ-FLOW-TEST-7 | With the intraday engine on, an intraday flow runs there with the same decisions as its intraday backtest. | could | new | `src/stonks/backtest/intraday.py`, `docs/design/intraday.md` |

## 11. Why did it buy this? (TRACE)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-TRACE-1 | A trader picks one name and one day, and every block shows the value it had for that name at that decision. | must | new | None in the Studio. `src/stonks/portfolio/explain.py` explains portfolio decisions only |
| REQ-FLOW-TRACE-2 | "Why did it buy this?" on any trade of a test lights the path through the map and says it in one sentence with the real numbers, such as "RSI was 27.4, under your limit of 30." | must | new | None. REQ-PORT-CON-13 is the same question for a portfolio |
| REQ-FLOW-TRACE-3 | "Why did it not buy this?" names the first block that said no or unknown, or the limit that was already full, and a test with no trades marks the block that stopped every name. | should | new | REQ-LAB-RUN-20 gives a reason for the whole run, not per block |
| REQ-FLOW-TRACE-4 | A trader can step to the day before, the day after and the next signal with buttons, keys or a slider, and each step shows values in at most 300 ms at p95. | should | new | None |
| REQ-FLOW-TRACE-5 | The day view shows only what was known that day and hides later prices until the trader asks for them, and asking counts as a look. | must | new | None. P2, P12 |
| REQ-FLOW-TRACE-6 | A strategy that came from a flow shows the same day view for its real decisions in a portfolio the person owns, read from the stored decision. | should | new | Decisions are stored per ticker (REQ-PORT-CON-13), per-block values are not |

## 12. Versions and compare (VER)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-VER-1 | Saved revisions of a flow are kept, named by time and change in words, and restoring one makes a new revision and loses nothing. | must | new | None. Extends REQ-STRAT-STUDIO-18 to flows |
| REQ-FLOW-VER-2 | A save based on an older revision is refused, and the person chooses between keeping theirs as a copy and opening the newer one. | must | new | `update_draft` in `src/stonks/app/studio.py` writes without a check. REQ-API-WRITE-3 |
| REQ-FLOW-VER-3 | Comparing two versions lists added, removed and changed blocks in words and marks them on the map, beside the two results with their look counts. | should | new | REQ-STRAT-STUDIO-25 compares results only |
| REQ-FLOW-VER-4 | Changing what a block computes makes a new block version, old flows keep the old one, and upgrading is offered with the difference in signals shown. | must | new | None. REQ-STRAT-CAT-13 pins strategies, not blocks |
| REQ-FLOW-VER-5 | Duplicate and Start from this work on a flow, a template and a registered rule strategy, and the copy carries the look count of its source flow. | should | new | None. Extends REQ-STRAT-STUDIO-19. Templates start at zero |

## 13. Templates, first use and states (START)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-START-1 | A first-time person starts on a working example with live values, never on a blank map, and is led through change one value, add one block and read the sentence. | must | new | Today `/studio` lists templates (REQ-STRAT-STATE-3) |
| REQ-FLOW-START-2 | At least 6 templates cover trend, pullback, breakout, quality ranking, monthly rotation and a market gate, each with its idea, when it fails and who might be on the other side. | should | partial | 3 exist in `src/stonks/strategies/rules/templates.py`. P1 |
| REQ-FLOW-START-3 | Templates are never sorted or badged by past return, and none of them raises the stake after a loss. | should | new | No test guards it. REQ-STRAT-INV-8. Sources CO and DE |
| REQ-FLOW-START-4 | Each block has exactly one of five states in words and shape (needs setup, waiting, ready, warning, failed), and a warning never looks like a failure. | must | new | None. REQ-STRAT-UI-12. Source HO |
| REQ-FLOW-START-5 | When the map cannot load, the step list opens in its place with one sentence, and nothing about the flow is lost. | must | new | None. P49 |

## 14. The assistant (AI)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-AI-1 | The assistant can turn a described idea into a flow as a list of small typed edits that pass the same server checks as a person's, and nothing changes until the trader accepts the drawn before and after. | should | new | REQ-STRAT-XA-7 lets it draft version 1 rules |
| REQ-FLOW-AI-2 | When the idea needs something no block can express, the assistant names it and does not put a simpler rule in its place. | must | new | None. Valid is not the same as right (source SM) |
| REQ-FLOW-AI-3 | The assistant's eval set has at least 20 strategy-building cases in English and Greek that score whether the flow means what was asked, not only whether it is valid. | should | new | `src/stonks/assistant/eval_baseline.json` has the gate, not these cases |
| REQ-FLOW-AI-4 | A test run by the assistant counts in the same lineage, the assistant states the looks before it runs, and it asks again after 10 looks in one request. | must | new | None. P2, REQ-LAB-RES-1 |
| REQ-FLOW-AI-5 | The assistant can never open the locked year, read a locked figure, put a flow on trial, or leave out a test that went badly. | must | new | REQ-LAB-RES-5 and REQ-STRAT-XA-7 cover research runs and drafts, not flows |

## 15. Sharing and files (SHARE)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-SHARE-1 | A flow exports to one JSON file and imports as a new unfinished draft, with embedded results ignored and every hash worked out again. | should | new | None. Design section 13 |
| REQ-FLOW-SHARE-2 | A trader can send a copy of a flow to another member, who sees "Built by another member" with its look count, and nothing runs or follows on opening. | should | new | None. Owner S3 allows sharing. REQ-STRAT-SEC-10 |
| REQ-FLOW-SHARE-3 | An export or a sent copy holds a private universe only as "private list, 43 names", never its name or members, and Put on trial lists each private list, note and hypothesis that everyone will see. | must | new | REQ-STRAT-SEC-6 covers name, rules and results. REQ-UNIV-SET-23 |

## 16. Size and cost limits (LIMIT)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-LIMIT-1 | A flow holds at most 100 blocks, 250 connections and 512 kB with every group's content counted, a condition keeps the bounds of REQ-STRAT-STUDIO-3, and a larger one is refused before it is evaluated. | must | new | None. 250 stays under the 300 connections at which the canvas library starts a worker that our content policy blocks (source FB) |
| REQ-FLOW-LIMIT-2 | Before a test the server estimates its cost from names, bars and blocks, and over the limit it offers fewer names or a lab job and never shortens the window in silence. | should | new | None. REQ-LAB-UI-8 |

## 17. Speed (SPEED)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-SPEED-1 | A rule backtest reads each ticker's asset class once per run, and 10 names over 252 bars run at least 15% faster than before on the reference PC. | must | new | `_asset_class` in `src/stonks/strategies/rule_based.py` caches by lake view, and each decision has a new view |
| REQ-FLOW-SPEED-2 | On the reference PC, changing one setting works out only that block and those after it, and shows new live values for 20 names and 500 bars in at most 300 ms at p95 with a warm cache and 2 s on first open. | must | new | None. `src/stonks/factors/cache.py` is the model. Whole-series indicators took 14 to 27 ms for 30 names and 1,300 bars in a rough test |
| REQ-FLOW-SPEED-3 | A quick test at its full size (20 names, 5 years) shows progress within 1 s and finishes in at most 10 s at p95 on the reference PC. | must | new | Today about 33 to 53 s, estimated from 1.3 to 2.1 ms per name and bar |
| REQ-FLOW-SPEED-4 | Dragging and zooming a 100-block map keeps at least 50 frames a second at p75 on the reference desktop and 30 on a mid-range tablet. | should | new | None. Proved first in the stage 0 trial of the library |
| REQ-FLOW-SPEED-5 | The Studio's map code loads only when a flow opens, adds nothing to the initial bundle, stays under 150 kB gzipped, and is not downloaded in advance by the service worker. | must | new | `web/ngsw-config.json` prefetches `/*.js` today. REQ-UX-PERF-3 |
| REQ-FLOW-SPEED-6 | A 40-block flow is ready to edit within 2 s on desktop and 3 s on a mid-range phone over 4G. | should | new | None. REQ-STRAT-LIM-7 sets a similar bar for lists |

## 18. Safety and privacy (SAFE)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-SAFE-1 | The editor adds no exception to the content security policy, and an end-to-end test of every Studio view reports no violation. | must | new | `src/stonks/api/csp.py` holds the policy, no test covers a map |
| REQ-FLOW-SAFE-2 | A flow, its revisions, previews, cached values, looks and exports are visible only to its owner and admins, another person gets 404, and a cached value never reaches someone who may not read the data behind it. | must | partial | REQ-STRAT-STUDIO-1 covers drafts and their jobs |
| REQ-FLOW-SAFE-3 | Creating, deleting, sharing, exporting and putting a flow on trial, and opening its locked year, each write one audit row without the flow's content. | must | new | None. Extends REQ-STRAT-AUD-1. P41 |

## 19. From RuleSpec version 1 (MIG)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-MIG-1 | Every version 1 draft opens as a flow with no action by its owner, the first catalogue covers everything version 1 can express, and a golden set of at least 50 specs gives identical orders from both forms. | must | new | `tests/unit/test_rule_strategy.py` and `tests/unit/test_rule_interpreter.py` pin version 1 alone |
| REQ-FLOW-MIG-2 | A flow that uses only version 1 features converts back to the same version 1 spec, and the stored version 1 spec is kept until the owner first edits the flow. | should | new | None. Property test under P48 |
| REQ-FLOW-MIG-3 | Strategies registered from version 1 keep their class, artifact, numbers and status, and only their page gains the map. | must | new | None. REQ-STRAT-STUDIO-11 |
| REQ-FLOW-MIG-4 | The old form is removed only after the step list passes every journey test the form has, and from then on the Studio has one editor. | should | new | `tests/e2e/test_journeys_build_and_research.py` tests the form |
| REQ-FLOW-MIG-5 | Existing drafts keep their old results when tests start to end at the practice end, and a What's new note says what changed and why. | must | new | None. REQ-UX-NEWS-1 |

## 20. Phone (PHONE)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-PHONE-1 | At 375 px a flow opens on the step list, and a trader can build, test and put on trial a strategy there with no sideways scroll and 44 px targets. | must | new | REQ-STRAT-STUDIO-17 covers the version 1 form |
| REQ-FLOW-PHONE-2 | The phone map is for reading: it runs top to bottom, opens a block on tap, and the page says "Edit in Steps". | must | new | None. REQ-UX-PHONE-4 |
| REQ-FLOW-PHONE-3 | The day view works on a phone with one thumb, with large step buttons and the path shown as a list of blocks. | should | new | None |

## 21. Greek and words (LANG)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-LANG-1 | Every block name, sentence, setting, state and error has a Greek text, and the build fails when a registered block lacks one. | must | new | `web/scripts/check-i18n.mjs` checks console strings, not a block catalogue. REQ-QUAL-I18N-9 |
| REQ-FLOW-LANG-2 | The sentence view builds whole sentences per language instead of joining translated pieces, and 10 sample flows per language are checked in tests. | should | new | Version 1 sentences come from `web/src/app/pages/studio/spec-words.ts` |
| REQ-FLOW-LANG-3 | The console never shows the words node, edge, port, graph, DAG or schema in the Studio, and a test fails on them. | must | new | None. `docs/design/vocabulary.md` sets the words |

## 22. API, MCP and CLI (API)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-API-1 | Everything a person can do to a flow's document has an API route and an MCP tool or a written reason why not, and the parity test fails otherwise. | must | partial | `tests/parity/capabilities.toml` lists today's Studio routes |
| REQ-FLOW-API-2 | One route returns the block catalogue with types, settings, bounds, versions and words, and the console keeps no block list of its own. | must | new | `GET /api/studio/schema` returns only the version 1 schema. P44 |
| REQ-FLOW-API-3 | The API accepts a list of typed edits against a named revision and applies all of them or none. | should | new | None. REQ-API-WRITE-3 |
| REQ-FLOW-API-4 | The CLI can validate, export and backtest a flow file with the same results as the console. | could | new | None |

## 23. Measures of success (GOAL)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-GOAL-1 | In a moderated test, at least 4 of 5 people who never wrote a strategy change an example, test it and say in their own words what it does within 10 minutes and without help. | must | new | None. Same style as REQ-UX-HELP-12 |
| REQ-FLOW-GOAL-2 | The same test compares Map and Steps on three tasks, and the view with more correct answers becomes the first view on wide screens. | should | new | None. In source RI blocks did better than a hybrid |
| REQ-FLOW-GOAL-3 | In the same test at least 4 of 5 people answer "Does this prove it will make money?" with no, and can say what the look count means. | must | new | None. Source ZG |
| REQ-FLOW-GOAL-4 | At least 70% of the shipped example strategies can be rebuilt as flows with the same signals, and the rest are listed with the missing block. | should | new | None. `docs/strategies/README.md` lists them |
| REQ-FLOW-GOAL-5 | An admin can see, with no content and no names, how many flows were started, tested, sent to the lab and put on trial, and the median looks before the first lab run. | should | new | None. REQ-QUAL-PRIV-1 |

## Conflicts resolved

- Visual programming against the evidence for steps. The owner asked for visual building, and the best study found that people did better with blocks than with a mix of blocks and graph. Both views edit the same document, the map guides with lanes and an Add button, a condition is always nested rows, and REQ-FLOW-GOAL-2 lets a test with people decide which view opens first.
- Test on the spot against honest testing. Live values are free because they show no performance. A performance figure needs a tap and counts (REQ-FLOW-HONEST-1, REQ-FLOW-HONEST-2).
- The lockbox against Studio backtests. REQ-LAB-DATA-12 keeps tuning and ordinary runs out of the last 12 months, and Studio backtests read them today. Flows close that gap (REQ-FLOW-HONEST-7). Other strategies' backtests keep today's rule.
- A fixed practice end against a rolling lockbox. The lab's lockbox starts 12 months before today. A flow's practice end is fixed at creation, so it is never later than the lab's date and both rules hold. The trader may move it forward to at most 12 months before today, and the move is logged.
- One lockbox per strategy class (LAB2) against flows. All flows share one class, so the class would open for everyone at once. A flow's lineage counts as its class here. Who may open it stays with LAB2 until FLOW18 is answered.
- Ends in targets against today's pipeline. Stops and sizing inside a strategy are ignored by every portfolio construction except `single_winner`. Until REQ-FLOW-BLOCK-8 is built, sizing blocks keep version 1 behaviour and REQ-FLOW-TEST-3 warns the follower.
- No limits (STRAT11, S6, CHAT5) against one preview per person. There is no cap on flows, revisions or looks. One running preview is not a quota: the newest edit replaces the older one and nothing is refused. The assistant's 10 looks are a point to ask again, not a cap.
- At most 3 tunable values (STRAT6) stays for flows. Every other setting is fixed for a run.
- REQ-STRAT-STUDIO-5, -14, -18 to -21 and -24 stay the rows for unfinished drafts, autosave, revisions, duplicate, tunable ranges, the regime gate and the benchmark. The FLOW rows only add what a flow needs on top.

## Out of scope

- Placing orders, choosing brokers or changing risk limits from a block.
- A general programming tool: loops, variables, web calls or files inside a flow.
- Live editing by several people at once, public galleries and rankings of flows.
- Options in production, and automatic search that invents strategies without a person.
- The lab's tests and presets ([lab.md](lab.md)), the code editor ([strat.md](strat.md) section 4) and the rest of the assistant ([assistant-chat.md](assistant-chat.md)).
