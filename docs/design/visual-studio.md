# Visual strategy building in the Studio

Status: design, not built. Written 2026-12-14. The requirements are [FLOW](../requirements/flow.md). The choices are FLOW1 to FLOW17 and FLOW19 to FLOW21 in [decisions.md](../requirements/decisions.md), made by Claude at the owner's request and open to the owner's change.

## 1. Why

The owner asked for a visual way to build strategies of any sort and test them on the spot.

Today the Studio is a long form. It can express simple entry and exit rules and nothing more: no ranking of a whole market, no market gate, no second timeframe, no sizing beyond equal slots. You learn whether an idea works only after you leave the form and start a job. You cannot ask the Studio why a test bought something.

The plan: you see your strategy as a map, every block shows what it says on real past data, and you can ask any trade why it happened.

## 2. Who it is for, and the goals

| Person | What they want | What success looks like |
|---|---|---|
| A family member with a first idea | "Buy good companies when they dip" | Changes an example, tests it and explains it in their own words in 10 minutes |
| A regular trader | Build, test, put on trial, watch it on paper | Does it all on a phone or a desktop without code |
| A researcher | Rankings, gates, formulas, pairs, forecasts | Rebuilds most of the shipped example strategies without Python |

A new account is a trader with paper money by default (REQ-ACCT-REG-4), so all three can build at once. A person an admin made a viewer reads strategies and cannot build, as today.

Goals:

1. Most strategies the platform can trade can be drawn, in stages. Code stays for the rest.
2. Every edit shows its effect at once.
3. The tool stays honest. It is easy to play and hard to fool yourself.
4. What you test is what trades.
5. One strategy, the same on desktop, phone, API, MCP and in the assistant.

## 3. Non-goals and what would be a failure

Non-goals: a general programming tool, placing orders, changing risk limits, live editing with other people, a public gallery, and a machine that invents strategies without a person.

It has failed if any of these is true:

- People build prettier strategies that lose more, because fast feedback helped them fit the past.
- A drawn stop or size does not happen in the real portfolio.
- A value on a block differs from the value the trading run uses.
- The map is fun for ten blocks and unusable at fifty.
- The phone can only look.
- Two editors live side by side for years.
- A preview slows a trading run or an order.

## 4. Approaches considered

| Approach | Good | Bad | Verdict |
|---|---|---|---|
| A. Extend today's form | Cheap, accessible, works on a phone | Does not show how parts connect. Not what the owner asked for. Grows into a wall of fields | No |
| B. Free node canvas | Powerful, looks modern | Blank page fear, crossing wires, poor on a phone, hard for a screen reader. Users of other tools complain from about 40 blocks | No |
| C. Guided lanes only | Easy to learn, tidy | Too stiff for pairs | Part of the answer |
| D. A map with lanes and an equal step list over one document | Visual, guided, works everywhere | Two views to keep equal | **Chosen** |

**The choice is D.**

- **The map** runs left to right through five lanes: Choose from, Measure, Decide, How much, Holdings. It lays itself out. You can build everything with the Add button. Dragging connections comes later as a faster way, never the only way.
- **The step list** shows the same blocks from top to bottom. It can do everything the map can.
- **In words** shows the same strategy as sentences. It is for reading. Tapping a sentence opens its block.
- **Conditions are never wired.** "All of these, any of these, not this" stays inside one block as nested rows, the same in both views.

