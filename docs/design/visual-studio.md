# Visual strategy building in the Studio

Status: design, not built. Written 2026-12-14. The requirements are [FLOW](../requirements/flow.md). The choices are FLOW1 to FLOW17 in [decisions.md](../requirements/decisions.md), made by Claude at the owner's request and open to the owner's change.

## 1. Why

The owner asked for a visual way to build strategies of any sort and test them on the spot.

Today the Studio is a long form. It can express simple entry and exit rules and nothing more: no ranking of a whole market, no market gate, no second timeframe, no sizing beyond equal slots. You learn whether an idea works only after you leave the form and start a job. You cannot ask the Studio why a test bought something.

The plan: you see your strategy as a map, every block shows what it does right now on real past data, and you can ask any trade why it happened.

## 2. Who it is for, and the goals

| Person | What they want | What success looks like |
|---|---|---|
| A family member with a first idea | "Buy good companies when they dip" | Changes an example, tests it and explains it in their own words in 10 minutes |
| A regular trader | Build, test, put on trial, watch it on paper | Does it all on a phone or a desktop without code |
| A researcher | Rankings, gates, pairs, forecasts, sleeves | Rebuilds most of the shipped example strategies without Python |

Goals:

1. Any strategy the platform can trade can be drawn, in stages.
2. Every edit shows its effect at once.
3. The tool stays honest. It is easy to play and hard to fool yourself.
4. What you test is what trades.
5. One strategy, the same on desktop, phone, API, MCP and in the assistant.

## 3. Non-goals and what would be a failure

Non-goals: a general programming tool, placing orders, changing risk limits, live editing with other people, a public gallery, and a machine that invents strategies without a person.

It has failed if any of these is true:

- People build prettier strategies that lose more, because fast feedback helped them fit the past.
- A drawn stop or size does not happen in the real portfolio.
- A live value differs from the value the tick uses.
- The map is fun for ten blocks and unusable at fifty.
- The phone can only look.
- Two editors live side by side for years.
- A preview slows a tick or an order.

## 4. Approaches considered

| Approach | Good | Bad | Verdict |
|---|---|---|---|
| A. Extend today's form | Cheap, accessible, works on a phone | Does not show how parts connect. Not what the owner asked for. Grows into a wall of fields | No |
| B. Free node canvas | Powerful, looks modern | Blank page fear, crossing wires, poor on a phone, hard for a screen reader. Users of other tools complain from about 40 blocks | No |
| C. Guided lanes only | Easy to learn, tidy | Too stiff for pairs and sleeves | Part of the answer |
| D. A map with lanes and an equal step list over one document | Visual, guided, works everywhere | Two views to keep equal | **Chosen** |

**The choice is D.**

- **The map** runs left to right through five lanes: Names, Measure, Decide, Size, Targets. It lays itself out. You can build everything with the Add button. Dragging connections is a faster way, never the only way.
- **The step list** shows the same blocks from top to bottom. It can do everything the map can.
- **In words** shows the same strategy as sentences.
- **Conditions are never wired.** "All of these, any of these, not this" stays inside one block as nested rows, the same in both views.

