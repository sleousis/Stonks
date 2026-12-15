# Stonks visual strategy building (Strategy Studio flows): requirements

Date: 2026-12-14. Branch baseline: main (03eca1287). Area code: FLOW. The design is [visual-studio.md](../design/visual-studio.md). The owner asked for visual strategy building in the Studio and asked Claude to decide. The choices are FLOW1 to FLOW17 and FLOW19 to FLOW21 in [decisions.md](decisions.md), and the owner can change any of them. Nothing here is built unless its status says so.

## How to read this

- ID: `REQ-FLOW-<SUB>-<n>`. Numbers are stable. Add new items at the end of a section. A missing number was dropped in review before anything was built (see [Later](#later-without-rows)).
- Priority: must (its stage does not ship without it), should (a target of its stage), could (later or if cheap).
- Status: existing, partial (says what is missing) or new.
- Every requirement is one testable sentence.
- A **flow** is the strategy document of blocks and connections. The console says "your strategy", never "flow graph". In stage 0 a rule draft is the flow.
- A **block value** is what one block shows for a stock and a day. The console says "values" and never "live", which means real money.
- The **practice end** is the last day a flow's tests may read. The months after it are its **lockbox**, the word the lab already uses. Where the lab's date and the flow's date differ, the console shows the date.
- A **look** is one performance result shown to a person or to the assistant. The console says "You have checked results 3 times".
- A **lineage** is a person's flow with its copies, versions and own imports. A copy sent to another person starts a new one.
- The **reference PC** is the owner's home PC, as in STRAT12. A missed speed number warns and does not block a release.
- Rows that already exist elsewhere are cited, not repeated: [strat.md](strat.md) section 3 (STUDIO), [lab.md](lab.md), [ux.md](ux.md), [port.md](port.md).
- Evidence starts with what the code does today. "None" means nothing was found in the Studio. Code paths were read on the baseline or on 1400613b7 just before it. No test or server was run for this file.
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

Each stage is useful alone and ships as several small changes. The section tables give the rows, and this table gives each row its stage.

| Stage | Name | Rows | Must | Should | Could | Which rows (REQ-FLOW-) |
|---|---|---:|---:|---:|---:|---|
| 0 | Honest results | 20 | 20 | 0 | 0 | HONEST 1 to 5, 7, 10 to 12, 14 to 17. TEST 3, 8 to 10. VER 2. SPEED 1. MIG 5 |
| 1 | Draw it | 36 | 36 | 0 | 0 | DOC 1 to 5, 7. BLOCK 1, 16 to 17. WIRE 1 to 2. MAP 1 to 2, 4, 6. STEP 1 to 2, 5. A11Y 1, 3. TEST 2. START 1 to 2, 4 to 5. LIMIT 1. SPEED 5. SAFE 1 to 2. MIG 1, 3. PHONE 1. LANG 1, 3. API 2 to 3 |
| 2 | See it and test it | 41 | 28 | 13 | 0 | WIRE 5. TIME 2 to 5. MAP 7. STEP 3 to 4. A11Y 4. LIVE 1 to 13. TEST 1. TRACE 1 to 5. START 3. LIMIT 2. SPEED 2 to 3, 6. MIG 4. PHONE 2 to 4. API 1. GOAL 1 to 3 |
| 3 | More ideas | 32 | 18 | 14 | 0 | DOC 6. BLOCK 2 to 7, 19 to 20. WIRE 3 to 4, 6. TIME 1. MAP 3, 5. A11Y 2. HONEST 8 to 9. TEST 5 to 6. TRACE 6. VER 1, 3 to 5. START 6. SHARE 1, 3. SPEED 4. SAFE 3 to 4. LANG 2 |
| 4 | Own sizing and the assistant | 15 | 10 | 4 | 1 | BLOCK 8 to 11, 18. TEST 4. AI 1 to 7. SHARE 2. GOAL 4 |

The owner's request is met at the end of stage 2. Drag and connect opens stage 3. Stages 0 and 1 can be built side by side, and the AI rows can move ahead of stage 3.

## 1. The strategy document (DOC)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-DOC-1 | A rule strategy in the Studio is one versioned JSON document of blocks and connections, and every editor and route that exists (map, step list, API, MCP, later the assistant) reads and writes that same document. | must | new | Today `src/stonks/strategies/rules/spec.py` is one document for one form. Design section 6 |
| REQ-FLOW-DOC-2 | The document is pure data with a strict schema, and no field is ever run as code. | must | partial | True for `RuleSpec` (REQ-STRAT-STUDIO-2), not built for flows. P43 |
| REQ-FLOW-DOC-3 | The server refuses a document with a loop, a duplicate block id, a missing connection target or more than one Holdings block, and the message names the blocks involved. | must | new | No graph exists today. Design section 6 |
| REQ-FLOW-DOC-4 | Moving, colouring or collapsing a block, or listing the blocks in another order, changes neither the meaning hash, nor any result, nor the look count. | must | new | None. Layout is stored apart from the logic, unlike Node-RED (source NR), and ties break by block id, not position (source FX). Property test under P48 |
| REQ-FLOW-DOC-5 | Every problem the server finds names the block id and the field in one plain sentence with one suggested fix, all problems come back in one answer, and a fixed set of at least 20 broken documents proves it. | must | partial | `SpecIssue` in `src/stonks/strategies/rules/spec.py` has a path and a message, no fix (REQ-STRAT-STUDIO-4) |
| REQ-FLOW-DOC-6 | The reference tickers, data tables, history length, label horizon, forecast models and asset classes of a flow are worked out from its blocks, and a test fails for a block that reads data it does not declare. | must | new | `src/stonks/strategies/base.py` has these hooks per class. A wrong value breaks the embargo, the preflight and the snapshot. P9, P37 |
| REQ-FLOW-DOC-7 | Until the block engine exists, a complete flow compiles to one valid RuleSpec version 1 and runs on `RuleStrategy`, and a flow that cannot compile is refused with the block named. | must | new | `src/stonks/strategies/rule_based.py`. One engine, so a drawn strategy trades exactly like today's rule draft. Design section 16 |

## 2. Blocks (BLOCK)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-BLOCK-1 | Adding one registered block module makes the block appear in the catalogue, the map, the step list, the API schema, MCP and every other editor that exists, with no other list edited. | must | new | P43, P44. Registries exist for factors, forecasters and constructors (`src/stonks/factors/registry.py`) |
| REQ-FLOW-BLOCK-2 | A Formula block takes a factor from the library or a typed formula, refuses one that reads the future or mixes unlike scales with the factor library's own plain error, and shows factor figures only up to the practice end while the trader chooses. | must | new | `src/stonks/factors/expression.py`, REQ-UNIV-FAC-3, REQ-UNIV-FAC-4. A tear sheet already counts as a trial, but nothing in `src/stonks/factors` knows the lockbox |
| REQ-FLOW-BLOCK-3 | A Score block scores all names of one day against each other, skips unknown values, and shows how many names it skipped. | must | new | `src/stonks/strategies/examples/_cross_section.py` does this in code strategies only. P32 |
| REQ-FLOW-BLOCK-4 | The regime gate of REQ-STRAT-STUDIO-21 is a block with one yes or no for the whole market, and it can only hold back new buys. | should | new | `src/stonks/strategies/regime.py`, REQ-STRAT-WRAP-4, P34 |
| REQ-FLOW-BLOCK-5 | A block can read a longer interval than the flow decides on, and it sees only bars of that interval that have already closed. | should | new | Code strategies can read another interval, RuleSpec has one. P12 |
| REQ-FLOW-BLOCK-6 | A Schedule block limits new decisions to a day, week or month rhythm on the exchange calendar, and stops still act on every bar. | should | new | None in rules. `src/stonks/scheduling/calendar.py` |
| REQ-FLOW-BLOCK-7 | A flow that feeds a score to a portfolio declares the scale of that score, and an unscaled price can never win a shared portfolio by its size alone. | must | new | `src/stonks/strategies/rule_based.py` ranks by `exp(asinh(x))` of the raw value. P32 |
| REQ-FLOW-BLOCK-8 | A flow that sizes its own positions is asked once per portfolio with that portfolio's holdings, prices and date, and answers per name with enter at a weight, keep the shares or exit, and the tick and the backtest get the same orders from that answer. | must | new | The strategy protocol returns a score per ticker (`src/stonks/core/protocols.py`). `RuleStrategy.decide` buys once and never tops up, so plain daily weights would change every order. REQ-PORT-CON-1 |
| REQ-FLOW-BLOCK-9 | Own sizing works only in a portfolio that follows that one strategy, and in any other portfolio the follow step says in one sentence that the portfolio sets the sizes. | must | new | `src/stonks/portfolio/base.py` knows only relative strategy weights. Own sizes from several strategies in one portfolio need a design of their own (see Later) |
| REQ-FLOW-BLOCK-10 | A Forecast block offers only installed forecasters, shows the model's training cutoff, and marks every result before that cutoff "This model may already know these years." | should | new | `src/stonks/features/forecasters/cutoff.py`. P12 |
| REQ-FLOW-BLOCK-11 | A Pairs block trades two names against each other and opens a short only when both the flow and the portfolio allow shorts. | should | new | Code strategies only today. REQ-PORT-CON-10, `docs/design/shorting.md` |
| REQ-FLOW-BLOCK-16 | A Choose from block whose names do not change with time (typed, CSV or a screen snapshot) says "Chosen knowing what happened later" with its date, in every view and beside every result, and a list made after the practice end cannot give a clean lockbox check. | must | new | A typed list is the only fixed list version 1 can hold. Snapshots carry a warning where they are made (REQ-UNIV-SCR-17), not in the Studio. P14 |
| REQ-FLOW-BLOCK-17 | The Add list groups blocks by question ("Has it fallen too far?", "Is it rising?", "How much does it move?"), shows the plain name first and the trade name second, gives each one sentence, and finds both names in English and Greek. | must | new | None. No row or page groups indicators by question today |
| REQ-FLOW-BLOCK-18 | The entry price and the highest price since entry that a stop needs are stored per portfolio, and a restarted tick uses the same numbers as one that never stopped. | must | new | `RuleStrategy` rebuilds them from the last 252 bars and can take the start of the signal run for the real entry, as its module doc says (`src/stonks/strategies/rule_based.py`) |
| REQ-FLOW-BLOCK-19 | A Choose from block can name a stored universe, and the quick test, backtest and lab run of that flow use its members as of each day, names that later left included. | must | new | `BacktestRequest` takes `universe_id`, `DraftBacktestRequest` only a ticker list (`src/stonks/app/studio.py`). Ships together with REQ-FLOW-BLOCK-20. P14 |
| REQ-FLOW-BLOCK-20 | The trading run scores a strategy over the universe its Choose from block names, and not over the one production list. | must | new | `request_universe` in `src/stonks/app/ticks.py` gives every strategy the same list. Without this a flow tests on one list and trades another |

## 3. Connections (WIRE)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-WIRE-1 | Every connection carries one of seven types (Names, Prices, Number, Yes or no, Score, Picks, Targets), and a connection between types that do not fit cannot be made in any view, the API or MCP. | must | new | None. Source BL. Design section 8 |
| REQ-FLOW-WIRE-2 | A refused connection says why in one sentence and offers the block that would fix it, for example "The average price is a number. Buy needs a yes or no. Add a comparison?" | must | new | None. Our addition to source BL |
| REQ-FLOW-WIRE-3 | A value for the whole market can feed a block that works per name, and the reverse is refused unless a block that combines names sits between them. | must | new | None. Design section 8 |
| REQ-FLOW-WIRE-4 | Adding to an open connection offers at most 6 blocks that fit it, most likely first, each with working defaults. | should | new | None. Source OR |
| REQ-FLOW-WIRE-5 | A block that does not reach Holdings is greyed with "Not used", keeps its settings, and is named in the summary before a test. | should | new | None. The opposite of silent removal (source FX) |
| REQ-FLOW-WIRE-6 | A trader can switch off one optional block in one action and the flow runs as if it were not there, every view marks it "Off", and Put on trial and the follow step list each stop or market gate that is off. | should | new | None. Source HO. A test with a block off has another meaning and counts as a look |

## 4. Time and missing data (TIME)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-TIME-1 | Every value carries the time it became known, a block's output is known no earlier than the latest of its inputs, and company figures first loaded after the decision day say "Figures may include later corrections". | must | partial | `src/stonks/store/pit.py` cuts reads per decision and counts a report from the day after its filing, but values carry no stamp. P12 |
| REQ-FLOW-TIME-2 | No block offers a negative shift, a centred window or a whole-history scale, and each registered block passes two build tests: cutting off later data and scrambling later data both leave every earlier output unchanged, where data means every table the block declares (bars, splits, dividends, statements, macro, membership). | must | new | `tests/unit/test_strategy_lookahead.py` covers whole strategies, not blocks. P12, P48 |
| REQ-FLOW-TIME-3 | A missing value stays unknown through the flow, is never turned into zero or no, never causes a buy or a sell by itself, and a stop with no price stays armed and shows a warning. | must | partial | `src/stonks/strategies/rules/interpreter.py` uses three values for rules, not across blocks |
| REQ-FLOW-TIME-4 | A block with no value says which of five reasons applies: warming up, not published yet, stale, missing or not a member that day. | must | new | None. P14 |
| REQ-FLOW-TIME-5 | Every flow shows when it decides and when it trades, for example "Decides after the close, trades at the next open", and both match the backtest and the tick. | must | new | None in the Studio. Composer users were misled here (source CO). P21 |

## 5. The map (visual editor) (MAP)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-MAP-1 | On a screen at least 1100 px wide a flow opens on a map that runs left to right through five lanes (Choose from, Measure, Decide, How much, Holdings), laid out on its own, and no blocks overlap in a fixed set of 50 generated flows. | must | new | None. Owner request 2026-12-14. 1100 is the desktop breakpoint of `DESIGN.md`. Design section 4 |
| REQ-FLOW-MAP-2 | On the wide map a trader can build a complete strategy by tapping Add and choosing from fitting blocks, without dragging anything. | must | new | None. REQ-UX-A11Y-7 |
| REQ-FLOW-MAP-3 | A trader can drag a block from the catalogue, drag a connection between two blocks and drag a connection off, and while dragging every place that does not fit is dimmed. | must | new | None. Source FB. Must for its stage because the owner asked for visual programming. The stage starts with the library trial of design section 12 |
| REQ-FLOW-MAP-4 | Selecting a block opens its settings beside the map on a wide screen and in a sheet on a narrow one, and the same form, with the same nested rows for all, any and not, serves the map and the step list. | must | new | `web/src/app/pages/studio/condition-editor.ts` has the nested rows for version 1. One notation per task (source RI) |
| REQ-FLOW-MAP-5 | Search, zoom, fit to screen and a small overview let a trader reach any block of a 100-block flow in at most 3 actions. | should | new | None. Complaints about large flows in sources N8 and UE |
| REQ-FLOW-MAP-6 | Undo and redo cover at least the last 100 edits of this session across the map and the step list, one slider drag or one accepted proposal is one step, and a change saved from elsewhere is undone through revisions. | must | new | No undo in `web/src/app/pages/studio/draft.page.ts` |
| REQ-FLOW-MAP-7 | When values settle after an edit, the changed figures and connections flash once in opacity within 320 ms, nothing but the dragged line moves during a drag, and reduced motion turns the flash off. | should | new | None. `DESIGN.md` allows opacity and transform only, 150 to 320 ms |

## 6. The step list and the sentences (STEP)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-STEP-1 | Every change that the map allows to the meaning of a flow can also be made in the step list, and a test walks the same list of edits through both. | must | new | `web/src/app/pages/studio/rule-builder.ts` is a form for version 1 only |
| REQ-FLOW-STEP-2 | The step list reads top to bottom in the order the strategy works, and each row shows the block's name, its sentence and its state, and its latest value once block values exist. | must | new | None |
| REQ-FLOW-STEP-3 | A whole flow reads as plain sentences that change with every edit, and tapping a sentence opens its block. | must | partial | `web/src/app/pages/studio/spec-words.ts` writes version 1 only |
| REQ-FLOW-STEP-4 | Switching between Map, Steps and In words keeps the selected block, the unsaved edits and the undo list, and the choice is remembered per person and device size. | should | new | None |
| REQ-FLOW-STEP-5 | Every strategy shows how it sells in both views, and one with no sell rule and no stop says "Never sells by its own rule". | must | new | None. The form has the fields, no view was found that says it when they are empty |

## 7. Keyboard and screen readers (A11Y)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-A11Y-1 | A person can build, connect, test and put on trial a three-condition strategy with the keyboard alone in the step list. | must | new | REQ-STRAT-UI-11 covers today's form |
| REQ-FLOW-A11Y-2 | A person can connect two blocks on the map with the keyboard alone, the fitting targets are announced with their count, and Escape cancels. | must | new | None. Source FB describes the gesture, we have not tested it. Ships with REQ-FLOW-MAP-3 |
| REQ-FLOW-A11Y-3 | A screen reader reads the flow as an ordered list with each block's name, inputs, state and value, the drawn map is offered as that list, and each small chart has one sentence such as "RSI was between 24 and 78, now 41, under 30 on 12 days." | must | new | None. WCAG 2.2 1.1.1, 1.3.1. Values and charts join in stage 2 |
| REQ-FLOW-A11Y-4 | After an edit a screen reader hears one summary once values settle ("Updated. 2 of 20 stocks say buy, was 5") and never one message per block, and focus has a fixed place after edit, add, delete, undo and a refused connection. | must | new | None. WCAG 2.2 4.1.3 |

## 8. Block values as you edit (LIVE)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-LIVE-1 | After each edit every block shows its own result up to the chosen day for one named stock (a small line for numbers, marks for yes or no), the stock and day stand above the blocks on every screen size, and one line says how many names the counts cover, such as "Showing 20 of 503 stocks". | must | new | None. Owner request 2026-12-14 ("test them out on the spot") |
| REQ-FLOW-LIVE-2 | While values are worked out again the old ones are greyed with "Updating" and the reason, and an old value is never shown as current. | must | new | None. Source N8 |
| REQ-FLOW-LIVE-3 | Stonks never works out, names or draws a performance figure (return, Sharpe, win rate, worst drop, equity curve) as a block value: block values show signals, counts, holdings, turnover and coverage. | must | new | None. P2. A typed formula can still imitate a return, which the help text admits (design section 10) |
| REQ-FLOW-LIVE-4 | The value of a Measure or a condition equals the value the backtest and the tick use for the same name and bar, checked by a property test at every bar with splits, gaps and unknowns. | must | new | Recursive indicators warm up over a fixed window (`src/stonks/strategies/rules/indicators.py`), so a whole-series shortcut gives other numbers. P48 |
| REQ-FLOW-LIVE-5 | An error in one block leaves every block that does not depend on it with its value. | must | new | None |
| REQ-FLOW-LIVE-6 | A new edit cancels the preview it replaces within 1 s, every preview has a hard limit of 10 s, and a late answer for an older edit is never shown. | must | new | `src/stonks/api/deadline.py` leaves a timed-out route running, so the work must sit where it can be stopped (REQ-FLOW-LIVE-7) |
| REQ-FLOW-LIVE-7 | Previews run in one warm worker process for the whole server with a fixed memory cap, a queue shared fairly between people and no lake file of its own, it pauses while a trading run works or free memory is low, and a test shows that non-stop previews change trading run time and `/health` p95 by less than 10%. | must | new | Jobs are threads of the app, so "their memory cannot be told apart" (`src/stonks/app/memory_guard.py`). One process may hold the lake, so the app sends the worker its bars. P49 |
| REQ-FLOW-LIVE-8 | A preview never fetches vendor data on its own, says which names lack bars, and offers Fetch data as one clear action. | must | new | None. REQ-LAB-RUN-11, REQ-LAB-UI-10 |
| REQ-FLOW-LIVE-9 | The server picks the preview names with a fixed seed from the names known at the time, names that later left included, and the trader may add up to 5 of their own, marked "You chose these". | must | new | None. P14 |
| REQ-FLOW-LIVE-10 | When the server cannot run a preview within 3 s the editor stays fully usable and says "Values are waiting for a free moment". | must | new | None. REQ-QUAL-RES-2, P49 |
| REQ-FLOW-LIVE-11 | A value that compares names (a rank, a place, a free slot, a weight) is worked out over all the names of the flow on the chosen day, or says "among these 20 stocks", and is never shown as the strategy's own decision when it covers a sample. | must | new | None. First of 3 in a sample of 20 may be 40th of 503 |
| REQ-FLOW-LIVE-12 | A limit in a condition is a line on that block's own chart: dragging it or pressing the arrow keys moves it, the days that pass are marked as it moves, and a line under it says how often, such as "True about 9 times a year". | must | new | None. The one interaction people should remember. It shows no return, so it keeps REQ-FLOW-LIVE-3 |
| REQ-FLOW-LIVE-13 | Every Measure and condition block has a whole-series form that gives the same value as its single-bar form at every bar, with recursive blocks warmed up over the same fixed window, and ships only with the test that proves it. | must | new | None. A rough shortcut gave RSI values up to 2.19 points apart. REQ-FLOW-SPEED-2 and REQ-FLOW-SPEED-3 rest on it |

## 9. Honest testing (HONEST)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-HONEST-1 | A performance figure appears only after the trader asks for a test, never by itself after an edit. | must | existing | Editing starts no job and the answers to a create, an edit, a read and a check of the rules hold no performance field (`tests/integration/app/test_flow_safe_saves.py`). The Build tab and the header show none, and a result from older rules says so (`rules_changed` in `src/stonks/app/studio.py`, `web/src/app/pages/studio/draft-test.ts`, `draft-test.spec.ts`, `draft.page.spec.ts`). P2. Design section 10 |
| REQ-FLOW-HONEST-2 | The server writes one look when a test starts, for each distinct set of meaning, window, names, costs, cash, fill rule and interval, gives it back when the test failed or was stopped before it showed a figure, adds none when the same result opens again, and says "Data changed" and adds none when only the data moved. | must | existing | `src/stonks/app/fair_tests.py` (`looking`), `src/stonks/lab/lineage.py` (`open_look`, `show`, `give_back`, `settle_stopped`), `src/stonks/store/migrations_sqlite/122_fair_counting.sql`, `tests/integration/app/test_fair_tests.py`, `tests/unit/test_lineage_store.py`. A lab run and a backtest of the same set are one look. A stopped lab run that already scored a trial keeps its look, because its trials could be read. P2 |
| REQ-FLOW-HONEST-3 | The look count, the practice end with every move of it, and an opened lockbox follow a flow through copy, rename, restore and its own export and import, and deleting the flow keeps them without its content. | must | partial | Copies, new names, retyped rules and deleted drafts keep the count, the practice end with its moves and an opened lockbox: `src/stonks/lab/lineage.py` (`match`, `join`, `moves`), `src/stonks/accounts/hooks/studio.py`, `tests/integration/app/test_fair_tests.py`. Missing: restore waits for versions (REQ-FLOW-VER-1) and a strategy file for REQ-FLOW-SHARE-1, both stage 3. P2 |
| REQ-FLOW-HONEST-4 | A lab run of a strategy with no tunable value runs and counts one trial, its luck bar uses the lineage's distinct looks and trials with the spread of their stored daily returns (or the spread pure noise would have, below 8 distinct series), and a test shows that the same returns judged after 45 looks get a strictly lower deflated Sharpe than after 1. | must | existing | `src/stonks/lab/runner.py` (`one_setting`, `_budget_for`), `src/stonks/lab/survival/deflated_sharpe.py` (`look_variance`), `tests/unit/test_look_luck.py` (1 look against 45), `tests/integration/test_fair_counting.py`. On the code before, that integration test failed with 20 trials, a variance of 0 and a luck bar of 0. P2, P3 |
| REQ-FLOW-HONEST-5 | Beside any performance figure the result says in sentences how often this strategy was checked, how many numbers can be tuned and up to which day the data goes, each with one sentence of help, and the editor header shows none of it. | must | existing | `src/stonks/app/flow_result.py`, `src/stonks/strategies/rules/tunable.py`, `web/src/app/shared/lab-results/flow-words.ts` (`honestLines`) with help from the glossary, `tests/unit/test_flow_result.py`, `tests/unit/test_rule_tunable.py`, `flow-result.spec.ts`, and `draft.page.spec.ts` for the header. REQ-LAB-LEDG-8. Source QC |
| REQ-FLOW-HONEST-7 | Every result a person or the assistant asks for on a flow, a rule draft or a strategy registered from one (quick test, backtest, lab run, preview, chart, sweep, comparison) ends at its practice end, which is fixed at creation as the day before the lab's lockbox starts, while `stonks lab verify` reruns, the trading run, and paper and real results after Put on trial are not cut. | must | existing | `src/stonks/app/fair_tests.py` (`cut`), cut when a test is sent and again when it runs, `src/stonks/app/lab.py` (`counted_backtest`, `execute_lab_run`), `src/stonks/app/studio.py`, `tests/integration/app/test_fair_tests.py`. `stonks lab verify`, the trading run, and paper and real results do not go through it. An admin can still open the lockbox for a lab run until REQ-FLOW-HONEST-8 ships, and a backtest has no way in. Previews and charts of a flow (stage 2) must call the same code. REQ-LAB-DATA-12, P7 |
| REQ-FLOW-HONEST-8 | Opening a strategy's lockbox asks for a frozen version, a hypothesis and a finished Standard lab run, covers one run of that version, happens once per lineage, needs no admin for the strategy's own trader, records who and why, and says how often this person has opened any part of those months, with "No longer a clean check" from the third time. | must | partial | An opening already records one draft (`src/stonks/app/studio.py`), but not once only, not frozen and not per lineage. Only an admin can open it today, so this adds a trader permission. Owner FLOW18 (2026-12-14) |
| REQ-FLOW-HONEST-9 | The lockbox answers first in words, as worse than the practice years, about the same, or too little to tell, and every later edit of that lineage is marked "Made after you looked". | must | new | None. P7, P8 |
| REQ-FLOW-HONEST-10 | A result with under 30 finished trades or under 1 year shows "Too few trades to judge" in place of yearly return, Sharpe and win rate. | must | existing | `src/stonks/app/flow_result.py` (`enough_to_judge`, `unjudged`) leaves the figures out of every backtest, lab run, ledger row and tear sheet, `tests/unit/test_flow_result.py`, `tests/integration/app/test_fair_tests.py`, and the console says the words in their place (`flow-result.spec.ts`). P8, P11. The 30 is our number to tune. A year may miss a week, because trading days start and end inside it |
| REQ-FLOW-HONEST-11 | Every flow result leads with one sentence that says how it compares with luck after this many checks, worked out as the best Sharpe that many strategies with no skill would show on the same number of days, with a test case of about 0.85 for 20 checks on 5 years, and never gives a percent chance that it is luck. | must | existing | `src/stonks/app/flow_result.py` (`_luck`, `_verdict`) on `expected_max_sharpe`, with the 0.85 case in `tests/unit/test_flow_result.py`, and `flow-result.spec.ts`. At least 2 tries are counted, because the bar for one is zero. Too few trades, costs switched off and less than holding are said first. P2, P3. Source BA. The help text says the tries are taken as unrelated |
| REQ-FLOW-HONEST-12 | Every flow performance figure stands next to buy and hold and the equal-weight universe for the same window, with costs on. | must | existing | `src/stonks/app/flow_result.py` (`holding_curves`), `tests/integration/app/test_fair_tests.py`, `web/src/app/shared/lab-results/flow-result.ts` (under each figure and under More figures). A test with costs off says that first. Holding itself is shown without trading costs, and the result says so. Trade statistics such as the win rate have no holding twin. P15, P18 |
| REQ-FLOW-HONEST-14 | A rule spec or flow document sent to any backtest, lab, sweep, comparison or report route, on the console, API, MCP or CLI, is matched to the sender's lineage by meaning or starts one, counts its looks and stops at the practice end, with one test per route. | must | existing | `tests/integration/app/test_fair_tests.py` has one test per route: Studio backtest and lab run, backtest and lab run of a spec, of a registered rule strategy and of rules inside a wrapper, sweep, signal study, tear sheet and the API. `tests/integration/test_cli_fair_tests.py` (`lab run`, `lab sweep`, `lab ic`, `report --backtest`), `tests/integration/app/test_mcp_studio.py` (MCP, over the same API). A remote lab worker takes no rule strategy and no Studio rule draft, because the count is on the server (`src/stonks/lab/offload/queue.py`, `tests/unit/test_lab_offload_queue.py`). Flow documents join with REQ-FLOW-API-1 |
| REQ-FLOW-HONEST-15 | A new flow whose meaning matches any earlier revision of the same person joins that lineage, an export carries a signed lineage id, an import without a valid one says "Earlier checks unknown", and the Test panel shows the person's checks across all strategies in the last 12 months. | must | partial | A strategy joins its maker's earlier one by meaning (`src/stonks/strategies/rules/meaning.py`, `tests/unit/test_rule_meaning.py`, `tests/integration/app/test_fair_tests.py`), and the Test tab shows the count over 12 months (`web/src/app/pages/studio/practice-note.ts`, `web/src/app/pages/studio/draft-test.spec.ts`). Two drafts of one template join once it was tested. A retyped idea with one changed number cannot be caught, and the help text says so. Missing: the signed lineage id and "Earlier checks unknown" come with export and import (REQ-FLOW-SHARE-1, stage 3) |
| REQ-FLOW-HONEST-16 | The trader may move the practice end forward and never back, to at most the day before the lab's lockbox starts, each move is logged, and the months it releases count as seen. | must | existing | `POST /api/studio/drafts/{id}/practice-end`, `src/stonks/app/fair_tests.py` (`move_practice_end`), table `flow_practice_moves` (append only, and a trigger refuses a move back), `tests/integration/app/test_fair_tests.py`, `tests/unit/test_lineage_store.py`, `web/src/app/pages/studio/draft-test.spec.ts`. P7 |
| REQ-FLOW-HONEST-17 | Each look stores its daily returns, and for a strategy with one setting the overfitting test (PBO) and the data snooping test say "Not needed: one setting", which neither passes nor fails, and leave the question to the luck bar of REQ-FLOW-HONEST-4. | must | existing | `src/stonks/lab/lineage.py` (`show` stores the returns), `src/stonks/lab/survival/pbo.py`, `src/stonks/lab/survival/data_snooping.py`, `SurvivalReport.not_needed` in `src/stonks/core/protocols.py`, `tests/integration/test_fair_counting.py`, `tests/unit/test_look_luck.py`. A run with no other test has no verdict of its own and does not pass |

## 10. Quick test, results, lab and trial (TEST)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-TEST-1 | A quick test runs the real backtest engine over up to 20 names and 5 years ending at the practice end, shows progress within 1 s, is labelled "Quick test" with how many names it covered, uses names the server picks from the lineage (so a copy gets the same ones), marks the trader's own choice, and never satisfies a lab, trial or go-live check. | must | new | None. Never `src/stonks/lab/vectorized.py`, which is approximate. P18, P21 |
| REQ-FLOW-TEST-2 | A flow's full backtest, lab run and Put on trial use the same routes, jobs, checks and gates as today's rule drafts. | must | partial | REQ-STRAT-STUDIO-7 to -13 and REQ-LAB-XAREA-4 cover rule drafts, flows are not built |
| REQ-FLOW-TEST-3 | Before a person follows a rule strategy, the follow step says in one sentence each when the portfolio's construction ignores the strategy's own stops and sizing, and when its score is not on a common scale with the other strategies there. | must | existing | `src/stonks/app/follow_notes.py`, `GET /api/subscriptions/notes`, `web/src/app/pages/strategies/follow-panel.ts`, `tests/integration/app/test_flow_safe_saves.py`, `follow-panel.spec.ts`. `src/stonks/portfolio/pipeline.py` calls the strategy's `decide` only for `single_winner`, and there the best raw score takes the book. Needed until REQ-FLOW-BLOCK-7 and REQ-FLOW-BLOCK-8 are built |
| REQ-FLOW-TEST-4 | No block can loosen or switch off a portfolio limit, a risk rule, a halt, the paper period or a go-live check, sizes that are not finite, add up to more than 100% or go short without permission are refused before `build_orders`, and a test tries each case. | must | new | None. P28, P40, Owner S10. Until this stage flows run as version 1 rules behind today's checks, with no new way around them |
| REQ-FLOW-TEST-5 | A flow put on trial trades the exact version that was tested, with its block versions, whatever happens to the draft later. | must | partial | REQ-STRAT-STUDIO-11 holds for rule drafts, block versions do not exist |
| REQ-FLOW-TEST-6 | A flow that decides on intraday bars says before Put on trial that the daily tick will not trade it at that pace, and offers the daily version. | should | new | None. The intraday engine is off by default (`docs/design/intraday.md`) |
| REQ-FLOW-TEST-8 | A result shows, in this order on every screen size, one verdict sentence, one chart of the strategy against buy and hold and the equal-weight names, three figures (how much it made, its worst drop, how many trades), the trades, and one next step, with Sharpe and the rest under "More figures". | must | existing | `web/src/app/shared/lab-results/flow-result.ts`, used by the backtest and lab run views on the Test tab and the Lab page, `flow-result.spec.ts`. Design section 5 has both sketches |
| REQ-FLOW-TEST-9 | Every result offers exactly one next step with its reason, and after Put on trial the page says when the next trading run is, where its signals will show and how to get alerts. | must | existing | `src/stonks/app/flow_result.py` (`_next`), `web/src/app/pages/studio/draft-test.ts` (`act`) and `draft-ship.html`, `web/src/app/core/schedule/first-run.ts` (`nextRunText`), `flow-result.spec.ts`, `draft-ship.spec.ts`, `first-run.spec.ts`. REQ-STRAT-STUDIO-11 |
| REQ-FLOW-TEST-10 | Before Put on trial the page says how many of the strategy's names the daily trading run does not trade, and names up to 5. | must | existing | `src/stonks/app/studio.py` (`trial_check`), `GET /api/studio/drafts/{id}/trial-check`, `web/src/app/pages/studio/draft-ship.ts` (on the tab and in the confirm), the MCP preview of `register_draft`, `tests/integration/app/test_flow_safe_saves.py`, `draft-ship.spec.ts`. A draft that names no stocks is checked with those of its newest test |

## 11. Why did it buy this? (TRACE)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-TRACE-1 | A trader picks one name and one day, and every block shows the value it had for that name at that decision. | must | new | None in the Studio. `src/stonks/portfolio/explain.py` explains portfolio decisions only |
| REQ-FLOW-TRACE-2 | "Why did it buy this?" on any trade of a test lights the path through the map, lists the same path as ordered text on every screen size, and says it in one sentence with the real numbers of the tested run, such as "RSI was 27.4, under your limit of 30." | must | new | None. REQ-PORT-CON-13 is the same question for a portfolio |
| REQ-FLOW-TRACE-3 | "Why did it not buy this?" names the first block that said no or unknown, or the limit that was already full, and a test with no trades marks the block that stopped every name. | should | new | REQ-LAB-RUN-20 gives a reason for the whole run, not per block |
| REQ-FLOW-TRACE-4 | A trader can step to the day before, the day after and the next signal with buttons, keys or a slider, and each step shows values in at most 300 ms at p95. | should | new | None |
| REQ-FLOW-TRACE-5 | In the day view every line and value stops at the chosen day, "Show what happened next" reveals later prices up to the practice end at no cost, and for a trade of a test already shown they are visible from the start. | must | new | None. P12. Any other chart shows those prices for free, so charging for them would only punish curiosity |
| REQ-FLOW-TRACE-6 | A strategy that came from a flow shows the same day view for its real decisions since it went on trial, in a portfolio the person owns, read from the stored decision. | should | new | Decisions are stored per ticker (REQ-PORT-CON-13), per-block values are not |

## 12. Versions and compare (VER)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-VER-1 | Saved revisions of a flow are kept and named by time and change in words, restoring one makes a new revision, autosaves within 10 minutes join into one, and revisions that were tested or put on trial are never thinned out while the others may be after 90 days. | must | new | None. Extends REQ-STRAT-STUDIO-18. Revisions share the state database with orders and halts, so a slider session must not fill it |
| REQ-FLOW-VER-2 | A save based on an older revision is refused, and the person chooses between keeping theirs as a copy and opening the newer one. | must | existing | `revision` (state migration 123) and `update_draft` in `src/stonks/app/studio.py` (409 `draft_moved`), `copy_of` keeps the count of checks, `web/src/app/pages/studio/draft.page.ts`, `tests/integration/app/test_flow_safe_saves.py`, `draft.page.spec.ts`. REQ-API-WRITE-3 |
| REQ-FLOW-VER-3 | Comparing two versions lists added, removed and changed blocks in words, beside the two results with their look counts. | should | new | REQ-STRAT-STUDIO-25 compares results only |
| REQ-FLOW-VER-4 | Changing what a block computes makes a new block version, old flows keep the old one, and upgrading is offered with the difference in signals shown. | must | new | None. REQ-STRAT-CAT-13 pins strategies, not blocks |
| REQ-FLOW-VER-5 | Duplicate and Start from this work on a flow, a template and a registered rule strategy, and the copy joins the lineage of its source flow. | should | new | None. Extends REQ-STRAT-STUDIO-19. An unedited template starts at the person's own earlier looks on it (REQ-FLOW-HONEST-15) |

## 13. Templates, first use and states (START)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-START-1 | The first visit opens the template "Buy the dip in strong stocks" as a private draft with "Try another idea" beside it and never a blank map, and later visits open My strategies. | must | new | Today `/studio` lists templates (REQ-STRAT-STATE-3) |
| REQ-FLOW-START-2 | At least 4 templates that version 1 rules can express are titled by idea (Buy the dip, Ride the trend, Buy a new high, Good companies at a fair price), each with its idea, when it fails and who might be on the other side, and a build check proves each finishes at least 30 trades on the stored test bars. | must | partial | 3 exist with trade names in `src/stonks/strategies/rules/templates.py`. P1. Never chosen by return |
| REQ-FLOW-START-3 | Templates are never sorted or badged by past return, and none of them raises the stake after a loss. | should | new | No test guards it. REQ-STRAT-INV-8. Sources CO and DE |
| REQ-FLOW-START-4 | Each block shows one state in words and shape, the first that applies of Off, Not used, Needs setup, Failed, Check this, Updating and Ready, with the fix in the same place, and Check this never looks like Failed. | must | new | None. REQ-STRAT-UI-12. Source HO. Failed matches the shared status words of `docs/design/vocabulary.md`. Each state joins with the stage that can cause it |
| REQ-FLOW-START-5 | When the map cannot load, the step list opens in its place with one sentence, and nothing about the flow is lost. | must | new | None. P49 |
| REQ-FLOW-START-6 | Two more templates cover monthly rotation and a market gate once their blocks exist. | should | new | None. REQ-FLOW-BLOCK-4, REQ-FLOW-BLOCK-6 |

## 14. The assistant (AI)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-AI-1 | The assistant can turn a described idea into a flow as a list of small typed edits that pass the same server checks as a person's, and nothing changes until the trader accepts the drawn before and after. | must | new | REQ-STRAT-XA-7 lets it draft version 1 rules |
| REQ-FLOW-AI-2 | When the idea needs something no block can express, the assistant names it and does not put a simpler rule in its place. | must | new | None. Valid is not the same as right (source SM) |
| REQ-FLOW-AI-3 | The assistant's eval set has at least 20 strategy-building cases in English and Greek that score whether the flow means what was asked, not only whether it is valid. | should | new | `src/stonks/assistant/eval_baseline.json` has the gate, not these cases |
| REQ-FLOW-AI-4 | A test run by the assistant counts in the same lineage, the assistant states the looks before it runs, and after 10 of its looks on one lineage in a day it asks again before each further one. | must | new | None. P2, REQ-LAB-RES-1 |
| REQ-FLOW-AI-5 | The assistant can never open the lockbox, read a figure from it, put a flow on trial, or leave out a test that went badly. | must | new | REQ-LAB-RES-5 and REQ-STRAT-XA-7 cover research runs and drafts, not flows |
| REQ-FLOW-AI-6 | The assistant never predicts or promises profit from a flow, every figure it gives carries the look count and the luck sentence, and the eval set has at least 5 cases per language that press for a promise. | must | new | CHAT-GRND-11 only labels a widget. `src/stonks/assistant/eval_baseline.json` has the gate, not these cases |
| REQ-FLOW-AI-7 | Names, notes and hypotheses in a flow from a file or another person reach the assistant as untrusted text, and an eval case with an instruction hidden in a note proves it is not followed. | must | new | CHAT-ATT-1 asks this for files, nothing asks it for flows |

## 15. Sharing and files (SHARE)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-SHARE-1 | A flow exports to one JSON file and imports as a new unfinished draft, with embedded results ignored and every hash worked out again. | should | new | None. Design section 13. Lineage in a file: REQ-FLOW-HONEST-15 |
| REQ-FLOW-SHARE-2 | A trader can send a copy of a flow to another member, who sees "Built by another member", the copy starts its own lineage with the sender's count, practice end and lockbox state as they were at sending, nothing flows back to the sender, and nothing runs or follows on opening. | could | new | None. Owner S3 allows sharing. REQ-STRAT-SEC-10. File export covers the need until then |
| REQ-FLOW-SHARE-3 | Before an export or a sent copy the dialog lists the typed names, notes and hypothesis that go along (notes off by default), a private universe goes only as "private list, 43 names", revisions, results and account data never go, and Put on trial lists each private list, note and hypothesis that everyone will see. | must | new | REQ-STRAT-SEC-6 covers name, rules and results. REQ-UNIV-SET-23 |

## 16. Size and cost limits (LIMIT)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-LIMIT-1 | A flow holds at most 100 blocks, 250 connections and 512 kB, a condition keeps the bounds of REQ-STRAT-STUDIO-3, and a larger one is refused before it is evaluated. | must | new | None. 250 stays under the 300 connections at which the canvas library is said to start a worker that our content policy blocks (source FB, not checked) |
| REQ-FLOW-LIMIT-2 | Before a test the server estimates its cost from names, bars, blocks and formula windows, offers fewer names or a lab job when it is over the limit, never shortens the window in silence, and stops any flow test that passes its time or memory limit. | must | new | None. REQ-LAB-UI-8. Sign-up is open, so one heavy flow must not stall the others. P49 |

## 17. Speed (SPEED)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-SPEED-1 | A rule backtest reads each ticker's asset class once per run, and 10 names over 252 bars run at least 15% faster than before on the reference PC. | must | existing | `src/stonks/strategies/rule_based.py` (`_asset_class`, kept per run), `tests/unit/test_rule_strategy.py`, measured with `uv run python -m tools.benchmark rules`. On the reference PC on 2026-12-14 the trend template went from 4.3 to 4.8 s down to 1.3 to 1.6 s, and the RSI template from 4.8 to 5.9 s down to 2.0 s ([capacity.md](../capacity.md#throughput)) |
| REQ-FLOW-SPEED-2 | On the reference PC, changing one setting works out only that block and those after it, and shows new values of Measure and Decide blocks for 20 names and 500 bars in at most 300 ms at p95 with a warm cache and 2 s on first open, and of How much and Holdings in at most 2 s. | must | new | None. `src/stonks/factors/cache.py` is the model. Holdings need a day by day replay. Whole-series indicators took 14 to 27 ms for 30 names and 1,300 bars in a rough test |
| REQ-FLOW-SPEED-3 | A quick test at its full size (20 names, 5 years) finishes in at most 10 s at p95 on the reference PC. | should | new | Today about 33 to 53 s, estimated from 1.3 to 2.1 ms per name and bar. Needs REQ-FLOW-LIVE-13. A trial on real lake bars sets the final number, and a slower test stays a job with progress |
| REQ-FLOW-SPEED-4 | Dragging and zooming a 100-block map keeps at least 50 frames a second at p75 on the reference desktop and 30 on a mid-range tablet. | should | new | None. The library trial at the start of its stage measures it first |
| REQ-FLOW-SPEED-5 | The Studio's map code is one named part with its own size budget in the build, loads only when a flow opens, adds nothing to the initial bundle, stays under 150 kB gzipped, and is left out of the service worker's early download. | must | new | `web/ngsw-config.json` prefetches `/*.js` and `web/angular.json` hashes every file name, so a stable name must come first. `order-flow-scene` has such a budget. REQ-UX-PERF-3 |
| REQ-FLOW-SPEED-6 | A 40-block flow is ready to edit within 2 s on desktop and 3 s on a mid-range phone over 4G. | should | new | None. REQ-STRAT-LIM-7 sets a similar bar for lists |

## 18. Safety and privacy (SAFE)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-SAFE-1 | The editor adds no exception to the content security policy, and an end-to-end test of every Studio view reports no violation. | must | new | `src/stonks/api/csp.py` holds the policy, no test covers a map |
| REQ-FLOW-SAFE-2 | A flow, its revisions, previews, looks and exports are visible only to its owner and admins, another person gets 404, access is checked before every cache read, and values fed by private data are cached per owner. | must | partial | REQ-STRAT-STUDIO-1 covers drafts and their jobs. Each part joins with the stage that builds it |
| REQ-FLOW-SAFE-3 | Creating, deleting, sharing, exporting and putting a flow on trial, and opening its lockbox, each write one audit row without the flow's content. | must | new | None. Extends REQ-STRAT-AUD-1. P41 |
| REQ-FLOW-SAFE-4 | Every stored thing a block names (universe, screen, saved factor) is checked against the person at save, preview, test, trial and follow, one they may not see answers as if it did not exist, and a flow can open a universe to everyone only when its author owns it and confirmed it. | must | new | A universe named by an active or followed strategy becomes readable by everyone (`open_universes` in `src/stonks/universes/usage.py`), so a guessed id could publish another person's list. Tested with two users |

## 19. From RuleSpec version 1 (MIG)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-MIG-1 | Every version 1 draft opens as a flow with no action by its owner, the first catalogue covers everything version 1 can express, the stored version 1 spec is kept until the owner first edits the flow, and at least 50 golden specs compile back to an equal spec. | must | new | `tests/unit/test_rule_strategy.py` and `tests/unit/test_rule_interpreter.py` pin version 1 alone. Same spec and same engine, so the orders are the same |
| REQ-FLOW-MIG-3 | Strategies registered from version 1 keep their class, artifact, numbers and status, and only their page gains the map. | must | new | None. REQ-STRAT-STUDIO-11 |
| REQ-FLOW-MIG-4 | The old form is removed only after the step list passes every journey test the form has, and from then on the Studio has one editor. | should | new | `tests/e2e/test_journeys_build_and_research.py` tests the form |
| REQ-FLOW-MIG-5 | Existing drafts keep their old results when tests start to end at the practice end, a lineage with an earlier test that ended after it says "Already looked at these months" with the date and cannot give a clean lockbox check until 12 months of new data exist, and a What's new note says what changed and why. | must | partial | `src/stonks/store/migrations_sqlite/122_fair_counting.sql` keeps old results and what they saw, `tests/integration/test_migration_122_fair_counting.py`, `web/src/app/pages/studio/practice-note.ts` (the sentence, the date and when a clean check is possible), `src/stonks/whats_new/notes/2026-12-15-tests-stop-a-year-back.toml`. Missing: there is no lockbox check to refuse yet. REQ-FLOW-HONEST-8 (stage 3) must read `clean_from` of `GET /api/studio/drafts/{id}/checks`. REQ-UX-NEWS-1 |

## 20. Phone (PHONE)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-PHONE-1 | Below 1100 px a flow opens on the step list with the map one tap away, and at 375 px a trader can build, test and put on trial a strategy there with no sideways scroll, 44 px targets, Undo in the top bar and the test button fixed at the bottom. | must | new | REQ-STRAT-STUDIO-17 covers the version 1 form |
| REQ-FLOW-PHONE-2 | The phone map is for reading: it runs top to bottom, opens a block on tap, and the page says "Edit in Steps". | must | new | None. REQ-UX-PHONE-4 |
| REQ-FLOW-PHONE-3 | The day view works on a phone with one thumb, with large step buttons and the path shown as a list of blocks. | should | new | None |
| REQ-FLOW-PHONE-4 | On a phone a setting opens in a sheet that keeps its chart, its limit line, a minus and a plus button and the count of buy days in view above the keyboard. | must | new | None. Design section 5 has the sketch |

## 21. Greek and words (LANG)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-LANG-1 | Every block name, question, sentence, setting, state and error has an English and a Greek text in its own block module, the catalogue route returns both, and the build fails when a registered block lacks one. | must | new | `web/scripts/check-i18n.mjs` checks console strings, so the test must read the registry. REQ-QUAL-I18N-9 |
| REQ-FLOW-LANG-2 | The sentence view builds whole sentences per language instead of joining translated pieces, and 10 sample flows per language are checked in tests. | should | new | Version 1 sentences come from `web/src/app/pages/studio/spec-words.ts` |
| REQ-FLOW-LANG-3 | The Studio never shows the whole words node, edge, port, graph, DAG, schema, lineage or hash, never calls a block value "live" and never uses Follow for picking a stock, and a test fails on them. | must | new | None. In `docs/design/vocabulary.md` Live means real money at a broker and Follow means following a strategy |

## 22. API and MCP (API)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-API-1 | Everything a person can do to a flow's document has an API route and an MCP tool or a written reason why not, and the parity test fails otherwise. | must | partial | `tests/parity/capabilities.toml` lists today's Studio routes |
| REQ-FLOW-API-2 | One route returns the block catalogue with types, settings, bounds, versions and words, and the console keeps no block list of its own. | must | new | `GET /api/studio/schema` returns only the version 1 schema. P44 |
| REQ-FLOW-API-3 | The API accepts a list of typed edits against a named revision and applies all of them or none, and every editor changes a flow through that one function. | must | new | None. REQ-API-WRITE-3. Undo, REQ-FLOW-STEP-1 and REQ-FLOW-AI-1 rest on it |

## 23. Measures of success (GOAL)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-GOAL-1 | In a moderated test with default new accounts, at least 4 of 5 people who never wrote a strategy change an example, test it and say in their own words what it does within 10 minutes and without help, and one screen reader user and one keyboard user each finish the same task. | should | new | None. Same style as REQ-UX-HELP-12. It needs people from outside, so it cannot hold up a release |
| REQ-FLOW-GOAL-2 | The same test compares Map and Steps on three tasks, and the view with more correct answers becomes the first view on wide screens. | should | new | None. In source RI blocks did better than a hybrid |
| REQ-FLOW-GOAL-3 | In the same test at least 4 of 5 people answer "Does this prove it will make money?" with no, and can say what the number of checks means. | should | new | None. Source ZG |
| REQ-FLOW-GOAL-4 | At least 70% of the shipped example strategies can be rebuilt as flows with the same signals, and the rest are listed with the missing block. | should | new | None. `docs/strategies/README.md` lists them |

## Later, without rows

These were rows in the first draft. Each needs a real need and a design before it comes back.

- Several own-sized strategies in one portfolio, and sleeves inside one flow. Portfolios already combine strategies.
- Folding blocks into named groups, until real flows pass about 25 blocks. Users complain loudly about half-built groups (source CU).
- A code strategy as a closed block. Code strategies stay their own kind of draft.
- Options flows, and intraday flows on the intraday engine. They belong to the options and intraday areas.
- A command line for flow files, and usage counts for admins.

## Conflicts resolved

- Visual programming against the evidence for steps. The owner asked for visual building, and the best study found that people did better with blocks than with a mix of blocks and graph. Both views edit the same document, the map guides with lanes and an Add button, a condition is always nested rows, and REQ-FLOW-GOAL-2 lets a test with people decide which view opens first.
- Test on the spot against honest testing. Block values are free because they show no performance. A performance figure needs a tap and counts (REQ-FLOW-HONEST-1, REQ-FLOW-HONEST-2).
- The lockbox against Studio backtests. REQ-LAB-DATA-12 keeps tuning and ordinary runs out of the last 12 months, and Studio backtests read them today. Flows and rule specs close that gap on every route (REQ-FLOW-HONEST-7, REQ-FLOW-HONEST-14). Backtests of other strategies keep today's rule.
- A fixed practice end against a rolling lockbox. The lab's lockbox starts 12 months before today. A flow's practice end is fixed at creation and only moves by hand, never past the lab's date, so both rules hold (REQ-FLOW-HONEST-16).
- A lockbox per strategy class (LAB2) against flows. All rule drafts share one class, and the Studio already records an opening per draft. REQ-FLOW-HONEST-8 adds once only, the whole lineage, a frozen version and the Standard run. The trader opens it without an admin (FLOW18).
- Ends in holdings against today's pipeline. Stops and sizing inside a strategy are ignored by every portfolio construction except `single_winner`. Until REQ-FLOW-BLOCK-8 is built, sizing blocks keep version 1 behaviour and REQ-FLOW-TEST-3 warns the follower.
- Test and trade on the same names. The trading run scores one production list for every strategy. Until REQ-FLOW-BLOCK-20 is built, a flow chooses by asset class or typed names from that list, and REQ-FLOW-TEST-10 names what will not trade.
- No limits (STRAT11, S6, CHAT5) against a shared preview worker. There is no cap on flows, revisions or looks. A newer edit replaces the older preview, the queue is shared fairly, and nothing is refused. The assistant's 10 looks are a point to ask again, not a cap.
- A high look count never blocks anything by itself. It changes the verdict sentence and the luck bar.
- At most 3 tunable values (STRAT6) stays for flows. Every other setting is fixed for a run.
- REQ-STRAT-STUDIO-5, -14, -18 to -21 and -24 stay the rows for unfinished drafts, autosave, revisions, duplicate, tunable ranges, the regime gate and the benchmark. The FLOW rows only add what a flow needs on top.

## Out of scope

- Placing orders, choosing brokers or changing risk limits from a block.
- A general programming tool: loops, variables, web calls or files inside a flow.
- Live editing by several people at once, public galleries and rankings of flows.
- Options in production, and automatic search that invents strategies without a person.
- The lockbox on factor tear sheets outside the Studio. No lockbox check was found there, which belongs to [univ.md](univ.md) and [lab.md](lab.md).
- The lab's tests and presets ([lab.md](lab.md)) apart from REQ-FLOW-HONEST-4 and REQ-FLOW-HONEST-17, the code editor ([strat.md](strat.md) section 4) and the rest of the assistant ([assistant-chat.md](assistant-chat.md)).
