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
| REQ-FLOW-DOC-1 | A rule strategy in the Studio is one versioned JSON document of blocks and connections, and every editor and route that exists (map, step list, API, MCP, later the assistant) reads and writes that same document. | must | partial: the step list reads the document and changes it only through typed edits (`web/src/app/pages/studio/flow/flow-editor.ts`). The map does not exist yet | `src/stonks/strategies/flow/document.py`, `src/stonks/app/studio_flow.py`, `src/stonks/api/routers/studio.py`, `src/stonks/mcp/tools/studio.py`, `src/stonks/store/migrations_sqlite/118_strategy_flows.sql`. `tests/integration/app/multiuser/test_studio_flow_api.py` `test_a_rule_spec_sent_to_blocks_changes_the_blocks`. Design section 6 |
| REQ-FLOW-DOC-2 | The document is pure data with a strict schema, and no field is ever run as code. | must | existing | `src/stonks/strategies/flow/document.py` (strict models, unknown parts refused), conditions are rows of data in `src/stonks/strategies/flow/conditions.py`. `tests/unit/flow/test_flow_check.py` (`unknown_part`, `unknown_part_of_a_block`). P43 |
| REQ-FLOW-DOC-3 | The server refuses a document with a loop, a duplicate block id, a missing connection target or more than one Holdings block, and the message names the blocks involved. | must | existing | `src/stonks/strategies/flow/checking.py`. `tests/unit/flow/test_flow_check.py` `test_a_broken_document_names_the_block_the_field_and_one_fix` (loop, duplicate_id, missing_target, two_holdings). Design section 6 |
| REQ-FLOW-DOC-4 | Moving, colouring or collapsing a block, or listing the blocks in another order, changes neither the meaning hash, nor any result, nor the look count. | must | existing | `src/stonks/strategies/flow/meaning.py`, the layout is stored apart (`view_json`). `tests/unit/flow/test_flow_edits.py` `test_layout_order_names_and_texts_never_change_the_meaning` (P48), `tests/integration/app/multiuser/test_studio_flow_api.py` `test_moving_a_block_is_no_try`. Unlike Node-RED (source NR), and ties break by block id, not position (source FX) |
| REQ-FLOW-DOC-5 | Every problem the server finds names the block id and the field in one plain sentence with one suggested fix, all problems come back in one answer, and a fixed set of at least 20 broken documents proves it. | must | existing | `src/stonks/strategies/flow/problems.py`, `src/stonks/strategies/flow/checking.py`. `tests/unit/flow/test_flow_check.py` (41 broken documents, `test_all_problems_come_back_in_one_answer`, `test_a_fix_with_edits_repairs_the_problem`) |
| REQ-FLOW-DOC-6 | The reference tickers, data tables, history length, label horizon, forecast models and asset classes of a flow are worked out from its blocks, and a test fails for a block that reads data it does not declare. | must | new | `src/stonks/strategies/base.py` has these hooks per class. A wrong value breaks the embargo, the preflight and the snapshot. P9, P37 |
| REQ-FLOW-DOC-7 | Until the block engine exists, a complete flow compiles to one valid RuleSpec version 1 and runs on `RuleStrategy`, and a flow that cannot compile is refused with the block named. | must | existing | `src/stonks/strategies/flow/rules_v1.py`, `src/stonks/app/studio.py` (`_rules`). `tests/unit/flow/test_flow_rules_v1.py` `test_a_block_outside_version_1_is_refused_by_name`, `tests/integration/app/multiuser/test_studio_flow_api.py` `test_a_drawn_strategy_trades_like_the_rules_it_came_from`, `test_an_unfinished_strategy_names_the_block_when_tested`. Design section 16 |

