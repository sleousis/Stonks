# Vocabulary

One set of words for the whole product. The console, notifications, Telegram, the assistant, the CLI help and the docs use these words and no others. Code identifiers keep their names. Only the words people read change.

## The one rule

**"Live" and "real money" only ever mean real money at a broker.** Nothing that trades on paper is called live, is stamped in brass, or uses a red button.

## Three ladders, three sets of words

Stonks has three separate ladders. Each has its own words, and no word is shared between them.

```mermaid
flowchart LR
  subgraph S[A strategy's status]
    direction LR
    s0[Draft] --> s1[On trial] --> s2[Approved] --> s3[Retired]
  end
  subgraph F[How you follow it]
    direction LR
    f0[Alerts only] --> f1[Paper] --> f2[Approve each trade] --> f3[Automatic]
  end
  subgraph P[Your portfolio's stage]
    direction LR
    p0[Simulated] --> pr[Broker read-only] --> p1[Broker paper or Practice] --> p2[Real money, small] --> p3[Real money, full]
  end
```

| Ladder | API value | Words people see | Meaning |
|---|---|---|---|
| Strategy status | (studio draft) | Draft | Being built. Not tested by the system yet. |
| | `shadow` | On trial | The system paper-tests it on its own test book every run. |
| | `active` | Approved | It passed the approval check. It trades for the people who follow it. |
| | `active`, by override | Approved by override | A member approved it with a written reason although the check did not pass. |
| | `retired` | Retired | It no longer decides. |
| Follow mode | `notify` | Alerts only | You get its signals. Nothing trades. |
| | `paper` | Paper | It trades your paper portfolio. No real money. |
| | `approve` | Approve each trade | Each trade waits for your approval as a ticket. |
| | `auto` | Automatic | Trades go out without asking. |
| Portfolio stage | `sim_paper` | Simulated | Simulated fills only. |
| | `gateway_readonly` | Broker read-only | Connected to the broker to read holdings, cash and prices and to reconcile. No order is sent. |
| | `broker_paper` | Broker paper | The broker's paper account. No real money. |
| | `exchange_practice` | Practice | Only at an exchange with no paper account: Stonks fills orders at the exchange's current prices. No real money. Greek: Εξάσκηση. |
| | `live_small` | Real money, small | Real money with the allocation you set and tight caps. |
| | `live_scale` | Real money, full | Real money at your full allocation. |

Whether a trade uses real money depends only on the **portfolio stage**. The follow mode says who decides (you, or the strategy). The strategy status says whether the strategy is allowed to be followed at all.

## Renamed words