**Where this goes against the evidence.** A controlled study with 113 people found that they performed better with blocks than with a mix of blocks and graph, although they slightly liked the mix more ([Ritschel and others](https://www.cs.ubc.ca/~rtholmes/papers/iwc_2025_ritschel.pdf)). That speaks for the step list as the first view. The owner asked for visual programming, so wide screens open on the map. The lanes, the Add button and the nested rows take the parts that worked in the study. A test with real people then decides (REQ-FLOW-GOAL-2). Phones always open on the step list.

```mermaid
flowchart LR
    subgraph Editors["Four ways to edit"]
        M[Map]
        S[Step list]
        W[In words]
        A[Assistant, API, MCP]
    end
    D[(One strategy document)]
    M & S & W & A -->|typed edits| D
    D --> C{Server check}
    C -->|live values, no performance| V[Preview lane]
    V --> Editors
    C -->|See how it did, counts a look| Q[Quick test]
    Q --> B[Backtest] --> L[Lab] --> T[On trial, paper] --> G[Go-live check]
    G --> P["build_orders: limits, risk rules, halts"]
    P --> O[Orders]
```

Everything from the go-live check to the orders is outside the document. No block can change it.

## 5. Screens

### Desktop

This is stage 2. In stage 1 the same map has no live values and no day view.

```text
+--------------------------------------------------------------------------------+
| Buy the dip in strong stocks   Saved   [Map] Steps  In words    Undo Redo  ... |
| Practice data ends 13 Dec 2025. Looks so far: 3. Free settings: 2              |
+--------------------------------------------------------------+-----------------+
| NAMES        MEASURE          DECIDE          SIZE   TARGETS | RSI             |
| +---------+  +------------+   +------------+  +-----+ +----+ | Measures how    |
| | US large|->| RSI 14     |-->| Buy when   |->|Equal|>|Done| | fast the price  |
| | 503     |  | ~~\_/~~ 41 |   | RSI < 30   |  |5 at | |4   | | rose or fell.   |
| | names   |  +------------+   | close > avg|  |most | |held| | Days   [ 14 ]   |
| |         |->| Average 50 |-->| 2 of 20    |  +-----+ +----+ | or drag a slider|
| +---------+  | ~~~~/  182 |   +------------+                 | [Switch off]    |
|      [+]          [+]              [+]          [+]          | [Delete]        |
+--------------------------------------------------------------+-----------------+
| Follow  [ Any name v ]  < [ 14 Mar 2024 ] >  next signal >>                    |
| 2 of 20 names said buy on this day.                        [ See how it did ]  |
+--------------------------------------------------------------------------------+
```

The strip at the bottom is the **day view**. Move the day and every block shows its value on that day.

### Phone

```text
+---------------------------+
| < Buy the dip       Saved |
| [Steps]  Map   In words   |
+---------------------------+
| 1 NAMES                   |
|  US large companies   503 |
|---------------------------|
| 2 MEASURE                 |
|  RSI, 14 days    ~\_/~ 41 |
|  Average, 50 days     182 |
|  [+ Add a measure]        |
|---------------------------|
| 3 DECIDE                  |
|  Buy when all are true    |
|   RSI is under 30     yes |
|   Price above average  no |
|---------------------------|
| 4 SIZE   Equal, 5 at most |
|---------------------------|
| Looks 3   [See how it did]|
+---------------------------+
```

The phone map reads top to bottom and opens a block on tap. Editing happens in Steps.

### Look and motion

- Blocks use the flat sections, mono figures and research colours of `DESIGN.md`. Never brass, because nothing here is real money.
- Each lane is a ruled column, not a floating cloud of boxes.
- Changing a value sends one short pulse along the connections that changed. Switching views lets each block move to its row. All motion stops under reduced motion.
- A block's state is a word and a shape, never only a colour.

## 6. The document

One JSON document per strategy. Three rules shape it:

1. **Connections are stored at the receiving block** (`in`). There is no separate list that can disagree.
2. **Meaning and layout are apart.** The `view` part is saved beside the document and is not in the hash. Moving a box changes nothing.
3. **The server decides.** The console checks types for quick feedback from the server's own catalogue. The server's answer wins.

```json
{
  "format": "stonks.flow",
  "version": 1,
  "name": "Buy the dip in strong stocks",
  "hypothesis": "Frightened sellers push good companies too low for a few days.",
  "decides": {"interval": "1d"},
  "blocks": [
    {"id": "names", "kind": "names.stored", "v": 1, "set": {"universe": "us_large"}},
    {"id": "rsi", "kind": "measure.rsi", "v": 1, "set": {"period": 14}, "in": {"prices": "names"}},
    {"id": "avg", "kind": "measure.sma", "v": 1, "set": {"period": 50}, "in": {"prices": "names"}},
    {"id": "close", "kind": "measure.close", "v": 1, "in": {"prices": "names"}},
    {"id": "buy", "kind": "decide.when", "v": 1,
     "in": {"a": "rsi", "b": "close", "c": "avg"},
     "set": {"all": [["a", "<", 30], ["b", ">", "c"]]}},
    {"id": "sell", "kind": "decide.when", "v": 1,
     "in": {"a": "rsi"}, "set": {"all": [["a", ">", 55]]}},
    {"id": "hold", "kind": "decide.hold", "v": 1,
     "in": {"names": "names", "buy": "buy", "sell": "sell", "rank": "rsi"},
     "set": {"prefer": "low", "most": 5, "stop_loss": 0.08}},
    {"id": "size", "kind": "size.equal", "v": 1, "in": {"picks": "hold"}},
    {"id": "out", "kind": "targets", "v": 1, "in": {"weights": "size"}}
  ]
}
```

- A block that takes prices can be connected straight to a Names block, which offers both its list and its prices.
- The meaning hash covers blocks, versions, settings and connections. It leaves out the name, notes, layout and block order.
- An unfinished document is allowed to exist. Only a test needs a complete one.
- Data needs (history, tables, reference tickers, label horizon) are worked out from the blocks. Today each strategy class declares them by hand.
- Saved revisions carry a number. A save based on an old number is refused and offers a copy.

## 7. Block families

| Family | Blocks | Stage |
|---|---|---|
| Names | Stored universe, a typed list (marked "You chose these names knowing today's winners"), asset class | 1 |
| Measure | Every version 1 indicator and company figure | 1 |
| Measure | Formula and library factor, longer interval, carry forward with a maximum age | 3 |
| Measure | Forecast | 4 |
| Decide | Buy when, Sell when, Hold (most names, ranking, stops) | 1 |
| Decide | Score across names, market gate, schedule | 3 |
| Decide | Pairs, shorts | 4 |
| Size | Equal slots as in version 1 | 1 |
| Size | By volatility, by score, by risk, from the portfolio constructors | 3 |
| Size | Sleeves: several strategies into one | 4 |
| Targets | One per strategy, always | 1 |
| Group | Named set of blocks with a few settings on its face | 3 |
| Closed code block | A sandboxed code strategy | 4 |
| Options | Own output type, research only | 5 |

One module adds one block everywhere. It brings its words in English and Greek, its types, its bounds, its history need and its tests.

Each block has a version. When its maths changes, strategies already built keep the old version until a person upgrades them.

## 8. Connections

Seven types. Each is for single names or for the whole market.

| Type | Example | Goes into |
|---|---|---|
| Names | US large companies on that day | Measure, Hold |
| Prices | Daily bars of each name | Measure |
| Number | RSI is 41 | Conditions, Score, Formula |
| Yes or no | RSI is under 30: yes, no or unknown | Hold, gates |
| Score | Place among all names, on one scale | Hold, Size |
| Picks | The names to hold, with entry price and stops | Size |
| Targets | 20% of the money in each | Targets, Sleeves |

A connection that does not fit is refused at once, in words: "A moving average is a number. Buy needs a yes or no. Add a comparison?" The last part is a button.

A whole-market value may feed a per-name block. The other way needs a block that combines names.

**Why it ends in targets.** Limits, risk rules, halts, the paper period and the go-live check belong to the portfolio and the platform. A strategy says what it would like to hold. It cannot order, and it cannot loosen a limit.

**The seam this needs.** Today a strategy gives a score per name and may make its own orders. `build_orders` calls the strategy's own sizing and stops only under `single_winner`. Every other construction ignores them. Drawing a stop would then be a lie. Stage 3 adds an optional "target weights" ability to a strategy, which `build_orders` honours everywhere. In a portfolio with several strategies, the portfolio's construction decides each one's share and the strategy's weights are scaled to it. Until then a plain warning covers the gap (REQ-FLOW-TEST-3, stage 0).

## 9. Time and missing data

- Every value has the time it became known. A block's output is known no earlier than its latest input.
- No block can look forward: no negative shift, no centred window, no scaling by the whole history, no fill at the close it decided on.
- Every block must pass two automatic tests before release. Cut off later data, or scramble it, and no earlier output may change. Types stop wrong wiring. Only these tests show that a block's own code is honest.
- A longer interval shows only bars that have closed.
- The strategy always shows its clock: "Decides after the close, trades at the next open."
- A missing value is unknown and says why: warming up, not published yet, stale, missing, or not a member that day. Unknown never buys or sells by itself and never becomes zero.

## 10. Testing on the spot

Fast feedback is the point of this feature and its main danger. With 45 tries on five years of data, the best rule with no skill at all shows a Sharpe ratio near 1 ([Bailey and others](https://carmamaths.org/jon/backtest.pdf)). In a study of an interactive chart tool, over 60% of the insights people reported were false ([Zgraggen and others](https://dspace.mit.edu/handle/1721.1/137892), abstract).

So there are two kinds of answer:

| | Live values | Performance |
|---|---|---|
| Shows | Signals, counts, holdings, turnover, coverage | Return, Sharpe, worst drop, win rate, curve |
| When | After every edit | Only after a tap on **See how it did** |
| Cost | Free | One look |

### Steps and speed targets

| Step | Data | Target on the reference PC | Counts |
|---|---|---|---|
| Live values | 20 names, 2 years | 300 ms at p95 for one change, 2 s on first open | No |
| Quick test | Up to 20 names, 5 years | First progress in 1 s, done in 10 s at p95 | One look |
| Backtest | The strategy's own names and window | A job with progress, as today | One look |
| Lab | As today | As today | Every trial |

Save time on names, not on years. Short windows are where luck looks best. The server picks the names with a fixed seed and includes names that later left the market.

The quick test target needs about four times today's speed. A rough test measured 1.3 to 2.1 ms per name and bar, so the full size takes about 33 to 53 s now. Two thirds of the time rebuilds indicators and about a quarter is a repeated lookup of the asset class. Both can be fixed. If 10 s is missed, the test still runs as a job with progress.

### The rules

- **Practice end.** All tests of a strategy stop at its practice end, fixed at creation at least 12 months back. Studio backtests read up to today now, so this changes them. For existing drafts the date is 12 months before the change ships. Their old results stay. The trader may move the date forward, to at most 12 months before today, and the move is logged.
- **Looks.** One look is one new combination of meaning, window, names and costs. Opening a result again is free. Copies, versions and imports share one count.
- **Fair judgement.** The lab judges a strategy by its own looks and trials. Today all rule drafts share one class count.
- **Plain verdict.** The headline is a sentence, not a return: "You have looked 20 times. Twenty rules with no skill would show a best score of about 0.85 on 5 years. Yours shows 0.70. This is probably luck."
- **Thin results.** Under 30 trades or 1 year there is no yearly return, Sharpe or win rate.
- **No fines.** A high count never blocks. At 20 and 45 looks one calm line suggests a simpler strategy, a written reason or the lab.
- **The locked year.** It opens once, after a Standard lab run, and answers in words: worse than expected, in line, or too little to tell. One year can never prove a strategy.
- **What the counter cannot catch.** Signals drawn on a price chart show outcomes to the eye. The help text says so.

### Same maths everywhere

Live values use the same block code as the backtest and the tick. A faster whole-series version of a block ships only with a test that proves it equal at every bar. This matters: indicators with a long memory warm up over a fixed window today, and a shortcut over the whole series gave RSI values up to 2.19 points apart in a rough test.

### Running it

- A preview has its own small lane and one running per person. A new edit cancels the old one.
- Results are cached per block by its settings, inputs, names, window, code version and data fingerprint. An edit works out only what comes after it.
- Nothing that depends on what is held is cached.
- A preview never buys vendor data and never waits behind a tick, a ticket or a lake write.
- The server runs it, not the browser (section 12).

## 11. Why did it buy this?

Pick a name and a day, or tap a trade in a test. The map lights the path that led to the decision and dims the rest. One sentence says it with real numbers: "Bought because RSI was 27.4, under your limit of 30, and the price was above its 50-day average. It was first of 3 candidates for 2 free places."

"Why did it not buy this?" names the first block that said no or unknown, or the limit that was full. A test with no trades marks the block that stopped every name.

The day view hides later prices until the trader asks. Asking is a look.

## 12. Technology

The library only draws and reports gestures. The document, types, undo, layout and step list are ours.

| Part | Choice | Why | If it fails |
|---|---|---|---|
| First map (stage 1) | Our own SVG with Angular signals | Small, accessible, also the phone map | It is the fallback |
| Full canvas (stage 2) | Foblex Flow 19.5, MIT, exact version pinned | Blocks are Angular templates, keyboard connecting exists, works without zone.js by its own account | ngx-vflow, or stay on our map |
| Layout | `@dagrejs/dagre` behind `GraphLayout` | 18 kB, MIT | Columns by depth |
| Preview | On the server, per block cache | One answer, point in time data, honest counting | Full re-run |
| Streaming | A `POST` answered as server-sent events, with abort | The API already streams this way | One plain reply |
| Undo | Our own list of typed edits | Shared by map, steps and assistant | Saved revisions |

**The seam.** One adapter component, `FlowCanvas`, takes blocks, connections and positions, and gives back typed edits. No library type leaves it. Replacing the library means rewriting one adapter.

**Before stage 2, a two day trial** (stage 0) with 60 and 100 blocks. Use the fallback if any line fails:

- Production build without zone.js, no console errors, no content policy violations.
- At most 150 kB gzipped, loaded only when a strategy opens, and not fetched in advance by the service worker.
- Smooth dragging on a mid-range tablet.
- Pan, pinch and connect by touch.
- A strategy built by keyboard and read by NVDA and VoiceOver.
- Greek labels and reduced motion.

**Not chosen:**

- **DuckDB in the browser.** It needs a looser content policy, downloads tens of megabytes, and gives a second answer that skips the point in time rules.
- **GPU drawing.** We have at most 100 blocks full of text and inputs.
- **Live co-editing.** Drafts belong to one person. A merge can join two good edits into a strategy nobody chose.
- **One prompt that writes a whole strategy.** See section 14.

## 13. Sharing

- A strategy exports to one JSON file. An import is a new unfinished draft. Results inside the file are ignored and hashes are worked out again.
- Sending it to another member sends a copy, marked "Built by another member", with its look count. Nothing runs when it opens.
- A private universe travels as "private list, 43 names". The receiver picks their own.
- Put on trial makes the strategy visible to everyone, as today. The dialog lists what that includes.
- There is no gallery ranked by return.

## 14. The assistant

It edits the same document with the same typed edits as a person.

1. It says the idea back in plain words.
2. It picks blocks from a short list the server found.
3. It proposes a few edits. The server checks them.
4. The trader sees the change drawn and accepts or rejects it. That is one undo step.

If the idea needs something no block can do, it says so and does not swap in a simpler rule. A valid document is not the same as the right one, so its eval cases score meaning, in English and Greek.

Its tests count as looks on the same strategy. It asks again after 10 in one request. It never opens the locked year, never puts a strategy on trial and never leaves out a bad result.

## 15. First use, empty and error states

**The first minute.** A working example opens with live values. Three prompts follow, each can be skipped: change one number and watch the map answer, add one suggested block, read the strategy as a sentence. Then **See how it did**, with a short note on what a look is.

| State | What the person sees |
|---|---|
| No strategies yet | Templates by idea, each with when it fails. Never sorted by past return |
| From scratch | Five lanes, one sentence each, one suggested block per lane |
| Block needs setup | "Needs setup", and the missing field |
| Block not connected | Greyed, "Not used". It is never dropped in silence |
| Working out | Old value greyed, "Updating" and why |
| No value | One of the five reasons from section 9 |
| Block failed | One sentence and a fix. Blocks that do not depend on it keep their values |
| Server busy | "Values are waiting for a free moment." Editing goes on |
| Data missing | "12 names have no prices before 2020. Fetch data?" |
| No trades | The block that stopped every name, and what to try |
| Saved elsewhere first | Keep mine as a copy, or open the newer one |
| Map cannot load | The step list opens, with one sentence |

## 16. From RuleSpec version 1

- Every version 1 draft opens as a flow. Nobody has to do anything.
- Indicators become Measure blocks. Entry and exit trees become Buy when and Sell when. Ranking, stops and slots become Hold and Size.
- The version 1 spec stays stored until the owner first edits the strategy as a flow.
- Version 1 documents keep running on `RuleStrategy`. They move to the new engine only when at least 50 golden specs give identical orders in both.
- Registered strategies keep their class, files and status.
- The old form goes away once the step list passes its journey tests.

## 17. Stages

| Stage | What a person gets | Main parts |
|---|---|---|
| 0 Honest ground | Faster Studio tests, a fair look count, a locked last year, a warning when a portfolio ignores a stop | Asset class lookup, lineage counting, practice end, canvas trial |
| 1 One document | Today's strategies as a map, steps and sentences, with undo, versions and Greek, on phone and desktop | Document, block registry, typed connections, our own map, step list, API and MCP |
| 2 Live map | Values in every block, quick test, "why did it buy this?", drag and connect | Preview lane, block cache, canvas library, day view |
| 3 Any idea | Formulas, rankings, market gate, schedules, own sizing, groups, assistant, sending copies | Target weights seam, new blocks, locked year result |
| 4 Whole books | Pairs, shorts, forecasts, sleeves, code blocks | New blocks on the same seams |
| 5 Faster markets | Intraday, then options research | Intraday engine, options output type |

Stage 2 is the moment the owner's request is met. Stages 0 and 1 make it safe and true. The row for each stage is in the [stage table](../requirements/flow.md#delivery-stages).

## 18. What we checked and what we did not

**Read in the code for this design** (main at 1400613b7): the RuleSpec limits and kinds, the two routes in `src/stonks/portfolio/pipeline.py`, per strategy decisions when a backtest sets no construction (`src/stonks/backtest/engine.py`), "Backtests are not lab runs and are not refused" (`src/stonks/app/lab_lockbox.py`), the draft try count (`115_compare_runs.sql`, `lab/trials.py`), the draft save without a revision check (`src/stonks/app/studio.py`), and the service worker that fetches all scripts in advance (`web/ngsw-config.json`).

**Measured roughly** on synthetic data while other work ran: backtest time per name and bar, indicator time, and the RSI difference.

**Read on the web:** sources are listed in [flow.md](../requirements/flow.md#how-to-read-this), with a note where only an excerpt or abstract was seen.

**Not checked:**

- Foblex Flow on our Angular version, its touch quality and its real size.
- Preview and quick test speed on the real lake, or during a backfill.
- Whether a look counter changes how people behave. We found no study. REQ-FLOW-GOAL-3 tests it.
- The numbers 20, 45, 30 trades, 25 visible blocks and the speed targets are our starting values.

## 19. Main risks

1. **The speed targets.** If quick tests stay slow, "on the spot" means live values only. Stage 0 measures this early.
2. **Two equal views.** A test walks the same edits through both, or they will drift apart.
3. **The target weights seam** touches the shared order pipeline. It needs parity tests for the tick, the backtest and the engine before any sizing block ships.
4. **One maintainer behind the canvas library.** The adapter and our own map are the answer.
5. **Honesty fatigue.** If the look count annoys people, they will test elsewhere. Keep it calm and watch the usability test.