## 2. Blocks (BLOCK)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-BLOCK-1 | Adding one registered block module makes the block appear in the catalogue, the map, the step list, the API schema, MCP and every other editor that exists, with no other list edited. | must | partial: the step list draws its blocks, settings and words from the catalogue. The map does not exist yet and must draw from it too | `src/stonks/strategies/flow/registry.py` finds one module per block in `src/stonks/strategies/flow/blocks/`. `tests/unit/flow/test_flow_blocks.py` `test_one_module_adds_a_block_everywhere` (catalogue, search, schema, edits). The API and MCP read the same registry. P43, P44 |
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
| REQ-FLOW-BLOCK-16 | A Choose from block whose names do not change with time (typed, CSV or a screen snapshot) says "Chosen knowing what happened later" with its date, in every view and beside every result, and a list made after the practice end cannot give a clean lockbox check. | must | partial: the server sends the sentence and the date with every strategy as blocks, and the console does not show them yet, nor beside results. The clean lockbox check joins with the practice end (REQ-FLOW-HONEST-16) | `src/stonks/strategies/flow/blocks/names_typed.py`, `src/stonks/strategies/flow/notes.py`. `tests/unit/flow/test_flow_edits.py` `test_stonks_dates_a_typed_list_and_an_edit_cannot`, `tests/integration/app/multiuser/test_studio_flow_api.py` `test_a_draft_can_start_as_blocks_and_stonks_dates_the_list`. A typed list is the only fixed list version 1 can hold. P14 |
| REQ-FLOW-BLOCK-17 | The Add list groups blocks by question ("Has it fallen too far?", "Is it rising?", "How much does it move?"), shows the plain name first and the trade name second, gives each one sentence, and finds both names in English and Greek. | must | existing | `src/stonks/strategies/flow/questions.py`, `src/stonks/strategies/flow/registry.py` (`search_blocks`). `tests/unit/flow/test_flow_blocks.py` `test_the_add_list_is_grouped_by_question`, `test_search_finds_the_plain_and_the_trade_name_in_both_languages`. The console Add list `web/src/app/pages/studio/flow/add-block.ts` shows each group, the plain name, the trade name second and one sentence, and searches through the route |
| REQ-FLOW-BLOCK-18 | The entry price and the highest price since entry that a stop needs are stored per portfolio, and a restarted tick uses the same numbers as one that never stopped. | must | new | `RuleStrategy` rebuilds them from the last 252 bars and can take the start of the signal run for the real entry, as its module doc says (`src/stonks/strategies/rule_based.py`) |
| REQ-FLOW-BLOCK-19 | A Choose from block can name a stored universe, and the quick test, backtest and lab run of that flow use its members as of each day, names that later left included. | must | new | `BacktestRequest` takes `universe_id`, `DraftBacktestRequest` only a ticker list (`src/stonks/app/studio.py`). Ships together with REQ-FLOW-BLOCK-20. P14 |
| REQ-FLOW-BLOCK-20 | The trading run scores a strategy over the universe its Choose from block names, and not over the one production list. | must | new | `request_universe` in `src/stonks/app/ticks.py` gives every strategy the same list. Without this a flow tests on one list and trades another |

## 3. Connections (WIRE)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-WIRE-1 | Every connection carries one of seven types (Names, Prices, Number, Yes or no, Score, Picks, Targets), and a connection between types that do not fit cannot be made in any view, the API or MCP. | must | existing | `src/stonks/strategies/flow/types.py`, `src/stonks/strategies/flow/checking.py`: the server refuses it, so no view, API call or MCP tool can store it. `tests/unit/flow/test_flow_check.py` `test_there_are_seven_types_and_only_a_fitting_one_connects`. Source BL. Design section 8 |
| REQ-FLOW-WIRE-2 | A refused connection says why in one sentence and offers the block that would fix it, for example "The average price is a number. Buy needs a yes or no. Add a comparison?" | must | existing | `src/stonks/strategies/flow/checking.py`. `tests/unit/flow/test_flow_check.py` `test_the_sentence_of_the_design_document`, `test_the_offered_block_goes_between`, `tests/integration/app/multiuser/test_studio_flow_api.py` `test_one_bad_edit_saves_nothing_and_says_why_in_both_languages`, `tests/integration/app/test_mcp_studio_flow.py`. Our addition to source BL |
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
| REQ-FLOW-MAP-4 | Selecting a block opens its settings beside the map on a wide screen and in a sheet on a narrow one, and the same form, with the same nested rows for all, any and not, serves the map and the step list. | must | partial: the one form serves the step list, beside it from 1100 px and in a sheet below. The map that opens the same form is not built | `web/src/app/pages/studio/flow/block-form.ts` with the nested all, any and not rows of `web/src/app/pages/studio/flow/flow-rows.ts`, laid out by `web/src/app/pages/studio/flow/flow-build.ts`. `web/src/app/pages/studio/flow/flow-build.spec.ts` `edits nested conditions in the same form as the map`, `opens the settings beside the list on a wide screen and in a sheet on a narrow one` |
| REQ-FLOW-MAP-5 | Search, zoom, fit to screen and a small overview let a trader reach any block of a 100-block flow in at most 3 actions. | should | new | None. Complaints about large flows in sources N8 and UE |
| REQ-FLOW-MAP-6 | Undo and redo cover at least the last 100 edits of this session across the map and the step list, one slider drag or one accepted proposal is one step, and a change saved from elsewhere is undone through revisions. | must | partial: undo and redo keep 200 steps of this session in the step list, and a run of changes to one field is one step. The map, accepted proposals (stage 4) and saved revisions (stage 3) are not built, so a change saved elsewhere reopens the newer version and clears this session's steps | `web/src/app/pages/studio/flow/flow-editor.ts` (`undo`, `redo`, `UNDO_DEPTH`, `JOIN_MS`) replays the edits the server returns. Undo and Redo in the page header and Ctrl+Z. `web/src/app/pages/studio/flow/flow-editor.spec.ts`, `web/src/app/pages/studio/draft.page.spec.ts` `a change saves at once and Undo in the top bar takes it back` |
| REQ-FLOW-MAP-7 | When values settle after an edit, the changed figures and connections flash once in opacity within 320 ms, nothing but the dragged line moves during a drag, and reduced motion turns the flash off. | should | new | None. `DESIGN.md` allows opacity and transform only, 150 to 320 ms |