| Old words | New words |
|---|---|
| Live (a strategy status), "It trades live now", "4 live" | Approved, "Approved: it trades for the people who follow it", "4 approved" |
| Go live (promote a strategy) | Approve |
| Back to paper trading (demote) | Back on trial |
| Stop (retire a strategy) | Retire |
| Go live (the admin review page) | Strategy review |
| Paper trading (the page of model books) | Trial results |
| Model book, shadow book, shadow | Test book |
| Tick, run (a daily trading run) | Trading run |
| Subscription, follow | Follow (the noun and the verb) |
| Sleeve | The strategy's part of your portfolio |
| Overview (the admin page), Health | Dashboard, in both the menu and the page title |
| Lists, My lists (the page of your ticker lists) | Watchlists, in both the menu and the page title |
| Users (the admin page) | People, in both the menu and the page title. The button is Add person |
| System settings (in the System menu) | Settings. The System workspace names the scope |
| Order drafts, Drafts (orders the assistant proposed) | Suggested orders, in Approvals |
| Live settings (a broker portfolio's settings page) | Real-money settings |
| Live safeguards | Safeguards |
| Kill switch (in what people read) | Stop trading |
| Go-live check, go-live gate | Approval check |
| Ingest (loading market data) | Data update |
| Live prices, live risk (not real money) | Real-time prices, current risk |
| The path to real money for one portfolio | Going live (the checklist page) |
| Live engine (the intraday engine page) | Intraday engine |
| Studio (in the menu and as the page's title) | Strategy Studio. Build a strategy stays the words of a button that opens it |
| Welcome, first-run guide | Get set up |
| Check order, then a second confirm (manual orders) | Review order, one step |
| Paper days: 4 of 20 | Your paper days: 4 of 20 |
| ok, succeeded, Good (run and check states) | The status words below |

## Code strategy words

| Words people see | Meaning |
|---|---|
| Code strategy | A strategy written in Python in Strategy Studio. |
| Sandbox | Where a code strategy runs: walled off from Stonks, the internet and everyone's data. |
| Stopped: it ran too long | A code strategy step passed its time limit and was stopped. |

## Block words

A strategy drawn in Strategy Studio is made of blocks. The words of each block, in English and Greek, live in its own module in `src/stonks/strategies/flow/blocks/`, and `GET /api/studio/blocks` returns them. Never write a block's name, a setting or an error in the console. A measure has one name: the block, the rule that reads it and the reason of a trade all say the same words (the unit in brackets may be left out). What a strategy buys is a stock in English, never "a name". `tests/unit/flow/test_flow_blocks.py` and `test_studio_words.py` fail on both.

| Words people see | Greek | Meaning |
|---|---|---|
| Block | Μπλοκ | One box of a strategy. Never node. |
| Connection | Σύνδεση | What one block reads from another. Never edge, wire or port. |
| Choose from, Measure, Decide, How much, Holdings | Επιλογή από, Μέτρηση, Απόφαση, Πόσα, Θέσεις | The five columns, in the order a strategy works. |
| Stocks, Prices, Number, Yes or no, Score, Picks, Targets | See the catalogue | The seven things a connection carries. |
| Off, Not used, Needs setup, Failed, Check this, Updating, Ready | Κλειστό, Δεν χρησιμοποιείται, Χρειάζεται ρύθμιση, Απέτυχε, Ελέγξτε το, Ενημερώνεται, Έτοιμο | What a block says about itself. The first that applies is shown. |
| Chosen knowing what happened later | Επιλέχθηκαν γνωρίζοντας τι έγινε αργότερα | Stocks typed by hand. Shown with the block and beside every result. |
| Map | Χάρτης | The blocks left to right through the five columns, from 1100 px wide. Never "graph", "canvas" or "flow". |
| Place | Θέση | One spot on a block that can take the connection being made. Never port, socket or target. |
| Steps | Βήματα | The step list: the blocks top to bottom in the order the strategy works. Never "graph" or "flow". |
| In words | Με λόγια | The strategy read as sentences. For reading: a tap on a sentence opens its block. |
| Edit in steps | Αλλαγές στα βήματα | On a phone the map is for reading, and changes are made in Steps. |
| Decides after the close, trades at the next open | Αποφασίζει μετά το κλείσιμο, συναλλάσσεται στο επόμενο άνοιγμα | When a strategy decides and when it trades, the same in a test and the daily run. |
| Warming up, Not published yet, Stale, Missing, Not a member | See the block values | The five reasons a block has no value for a stock on a day. Never "null" or "N/A". |
| Buy when, Sell when | Αγορά όταν, Πώληση όταν | A rule that feeds Hold's buy or sell. |
| Never sells by its own rule | Δεν πουλά ποτέ με δικό της κανόνα | Said when a strategy has no sell rule and no stop. |
| Undo, Redo | Αναίρεση, Επανάληψη | Takes back the last change to the steps, or does it again. |
| Try another idea | Δοκιμάστε άλλη ιδέα | On the first visit, beside the template it opened. |
| Buy the dip in strong stocks, Ride the trend, Buy a new high, Good companies at a fair price | See the templates | Starting ideas, titled by idea. Never by a past return. |
| Suggestion | Πρόταση | A change the assistant would make to a strategy. Nothing changes until it is accepted. Never "proposal" or "diff". |
| Before, After | Πριν, Μετά | The two sides of a suggestion on the map. |
| Added, Changed, Removed | See the map | What a suggestion does to a block. |
| Picked by the assistant, not by you | See the suggestion | Values the assistant chose because the idea did not say. |
| Built by another member | See the copy | A strategy that came as a copy. The sender is not named. |
| Trying out | See the Studio | Building by describing with a model that has not passed the cases yet. |

The Studio never shows node, edge, port, graph, DAG, schema, lineage or hash, never calls a block value live and never uses Follow for picking a stock. `tests/unit/flow/test_studio_words.py` fails on them.

## Status words

One word per state, on every page.

| State | Word |
|---|---|
| A run or job that finished well | Done |
| A run that finished with some errors | Partly done |
| A run or job that failed | Failed |
| A check that passed | Passed |
| A check that failed | Failed |
| A check with too little data | Not enough data yet |
| A job or run in progress | Running |
| A job or run not started yet | Waiting |
| A job that was stopped | Cancelled |
| A job that had nothing to do | Skipped |

## Job words

A job is work Stonks does in the background: a lab run, a backtest, a data update, a backup, a trading run. See `docs/design/live-progress.md`.

| Words people see | Meaning |
|---|---|
| Jobs: 2 running (top bar) | The jobs you may see that run or wait now. Hidden when nothing runs. Opens a short list. |
| Running jobs | The heading of that list. Each row names the job, what it does now, the percent and the time left. |
| Waiting for a worker | A job that has not started yet. |
| All jobs | Opens the Jobs page. |
| Lab run started, Lab run ended | What a screen reader hears when a job starts or ends. Never the percent. |
| Kept for 30 days | A finished job and its log stay on the Jobs page for 30 days, then are deleted. An old link to it says "This no longer exists". |
| Failed after 4 tries | The end of an alert for a data job that retried on its own (a price update, the calendars) and still failed. Only the last try alerts. |
| Stonks keeps crashing | The alert every admin gets when the app crashed 3 times within an hour and the Windows service restarted it each time. |
| Windows service | How the home PC runs Stonks: it starts with the PC, nobody needs to sign in, and it opens no window. A stop waits for running work (the drain). |

## Backup words

| Words people see | Meaning |
|---|---|
| Backup | The nightly copy of the lake, the state database and the artifacts, on this machine. |
| Backup off the machine | An encrypted copy of the newest backup in a cloud bucket (B2 or R2) or on another disk. Never "cloud sync" or "offsite". |
| Backups off the machine (status page) | The age of the newest copy in the bucket: current, more than a day old, or too old. |
| Restore drill | A practice restore from the bucket into a scratch folder, timed. It never touches the live data. |
| Backup key | The key that encrypts the copies off the machine (`STONKS_BACKUP_KEYS`). Without it they cannot be opened. |
| Where the keys are kept | The place of the backup key, the app's secret keys and the bucket access, and who else can reach them. Never a key. |
| Recovery point (RPO) | How much data a restore may lose: 24 hours. |
| Recovery time (RTO) | How long a restore after a lost machine may take: 4 hours. |

## Roles

The Add person form shows one line per role. Trader is chosen first.

| Role | Line people read |
|---|---|
| Viewer | Viewer: sees everything, changes nothing. |
| Trader | Trader: follows strategies and approves orders on their own portfolios. |
| Admin | Admin: everything, including people and settings. |
| Deputy | Deputy: can stop all trading while you are away, and nothing else. |
| Practice stop | Once a year the deputy stops one paper portfolio with the printed page alone. Never "drill" in the console. |

A viewer reads their line in the account menu, under their name. Traders and admins see only the role word there.

### Real money for one person

A new account is a Trader with paper money at once. Real money is each trader's own responsibility (decision S10). No admin allows it or takes it away.

| Word | Where | Meaning |
|---|---|---|
| Accept the terms and the risk notice | Refusals before a new real-money step | What the person still has to do, next to a confirmed email and an authenticator app. |
| Approved by a member with an override | Strategy page | Somebody approved it without a passing check, with a written reason. |

## Account security words

| Words people see | Where | Meaning |
|---|---|---|
| Signed-in devices | Profile, Security | The browsers signed in to your account, the most recently used first. |
| This device | Signed-in devices | The browser you are using now. |
| Last used 5 min ago | Signed-in devices | When that browser last reached Stonks. |
| This computer, Tailscale, Home network, Internet | Signed-in devices, alerts | The network a sign-in came from, read from its address. |
| Sign out | Signed-in devices, one row | Signs that one browser out. |
| Sign out everywhere else | Signed-in devices | Signs out every browser but this one. |
| New sign-in to your account | Alert | A browser and network not seen on your account in 90 days signed in. |
| Sign-in after failed tries | Alert | A sign-in came after wrong passwords or codes. |
| Not you? Sign out everywhere else and change your password. | Every security alert | What to do next. |
| Audit log | System menu, admins | Every recorded action: who did what to which object, and when. |
| Export CSV | Audit log | The rows the filters show, as a spreadsheet file. |

## Today and Approvals words

| Words people see | Meaning |
|---|---|
| Waiting for you | Orders that wait for your approval: strategy tickets and suggested orders. |
| Approve all N | Opens one ticket for every order of a trading run, with the PAPER or LIVE stamp. |
| Last trading run, Next trading run | The trading run that finished last and the one that starts next. |
| Get set up: 2 of 3 done | The setup steps, folded to one line once you have a portfolio and a follow. |

## Halt words

| Words people see | Meaning |
|---|---|
| Trading stopped (red rail) | A halt covers the portfolio picked in the rail: that portfolio, all its owner's portfolios, or every portfolio. |
| 1 other portfolio stopped, 2 other portfolios stopped | A neutral chip for halts on portfolios other than the picked one. The rail stays calm. |
| N orders waiting for your approval are held and come back when you resume. | What Stop trading does to suggested orders in its scope. They cannot be approved and do not expire while trading is stopped. |
| Held while trading is stopped. It comes back when you resume. | The line on a suggested order Stop trading holds. Approve is off until trading resumes. |
| Trading stopped in Telegram, on the server (the CLI), with an API token, by the assistant, by Stonks | The red rail's title when Stop trading was turned on outside the console. The console itself adds nothing. |
| Cancelling…, Cancel sent, Cancelled, Filled before the cancel, Not cancelled | What came of one broker order Stop trading set out to cancel. Not cancelled always says the next step. |
| Trading resumed, Halt cleared, Buying resumed (messages) | A halt ended. Buying resumed is the one that ended by itself, once the health checks passed. Never sent while another halt still holds the same orders. |
| Daily loss limit (halt kind `day_loss`) | A portfolio lost more than 3% since the last run: no new buys for the rest of that day. |
| Resume trading (paper) | Ends a Stop trading that covers paper only. A reason is enough: no typed words, no fresh code. |
| Resume trading (LIVE) | Ends a Stop trading over real money. The reason, the typed words RESUME TRADING and a fresh code. |
| Clear the halt (LIVE) | Ends a breaker, drift or runaway halt over real money. The reason and a fresh code. |
| Stop this strategy | Stops one strategy in your own portfolios. It opens nothing new there; its exits and the positions it holds go on. |
| Stopped strategies | The list of your strategy stops, each with Resume. |
| Controls review | The quarterly check of every risk limit, the halts that tripped and the Stop trading drill, signed off by an admin. Nothing blocks while it waits. |
| Stop trading drill | A Stop trading run on scratch state with a simulated broker, to prove it works. |

## Time and session words

| Words people see | Meaning |
|---|---|
| Opens 15:30, Closes 22:00, Run 22:45 | Market and run times, always in your own time zone (Profile, Display). |
| Exchange time: 09:30 New York | The tooltip on a market time: the same moment in the exchange's own zone. |
| Still there? | The warning 2 minutes before an idle sign-out. |
| Stay signed in | Its one action. Keeps the session and what you typed. |
| You were signed out after a long time without activity. Sign in to carry on. | The sign-in page's line after an idle sign-out. |

## Lab words

| Words people see | Meaning |
|---|---|
| Hypothesis | What edge a strategy exploits and who pays for it, written before the run. A run that registers a strategy and every sweep need one of at least 20 characters. |
| What could go wrong | The premortem: how the strategy is expected to fail. Needed with the hypothesis. |
| Lockbox | The last 12 months before today, kept back from every lab run and sweep so a final check sees data nobody tuned on. Only an admin opens it, with a reason. |
| Practice window, practice end | The months every test of a Studio strategy may read, and their last day. It is fixed when the strategy is made, a year before that day, and only moves forward, by hand. |
| Check | One new result seen for a strategy. "This strategy was checked 3 times so far." The same test again adds none. |
| Luck check | A rule strategy's Sharpe beside the best one that as many rules with no skill would show on as many days. Said in words, never as a chance in percent. |
| Too few trades to judge | Under 30 finished trades or under a year. It stands in place of the yearly return, the Sharpe and the win rate. |
| Holding the same stocks | Equal parts of the tested stocks, bought on the first day and kept. Never "equal-weight universe" on a rule strategy's result. |
| More figures | The fold under a rule strategy's result with the Sharpe and everything else. |
| Already looked at these months | An earlier test read past the practice end, so those months are not new for the final check. |
| Not needed | A robustness test that has nothing to judge, such as the overfitting tests for a strategy with one setting. Neither passed nor failed. |
| Open the lockbox | The admin's action on a lab run: the run may read the lockbox, and the reason is recorded. |
| Lab jobs at once | The fairness cap: each person runs at most 2 lab jobs and queues at most 10 more. Admins are exempt. |
| Stalled | A lab run whose progress has not moved for 30 minutes. Its owner and the admins get one alert. Nothing stops it. |
| Counts as a trial | A signal IC run or a factor tear sheet is recorded in the trial ledger, because looking and then tuning is a search too. |
| Review due | An approved strategy past its next review date (90 days after approval or its last review with real money, 180 on paper, 365 when nobody follows it). Admins get one alert. Trading goes on. |
| Mark reviewed | The action of the strategy's author or an admin that records a review and sets the next review date. |

## Error titles

An error says what happened and what to do. The title comes from the status, never from the server, and no HTTP status name, field name or id (`sub_`, `pf_`, `tk_`, hex strings) shows.

| Status | Title |
|---|---|
| 400, 422 | Check what you entered |
| 401 | Sign in again |
| 403 | You do not have access to this |
| 403, the code prompt closed | This needs a code from your authenticator app |
| 404 | This no longer exists |
| 409 | This was not done |
| 413 | This is too large |
| 429 | Too many tries |
| 503 | Stonks is busy. Try again in a minute |
| Other 5xx | Something went wrong on the server. Try again |
| No connection | Cannot reach Stonks |

A field error uses the field's words: "Fill in Start date." or "Start date: must be before End date."

## Failure messages

The message under the title always ends with what the person can do (`core/http/next-step.ts`). When the server's sentence already says it, it stays as it is. Otherwise the console adds one step, from the problem's code first and its status second.

| Failure | The step |
|---|---|
| 400, 422 without a named field | Check the form and try again. |
| 401 | Sign in again. |
| 403 | Ask an admin if you need it. |
| 404, 410 | Reload the page to see what is there now. |
| 409 | Reload the page to see where it stands, then try again. |
| 429, 503 | Wait a moment, then try again. With the wait when the server names one: "Wait 5 minutes, then try again." |
| Other 5xx | Try again. If it keeps happening, tell your admin. |
| A refused order | Change the order and check it again. |
| Real money not unlocked | Finish the open steps in Going live, then try again. |
| Too many sign-in tries | Too many tries. Wait 14 minutes, then try again. The same for every email, known or not. |

A code such as `order_refused` never shows on its own: its meaning and its step do.

A sentence written in a page follows the same rule: "Could not save the list. Try again." A short title without a full stop ("Could not load orders") needs none, because the message and Try again sit under it. `web/scripts/check-next-step.mjs` checks this in `npm run lint`.

A form that could not be saved keeps what was typed, marks the failing fields and puts the cursor in the first one (`core/forms/form-focus.service.ts`).

## Stamps

Every portfolio carries one stamp next to its name.

| Stamp | Meaning |
|---|---|
| PAPER | Pretend money, filled inside Stonks. |
| BROKER PAPER | The broker's paper account. No real money. |
| LIVE (brass) | Real money at a broker, at a Real money stage. |
| READ ONLY (grey) | A real account Stonks only reads, such as a DEGIRO account from CSV files. Stonks never trades it. |

## Money and alert words

The money pages and alerts use these words. Each has a glossary entry.

| Words people see | Meaning |
|---|---|
| Gross exposure | Long plus short positions as a share of value. |
| Net exposure | Long minus short positions as a share of value. |
| The strategy's part | The part of a portfolio one strategy holds (was "sleeve"). |
| Your limit | A risk limit you set that is stricter than the system's. |
| Year total | A year's months compounded, in the monthly returns (never a second "Year"). |
| Base currency | The currency a portfolio is valued in. |
| Lot, Oldest first (FIFO), Specific lots, Cost basis, Wash sale, Long term | Tax lot words. |
| Cash flow, Deposit, Withdrawal, Net deposits | Money put in or taken out. Never profit. |
| Currency conversion | Money changed into the currency a buy trades in, just before the buy (a EUR account buying a US stock). The ticket shows its amount and estimated cost. |
| Price alert | A rule on a ticker's daily close. |
| Alert settings | The one page for what reaches you, where and when. |
| Quiet hours | Hours when alerts wait for a morning summary. Only halts, rejected orders, drift and failures on a real-money portfolio come through. |
| Fill alert | "Order filled" on a real-money portfolio. Paper fills never alert; they show in the daily summary. |
| Briefing | The assistant's morning note. Its own alert kind, apart from system alerts. |
| Task | A question the assistant asks for you on a schedule. A Job is work the server does. |
| Once, Every time | How often a price alert fires. Once (the default) turns the alert off after it fires. Every time waits a cooldown between firings. |
| Ends on | The date after which a price alert stops checking. |
| Clear feed | Hide every alert in your feed. Stonks keeps its own copy for the audit trail. |
| Signing secret | The key Stonks signs each webhook with, so the receiver can prove it came from Stonks. Shown once. |
| Costs and fees, about | The ticket line with the cost model's estimate for the order: the spread and market impact plus commissions and fees. On every order ticket, paper included. |
| Cyprus, Domiciled, Non-domiciled | Where you file tax (`cy`) and whether you are domiciled in Cyprus for the Defence contribution. |
| Defence contribution | Cyprus Special Defence Contribution on dividends of a domiciled person, at the rate of the dividend's year. |
| Real money, Paper (in admin totals) | The two sums admin totals show, each book converted to EUR. Never added together. |
| Real money since (a day) | The day a portfolio moved to real money: its profit, loss and returns count from then. |
| Earlier results | A portfolio's paper history before real money, kept readable and labelled Paper. |
| Day note | One note per trading day: the plan before the session and the review after it. |
| Screenshots | Up to 3 chart images kept with a trade's review, seen only by you. |
| Live caps | The real-money limits: 5,000 per order, 25,000 a day and a price within 5% (the price band), in the portfolio currency. |
| Large order check | An order above 10% of the portfolio or 5 times your usual order: you type its amount to place it (was "fat-finger check"). |
| Stop point | The loss since approval at which a strategy counts as broken (was "quit threshold"). |
| Auto-demote | Passing the stop point moves the strategy back to On trial by itself. |
| A strategy you follow stopped | The question a retired strategy leaves its followers. The answers are "Sell at the next run" and "Keep them". Nothing is sold before an answer. |
| Regular investing, Plan | A set amount into one of your portfolios every week, month or quarter. |
| Remind me, Ask me first, Automatic (a plan) | What happens on a plan's date: you get a list and buy yourself, Stonks waits for your yes, or it buys by itself. |
| Carried | Money of a plan's date that bought nothing and waits for the next date. |
| Not bought for now | Tickers a plan stopped buying, with the reason. Their money is kept, and nothing replaces them. |
| The mix has drifted | A ticker is further from its share of the plan than the band you set. Stonks suggests a full rebalance and never does it for you. |
| A change waits for you | A change to a plan that the assistant, MCP or an API token drafted. It does nothing until you make it. |
| What moves together | The Insights page on which holdings rise and fall alike. Never "correlation matrix". |
| Share of the risk | A holding's part of the portfolio's ups and downs, always beside its Share of the money. Never "risk contribution". |
| Independent bets | How many equal, unrelated holdings would spread risk as well. |
| Very alike, Alike, Somewhat alike, Hardly alike, Opposite ways | How two names move, from 0.8, 0.6, 0.3 and -0.2 up, and below that. The figure always stands beside the word. |
| Act like one | Names that are 0.6 alike or more on average. |
| Swing in a year | How far the value moves up or down in a usual year (volatility). |
| No figure for these | Names left out for lack of history, each with its reason. Never a zero. |
| Try a basket | Compare the portfolio with and without a purchase. It never orders. |

## Assistant words

The assistant chat uses these words. Each has a glossary entry under "The assistant".

| Words people see | Meaning |
|---|---|
| Skill | Saved instructions the assistant follows in one chat. Picked with / or the Skill chip. |
| Built-in skill | A skill that ships with Stonks. Read only; Copy to my skills makes an editable copy. |
| Thinking | The model works through a question before it answers. A per-chat switch when the model can. |
| Queued | A message sent while an answer runs. It goes when that answer ends. Only in the chat; research jobs say Waiting. |
| Version | An earlier answer kept when you edit a message or ask again ("Version 2 of 3"). |
| Research only | The assistant can read and research but cannot suggest orders now. |
| Context | How much of the model's memory a chat fills, shown as "Context 62%". |
| Not run | A step the assistant planned but did not run. |
| Soak period | The first weeks of the chat, when it suggests orders for paper portfolios only. An admin ends it with a reason. |
| Suggested order | An order the assistant proposed. It waits in Approvals; only you approve it, with your code. Never "placed by the assistant". |

The assistant never "trades", "buys" or "places". It suggests, and you approve.

## Stop buttons

- **Kill switch:** "Stop trading". One pattern everywhere: a sheet that defaults to the portfolio on screen, shows a ticket and needs a reason.
- **Retire a strategy:** "Retire", as a quiet button, never red, never next to the kill switch.
- **Stop one strategy in your portfolios:** "Stop this strategy", red, on the Halts page. Retire stays the admin's way to stop it for everyone.

## Typed words

What a person types to confirm an action with a big effect. Always in capitals.

| Typed words | Where |
|---|---|
| RESUME TRADING | Resuming Stop trading over real money. |
| RUN LIVE JOB | Run now on a job that sends real-money orders (the trading run, live submit, live stops, algo slices, live options), with a reason. |
| LOOSEN THE BREAKER | Saving a circuit breaker limit that allows more loss, or a shorter cooldown. Every admin gets an alert. |

The risk limits switch has no typed words in the console: only the config file or the shell turns the limits off. The console can only turn them back on.

## Data rules words

| Word | Meaning |
|---|---|
| Quarantined bar | A bar the ingest checks kept out of the data. Only an admin can release it, with a reason. |
| Release | An admin puts a quarantined bar into the data after checking it. Always audited. |
| Bar revision | A stored bar a later ingest changed. Stonks keeps the old values with when it saw the change. |
| Publication lag | Days after its period ends that a macro number becomes public. Each series has a default. |
| Delisting reason | Why a name stopped trading: merger, bankruptcy or other. A backtest settles the holding by it. |
| Retention | How long Stonks keeps a kind of record before the daily job removes it. |
| Dormant account | An account with no sign-in for 24 months. It gets a warning, then is deleted 30 days later. |
## Sign-in words

| Words people see | Meaning |
|---|---|
| Code, Code from your authenticator app | The six-digit code (TOTP). Never "OTP" or "token". |
| Recovery code | A one-time code for a lost phone. |
| Passkey, Use passkey or fingerprint | The phone's fingerprint or face, or a security key, as the second factor (WebAuthn). Never "WebAuthn" or "FIDO" on screen. |
| Confirm it is you | The step-up prompt before a sensitive change. |

## Where to add a word

Add a new term here first, then in the console glossary (`web/src/app/core/help/`), then in the page. A term that is not here does not ship.

## Intraday and options words

| Words people see | Meaning |
|---|---|
| Engine book | A portfolio, or its tickers, traded by the intraday engine during the day. |
| Delayed data | The label on an engine book that runs on quotes about 15 minutes old. Paper only: a real-money engine book refuses delayed quotes. |
| Stop this engine book | The Stop trading button on an engine book. It stops the whole portfolio, the daily trading run included, until someone resumes trading. |
| The engine's tickers | The tickers an engine book owns when it shares a portfolio with the daily trading run. The daily run never trades them. |
| Paused by the exchange | A ticker the exchange halted (a limit up limit down pause or a regulatory halt). It gets no orders until it trades again. |
| Real-time prices on | The admin switch for real-time prices. Off, intraday trading stops too. |
| Intraday trading on | The admin switch for everyone's intraday portfolios. |
| Trade during the day | Put an intraday strategy on one of your own paper portfolios. |
| The replay | After the close the day's prices go through the same strategy again. It says whether the engine decided the same. |
| Day trading rule | What the broker applies to day trades on a margin account: the old 25,000 USD rule, the new intraday margin rule or none. |
| Real-money options on | The admin switch for option orders with real money. Changing it needs a fresh second factor and a reason. |
| Option chain snapshot | The job that keeps each day's option prices for what people hold or watch. |
| GPU, CPU | Where a forecasting model runs. The assistant has the GPU first. |

## Research words

| Old words | New words |
|---|---|
| Survival tests | Robustness tests (24, each named in plain words with what it guards against) |
| Go-live suite (the `promotion` preset) | Full suite |
| Verdict (of a lab run) | Held up or Did not hold up |
| A trial that ran, a trial that broke | Done, Error (a trial is one setting the search tried, never a test) |
| Start paper trading if it passes | Put it on trial if it passes |
| Strategy class, parameters | Strategy, settings |
| Waiting for a worker, Queued | Waiting |
| Trial ledger | Lab history |
| Signal IC | Signal check |
| Shuffles | Number of reshuffles |
| Max p-value | Chance it is luck, at most |
| Default (PSR) | Default: probability the Sharpe ratio is real |
| A crashed job's error text | "The test stopped because of a problem on our side." The raw error stays under Details for admins. |

## Greek words

The console speaks English and Greek (owner decision QUAL10, REQ-QUAL-I18N-9). These are the Greek words for the terms above. Every page uses them and no others. The full catalogue is `web/src/app/core/i18n/el.json`, keyed by the English text.

| English | Greek |
|---|---|
| Draft, On trial, Approved, Retired | Πρόχειρο, Σε δοκιμή, Εγκεκριμένη, Αποσυρμένη |
| Alerts only, Paper, Approve each trade, Automatic | Μόνο ειδοποιήσεις, Εικονικά, Έγκριση κάθε συναλλαγής, Αυτόματα |
| Check, checks so far | Έλεγχος, έλεγχοι ως τώρα |
| Luck check | Έλεγχος τύχης |
| Too few trades to judge | Πολύ λίγες συναλλαγές για να κριθεί |
| Holding the same stocks | Διακράτηση των ίδιων μετοχών |
| More figures | Περισσότερα νούμερα |
| Keep mine as a copy, Open the newer one | Κράτηση των δικών μου ως αντίγραφο, Άνοιγμα του νεότερου |
| Put on trial, Approve, Back on trial, Retire | Θέση σε δοκιμή, Έγκριση, Πίσω σε δοκιμή, Απόσυρση |
| Paper portfolio | Εικονικό χαρτοφυλάκιο |
| Real money, live portfolio | Πραγματικά χρήματα, χαρτοφυλάκιο με πραγματικά χρήματα |
| Going live (the checklist page) | Προς πραγματικά χρήματα |
| Trading run | Κύκλος συναλλαγών |
| Test book | Δοκιμαστικό βιβλίο |
| Ticket | Δελτίο |
| Follow (a strategy) | Ακολουθώ |
| Orders, Journal, Calendar, Watchlists | Εντολές, Ημερολόγιο, Ατζέντα, Λίστες παρακολούθησης |
| Done, Partly done, Failed, Running, Waiting | Ολοκληρώθηκε, Μερικώς, Απέτυχε, Εκτελείται, Σε αναμονή |
| Viewer, Trader, Admin | Θεατής, Επενδυτής, Διαχειριστής |
| PAPER, LIVE, READ ONLY, BROKER PAPER (stamps) | ΕΙΚΟΝΙΚΑ, ΠΡΑΓΜΑΤΙΚΑ, ΜΟΝΟ ΑΝΑΓΝΩΣΗ, ΕΙΚΟΝΙΚΑ ΧΡΗΜΑΤΙΣΤΗ |
| Broker | Χρηματιστής (never μεσίτης) |
| Halt, Clear halt | Παύση, Άρση παύσης |
| Stop trading | Διακοπή συναλλαγών |
| Dry run | Δοκιμαστική εκτέλεση |
| Backtest, Lab run | Ιστορική δοκιμή, Εκτέλεση εργαστηρίου |
| Task (the assistant's) | Προγραμματισμένη ερώτηση |
| Sweep, trial (one setting tried) | Σάρωση, παραλλαγή |
| Robustness tests | Έλεγχοι αντοχής |
| Fill | Εκτέλεση |
| Drawdown | Πτώση από την κορυφή |
| Benchmark | Δείκτης αναφοράς |
| Tear sheet | Συνοπτική αναφορά |
| Factor, Screen, Universe | Παράγοντας, Φίλτρο, Σύμπαν |
| Ranking, Version, Rank test, Who comes first | Κατάταξη, Έκδοση, Δοκιμή κατάταξης, Ποιες έρχονται πρώτες |
| Ticker | Σύμβολο |
| Option (the contract) | Δικαίωμα |
| Lot, Cost basis | Παρτίδα, Κόστος κτήσης |
| What moves together, Alike | Τι κινείται μαζί, Μοιάζουν |
| Share of the risk, Share of the money | Μερίδιο του κινδύνου, Μερίδιο των χρημάτων |
| Independent bets | Ανεξάρτητα στοιχήματα |
| Rebalance | Αναπροσαρμογή |
| Slippage, Margin, Short sale | Ολίσθηση, Περιθώριο, Ανοιχτή πώληση |
| Playbook | Σενάριο |
| Scheduler | Προγραμματιστής |
| Assistant, Chat, Skill | Βοηθός, Συνομιλία, Δεξιότητα |
| Authenticator app, Recovery code | Εφαρμογή ταυτοποίησης, Κωδικός ανάκτησης |
| Passkey, fingerprint, security key | Κλειδί πρόσβασης, δακτυλικό αποτύπωμα, κλειδί ασφαλείας |
| Market open, Market closed, Pre-market, After hours | Αγορά ανοιχτή, Αγορά κλειστή, Προσυνεδρίαση, Μετά το κλείσιμο |

Rules for Greek text:

- Speak to people with the polite plural (εσείς: "Επιλέξτε", "σας"), never the singular.
- A text that is not marked for the catalogue fails `npm run lint` (`scripts/check-i18n.mjs`, REQ-QUAL-I18N-6). Code words such as Sharpe, CAGR and exchange codes sit in its allowlist.

- "Live" stays real money only. Paper is always Εικονικά, never "ζωντανά".
- Weekday and month names follow the console language, never the browser. Digits, separators and currency follow the region format the person picked.
- Tickers, product names (Stonks, Telegram) and the typed words stay in English.

## MCP words

| Words people see | Meaning |
|---|---|
| Remote MCP | The MCP tools reached over the tailnet from a phone or laptop (`stonks mcp --remote`), never from the internet. |
| Sign in with a personal API token | How a person connects a remote MCP client: they paste one of their own `stk_` tokens, so the tools act as them. |
| Prompt (MCP) | A ready-made request for a common flow (Morning check, Why did it trade?, Compare strategies) that uses only read tools. |
| Showing N of M rows | The note on a tool result cut at 50 rows or 64 KB, with the offset that fetches the rest. |

## Calendar, universe and ticker page words

| Thing | Words people see |
|---|---|
| The iCalendar feed URL behind a token | Feed URL. Buttons: Make a feed URL, Make a new URL, Stop the URL |
| Subscribing to it in Google | Add to Google Calendar |
| The Google Calendar API push | Push to Google Calendar. Buttons: Connect Google Calendar, Push now, Disconnect |
| A universe's visibility switch | Shared with everyone (on), private (off). Others see "Shared with you, read only" |
| The universe `[production].universe` names | The universe the daily trading run trades (never "production universe" or "tick") |
| The facts next to a chart | About TICKER (the instrument page) |
| A forecaster's quantile bands | Forecast fan, always stamped Research only |
| The currency a screen compares money in | "Prices, dollar volume and market cap in EUR" |