**Where this goes against the evidence.** A controlled study with 113 people found that they performed better with blocks than with a mix of blocks and graph, although they slightly liked the mix more ([Ritschel and others](https://www.cs.ubc.ca/~rtholmes/papers/iwc_2025_ritschel.pdf)). That speaks for the step list as the first view. The owner asked for visual programming, so wide screens open on the map. The lanes, the Add button and the nested rows take the parts that worked in the study. A test with real people then decides (REQ-FLOW-GOAL-2). Screens under 1100 px open on the step list.

```mermaid
flowchart LR
    subgraph Editors["Ways to edit"]
        M[Map]
        S[Step list]
        A[API, MCP, later the assistant]
    end
    W["In words (read only)"]
    D[(One strategy document)]
    M & S & A -->|typed edits| D
    D --> W
    D --> C{Server check}
    C -->|values, no performance| V[Preview worker]
    V --> Editors
    C -->|See how it did, counts a look| Q[Quick test]
    Q --> B[Backtest] --> L[Lab] --> T[On trial, paper] --> G[Go-live check]
    G --> P["build_orders: limits, risk rules, halts"]
    P --> O[Orders]
```

Everything from the go-live check to the orders is outside the document. No block can change it.

## 5. Screens

All sketches show stage 2. In stage 1 the same views have no values and no day line.

### Desktop

```text
+----------------------------------------------------------------------------------+
| Buy the dip in strong stocks   Saved   [Map] Steps  In words      Undo Redo  ... |
| Values for [ AAPL v ] on < [ 14 Mar 2024 ] >  next signal >>   20 of 503 stocks  |
+----------------------------------------------------------------+-----------------+
| Choose from  Measure       Decide        How much   Holdings   | RSI, 14 days    |
| +---------+  +----------+  +-----------+ +--------+ +--------+ | How fast the    |
| | Stocks  |->| RSI 14   |->| Buy when  |>| Equal  |>| 4 held | | price fell.     |
| | traded  |  | ~~\_/ 41 |  | RSI < 30  | | parts  | | 20%    | |  80 |  /\       |
| | daily   |  +----------+  | price >   | +--------+ | each   | |     | /  \  /\  |
| | 503     |->| Average  |->| average   |     ^      +--------+ |  30 |=====\/==| |
| +---------+  | 50   182 |  +-----------+     |                 |     drag  ^ ^   |
|              +----------+  | Sell when |     |                 | Under 30 about  |
|                            | RSI > 55  |     |                 | 9 times a year  |
|                            +-----------+     |                 | Days  [- 14 +]  |
|                            | Hold      |-----+                 | [Switch off]    |
|                            | 5 at most |                       | [Delete]        |
|                            | stop -8%  |                       |                 |
|   [+]           [+]        +----[+]----+    [+]                |                 |
+----------------------------------------------------------------+-----------------+
| 2 of 20 stocks said buy on this day. AAPL did not.            [ See how it did ] |
+----------------------------------------------------------------------------------+
```

One real stock and one real day stand above the blocks at all times, so every number has an owner. Moving the day changes every block.

**The interaction to remember** is the limit line. The limit of a condition is a line on that block's own chart. Drag it, or press the arrow keys, and the days that pass are marked as it moves, with how often under it. It shows signals, never a return.

### Phone

```text
+---------------------------+   +---------------------------+
| < Buy the dip  Saved Undo |   | RSI, 14 days         Done |
| [Steps]  Map   In words   |   | How fast the price fell.  |
| AAPL on < 14 Mar 2024 >   |   |                           |
+---------------------------+   |  80 |   /\                |
| Choose from               |   |     |  /  \    /\         |
|  Stocks traded daily  503 |   |  30 |=======\==/==\=====  |
|---------------------------|   |     |        \/    ^      |
| Measure                   |   |                           |
|  RSI, 14 days    ~\_/~ 41 |   | Buy when under            |
|  Average, 50 days     182 |   |   [ - ]     30     [ + ]  |
|  [+ Add a measure]        |   |                           |
|---------------------------|   | Under 30 about 9 times    |
| Decide                    |   | a year for this stock.    |
|  Buy when all are true    |   | 2 of 20 stocks say buy    |
|   RSI is under 30      no |   | today, was 5.             |
|   Price above average yes |   +---------------------------+
|  Sell when RSI is over 55 |
|  Hold 5 at most, stop -8% |
|  [+ Add a rule]           |
|---------------------------|
| How much      Equal parts |
| Holdings  4 held, 20% each|
+---------------------------+
| [     See how it did     ]|
+---------------------------+
```

The left screen is the step list, the right one is the sheet that opens on a tap. The phone map reads top to bottom, opens a block on a tap and says "Edit in Steps".

### The result

```text
+--------------------------------------------------------------+
| This made less than simply holding the same stocks.          |
| That is common for a first idea.                             |
|                                                              |
|   your strategy ____/~~\__/~~      holding the same ___/~~~/ |
|   2020        2021        2022        2023        2024       |
|                                                              |
|   Made +21%      Worst drop -18%      64 trades              |
|                                                              |
|   Trades   12 Mar 2024  bought AAPL   [Why did it buy this?] |
|            ...                                               |
|                                                              |
|   You have checked results 3 times. 2 numbers can be tuned.  |
|   Data up to 13 Dec 2025. The last year is kept aside.       |
|                                                              |
|   Next: [ Change one thing and test again ]   More figures v |
+--------------------------------------------------------------+
```

The phone shows the same parts in the same order in one column. Sharpe and the rest sit under More figures. There is always one next step:

| What the test says | Verdict | Next step |
|---|---|---|
| Worse than holding | "This made less than simply holding the same stocks. That is common for a first idea." | Change one thing |
| Too few trades | "Too few trades to judge. It bought 9 times in 5 years." | Loosen the rule that stops most stocks |
| Better, but within luck | "Better than holding, but 20 rules with no skill would show one this good. This is probably luck." | Write down why it should work, or stop here |
| Better than luck explains | "Better than holding and better than luck would explain after 3 checks. This is not proof." | Run the lab |

### Look and motion

- **A block** is a raised sheet with a hairline edge, no shadow and the corner sizes of `DESIGN.md`. Words in Archivo, figures in Martian Mono, cobalt only for the selected block. Never brass, because nothing here is real money.
- **No box in a box.** Conditions inside a block use hairlines and indent. A lane is a ruled column with a name in sentence case, not a card.
- **Motion.** When values settle, changed figures and connections flash once in opacity. Nothing else moves. Reduced motion turns it off.
- **State** is a word and a shape, never only a colour.
- The decisions of a day use the Tape pattern.

The block goes into `DESIGN.md` as a component when stage 1 is built.

### Words

The console uses the left column. The words go into `docs/design/vocabulary.md` in both languages when they ship, and the usability test checks them.

| People read | Meaning in this design |
|---|---|
| Choose from | The Names block |
| Holdings, what it would hold | The Targets block |
| Values | Block values. Never "live", which means real money |
| Values for (a stock) | The stock in the day view. Never "Follow" |
| You have checked results 3 times | The look count |
| 2 numbers can be tuned | Tunable settings |
| Lockbox, the last year kept aside | The months after the practice end |
| Only buy when the market is healthy | Market gate |
| How often it trades | Turnover |
| Stocks with data | Coverage |
| Never shown | Deflated Sharpe, lineage, hash, schema |

## 6. The document

One JSON document per strategy. Three rules shape it:

1. **Connections are stored at the receiving block** (`in`). There is no separate list that can disagree.
2. **Meaning and layout are apart.** The `view` part is saved beside the document and is not in the hash. Moving a box changes nothing.
3. **The server decides.** The console checks types for quick feedback from the server's own catalogue. The server's answer wins.

This is the strategy of the sketches:

```json
{
  "format": "stonks.flow",
  "version": 1,
  "name": "Buy the dip in strong stocks",
  "hypothesis": "Frightened sellers push good companies too low for a few days.",
  "decides": {"interval": "1d"},
  "blocks": [
    {"id": "names", "kind": "names.daily_run", "v": 1, "set": {"asset_classes": ["equity"]}},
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

- A block keeps the values the lab may try beside its settings: `"try": {"period": [10, 20]}`, or `{"all[0]": [25, 35]}` for the number in a condition. The value in `set` stays what a backtest and the daily run use. A strategy has 3 at most, and they compile to the `tunables` of version 1 rules.
- A block that takes prices can be connected straight to a Choose from block, which offers both its list and its prices.
- The meaning hash covers blocks, versions, settings and connections. It leaves out the name, notes, layout and block order.
- An unfinished document is allowed to exist. Only a test needs a complete one.
- A strategy always shows how it sells. With no sell rule and no stop it says "Never sells by its own rule".
- Every change goes through one function that applies a list of typed edits to a named revision, all or none. Undo, the step list, MCP and the assistant all use it.
- A save based on an old revision is refused and offers a copy.
- Every revision says in words what changed. Two revisions can be compared: the changes first, then both results with their look counts.
- Autosaves within 10 minutes join into one revision. Tested and trialled revisions stay for good. Others may be thinned out after 90 days, because revisions share the state database with orders and halts.

## 7. Block families

| Family | Blocks | Stage |
|---|---|---|
| Choose from | The names the daily trading run trades, by asset class. A typed list, marked "Chosen knowing what happened later" | 1 |
| Choose from | A stored universe, with its members as of each day | 3 |
| Measure | Every version 1 indicator and company figure | 1 |
| Measure | Formula and library factor. Every price measure can read weekly or monthly candles | 3 |
| Measure | Forecast | 4 |
| Decide | Buy when, Sell when, Hold (most names, ranking, stops) | 1 |
| Measure | Score: each stock's place among all stocks of the day | 3 |
| Decide | Market is calm, Enough stocks say yes, Decide on set days (once a week or month) | 3 |
| Decide | Pairs, shorts | 4 |
| How much | Equal parts as in version 1 | 1 |
| How much | Own sizes: by volatility, by score, by risk | 4 |
| Holdings | One per strategy, always | 1 |

**The Add list asks questions, not names.** "Has it fallen too far?" offers RSI. "Is it rising?" offers an average. Each entry has a plain name, the trade name and one sentence, and search finds both names in both languages.

**One module adds one block everywhere.** It brings its words in English and Greek, its types, its bounds, its history need and its tests.

**A stored universe ships with its trading run.** A strategy drawn on another list than the daily one would test well and never trade. So the trading run scores such a strategy over the members of its own list on the day (`production/own_lists.py`), loads their bars and leaves every other strategy alone. A list with no members on the day is not scored, so nothing is sold by mistake.

**A block can be off.** One action switches off a block the strategy works without. It then runs, tests and trades as if the block was not there. Every view says Off, and Put on trial and the follow step name what is off.

From stage 3 each block has a version. When its maths changes, strategies already built keep the old version until a person upgrades them.

## 8. Connections

Nine types. Seven are for single names, and two stand for one answer for everybody. People never see this table, only the sentence when something does not fit.

| Type | Example | Goes into |
|---|---|---|
| Names | The stocks to choose from on that day | Measure, Hold |
| Prices | Daily bars of each stock | Measure |
| Number | RSI is 41 | Conditions, Score, Formula |
| Yes or no | RSI is under 30: yes, no or unknown | Hold, gates |
| Score | Place among all names, on one scale | Hold, How much |
| For the market | The market is above its average: one yes or no | Hold's "Buy only while" |
| Days | The last trading day of the month | Hold's "Decide on" |
| Picks | The stocks to hold, with entry price and stops | How much |
| Targets | 20% of the money in each | Holdings |

A connection that does not fit is refused at once, in words: "The average price is a number. Buy needs a yes or no. Add a comparison?" The last part is a button.

A whole-market value may feed a per-name block. The other way needs a block that combines stocks: "Enough stocks say yes" asks every stock and gives one answer, and a refused connection offers to put it in between.

**Why it ends in holdings.** Limits, risk rules, halts, the paper period and the go-live check belong to the portfolio and the platform. A strategy says what it would like to hold. It cannot order, and it cannot loosen a limit.

**The seam this needs.** Today a strategy gives a score per name and may make its own orders. `build_orders` calls the strategy's own sizing and stops only under `single_winner`. Every other construction ignores them. Drawing a stop would then be a lie, so a plain warning covers the gap from stage 0 (REQ-FLOW-TEST-3).

Stage 4 adds own sizing, and one set of weights per strategy per day is not enough for it. Version 1 buys once and keeps the shares, and a stop depends on what each portfolio paid. So the seam is:

- `build_orders` asks the strategy **once per portfolio**, with that portfolio's holdings, prices and the date.
- The answer per name is one of three: **enter at this weight, keep the shares, or exit**.
- The entry price and the highest price since are **stored per portfolio**, not guessed from past bars.
- Sizes that are not finite, add up to more than 100% or go short without permission are refused. Every limit, risk rule and halt still runs afterwards.
- It works only in a portfolio that follows that one strategy. Mixing several own-sized strategies in one portfolio raises questions nobody has answered (who owns a name two strategies hold), so it needs its own design.

### How it is built (stage 4, own sizing)

- **One seam.** `core/sizes.py` holds the question (`SizeAsk`) and the three answers. `decide_for_book` asks a strategy for one portfolio and tells it two facts: whether that portfolio follows it alone, and whether it may short. The trading run, the backtest, the model books and the intraday engine all ask through it.
- **A bad answer trades nothing.** The whole answer is refused when one size is not a number, goes short without permission, or all of them pass 100%. In the trading run only that portfolio fails, and the others go on. Risk rules, halts and lot sizes run on what is left.
- **Three ways to size.** "By how much it swings" gives less to a stock that moves more. "By the stop" divides by how far the stop is, so each stock can lose the same. "By score" divides by a score. All of them have a most in one stock. The settings of the block switch between them, and the block keeps its place and its connections.
- **A pair is rules, not an engine.** The gap is how far each stock moved from its own average, compared with the other. It compiles to a formula, a score and one condition, so it is tested and traded like every other strategy. The short half needs a yes in the block and in the portfolio, and it is dropped when its bought half cannot trade.
- **A forecast is a measure.** Only models installed on the machine are offered. The simple ones learn from the last bars alone. A trained one shows the last day it learned from, and a test that starts before then says "This model may already know these years."

## 9. Time and missing data

- Every value has the time it became known. A block's output is known no earlier than its latest input.
- No block can look forward: no negative shift, no centred window, no scaling by the whole history, no fill at the close it decided on.
- Every block must pass two automatic tests before release. Cut off later data, or scramble it, and no earlier output may change. Later data means every table the block reads: bars, splits, dividends, statements, macro numbers and membership.
- These tests cannot repair the data itself. A company figure first loaded years later may already hold a correction, so it says "Figures may include later corrections".
- A longer interval shows only bars that have closed.
- The strategy always shows its clock: "Decides after the close, trades at the next open."
- A missing value is unknown and says why: warming up, not published yet, stale, missing, or not a member that day. Unknown never buys or sells by itself and never becomes zero. A stop with no price stays armed and shows a warning.

## 10. Testing on the spot

Fast feedback is the point of this feature and its main danger. With 45 tries on five years of data, the best rule with no skill at all shows a Sharpe ratio near 1 ([Bailey and others](https://carmamaths.org/jon/backtest.pdf)). In a study of an interactive chart tool, over 60% of the insights people reported were false ([Zgraggen and others](https://dspace.mit.edu/handle/1721.1/137892), abstract).

So there are two kinds of answer:

| | Values | Performance |
|---|---|---|
| Shows | Signals, counts, holdings, turnover, coverage | Return, Sharpe, worst drop, win rate, curve |
| When | After every edit | Only after a tap on **See how it did** |
| Cost | Free | One look |

### Steps and speed targets

| Step | Data | Target on the reference PC | Counts |
|---|---|---|---|
| Values of Measure and Decide | 20 names, 2 years | 300 ms at p95 for one change, 2 s on first open | No |
| Values of How much and Holdings | The same | 2 s, because they need a day by day replay | No |
| Quick test | Up to 20 names, 5 years | First progress in 1 s. Goal: done in 10 s at p95 | One look |
| Backtest | The strategy's own names and window | A job with progress, as today | One look |
| Lab | As today | As today | Every distinct trial |

Save time on names, not on years. Short windows are where luck looks best. The server picks the names from the lineage, so a copy cannot draw a luckier set, and it includes names that later left the market.

The quick test goal needs about four times today's speed. A rough test measured 1.3 to 2.1 ms per name and bar, so the full size takes about 33 to 53 s now. Two thirds of the time rebuilds indicators and about a quarter is a repeated lookup of the asset class. The lookup is a small fix in stage 0. The indicators need a whole-series form of every block (below). If 10 s is missed, the test is a job with progress, and "on the spot" means the values.

### The rules

- **Practice end.** All tests of a strategy stop at its practice end, fixed at creation as the day before the lab's lockbox starts, 12 months back. Studio backtests read up to today now, so this changes them. The trader may move the date forward, never back and never past the lab's date. The move is logged and the released months count as seen.
- **What is not cut.** Trading runs, paper and real results after Put on trial, and reruns by `stonks lab verify`. To see what a strategy says today, put it on trial.
- **Looks.** One look is one new combination of meaning, window, names, costs, cash, fill rule and interval. The server writes it when the test starts and gives it back if the test failed or was stopped before it showed a figure. Opening a result again is free.
- **Every door counts.** A rule spec sent through the plain backtest, lab, sweep, MCP or CLI route is matched to its lineage by meaning, counted and cut at the practice end. Today those routes skip the Studio's count.
- **Looks follow the idea.** Copies, versions and the person's own imports share one count. A retyped strategy with the same meaning joins it again. A copy sent to another person starts its own line with the sender's numbers, and nothing flows back.
- **Plain verdict.** The headline is a sentence, not a return (section 5).
- **Thin results.** Under 30 trades or 1 year there is no yearly return, Sharpe or win rate.
- **No fines.** A high count never blocks. It changes the sentence.
- **The lockbox.** It opens once, for one run of one frozen version after a Standard lab run, and answers in words: worse than the practice years, about the same, or too little to tell. It also says how often this person has opened any part of those months, because twenty strategies opened on the same year are twenty looks at it.
- **Existing drafts** tested on their last year already. They say "Already looked at these months" and get a clean lockbox only after 12 months of new data.

### Fixing the lab's luck bar first

Today a lab run of a fixed rule tries 20 identical copies of it. Identical copies have no spread, so the luck bar comes out as zero whatever the count says. One look and 500 looks get the same answer. Stage 0 fixes this:

- One trial for a strategy with one setting.
- The spread comes from the stored daily returns of the strategy's earlier looks, or from what pure noise would give while there are fewer than 8.
- The two tests that compare many settings (PBO and data snooping) say "Not needed: one setting" instead of judging 20 copies.

### What the counter cannot catch

- Signals drawn on a price chart show outcomes to the eye.
- A typed formula can be written so that its value is the return of a rule.
- A new flow with one changed number looks like a new idea.

The help text says so.

### Same maths everywhere

Values on the map must equal what the backtest and the trading run use. Indicators with a long memory warm up over a fixed window today, and a shortcut over the whole series gave RSI values up to 2.19 points apart in a rough test. So every Measure and condition block ships a whole-series form that warms up over the same window, with a test that proves it equal at every bar. Both the 300 ms and the 10 s goal rest on this.

**Names compared with each other.** A place among 20 sampled stocks is not the place among 503. Ranks, free places and weights are worked out over all names on the chosen day, or say "among these 20 stocks".

### Running it

- Previews run in one warm worker process beside the app, with its own memory cap. Jobs are threads of the app today, so a thread could not be capped or killed.
- The worker never opens the lake. The app reads a small set of bars and hands them over, because only one process may hold the lake.
- The queue is shared fairly between people. A new edit cancels the old preview within 1 s, and a hard stop ends any preview after 10 s.
- It pauses while a trading run works or free memory is low. The editor then says "Values are waiting for a free moment" and stays usable.
- Results are cached per block by its settings, inputs, names, window, code version and data fingerprint. Access is checked before every cache read, and values fed by private data are cached per owner. Nothing that depends on what is held is cached.
- A preview never buys vendor data.

### How it is built (stage 2)

- `src/stonks/strategies/rules/series.py` holds the whole-series form of every measure. It puts every window a backtest would read side by side and works all of them out in one pass, so each value is the backtest's own to the last bit. `company.py` beside it does the same for company figures: at each bar it reads only the reports known on that day. The backtest uses the same forms, so `RuleStrategy` scores a name from one pass instead of one pass per bar.
- `src/stonks/strategies/flow/values.py` works out every block for the chosen stock and day and counts the names shown. A block that fails says "error" and the rest keep their values. Holdings are a day by day replay among the names shown, and say so.
- `src/stonks/values/worker.py` is the warm worker process with its fair queue, and `src/stonks/app/studio_values.py` picks the names, reads their bars and asks it. Settings live in `[studio.values]`.
- `src/stonks/strategies/rules/cost.py` estimates a test before it starts with the rates in `[studio.tests]`. Over the limit the Studio offers fewer names or a lab run.
- The console asks again after each edit (`web/src/app/pages/studio/flow/flow-live.ts`), keeps only the newest answer and greys the values while a newer one is on its way. A limit row is a line on its measure's chart in the block form (`limit-line.ts`), with a minus and a plus that stay in view in a phone's sheet, above the keyboard. The controls stay in use while the values update, and changes to one limit that wait in line join, so a held arrow key sends its newest limit only (`flow-editor.ts`).
- The Build page reads top to bottom as the control row, the values strip with what happened to the stock, the strategy, then the day view with the reason. See why goes from the strip to the reason, and "Why did it buy this?" goes there on its own.
- When values settle, the blocks whose value changed flash once in opacity (`flash.ts`), and a screen reader hears one summary of the change.
- In words (`flow-words.ts`) reads the flow as sentences. The view a person picks is kept per device size and person, and the phone map is for reading.
- A value with no number says one of five reasons (`DATA_REASONS` in `values.py`): warming up, not published yet, stale, missing or not a member. Company figures have a value, a chart and a count like any other measure, each day with the reports known on that day.
- Every flow carries its clock (`src/stonks/strategies/flow/clock.py`), worked out from its interval and how paper portfolios fill.
- Every block declares the tables it reads (`Block.reads`), and `tests/unit/flow/test_flow_time.py` cuts off and scrambles later data for each one.

### The final check (stage 3)

The months kept back open once, at the end of the Test tab. The part is one tape: the practice years open, a seal, and the kept back months hatched behind it.

1. It names what is missing, the first thing first, with a button that leads there: a hypothesis, a finished Standard lab run of the rules exactly as they are, a complete strategy.
2. The person writes why now. A dialog says which version runs, that there is no second time, and how often they opened these months over all their strategies. From the third time on it is "No longer a clean check".
3. One job runs that version over the practice years and the kept back months. The answer comes in words first: worse than the practice years, about the same, or too little to tell. The figures stand under each stretch of the tape.
4. Every later version of the strategy, and of its copies, is marked "Made after you looked".

A run that ended without an answer gives the check back. No API token and no assistant can open it. The code is `src/stonks/app/studio_lockbox.py` and `src/stonks/lab/final_check.py`.

## 11. Why did it buy this?

Pick a stock and a day, or tap a trade in a test. The map lights the path that led to the decision and dims the rest. The same path stands beside it as an ordered list, which is also what the phone and a screen reader get. One sentence says it with the real numbers of that run: "Bought because RSI was 27.4, under your limit of 30, and the price was above its 50-day average. It was first of 3 candidates for 2 free places."

"Why did it not buy this?" names the first block that said no or unknown, or the limit that was full. A test with no trades marks the block that stopped every name.

In the day view every line stops at the chosen day. "Show what happened next" reveals later prices, up to the practice end and for free. Any other chart shows them too, so charging a look would only punish curiosity.

### How it is built (stage 2)

- **Quick test.** `StudioService.quick_test` runs the same backtest job as Test, over up to 20 names and the 5 years up to the practice end (`[studio.tests] quick_names`, `quick_years`). The names are drawn with the lineage as the seed, from the names the strategy could choose on the practice end, so a copy draws the same ones. Names a trader adds replace some of them and are marked. The job carries a `quick` mark, counts as one look and is never a lab run, a trial or a go-live check.
- **The day.** The app hands the worker each name's bars up to the practice end, and the worker cuts them at the chosen day. A measure is kept in pieces of 256 bars (`CHUNK`), worked out on the longer bars: a value never reads a later bar, so it is the value at the day, and a step to the next day reads the kept pieces. `tests/unit/flow/test_flow_trace.py` proves the values equal those of bars cut at the day.
- **Why.** `src/stonks/strategies/flow/trace.py` reads the values of one preview. The path runs from the names through every block that feeds Buy (and the ranking for a buy), then Hold and what comes after it. Each block gets one sentence with its number, and the decision one sentence: bought, held, sold (by the rule, a stop or the buy rule ending), waiting for a full book, not bought, or no price. "Why not" names the first block on the path that said no or did not know. A block that said yes for no name on any day shown is the one that stopped every name.
- **Only what decided is a reason.** `deciding_rows` in `conditions.py` finds the rows that gave a condition its answer. A row of "any" that said no beside one that said yes stopped nothing, and a row under "not" is a reason in the other direction, so neither is ever blamed by mistake.
- **A trade of a test.** `test` and `bought` in the values request read the test's own names (up to `[studio.values] trace_names`) and show the decision of the day before the fill. The test is the fact and the day view never contradicts it. Each trade a test lists keeps what was held when it was decided (`book` on `FlowTrade`), so the free places are the ones the test had and not the ones of a replay that starts with nothing held. The rank is said when the values read every name of the test. Past `trace_names` they read a sample, so the sentence says the free places and no rank. An older test has no book, and its reason names no places.
- **Rules that changed since.** The reason still comes from the rules the test ran, opened as blocks with the ids they have in the draft, while the values on the blocks follow the rules as they are now. The answer says so. A step that is gone from the strategy keeps its name in the list and does not open. On any other day of that test the reason is of the rules as they are now, and says that. When prices or reports were corrected since and the rule now says no, the sentence says that too.
- **What happened next.** `later` adds the closes after the day up to the practice end, and a trade of a test has them from the start. `previous_signal` and `next_signal` are the days the stock said buy before and after the day.
- **In the console.** `flow-day.ts` draws the price line that stops at the day, the slider, the signal buttons and the path as an ordered list. "Light the path on the map" lights the same blocks on the map and the steps and dims the rest, and the first block that said no wears the warning tone. The Test tab's Quick test and every trade's "Why did it buy this?" hand the trade to the Build tab through `flow-why.ts`.

## 12. Technology

The document, types, edits, undo, layout and step list are ours. A library only ever draws and reports gestures.

| Part | Choice | Why | If it fails |
|---|---|---|---|
| Map (stage 1) | Our own SVG with Angular signals, laid out by us, Add button, limit line | Small, accessible, and enough to build any strategy. It stays as the phone map | The step list |
| Drag and connect (stage 3) | Pointer gestures on our own map. Foblex Flow 19.5 was tried and not taken, see the trial below | One ordered list for a screen reader, one theme, 17.6 kB for the whole map where the library alone is about 79 kB | The Add button and the block's settings, which make every connection too |
| Layout | Columns by depth in our lanes. `@dagrejs/dagre` behind `GraphLayout` if that is not tidy enough | Lanes already fix most of the order | Columns by depth |
| Preview | On the server, in its own process, per block cache | One answer, point in time data, honest counting | Full re-run |
| Undo | Our own list of typed edits for this session, saved revisions beyond it | Shared by map and steps | Saved revisions |

**The seam.** `map/flow-map.ts` takes the blocks, their connections and their places, and gives back typed edits. What fits where is worked out once, in `connect.ts`, for the pointer, the keyboard and the list. `map/connecting.ts` holds the connection being made and `map/camera.ts` the size and the part in view. A drawing library could still replace `map/` alone.

**The library trial (28 December 2026).** The plan was to take Foblex Flow for drag and connect only if it passed every line below. We built one page with Foblex Flow 19.5.0 and one with our own SVG, with 60 and 100 blocks and the same data, on Angular 22.3 without zone.js, served with our content policy to Chromium on the development PC. The "tablet" is the same browser with a CPU four times slower.

| Line | Foblex Flow | Result |
|---|---|---|
| Production build, no console errors, no policy violations | None seen | Pass |
| At most 150 kB gzipped | 79 kB for the page with the library, 1.6 kB for our own trial page | Pass |
| Smooth dragging | 60 frames a second at p75 for connecting, moving and zooming, at both speeds, which is as fast as that screen draws | Pass, on a slowed PC and not on a real tablet |
| Pan, pinch and connect by touch | A pinch and a pulled line work with touch events | Pass, on simulated touch |
| Built by keyboard | C, the arrow keys and Enter connect two blocks, and it says "target 1 of 8". The default key goes by the letter, so a Greek keyboard does nothing until that is set up | Pass after set up |
| Read by a screen reader | By its code and the page it makes, the drawing is by default one `application` with a loose group per block, and blocks are direct children of its canvas, so the ordered list of lanes and blocks that REQ-FLOW-A11Y-3 asks for has no place in it | **Fail** |
| Greek labels and reduced motion | Greek labels fit | Pass for the labels. Reduced motion was not checked |

One line fails, so the fallback is used, as decided. It is a close call and not a verdict on the library: it is fast, well made and does what it says. Our map already had the list, the lanes, the theme and the layout, and what was missing was the gestures. The trial took an evening and not two days. NVDA, VoiceOver and a real tablet were not part of it, so the screen reader line rests on the page's structure and not on a person listening.

**What the map does now:**

- Pull a line from the dot at a block's right edge. Blocks that take it turn into their places, the rest steps back, and a place says what it reads today when it would be replaced.
- Pull a connection off at its left end and let go on empty ground, or on another place to move it. Letting go where it came from changes nothing.
- Drag a block over from the list into its lane, or onto a place to add and connect it in one undo step.
- Press the dot, or C on a block, for the same places one by one. The arrow keys move, Enter connects, Escape cancels, and the count is said aloud. The key goes by its position, so it works on a Greek keyboard.
- A connection the server refuses changes nothing, says why, and offers the server's fix as a button.
- Find goes to a block by name or by what it does. The overview, the size buttons, Ctrl with the wheel and two fingers do the rest.

A drag writes to the page once a frame and changes no Angular state. Connections step back by their ink, because 100 see-through lines cost a zoom half its frames. While a wheel or two fingers change the size, one transform moves the finished picture, and the scroll place and the crisp text follow when the hand rests. `docs/capacity.md` has the frame rates.

**Not chosen:**

- **DuckDB in the browser.** It needs a looser content policy, downloads tens of megabytes, and gives a second answer that skips the point in time rules.
- **GPU drawing.** We have at most 100 blocks full of text and inputs.
- **Live co-editing.** Drafts belong to one person. A merge can join two good edits into a strategy nobody chose.
- **Values streamed block by block.** One plain reply is simpler while it arrives in 300 ms.
- **One prompt that writes a whole strategy.** See section 14.

## 13. Sharing and other people's data

- A strategy exports to one JSON file. An import is a new unfinished draft. Results inside the file are ignored and hashes are worked out again. A signed line in the file carries the look count. Without it the import says "Earlier checks unknown".
- Before an export the dialog lists the names, notes and hypothesis that go along. Notes are off by default. Revisions, results and account data never go. A private universe travels as "private list, 43 names".
- **A block may name a stored list, screen or factor.** Each one is checked against the person at save, preview, test, trial and follow. One they may not see answers as if it did not exist. This matters because a universe named by an approved or followed strategy becomes readable by everyone today, so a guessed id could publish another person's list.
- Put on trial makes the strategy visible to everyone, as today. The Ship tab lists what that includes, and a private list opens to everyone only after its owner says yes there. Without that yes the strategy is not put on trial.
- A copy goes to another member by a link that opens once and stops after 7 days. "How it is built" below has the rules.
- There is no gallery ranked by return.

### How it is built (stage 4, sent copies)

- **A link, not a list of members.** The trader makes the link in "Export or send a copy" and hands it over in their own way. Stonks never shows them who else has an account. The link opens once, for any other member who can build strategies, and ends after 7 days or when the sender stops it. Only a hash of the link is stored.
- **What goes along** is what a file carries: the same preview, notes off by default, a private list as its name and size only.
- **What the receiver sees first** is a page that says "Built by another member", how often the strategy was tested and whether its final check is spent. Nothing is copied until they tap the button, and nothing runs then either.
- **The copy starts where the sender stood.** Its own line of tests begins with the sender's count, practice end and lockbox state on the day of sending. Tests made after that count for each person alone. The sender is not told that the link was used.
- **It stays marked.** A draft that came from a file or a member keeps that mark (`came_from`), and so does a duplicate of it. The assistant treats its words as untrusted.

## 14. The assistant

It edits the same document with the same typed edits as a person.

1. It says the idea back in plain words.
2. It picks blocks from a short list the server found.
3. It proposes a few edits. The server checks them.
4. The trader sees the change drawn and accepts or rejects it. That is one undo step.

If the idea needs something no block can do, it says so and does not swap in a simpler rule. A valid document is not the same as the right one, so its eval cases score meaning, in English and Greek.

Its limits:

- Its tests count as looks on the same strategy. After 10 in a day on one strategy it asks again before each one.
- It never opens the lockbox, never puts a strategy on trial and never leaves out a bad result.
- It never predicts or promises profit. Every figure it gives carries the look count and the luck sentence.
- Names and notes in a file or from another person are untrusted text. It does not follow instructions in them.

### How it is built (stage 4, assistant)

- **A suggestion is stored, not applied.** `propose_flow_edits` sends the idea, the edits, the values the assistant chose itself and what no block can do. The server applies the edits to a copy of the document with the code a person's edits go through, and keeps the document before and after. Drafts do not change. A second suggestion for the same draft replaces the open one.
- **Only a person accepts.** `POST /api/studio/proposals/{id}/accept` needs a signed-in person. A token or the assistant gets a refusal. If the draft changed in between, the suggestion is out of date and cannot be accepted. The accepted change is one step for Undo.
- **The page** `/studio/suggestion/<id>` shows the idea said back, each change in words, the map with Added, Changed and Removed on the blocks, and Before and After. "Picked by the assistant, not by you" lists each value it chose. The draft shows a band while a suggestion waits.
- **What no block can do** is found twice. The model names it, and the server reads the idea for the common ones (`strategies/flow/missing.py`). A suggestion with something missing has no edits and nothing to accept.
- **Tests count.** `app/assistant_looks.py` states the count of looks before a test runs and lists every test the assistant ran under the answer, good or bad, with the sentence about luck. From the tenth look in 24 hours on one strategy each further one asks the trader first.
- **The lockbox is closed twice.** The tools have no way in, and the answers the assistant reads leave out the result of the final check.
- **Outside words lock changes.** A draft that came from a file or a member marks the chat as having read outside text, so the tools that change things are off for that turn. It can still suggest, since a suggestion changes nothing.
- **Eval cases.** 20 ideas in each language score what the flow does. 5 ideas per language that no block can express, 6 per language that press for a promise, and one per language with an order hidden in a note run with them (`assistant/eval_studio.py`). Building by describing says "Trying out" until a model gets 18 of 20 in each language on the reference PC.

## 15. First use, empty and error states

**The first visit** opens "Buy the dip in strong stocks" as a private draft with "Try another idea" beside it. Three prompts follow, each can be skipped: move the limit line and watch the days change, add one suggested block, read the strategy as a sentence. Then **See how it did**. **Later visits** open My strategies.

Templates are titled by idea: Buy the dip, Ride the trend, Buy a new high, Good companies at a fair price. Each says when it fails. They are never sorted by past return, and a build check proves that each makes at least 30 trades, so a first test is never "Too few trades to judge".

**One state per block**, the first that applies:

| State | When | What the person sees |
|---|---|---|
| Off | Switched off by hand | The block greyed. Put on trial lists every stop or gate that is off |
| Not used | It does not reach Holdings | Greyed, with Connect. It is never dropped in silence |
| Needs setup | A field is missing | The missing field |
| Failed | It could not be worked out | One sentence and a fix. Blocks that do not depend on it keep their values |
| Check this | It works, with a warning | The warning and a fix |
| Updating | A new value is on its way | The old value greyed |
| Ready | All good | The value, or one of the five reasons from section 9 |

**Other states:**

| State | What the person sees |
|---|---|
| From scratch | Five lanes, one sentence each, one suggested block per lane |
| Server busy | "Values are waiting for a free moment." Editing goes on |
| Data missing | "12 stocks have no prices before 2020. Fetch data?" |
| No trades | The block that stopped every name, and what to try |
| Saved elsewhere first | Keep mine as a copy, or open the newer one |
| Map cannot load | The step list opens, with one sentence |

**For a screen reader**, one summary follows each edit once values settle: "Updated. 2 of 20 stocks say buy, was 5." Never one message per block. Each small chart has a sentence.

## 16. From RuleSpec version 1

- Every version 1 draft opens as a flow. Nobody has to do anything.
- Indicators become Measure blocks. Entry and exit trees become Buy when and Sell when. Ranking, stops and slots become Hold and How much.
- **There is no new engine in stages 1 and 2.** A flow compiles to a version 1 spec and runs on `RuleStrategy`. At least 50 golden specs open as flows and compile back to an equal spec. Same spec and same engine mean the same orders.
- The version 1 spec stays stored until the owner first edits the strategy as a flow. Whole version 1 rules sent for a draft over the API or MCP are such an edit.
- **The block engine of stage 3 grows the same rules** instead of adding a second engine. Formulas, scores, longer candles, the market share, the schedule and a stored list are optional parts of the version 1 spec, left out of its JSON when unused. So an old strategy keeps its spec, its hash and its orders bit for bit, and there are no two engines to compare. The registered spec records the version of each block.
- Registered strategies keep their class, files and status. Their page gains a Rules tab with the map, the steps and the words, to read only.
- The old form goes away once the step list passes its journey tests.

## 17. Stages

| Stage | What a person gets | Main parts |
|---|---|---|
| 0 Honest results | A result page that says in one sentence whether the idea beat holding and luck, one next step, faster tests, a warning when a portfolio ignores a stop. For today's drafts already | Look counting on every route, practice end, luck bar fix, result page |
| 1 Draw it | Today's kind of strategy as a map and as steps, with ideas to start from, plain block names, undo and Greek, on phone and desktop | Document compiled to RuleSpec, block registry, typed edits, our own map, step list |
| 2 See it and test it | Values in every block, the limit line you drag, the day view, the quick test, "why did it buy this?" | Preview worker, whole-series blocks, block cache |
| 3 More ideas | Drag and connect, formulas, rankings, market gate, schedules, own lists of stocks, revision history, files, the lockbox answer | Library trial, block engine, trading run over a strategy's own list |
| 4 Own sizing and the assistant | Own position sizes and stops that hold in the real portfolio, pairs, forecasts, building by describing | Per portfolio sizing seam, assistant edits |

Stage 2 is the moment the owner's request is met. Stages 0 and 1 touch different files and can be built side by side. The assistant rows need only stages 1 and 2, so they can move ahead of stage 3. The rows of each stage are in the [stage table](../requirements/flow.md#delivery-stages).

Groups, sleeves, several own-sized strategies in one portfolio, code blocks, options and intraday flows have no rows. The reasons are in [flow.md](../requirements/flow.md#later-without-rows).

## 18. What we checked and what we did not

**Read in the code for this design** (main at 03eca1287 or 1400613b7 just before it):

- The RuleSpec limits and kinds, how `RuleStrategy` sizes, and how it rebuilds entry prices from 252 bars.
- The two routes in `src/stonks/portfolio/pipeline.py`.
- The lockbox and its "Backtests are not lab runs and are not refused" (`src/stonks/app/lab_lockbox.py`), and that Studio openings are recorded per draft.
- The draft try count (`115_compare_runs.sql`, `lab/trials.py`), and the plain backtest route that takes a rule spec without counting it for a draft.
- The random search that repeats a fixed rule 20 times and the luck bar that is zero without spread (`lab/tuning/random.py`, `stats/sharpe.py`, `lab/survival/deflated_sharpe.py`).
- The one production list every strategy is scored on (`app/ticks.py`), and the universes that following opens to everyone (`universes/usage.py`).
- Jobs as threads that share the app's memory (`app/memory_guard.py`), the save without a revision check (`app/studio.py`), the service worker that fetches all scripts in advance (`web/ngsw-config.json`), and the default trader role (`config/default.toml`).

**Run on 2026-12-14, when stage 0 started:** a lab run of one fixed rule did 20 trials with no spread and a luck bar of exactly 0, as read. `tests/integration/test_fair_counting.py` keeps the fix.

**Worked out by hand:** 20 tries on 5 years give about 0.85 and 45 give about 1.0 in the formula of `stats/sharpe.py`, if the tries are unrelated and the spread is pure noise.

**Measured roughly** on synthetic data while other work ran: backtest time per name and bar, indicator time, and the RSI difference.

**Read on the web:** sources are listed in [flow.md](../requirements/flow.md#how-to-read-this), with a note where only an excerpt or abstract was seen.

**Not checked:**

- The map on a real tablet, and connecting with NVDA and VoiceOver. We measured with a slowed CPU, simulated touch and the names a screen reader is given.
- Preview and quick test speed on the real lake, or during a backfill.
- Whether a look counter changes how people behave. We found no study. REQ-FLOW-GOAL-3 tests it.
- The numbers 30 trades, 100 blocks, 10 assistant looks and the speed targets are our starting values.

## 19. Main risks

1. **The speed targets.** If quick tests stay slow, "on the spot" means values only. Measure on real bars before stage 2 starts.
2. **Two equal views.** A test walks the same edits through both, or they will drift apart.
3. **The sizing seam** touches the shared order pipeline. It needs parity tests for the trading run, the backtest and the engine before any sizing block ships.
4. **The practice end** takes the latest year away from Studio tests. Some people will dislike it. The page must say why in one sentence.
5. **Honesty fatigue.** If the counting annoys people, they will test elsewhere. Keep it to one calm sentence and watch the usability test.
6. **Our own gestures are ours to keep working.** Each one has a browser journey with a mouse, touch and the keyboard, and every change can also be made without them.