## 6. The step list and the sentences (STEP)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-STEP-1 | Every change that the map allows to the meaning of a flow can also be made in the step list, and a test walks the same list of edits through both. | must | partial: the step list makes every change to the meaning, and `web/src/testing/edit-walk.ts` lists them. The map does not exist yet, so the same walk runs through the step list only | `web/src/app/pages/studio/flow/flow-steps.ts`, `web/src/app/pages/studio/flow/block-form.ts` and `web/src/app/pages/studio/flow/flow-rows.ts` send each change as typed edits through `web/src/app/pages/studio/flow/flow-editor.ts`. `web/src/app/pages/studio/flow/flow-build.spec.ts` `walks every change the map allows through the step list` |
| REQ-FLOW-STEP-2 | The step list reads top to bottom in the order the strategy works, and each row shows the block's name, its sentence and its state, and its latest value once block values exist. | must | existing | `web/src/app/pages/studio/flow/flow-model.ts` (`stepLanes`, `sentenceOf`, `stateOf`), `web/src/app/pages/studio/flow/flow-steps.html`. `web/src/app/pages/studio/flow/flow-model.spec.ts` `reads top to bottom in the order the strategy works`, `web/src/app/pages/studio/flow/flow-build.spec.ts` `lists the blocks as ordered steps`. Values join with stage 2 |
| REQ-FLOW-STEP-3 | A whole flow reads as plain sentences that change with every edit, and tapping a sentence opens its block. | must | partial | `web/src/app/pages/studio/spec-words.ts` writes version 1 only |
| REQ-FLOW-STEP-4 | Switching between Map, Steps and In words keeps the selected block, the unsaved edits and the undo list, and the choice is remembered per person and device size. | should | new | None |
| REQ-FLOW-STEP-5 | Every strategy shows how it sells in both views, and one with no sell rule and no stop says "Never sells by its own rule". | must | partial: the step list says it, and the map, the second view, is not built | `web/src/app/pages/studio/flow/flow-model.ts` (`sellsWords`), the Decide lane of `web/src/app/pages/studio/flow/flow-steps.html`. `web/src/app/pages/studio/flow/flow-model.spec.ts` and `web/src/app/pages/studio/flow/flow-build.spec.ts` `says "Never sells by its own rule" when nothing sells` |

## 7. Keyboard and screen readers (A11Y)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-A11Y-1 | A person can build, connect, test and put on trial a three-condition strategy with the keyboard alone in the step list. | must | existing | Every control of `web/src/app/pages/studio/flow/flow-steps.html` and `web/src/app/pages/studio/flow/block-form.html` is a native button, select or field. Focus moves to the settings and back, and stays in a rule when a change swaps the control in use (`web/src/app/pages/studio/flow/block-form.ts` `restoreFocus`). `tests/e2e/test_journeys_studio_flow.py` `test_a_three_condition_strategy_is_built_and_put_on_trial_by_keyboard`, `web/src/app/pages/studio/flow/flow-build.spec.ts` `keeps focus in the rule` |
| REQ-FLOW-A11Y-2 | A person can connect two blocks on the map with the keyboard alone, the fitting targets are announced with their count, and Escape cancels. | must | new | None. Source FB describes the gesture, we have not tested it. Ships with REQ-FLOW-MAP-3 |
| REQ-FLOW-A11Y-3 | A screen reader reads the flow as an ordered list with each block's name, inputs, state and value, the drawn map is offered as that list, and each small chart has one sentence such as "RSI was between 24 and 78, now 41, under 30 on 12 days." | must | partial: the step list is an ordered list of lanes and blocks, and each block is read with its name, sentence, what it reads and its state. Values, the map and the chart sentences join with stage 2 and the map | `web/src/app/pages/studio/flow/flow-steps.html` (`ol` of lanes, `ol` of steps, `reads`), `web/src/app/pages/studio/flow/flow-editor.ts` says one summary after each change. `web/src/app/pages/studio/flow/flow-build.spec.ts` `lists the blocks as ordered steps with name, sentence and state` |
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
| REQ-FLOW-HONEST-1 | A performance figure appears only after the trader asks for a test, never by itself after an edit. | must | partial | Today a backtest starts only from its own request (`src/stonks/app/studio.py`), and no test guards that. P2. Design section 10 |
| REQ-FLOW-HONEST-2 | The server writes one look when a test starts, for each distinct set of meaning, window, names, costs, cash, fill rule and interval, gives it back when the test failed or was stopped before it showed a figure, adds none when the same result opens again, and says "Data changed" and adds none when only the data moved. | must | partial | `src/stonks/store/migrations_sqlite/115_compare_runs.sql` counts every started backtest and lab run of a draft, for display only. P2 |
| REQ-FLOW-HONEST-3 | The look count, the practice end with every move of it, and an opened lockbox follow a flow through copy, rename, restore and its own export and import, and deleting the flow keeps them without its content. | must | new | `draft_runs` hangs on one draft id and no copy carries it. P2 |
| REQ-FLOW-HONEST-4 | A lab run of a strategy with no tunable value runs and counts one trial, its luck bar uses the lineage's distinct looks and trials with the spread of their stored daily returns (or the spread pure noise would have, below 8 distinct series), and a test shows that the same returns judged after 45 looks get a strictly lower deflated Sharpe than after 1. | must | new | The default search runs 20 copies of a fixed rule (`src/stonks/lab/tuning/random.py`). Copies have no spread, so `expected_max_sharpe` in `src/stonks/stats/sharpe.py` is 0 whatever the count, and one column with more than one trial fails (`src/stonks/lab/survival/deflated_sharpe.py`). P2, P3 |
| REQ-FLOW-HONEST-5 | Beside any performance figure the result says in sentences how often this strategy was checked, how many numbers can be tuned and up to which day the data goes, each with one sentence of help, and the editor header shows none of it. | must | new | None. REQ-LAB-LEDG-8. Source QC |
| REQ-FLOW-HONEST-7 | Every result a person or the assistant asks for on a flow, a rule draft or a strategy registered from one (quick test, backtest, lab run, preview, chart, sweep, comparison) ends at its practice end, which is fixed at creation as the day before the lab's lockbox starts, while `stonks lab verify` reruns, the trading run, and paper and real results after Put on trial are not cut. | must | new | Backtests skip the lockbox today (`src/stonks/app/lab_lockbox.py`). Until REQ-FLOW-HONEST-8 ships, an admin can still open the lockbox for a lab run as today, and a backtest has no way in. REQ-LAB-DATA-12, P7 |
| REQ-FLOW-HONEST-8 | Opening a strategy's lockbox asks for a frozen version, a hypothesis and a finished Standard lab run, covers one run of that version, happens once per lineage, needs no admin for the strategy's own trader, records who and why, and says how often this person has opened any part of those months, with "No longer a clean check" from the third time. | must | partial | An opening already records one draft (`src/stonks/app/studio.py`), but not once only, not frozen and not per lineage. Only an admin can open it today, so this adds a trader permission. Owner FLOW18 (2026-12-14) |
| REQ-FLOW-HONEST-9 | The lockbox answers first in words, as worse than the practice years, about the same, or too little to tell, and every later edit of that lineage is marked "Made after you looked". | must | new | None. P7, P8 |
| REQ-FLOW-HONEST-10 | A result with under 30 finished trades or under 1 year shows "Too few trades to judge" in place of yearly return, Sharpe and win rate. | must | new | None. P8, P11. The 30 is our number to tune |
| REQ-FLOW-HONEST-11 | Every flow result leads with one sentence that says how it compares with luck after this many checks, worked out as the best Sharpe that many strategies with no skill would show on the same number of days, with a test case of about 0.85 for 20 checks on 5 years, and never gives a percent chance that it is luck. | must | new | `expected_max_sharpe` in `src/stonks/stats/sharpe.py`. P2, P3. Source BA. The help text names the assumption that the tries are unrelated |
| REQ-FLOW-HONEST-12 | Every flow performance figure stands next to buy and hold and the equal-weight universe for the same window, with costs on. | must | new | REQ-STRAT-STUDIO-24 is partial for drafts. P15, P18 |
| REQ-FLOW-HONEST-14 | A rule spec or flow document sent to any backtest, lab, sweep, comparison or report route, on the console, API, MCP or CLI, is matched to the sender's lineage by meaning or starts one, counts its looks and stops at the practice end, with one test per route. | must | new | The plain backtest route accepts `RuleStrategy` with any spec, reads up to today and counts nothing for a draft (`src/stonks/app/lab.py`, `RuleStrategySource` in `src/stonks/app/studio.py`) |
| REQ-FLOW-HONEST-15 | A new flow whose meaning matches any earlier revision of the same person joins that lineage, an export carries a signed lineage id, an import without a valid one says "Earlier checks unknown", and the Test panel shows the person's checks across all strategies in the last 12 months. | must | new | None. A retyped idea with one changed number cannot be caught, and the help text says so. Export and import join in stage 3 |
| REQ-FLOW-HONEST-16 | The trader may move the practice end forward and never back, to at most the day before the lab's lockbox starts, each move is logged, and the months it releases count as seen. | must | new | None. P7 |
| REQ-FLOW-HONEST-17 | Each look stores its daily returns, and for a strategy with one setting the overfitting test (PBO) and the data snooping test say "Not needed: one setting", which neither passes nor fails, and leave the question to the luck bar of REQ-FLOW-HONEST-4. | must | new | Both need several usable trials (8 and 2 by default, `src/stonks/lab/survival/pbo.py`, `src/stonks/lab/survival/data_snooping.py`), a number that 20 copies of one rule reach today without testing anything |

## 10. Quick test, results, lab and trial (TEST)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-TEST-1 | A quick test runs the real backtest engine over up to 20 names and 5 years ending at the practice end, shows progress within 1 s, is labelled "Quick test" with how many names it covered, uses names the server picks from the lineage (so a copy gets the same ones), marks the trader's own choice, and never satisfies a lab, trial or go-live check. | must | new | None. Never `src/stonks/lab/vectorized.py`, which is approximate. P18, P21 |
| REQ-FLOW-TEST-2 | A flow's full backtest, lab run and Put on trial use the same routes, jobs, checks and gates as today's rule drafts. | must | existing | `src/stonks/app/studio.py` runs backtests, lab runs and registration on `_rules(draft)`. `tests/integration/app/multiuser/test_studio_flow_api.py` `test_a_strategy_made_of_blocks_tests_and_goes_on_trial_through_the_same_routes` and `test_a_drawn_strategy_trades_like_the_rules_it_came_from` |
| REQ-FLOW-TEST-3 | Before a person follows a rule strategy, the follow step says in one sentence each when the portfolio's construction ignores the strategy's own stops and sizing, and when its score is not on a common scale with the other strategies there. | must | new | `src/stonks/portfolio/pipeline.py` calls the strategy's `decide` only for `single_winner`, and there the best raw score takes the book. Needed until REQ-FLOW-BLOCK-7 and REQ-FLOW-BLOCK-8 are built |
| REQ-FLOW-TEST-4 | No block can loosen or switch off a portfolio limit, a risk rule, a halt, the paper period or a go-live check, sizes that are not finite, add up to more than 100% or go short without permission are refused before `build_orders`, and a test tries each case. | must | new | None. P28, P40, Owner S10. Until this stage flows run as version 1 rules behind today's checks, with no new way around them |
| REQ-FLOW-TEST-5 | A flow put on trial trades the exact version that was tested, with its block versions, whatever happens to the draft later. | must | partial | REQ-STRAT-STUDIO-11 holds for rule drafts, block versions do not exist |
| REQ-FLOW-TEST-6 | A flow that decides on intraday bars says before Put on trial that the daily tick will not trade it at that pace, and offers the daily version. | should | new | None. The intraday engine is off by default (`docs/design/intraday.md`) |
| REQ-FLOW-TEST-8 | A result shows, in this order on every screen size, one verdict sentence, one chart of the strategy against buy and hold and the equal-weight names, three figures (how much it made, its worst drop, how many trades), the trades, and one next step, with Sharpe and the rest under "More figures". | must | new | None in this order. Design section 5 has both sketches |
| REQ-FLOW-TEST-9 | Every result offers exactly one next step with its reason, and after Put on trial the page says when the next trading run is, where its signals will show and how to get alerts. | must | new | None found. REQ-STRAT-STUDIO-11 |
| REQ-FLOW-TEST-10 | Before Put on trial the page says how many of the strategy's names the daily trading run does not trade, and names up to 5. | must | new | None. A typed ticker outside the production list tests well and never trades (`src/stonks/app/ticks.py`) |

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
| REQ-FLOW-VER-2 | A save based on an older revision is refused, and the person chooses between keeping theirs as a copy and opening the newer one. | must | new | `update_draft` in `src/stonks/app/studio.py` writes without a check. REQ-API-WRITE-3 |
| REQ-FLOW-VER-3 | Comparing two versions lists added, removed and changed blocks in words, beside the two results with their look counts. | should | new | REQ-STRAT-STUDIO-25 compares results only |
| REQ-FLOW-VER-4 | Changing what a block computes makes a new block version, old flows keep the old one, and upgrading is offered with the difference in signals shown. | must | new | None. REQ-STRAT-CAT-13 pins strategies, not blocks |
| REQ-FLOW-VER-5 | Duplicate and Start from this work on a flow, a template and a registered rule strategy, and the copy joins the lineage of its source flow. | should | new | None. Extends REQ-STRAT-STUDIO-19. An unedited template starts at the person's own earlier looks on it (REQ-FLOW-HONEST-15) |

## 13. Templates, first use and states (START)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-START-1 | The first visit opens the template "Buy the dip in strong stocks" as a private draft with "Try another idea" beside it and never a blank map, and later visits open My strategies. | must | existing | `POST /api/studio/first-visit` (`StudioService.first_visit` in `src/stonks/app/studio.py`, recorded once per person in `onboarding_steps`), `web/src/app/pages/studio/studio.page.ts` and the note with Try another idea in `draft.page.html`. `tests/integration/app/multiuser/test_studio_flow_api.py` `test_the_first_visit_opens_buy_the_dip_once_as_a_private_draft`, `web/src/app/pages/studio/studio.page.spec.ts`, `tests/e2e/test_journeys_studio_flow.py` `test_a_first_visit_opens_a_template_and_the_test_is_one_tap_away` |
| REQ-FLOW-START-2 | At least 4 templates that version 1 rules can express are titled by idea (Buy the dip, Ride the trend, Buy a new high, Good companies at a fair price), each with its idea, when it fails and who might be on the other side, and a build check proves each finishes at least 30 trades on the stored test bars. | must | existing | `src/stonks/strategies/rules/templates.py`: Buy the dip in strong stocks, Ride the trend, Buy a new high, Good companies at a fair price, each with idea, when it fails and the other side in English and Greek. `tests/integration/test_template_trades.py` proves at least 30 finished trades each on sixteen stored test stocks over three years. P1: listed in a fixed order, never by return |
| REQ-FLOW-START-3 | Templates are never sorted or badged by past return, and none of them raises the stake after a loss. | should | new | No test guards it. REQ-STRAT-INV-8. Sources CO and DE |
| REQ-FLOW-START-4 | Each block shows one state in words and shape, the first that applies of Off, Not used, Needs setup, Failed, Check this, Updating and Ready, with the fix in the same place, and Check this never looks like Failed. | must | existing | `web/src/app/pages/studio/flow/block-state.ts` (word and glyph per state), `web/src/app/pages/studio/flow/flow-model.ts` `stateOf`, problems with their one-tap fix in `web/src/app/pages/studio/flow/block-form.html`. `web/src/app/pages/studio/flow/flow-model.spec.ts` `shows the first state that applies`, `web/src/app/pages/studio/flow/flow-build.spec.ts` `shows each block’s problem with its one-tap fix in the same place`. Off, Failed and Updating join with the stages that can cause them |
| REQ-FLOW-START-5 | When the map cannot load, the step list opens in its place with one sentence, and nothing about the flow is lost. | must | partial: the step list is the only view for now, and when the steps cannot load the page says so with Retry and nothing is lost. The map, and the step list opening in its place, join with the map | `web/src/app/pages/studio/flow/flow-build.html` (error state with Retry) |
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
| REQ-FLOW-LIMIT-1 | A flow holds at most 100 blocks, 250 connections and 512 kB, a condition keeps the bounds of REQ-STRAT-STUDIO-3, and a larger one is refused before it is evaluated. | must | existing | `src/stonks/strategies/flow/document.py` (limits), `src/stonks/strategies/flow/checking.py` (size first). `tests/unit/flow/test_flow_check.py` `test_a_hostile_document_is_refused_before_it_is_read`, `test_250_connections_fit_and_one_more_is_refused`, `tests/integration/app/multiuser/test_studio_flow_api.py` `test_a_hostile_document_never_breaks_the_server`. 250 stays under the 300 connections at which the canvas library is said to start a worker that our content policy blocks (source FB, not checked) |
| REQ-FLOW-LIMIT-2 | Before a test the server estimates its cost from names, bars, blocks and formula windows, offers fewer names or a lab job when it is over the limit, never shortens the window in silence, and stops any flow test that passes its time or memory limit. | must | new | None. REQ-LAB-UI-8. Sign-up is open, so one heavy flow must not stall the others. P49 |

## 17. Speed (SPEED)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-SPEED-1 | A rule backtest reads each ticker's asset class once per run, and 10 names over 252 bars run at least 15% faster than before on the reference PC. | must | new | `_asset_class` in `src/stonks/strategies/rule_based.py` caches by lake view, and each decision has a new view |
| REQ-FLOW-SPEED-2 | On the reference PC, changing one setting works out only that block and those after it, and shows new values of Measure and Decide blocks for 20 names and 500 bars in at most 300 ms at p95 with a warm cache and 2 s on first open, and of How much and Holdings in at most 2 s. | must | new | None. `src/stonks/factors/cache.py` is the model. Holdings need a day by day replay. Whole-series indicators took 14 to 27 ms for 30 names and 1,300 bars in a rough test |
| REQ-FLOW-SPEED-3 | A quick test at its full size (20 names, 5 years) finishes in at most 10 s at p95 on the reference PC. | should | new | Today about 33 to 53 s, estimated from 1.3 to 2.1 ms per name and bar. Needs REQ-FLOW-LIVE-13. A trial on real lake bars sets the final number, and a slower test stays a job with progress |
| REQ-FLOW-SPEED-4 | Dragging and zooming a 100-block map keeps at least 50 frames a second at p75 on the reference desktop and 30 on a mid-range tablet. | should | new | None. The library trial at the start of its stage measures it first |
| REQ-FLOW-SPEED-5 | The Studio's map code is one named part with its own size budget in the build, loads only when a flow opens, adds nothing to the initial bundle, stays under 150 kB gzipped, and is left out of the service worker's early download. | must | new | `web/ngsw-config.json` prefetches `/*.js` and `web/angular.json` hashes every file name, so a stable name must come first. `order-flow-scene` has such a budget. REQ-UX-PERF-3 |
| REQ-FLOW-SPEED-6 | A 40-block flow is ready to edit within 2 s on desktop and 3 s on a mid-range phone over 4G. | should | new | None. REQ-STRAT-LIM-7 sets a similar bar for lists |

## 18. Safety and privacy (SAFE)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-SAFE-1 | The editor adds no exception to the content security policy, and an end-to-end test of every Studio view reports no violation. | must | new | `src/stonks/api/csp.py` holds the policy, no test covers a map |
| REQ-FLOW-SAFE-2 | A flow, its revisions, previews, looks and exports are visible only to its owner and admins, another person gets 404, access is checked before every cache read, and values fed by private data are cached per owner. | must | partial: a strategy as blocks is private like its draft (REQ-STRAT-STUDIO-1). Revisions, previews, looks and exports join with the stage that builds each, and no block value is cached yet | `src/stonks/app/studio_flow.py` (`_rule_row`). `tests/integration/app/multiuser/test_studio_flow_api.py` `test_another_persons_blocks_are_not_found` |
| REQ-FLOW-SAFE-3 | Creating, deleting, sharing, exporting and putting a flow on trial, and opening its lockbox, each write one audit row without the flow's content. | must | new | None. Extends REQ-STRAT-AUD-1. P41 |
| REQ-FLOW-SAFE-4 | Every stored thing a block names (universe, screen, saved factor) is checked against the person at save, preview, test, trial and follow, one they may not see answers as if it did not exist, and a flow can open a universe to everyone only when its author owns it and confirmed it. | must | new | A universe named by an active or followed strategy becomes readable by everyone (`open_universes` in `src/stonks/universes/usage.py`), so a guessed id could publish another person's list. Tested with two users |

## 19. From RuleSpec version 1 (MIG)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-MIG-1 | Every version 1 draft opens as a flow with no action by its owner, the first catalogue covers everything version 1 can express, the stored version 1 spec is kept until the owner first edits the flow, and at least 50 golden specs compile back to an equal spec. | must | existing | `src/stonks/strategies/flow/rules_v1.py` (`open_rules`). `tests/unit/flow/test_flow_rules_v1.py` with 61 golden specs in `tests/unit/flow/golden_specs.jsonl` and a property test over any version 1 spec, `tests/integration/app/multiuser/test_studio_flow_api.py` `test_an_old_draft_opens_as_blocks_and_stays_as_it_was`, `test_moving_a_block_keeps_the_old_rules`. Same spec and same engine, so the orders are the same |
| REQ-FLOW-MIG-3 | Strategies registered from version 1 keep their class, artifact, numbers and status, and only their page gains the map. | must | partial: the server gives a registered rule strategy as blocks to read, and its page has no map yet | `src/stonks/app/studio_flow.py` (`of_strategy`). `tests/integration/app/multiuser/test_studio_flow_api.py` `test_a_registered_strategy_is_read_and_never_written` (rows and artifact bytes). REQ-STRAT-STUDIO-11 |
| REQ-FLOW-MIG-4 | The old form is removed only after the step list passes every journey test the form has, and from then on the Studio has one editor. | should | new | `tests/e2e/test_journeys_build_and_research.py` tests the form |
| REQ-FLOW-MIG-5 | Existing drafts keep their old results when tests start to end at the practice end, a lineage with an earlier test that ended after it says "Already looked at these months" with the date and cannot give a clean lockbox check until 12 months of new data exist, and a What's new note says what changed and why. | must | new | Draft backtests read up to today now, so their last year is not unseen. REQ-UX-NEWS-1 |

## 20. Phone (PHONE)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-PHONE-1 | Below 1100 px a flow opens on the step list with the map one tap away, and at 375 px a trader can build, test and put on trial a strategy there with no sideways scroll, 44 px targets, Undo in the top bar and the test button fixed at the bottom. | must | partial: below 1100 px the flow opens on the step list with settings in a sheet, Undo in the top bar and See how it did fixed at the bottom, and the journeys check 375 px with no sideways scroll. The map one tap away is not built | `web/src/app/pages/studio/draft.page.html` (`.undo-bar`, `.test-bar`), `web/src/app/pages/studio/flow/flow-build.ts`. `tests/e2e/test_journeys_studio_flow.py` and `tests/e2e/test_journeys_build_and_research.py` run at 375 px |
| REQ-FLOW-PHONE-2 | The phone map is for reading: it runs top to bottom, opens a block on tap, and the page says "Edit in Steps". | must | new | None. REQ-UX-PHONE-4 |
| REQ-FLOW-PHONE-3 | The day view works on a phone with one thumb, with large step buttons and the path shown as a list of blocks. | should | new | None |
| REQ-FLOW-PHONE-4 | On a phone a setting opens in a sheet that keeps its chart, its limit line, a minus and a plus button and the count of buy days in view above the keyboard. | must | new | None. Design section 5 has the sketch |

## 21. Greek and words (LANG)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-LANG-1 | Every block name, question, sentence, setting, state and error has an English and a Greek text in its own block module, the catalogue route returns both, and the build fails when a registered block lacks one. | must | existing | `src/stonks/strategies/flow/words.py`, each module in `src/stonks/strategies/flow/blocks/`, the states in `src/stonks/strategies/flow/catalogue.py`. `tests/unit/flow/test_flow_blocks.py` `test_every_block_has_english_and_greek_words`, `test_every_error_text_in_the_source_is_in_both_languages`, `test_a_block_without_greek_fails_the_build`. REQ-QUAL-I18N-9 |
| REQ-FLOW-LANG-2 | The sentence view builds whole sentences per language instead of joining translated pieces, and 10 sample flows per language are checked in tests. | should | new | Version 1 sentences come from `web/src/app/pages/studio/spec-words.ts` |
| REQ-FLOW-LANG-3 | The Studio never shows the whole words node, edge, port, graph, DAG, schema, lineage or hash, never calls a block value "live" and never uses Follow for picking a stock, and a test fails on them. | must | existing | `tests/unit/flow/test_studio_words.py` reads the block catalogue, the templates and every console text of `web/src/app/pages/studio` in English and Greek. `docs/design/vocabulary.md` |

## 22. API and MCP (API)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-FLOW-API-1 | Everything a person can do to a flow's document has an API route and an MCP tool or a written reason why not, and the parity test fails otherwise. | must | partial | `tests/parity/capabilities.toml` lists today's Studio routes |
| REQ-FLOW-API-2 | One route returns the block catalogue with types, settings, bounds, versions and words, and the console keeps no block list of its own. | must | partial: the step list and its Add list draw only from the route. The old rule form (`web/src/app/pages/studio/rule-builder.ts`) and its indicator list in `rule-spec.ts` are still in the code, no longer used by the draft page, until they are removed | `GET /api/studio/blocks` in `src/stonks/api/routers/studio.py`, `src/stonks/strategies/flow/catalogue.py`. `tests/integration/app/multiuser/test_studio_flow_api.py` `test_the_catalogue_has_every_block_with_bounds_and_both_languages`. P44 |
| REQ-FLOW-API-3 | The API accepts a list of typed edits against a named revision and applies all of them or none, and every editor changes a flow through that one function. | must | existing | `src/stonks/strategies/flow/edits.py` (`apply_edits`), `src/stonks/app/studio_flow.py` (`edit`, and `replace` for a client that sends rules). `tests/unit/flow/test_flow_edits.py` `test_one_bad_edit_refuses_all_of_them`, `test_undo_brings_back_the_state_before`, `tests/integration/app/multiuser/test_studio_flow_api.py` `test_a_change_on_an_old_revision_is_refused`. REQ-API-WRITE-3. Undo, REQ-FLOW-STEP-1 and REQ-FLOW-AI-1 rest on it |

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
