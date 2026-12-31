# Vibe-Trading: what to adopt, port or build better

Checked on 2026-12-24. This page compares Stonks (main at `90ed7256d`) with [HKUDS/Vibe-Trading](https://github.com/HKUDS/Vibe-Trading) (commit `47e1b89f3`, version 0.1.21, MIT). Their code was read as text and never run. A claim from their README counts only where we found the code that does it. File paths below are theirs in the column about them and ours in the column about us. It uses the decision words of [open-source-adopt-or-build.md](open-source-adopt-or-build.md).

## The answer

Vibe-Trading is an AI research agent for traders, with a chat, a multi-agent "Desk" that writes reports, a backtester, 478 factor files, 86 skills, 20 broker connectors and 16 chat adapters. **We should not adopt it whole**, because it would bring a second backtest engine, a second order path and a second store beside our point-in-time lake, and those are the parts that make a Stonks result trustworthy.

It is really ahead of us in five places. Its reports tie each figure to a named source field, while our chat check only asks whether a number appears somewhere in the results. Its assistant can read company accounts and filings, takes on repeated tasks and reports back when work ends. It explains why a portfolio's value moved, it charges market taxes in backtests, and it turns a set of factors into a tested strategy in a few steps.

We are ahead on history as it was known, on validation, on real order handling, on account rules and on running with a local model only. The study also found seven faults in our own code, listed below, and those come first. So the first things to do are to correct share volume around splits, let skills bring the tools they need, make a long turn end with an answer, charge the fees and taxes a trader will really pay, and tie every figure in an answer to its ticker and measure. Almost everything else worth having is an idea to rebuild on seams we already have, and only three small pieces of their code are worth porting.

## Side by side

| Area | Ahead | Why, in one line |
|---|---|---|
| Figures in reports | Vibe-Trading | A Desk report binds a figure to an evidence id and a field. Ours matches the number only. |
| Figures in ordinary chat | Stonks | We check every number. Their chat checks the cells of five fixed table layouts. |
| Assistant reach (accounts, filings, tasks) | Vibe-Trading | Ours cannot read stored statements, insiders or holders, and has no tasks of a person's own. |
| Assistant safety and local use | Stonks | It only drafts orders, and it plans for a small local model's window. |
| Factor library and use | Vibe-Trading | More factors, a bench on a page, and a path from factors to a paper strategy. |
| Factor evidence | Stonks | Dated index members, robust errors, a count of every test, a holdout. |
| Backtest costs by country | Vibe-Trading | UK, Hong Kong and US charges are in the engine. |
| Backtest honesty | Stonks | 15 promotion tests and a trial ledger. Their validation block is optional. |
| Look-ahead check | Vibe-Trading | They cut the data at each decision on every Python strategy run. Ours is optional. |
| Data history | Stonks | Every revised value keeps the time we first saw it. |
| Data labels | Vibe-Trading | Each price series states its adjustment, currency and volume unit. |
| Broker count | Vibe-Trading | 20 connectors against our three order routes. |
| Real order handling | Stonks | Unknown order states, stops held at IBKR, a kill switch with a second sweep, five live stages. |
| Why the value moved | Vibe-Trading | Price, currency and holdings effects that add up. Ours shows costs only. |
| Options research | Stonks | Stored quotes and American pricing. They are ahead on free strategy legs and price views. |
| Chart work | Vibe-Trading | Pick a period and ask about it, and more indicators. |
| Tests and release gates | Stonks | Enforced coverage and types, plus property, fault and mutation tests. |

## Where they are ahead

Effort is in working days for one person, tests included, as on the other page. The decisions are:

- **Adopt library**, **Port code**, **Rebuild idea** and **Skip**, as on the other page.
- **Fix ours:** the study found a fault in Stonks, and their way of working shows the better rule.
- **Raise:** a requirement row already exists and should be built sooner.

"New row" means no requirement row exists yet. None is added by this page.

### The top 15

The writer checked each of these again in both code bases. Order is by value to a person trading their own money, then cost and risk. Licence is "idea" when no code is taken, so no notice is needed.

| # | Feature | What they do | What we have | Decision | Seam | Effort | Risk | Licence | Requirement |
|---|---|---|---|---|---|---|---|---|---|
| 1 | Figures tied to a source, ticker and measure | A Desk report cites an evidence id and a field path, and code checks it (`agent/src/desk/lead.py:68`, `agent/src/desk/markdown.py:790`). Ordinary chat checks only five table layouts (`agent/src/product/price_check.py:13`). A second gate blocks a tool call for a ticker nobody resolved (`agent/src/product/identity/ledger.py:217`). | Every number in an answer is checked, but only by value (`src/stonks/assistant/chat_grounding.py:178`, `:647`). In our run, two swapped P/E ratios, a P/E written as a price and a loss written as a gain all passed. Only `draft_order` needs a resolved ticker (`src/stonks/assistant/chat_loop.py:1254`). | Rebuild idea | `chat_grounding.py`, tool results | 7 to 9 | Medium. Too strict a check marks true figures as unverified. | Idea | CHAT-GRND-1, CHAT-GRND-2, CHAT-SAFE-4 |
| 2 | One price series, one basis | Each source states its adjustment and volume unit, and a stored series refuses rows on another basis (`agent/backtest/loaders/registry.py:264`, `agent/src/data_gateway/history_router.py:200`). | EODHD sends the close as traded but the volume already adjusted for splits, and we store both as sent (`src/stonks/ingest/sources/eodhd.py:551`). On the four splits we checked, close times volume is too high by the split ratio before the split. It feeds liquidity rules, screens and factors. | Fix ours, then rebuild idea | `DataSource`, a basis column on `bars` | 4 to 6 | Medium. Stored history must be corrected once, with a backup. | Idea | New row, serves P13 |
| 3 | A skill brings its tools | Loading a skill also shows the model the tools that skill names (`agent/src/product/tool_loading.py:146`). | Our skills name tools, but the turn may not offer them. `news-digest` names a tool that does not exist. `find_tools` finds nothing for "fees" or "dividend" (`src/stonks/assistant/catalog.py:606`, `:1105`). | Fix ours | `catalog.turn_tools`, `builtin_skills/` | 1 to 2 | Low | Idea | CHAT-SKILL-11 |
| 4 | A long turn ends with an answer, and finished work reports back | The Desk keeps tokens aside for its report (`agent/src/desk/lead.yaml:15`). A finished background job starts a short turn with no tools (`agent/src/session/service.py:742`). Ordinary chat can still end with no answer. | A turn that meets its deadline ends in an error with no summary (`src/stonks/assistant/chat_loop.py:680`). `wait_for_job` waits up to 120 s, but the assistant stops each tool after 30 s (`src/stonks/mcp/tools/jobs.py:582`, `config/default.toml:1138`). No notice when a long lab run ends. | Rebuild idea, raise | `chat_loop.py`, `notify/` | 3 to 5 | Low | Idea | CHAT-FAIL-1, [REQ-LAB-PROG-11](../requirements/lab.md) |
| 5 | Costs of the country and the broker | UK stamp duty, Hong Kong charges and US fees are in the engine (`agent/backtest/engines/global_equity.py:115`, `:246`). It leaves exemptions to the user. | We planned market taxes ([live-trading.md](live-trading.md)) and never built them. A London book that turns over once a month misses about 6% a year. The IBKR fee choice in the backtest form is dropped before it is sent (`web/src/app/pages/lab/lab-requests.ts:392`). | Fix ours, then rebuild idea | A market tax registry beside `COMMISSIONS` in `src/stonks/backtest/commissions.py` | 4 to 7 | Low. Rates need a date and a source. | Idea | New row |
| 6 | Company accounts the assistant can read | One tool returns statements, for US companies from the SEC (`agent/mcp_server.py:2481`, `agent/src/tools/financial_statements_tool.py:1`). | The lake holds statements with the time they were known, and insiders, analysts and top holders. No route or tool returns them, and nothing reads the holders table (`src/stonks/store/lake.py:3376`). | Rebuild idea | New read tools over the `_versions` tables, a block on the instrument page | 4 to 6 | Low | Idea | New row, near [REQ-UNIV-MKT-9](../requirements/univ.md) |
| 7 | Stops at eToro | A stop on an open position can be changed through eToro's official API, on demo accounts only (`agent/src/trading/connectors/etoro/trading.py:260`). | Our going-live check accepts "protective stops are on" for any broker (`src/stonks/production/live/gates.py:810`), while our eToro broker refuses every stop order (`src/stonks/execution/brokers/etoro/broker.py:685`). eToro trading is off by default. | Fix ours, then rebuild idea | `gates.py`, `MarketOrdersOnly` in `execution/brokers/base.py`, the `Broker` stop methods | 7 to 10 (1 for the check) | High. Real money. | Idea | [REQ-EXEC-DOWN-1, REQ-EXEC-DOWN-2](../requirements/exec.md) |
| 8 | Look-ahead check on every run | A daily Python strategy sees only the data up to each decision, and each decision is made twice to catch random results (`agent/backtest/engines/base.py:1160`, `agent/backtest/signal_timing.py:39`). | We have the check as a survival test, but no preset runs it (`src/stonks/lab/survival/registry.py:64`). | Raise | `SUITE_PRESETS`, `lab/survival/lookahead.py` | 1 to 2 | Low. Adds run time, so sample the days. | Idea | [REQ-LAB-SURV-18](../requirements/lab.md) |
| 9 | Assistant tests on a real model | A verifier scores saved runs of real models, with 20 finance tasks (`agent/evals/harness/README.md`). | We have 48 cases. The stored baseline holds only runs of a fake model, the newest on 15 cases (`src/stonks/assistant/eval_baseline.json`). So we cannot say how good the default model is. | Raise | `assistant/evals.py`, `eval_baseline.json` | 1 to 2, plus graphics card time | Low | Idea | CHAT-OBS-6 to CHAT-OBS-9 |
| 10 | Why the value changed | Two snapshots are split into price, currency, holdings and cash effects, with what is left over shown (`agent/src/portfolio/changes.py:255`, `:516`). | We split off fees, financing and slippage only (`src/stonks/production/pnl_costs.py:43`). | Rebuild idea | `production/pnl_costs.py`, the overview page | 6 to 8 | Medium. The parts must add up. | Idea | New row, near [REQ-PORT-PNL-15](../requirements/port.md) |
| 11 | Risk share per holding and a basket check | One tool gives volatility share, correlation and tail loss for any list of tickers and weights (`agent/src/tools/portfolio_risk_tool.py:60`, `agent/backtest/risk_xray.py:272`). | `risk_contributions` exists and nothing calls it (`src/stonks/portfolio/diversification.py:28`). | Rebuild idea | `portfolio/diversification.py`, a route and a tool | 3 to 4 | Low | Idea | New row, serves P33 |
| 12 | From factors to a paper strategy | A person picks up to 32 factors, weights and a top count and gets a tested strategy (`agent/src/factors/strategy_run.py:27`, `agent/src/api/alpha_routes.py:578`). The factor bench runs from a page. | Rankings can be saved but not used by id in a strategy. The bench runs from the command line only. P/E, yield and margins are screen metrics, not factors (`src/stonks/screener/metrics/fundamentals.py:45`). A big universe is told it needs a job, and no job exists (`src/stonks/app/ranking.py:199`). | Raise, rebuild idea | `factors/registry.py`, `ScreenMetric` as `Factor`, a bench job | 12 to 19 | Medium | Idea | [REQ-LEAD-RANK-2, -6, -17](../requirements/lead.md), new row for the bench |
| 13 | What a backtest held each day | A Positions tab shows holdings on any day, and a Trades tab lists each trade (`frontend/src/components/run/PositionsTab.tsx:101`, `frontend/src/pages/RunDetail.tsx:189`). | The API returns the trades, but the result page shows only totals for them (`web/src/app/shared/lab-results/backtest-result.ts:155`). Daily holdings are not returned (`src/stonks/app/lab.py:455`). | Rebuild idea | `BacktestResult`, a run file for daily holdings | 7 to 11 | Low. Size needs a cap. | Idea | New row |
| 14 | Repeated tasks of your own | A person saves a question and it runs on a schedule. The form offers every day or every weekday (`agent/src/scheduled_research/models.py`, `frontend/src/pages/Scheduled.tsx:27`). | Two fixed briefings only, on the older assistant loop (`src/stonks/app/briefings.py:200`). Built since: CHAT-TASK-1 to CHAT-TASK-6. | Rebuild idea | `scheduling/`, `ChatTurn`, `notify/` | 9 to 12 | Medium. Shares one graphics card. | Idea | New row, CHAT-SAFE-29 needs new words |
| 15 | Ask about a period on a chart | Pick one or two days on a price chart and send the dates and closes to the chat (`frontend/src/components/chat/WorkspaceChart.tsx:18`). | Our charts have no selection, and the news read takes no dates. | Rebuild idea | The chart seam, a context chip | 4 to 6 | Low | Idea | New row, near [REQ-UNIV-MKT-12](../requirements/univ.md) |

The top 15 add up to about 73 to 109 days.

### Next in line

These rows were checked in both code bases by the reviewers of each part. The writer did not check all of them a second time.

| Feature | What they do | What we have | Decision | Effort | Requirement |
|---|---|---|---|---|---|
| Backtests across currencies | The ordinary engine refuses a mix, as ours does (`agent/backtest/engines/composite.py:109`). A separate paper research path converts between three currencies (`agent/src/research_lab/models.py:29`). | Refused with a clear reason (`src/stonks/lab/preflight.py:217`). | Rebuild idea | 8 to 12 | [REQ-LAB-DATA-15](../requirements/lab.md), [REQ-PORT-CON-19](../requirements/port.md) |
| Real result against paper, explained | A gap history split by cause (`agent/src/personal/comparison.py:519`). | One gap sentence. The split is planned. | Raise | Not estimated | [REQ-LEAD-GAP-10](../requirements/lead.md) |
| SEC quarters and trailing year | Q4 is worked out from the full year and dated by its last input (`agent/backtest/loaders/fundamentals_loader.py:166`). | Built: quarters the filings do not print, the last twelve months and basic ratios, each value with its filings (`src/stonks/store/filed_quarters.py`, `filed_accounts.py`). Loading the filings stays off by default. | Raise | 4 to 6 | [REQ-LEAD-HIST-12](../requirements/lead.md) |
| Text of a filing, with the passage quoted | Reads a named section and keeps its place in the filing (`agent/src/tools/_sec_filing_text.py`). | Built: a named section as passages with their place and a link (`src/stonks/ingest/filing_text.py`, `src/stonks/app/filing_text.py`). | Port code | 2 to 4 | [REQ-DATA-SRC-16](../requirements/data.md), CHAT-SAFE-5 applies |
| One broker test suite and dated proof | A dated evidence file per connector. | Each adapter has its own tests. | Raise | 6 to 10 | [REQ-LEAD-BRK-1, -2, -5, -6](../requirements/lead.md) |
| Reasons for buying, with a dated review | A thesis with "what would prove it wrong" and reviews at 1, 3 and 6 months (`agent/src/memory/theses.py:259`). | A reason on manual orders and trade reviews, no such field and no date. | Rebuild idea | 2 to 3 | New row, near [REQ-BOOKS-JRN-8](../requirements/books.md) |
| Holdings list in, any broker | An open request there, not built. | DEGIRO holdings files only. | Rebuild idea | 2 to 3 | New row |
| Start paper from a copy of your holdings | Yes. | Paper starts from cash only. | Rebuild idea | 2 to 3 | New row |
| Unfilled orders, counted by ticker and reason | A total and reasons in each result (`agent/backtest/engines/base.py:980`). | A reason only when nothing fills at all. | Copy the practice | 2 to 3 | New row, near [REQ-LAB-RUN-20](../requirements/lab.md) |
| Free option legs and value before expiry | A strategy builder with presets. | Expiry payoff of listed strategies. | Rebuild idea | 6 to 9 | [REQ-ADV-OPTVIEW-5](../requirements/adv.md) |
| Volatility smile and term structure | Built. | Planned. | Raise | 3 to 4 | [REQ-ADV-OPTVIEW-6](../requirements/adv.md) |
| Exact data of a run is kept | Every run stores its input bars. | We store a fingerprint and can say data moved, not rerun on the old data. | Raise | 4 to 6 | [REQ-LAB-REPRO-9](../requirements/lab.md) |
| Named finance sums for the assistant | A tool with 27 maths modules, and a safe calculator (`agent/src/tools/financial_rigor_tool.py:371`). | Four kinds (`src/stonks/assistant/compute.py`). | Rebuild idea | 1 to 2 | New row |
| Trimming inside one long turn | Old tool results become short notes. | Only whole older turns are dropped. | Rebuild idea | 2 to 3 | CHAT-FAIL-1 |
| Indicators on the chart | EMA, Bollinger bands, MACD, RSI and KDJ. | Three moving averages and volume (`web/src/app/pages/charts/chart-data.ts:23`). | Rebuild idea | 3 to 4 | [REQ-UNIV-MKT-4, REQ-UNIV-SCR-7](../requirements/univ.md) |
| Future-data test for every factor | One test corrupts the future and checks that nothing changes. | 15 formulas are covered. | Copy the practice | 1 | New row |
| Factor costs, likeness and halves in one bench | Partly. | Turnover without cost. | Raise | 4 to 5 | [REQ-UNIV-FAC-9](../requirements/univ.md) |
| Shared contract test for data sources | One helper used by 28 test files (`agent/tests/loader_contract.py`). | Each source has its own tests. | Copy the practice | 1 | New row |
| Your own price files | A folder of CSV or Parquet files. | None. | Rebuild idea | 4 to 5 | New row |
| Extra kernel layer for strategy code on Linux | Landlock and seccomp rules in the child process. | Our own sandbox seam in `src/stonks/sandbox/`. | Port code | 3 to 4 | [REQ-STRAT-CODE-11](../requirements/strat.md) |
| Tell a person their briefing failed | Failed tasks show as failed. | A count in the run summary. | Raise | 1 | [REQ-NOTIF-BRIEF-8](../requirements/notif.md) |
| Chat beside any page | Their pane exists on the chat page only. | Not built. | Raise | 8 to 12 | CHAT-CONV-13 |

### Skip

| Feature | Why |
|---|---|
| The full Desk (31 templates, 29 role cards) | A live run may use up to 1,000,000 tokens (`agent/src/desk/lead.yaml:7`). A local model cannot do that in useful time. They have a comparison tool (`agent/evals/desk_ab/`), and I did not find a published result that shows a gain over one careful turn. |
| 16 chat adapters and 24 model providers | Upkeep with little gain. Push, email and Telegram cover our alerts, and a local model must be enough. |
| The 191 factor set | Their own study counts 8 of 191 as still alive (`wiki/research-lab/posts/alpha-191-in-2026.html`). |
| Price sources without an official API | Their terms are unclear and they break often. We already use one such source as an option, Yahoo through yfinance, and should not add more. |
| Connectors for India, Korea and MetaTrader | They are outside the EU and US focus of our plan. |
| Copy trading and an agent that trades alone | Real money stays each trader's own decision after the checks. |
| Desktop app | The console already installs as a web app. |
| Web search from the assistant | It would send a person's questions to other services. |

### Faults of our own this study found

| Fault | Where | How we know |
|---|---|---|
| Share volume before a split is on another basis than the price | `src/stonks/ingest/sources/eodhd.py:551`, `src/stonks/production/prices.py:148` | Read from the stored bars. NVDA.US on 2024-06-07 closes at 1,208.88 with 412 million shares, and after the ten for one split at 121.79 with 314 million. AAPL.US 2020, TSLA.US 2022 and AMZN.US 2022 show the same. |
| The figure check accepts the wrong ticker, measure or sign | `src/stonks/assistant/chat_grounding.py:178`, `:444`, `:647` | Run with planted errors. With 60 bars in the result, 96% of invented whole dollar prices inside the range also passed. |
| Skills ask for tools the turn does not offer | `src/stonks/assistant/builtin_skills/`, `src/stonks/mcp/prompts.py` | Run. `news-digest` got the portfolio tool and no news tool. |
| "IBKR tiered fees" and "IBKR fixed fees" in the backtest form change nothing | `web/src/app/pages/lab/lab-requests.ts:392`, `web/src/app/pages/studio/draft-test.ts:473` | Read. Only two of the four choices are sent. |
| Waiting inside a chat turn fails for any job that needs more than 30 s | `config/default.toml:1138`, `src/stonks/assistant/chat_loop.py:1781` | Read. A third equal call then ends the turn as a loop. |
| The going-live check counts stops that eToro cannot hold | `src/stonks/production/live/gates.py:810`, `src/stonks/app/live.py:1341` | Read. |
| A London backtest counts all money in pence, so a start of 10,000 means 100 pounds | `src/stonks/app/lab_outcome.py:80` | Read. |

## Technologies

| Their choice | Our choice | Verdict |
|---|---|---|
| Own agent loop with LangChain as the model client | Own agent loop and a thin client for an OpenAI-style address | Keep ours. LangChain adds a layer and no feature we lack. |
| A 74 line loop kernel with a test that limits its imports (`agent/src/kernel/loop.py`, `agent/tests/test_kernel_boundary.py`) | One loop file of 2,375 lines, and an older loop still used by the briefings | Copy the practice. Split ours into parts with an import test, and retire the older loop. 6 to 8 days. |
| fastmcp for the tool server | The official `mcp` package | Keep ours. |
| React 19, ECharts, Tailwind, Zustand | Angular 22, lightweight-charts, a client generated from the API spec | Keep ours. A rewrite buys nothing for the trader. |
| pandas with bottleneck, results as CSV files per run | DuckDB lake, Parquet bars, SQL factors | Keep ours. |
| Many price sources with a fallback order | One main source with a checked second one | Keep ours, and copy their labels for adjustment, currency and volume unit. |
| CCXT for crypto | Decided, not built | Same choice. The plan in lead.md stands. |
| A weekly job that calls each public source | Checks inside the app | Copy the idea, inside the app, with an alert only on change. All 15 of their public runs so far ended in failure, so the job needs care to stay useful. |
| Landlock and seccomp for strategy code | A separate worker process behind a sandbox seam | Port the two Linux files as one more layer. |
| WeasyPrint for PDF reports | A print page in the console | Keep ours. |
| Electron desktop build | Installable web app | Keep ours. |
| Browser speech input | None | Later. A local speech model fits our rules better, and Greek is unproven. |

## Where Stonks is ahead

- **History as it was known.** `PointInTimeLake` (`src/stonks/store/pit.py:175`) serves each value as first seen. Their S&P 500 bench uses today's members and says so itself (`agent/src/factors/universes/sp500.py:69`).
- **Validation.** The `promotion` preset runs 15 tests (`src/stonks/lab/survival/registry.py:75`) and every trial is counted (`src/stonks/lab/trials.py`). Their validation runs only when a config asks for it (`agent/backtest/engines/base.py:1409`), and their walk-forward splits one finished curve, as its own text says (`agent/backtest/validation.py:249`).
- **One order path.** The tick, the backtest and the engine share `build_orders` (`src/stonks/portfolio/pipeline.py`).
- **Real orders.** An order with no answer becomes `unknown` and stops new ones (`src/stonks/execution/order_state.py:14`), the kill switch sweeps twice (`src/stonks/execution/cancel.py:134`), and a portfolio passes five stages (`src/stonks/production/live/stages.py:36`). Their IBKR connector is read only (`agent/src/trading/connectors/ibkr/local.py:79`), and their README calls broker trading experimental and not verified against a real account.
- **Account rules** for the EU, the UK and the US (`src/stonks/accounts/rules/`). I did not find an equal in `agent/src/trading` or `agent/src/live`.
- **A small local model is enough.** Our context planner works from the real window of the loaded model (`src/stonks/assistant/context.py:52`). Theirs assumes 128,000 tokens for a model it does not know (`agent/src/providers/context_windows.json:3`).
- **Honest research loop.** Model proposals have a trial, time and proposal budget (`src/stonks/assistant/research.py:425`).
- **Several people.** Accounts with roles, and one permission per API route. I did not find user accounts in `agent/src/api`.
- **Quality gates.** Coverage, types, property and fault tests must pass, and mutation tests run on the money code. Their main test job runs each failed test up to twice more and has a coverage floor of 0 (`.github/workflows/test.yml:212`, `pyproject.toml:345`).

## Mistakes we must not copy

| Do not copy | Why |
|---|---|
| Counting features | 478 factor files sound like an edge. Their own published study found that most of one large set no longer works. We rank by evidence. |
| Validation as an option | A result without it looks the same to a reader. |
| "Monte Carlo" that only reorders the same trades (`agent/backtest/validation.py:83`) | The final sum never changes, so it tests the order of the trades and not whether the edge is real. |
| Falling back to equal weight when an optimiser cannot load (`agent/backtest/engines/base.py:509`) | The run goes on with another method and only prints a warning. We stop with a reason. |
| A saved entry price that is never adjusted again (`agent/src/memory/theses.py`) | After a split or dividend the later comparison is off. We recompute both prices from the bars. |
| Holidays typed into the code up to 2027 (`agent/src/live/runtime/triggers.py:79`) | They run out. We use an exchange calendar library. |
| "Verified" for a file that exists | Existing is not the same as supporting the claim. |
| One very large file for the engine (2,787 lines) | We have the same fault in our chat loop and should fix it. |
| A default model window for unknown models | Long chats fail late and without a clear reason. |

## Plan

Lanes in one wave own different files and can run at the same time. Each wave ends with the usual checks. New requirement rows are listed at the end, to be added when the owner agrees.

### Wave 1: quick wins and wrong numbers

| Lane | Work | Effort | How ours will be better |
|---|---|---|---|
| 1A Volume and price basis | Check more splits first, correct volume on read-in and in stored bars, add basis columns | 4 to 6 | Theirs labels a series. Ours also proves it: a test compares dollar volume across every stored split. |
| 1B Backtest fees | Send the IBKR choices, count London in pounds, add a minimum fee to the typical costs | 1 to 2 | The result page names the fee schedule it used and the cost in money and per cent. |
| 1C Skills and tool search | A picked skill opens its tools, fix the wrong names, rank search by any matching word | 1 to 2 | A test fails when any skill names a tool that does not exist. Theirs only lists it as not available. |
| 1D Turn endings | Keep time and tokens for a last answer, wait for a job in short steps | 2 to 3 | Works in ordinary chat, where theirs can still end without an answer. |
| 1E eToro stop check | The going-live check asks the broker whether it can hold stops | 1 | The page says which broker cannot hold a stop, before real money. |
| 1F Look-ahead everywhere | Run the check on every new lab run, add a repeat check | 1 to 2 | It also covers rule strategies, data learned in training and warm-up. Theirs covers daily Python strategies. |
| 1G Assistant baseline | Run all 48 cases on the default local model and store the result | 1 to 2 | The gate fails when cases go missing or the pass rate drops, with a real model named. |
| 1H Copied practices | Future-data test for every factor, one contract test for every data source, a description for every tool parameter | 2 to 3 | One discovery test per registry, so a new factor or source is covered with no list to edit. |

Wave 1 is about 13 to 21 days.

### Wave 2: answers that hold

| Lane | Work | Effort | How ours will be better |
|---|---|---|---|
| 2A Figure check | Match number, ticker, measure, unit, sign and date. Include tables, attached files and Greek | 5 to 7 | Theirs binds reports only. Ours binds every chat answer, with no work for the model. |
| 2B Known instruments and sums | A tool call needs a ticker the person or a search gave. Add about ten named sums | 3 to 4 | The inputs of each sum must come from a tool result, so a made-up input is refused. |
| 2C Company figures | Statements, insiders, analysts and holders as tools, API and a page block, with a date | 4 to 6 | Asked for a past date, ours answers with what was known that day. |
| 2D Work that reports back | One notice when a long lab run ends, with the verdict in words | 1 to 2 | It needs no model, so it always arrives. |
| 2E Market taxes | UK and Ireland first, then France and Italy, with dated rates and exemptions | 3 to 5 | Rates have dates and exemptions, and paper and live estimates use the same table. |
| 2F Risk share (built: [What moves together](../moves-together.md)) | Share of risk, correlation, and a check of a basket before buying | 3 to 4 | It counts the whole portfolio plus the new orders, and looks through funds. |

Wave 2 is about 19 to 28 days.

### Wave 3: see why

| Lane | Work | Effort | How ours will be better |
|---|---|---|---|
| 3A Why the value changed | Price, currency, trades, dividends, costs and cash per holding and period | 6 to 8 | It uses real fills and fees, so little is left over, and it shows what is. |
| 3B Trades and holdings of a backtest | List the trades, then holdings on any day | 7 to 11 | Each trade opens the signal and rule that caused it. |
| 3C Rankings as strategies | Screen metrics as factors, rankings by id, versions, then paper | 8 to 13 | The strategy keeps the version it was tested with, and only as-known data enters. |
| 3D Bench page (built: [The factor bench](../factors.md#the-factor-bench)) | The factor bench as a job with a page | 4 to 6 | It stops at the holdout, counts each try and shows cost beside the score. |
| 3E Stops at eToro | Set, move and cancel a stop on a position | 6 to 9 | It passes the same stop tests as IBKR and is checked daily against the broker. |
| 3F Ask about a period | Selection on the chart, news by date, then indicators | 7 to 10 | Works by keyboard and on a phone, and carries news and your own trades from that period. |

Wave 3 is about 38 to 57 days.

### Wave 4: works while you are away

| Lane | Work | Effort | How ours will be better |
|---|---|---|---|
| 4A Your own tasks | Save a question, a time and a condition. Move the briefings to the same path | 9 to 12 | It can follow exchange sessions, stay silent when nothing changed, and it says when it failed. |
| 4B Assistant beside a page | A side sheet that knows the page | 8 to 12 | It opens on every page. Theirs sits on the chat page. |
| 4C Currencies in one backtest | One account currency with the rate known that day | 8 to 12 | The same rule in backtest, paper and live. |
| 4D Reasons and reviews | "I am wrong if" and a review date on an order | 2 to 3 | The review compares with the index and uses prices corrected for splits. |
| 4E SEC accounts | Quarters and trailing year from filed facts | 4 to 6 | Each value names its filing and never mixes two sources. |
| 4F One broker suite | The shared tests of lead.md for every adapter | 6 to 10 | A route that has not passed cannot take live orders. |
| 4G Bring your holdings | A general holdings file, then a paste box, then paper from a copy | 4 to 6 | It shows what it could not match before anything is saved. |
| 4H Chat loop in parts | Small modules with an import test, older loop retired | 6 to 8 | One loop for chat, tasks and tests. |

Wave 4 is about 47 to 69 days. All four waves together are about 117 to 175 days, and each wave can stop there without leaving half-built parts.

### Not in a wave

These stay on the list until a wave ends early or the owner asks for one: free option legs and the volatility views, keeping the exact data of a run, trimming inside a long turn, your own price files, the extra kernel layer, and unfilled orders in a result. The split of the real result against paper (REQ-LEAD-GAP-10) builds on lane 3A and should follow it.

### Candidate requirement rows

Not added yet: price and volume basis, market taxes and fee schedules in backtests, company figures and holders, instrument check on tool calls, named sums, value change by cause, trades and holdings of a backtest, a person's own tasks, asking about a chart period, unfilled orders in a result, reason and review date, general holdings import, paper from a copy, your own price files.

## Licences and origin

Vibe-Trading is MIT, "Copyright (c) 2026 Vibe-Trading Contributors". MIT lets us use and change the code in a product that keeps all rights reserved, as long as the notice ships with it. Ideas need no notice.

| What | May we port it | Condition |
|---|---|---|
| Filing text reader (`agent/src/tools/_sec_filing_text.py`, 283 lines, standard library only) | Yes | Notice below |
| Linux sandbox files (`agent/src/paper/sandbox/_linux.py` and `_seccomp.py`, 241 lines) | Yes | Notice below, and they stay behind `src/stonks/sandbox/` |
| Rules for amended 13F filings (`agent/src/tools/institutional_holdings_tool.py`) | Yes, low priority | Notice below |
| `qlib158` factors | No need | We already have Alpha158 under Qlib's MIT licence. Their NOTICE names Apache 2.0 for Qlib, while Qlib's own licence file is MIT. |
| `gtja191` and `alpha101` factor files | No | If we ever want a formula, we write it from the published paper and test it first. |
| Skills that follow vendor documents (`tushare`, `okx-market`, `eastmoney`) | No | Their NOTICE does not name the origin of the texts. |
| Chat adapters and the glass style of the interface | No | Parts come from another MIT project ([HKUDS/nanobot](https://github.com/HKUDS/nanobot)). We do not need them. |
| Text, images, name and logo | No | This page is written in our own words. |

**The notice.** A port goes in `third_party/vibe-trading/` with their `LICENSE` and a `README.md` that names the repository, the commit, our files and what we changed. The ported file keeps their copyright line at the top. `tools.licence_check` enforces this.

## Owner questions

| Question | Recommendation |
|---|---|
| May a task that a person set up send a notice when it ends? CHAT-SAFE-29 allows notices only for turns the person started. | Yes. Setting up the task is the person's own act. Keep a limit of about ten tasks, one switch that pauses all, and no notice when nothing changed. |
| Should people be able to ask the assistant questions from Telegram? CHAT-OOS-1 says no. | Not now. Add an "Ask why" link on alerts that opens the app. Look at it again when tasks work. |
| May Stonks look for rules in a person's own past trades? The books requirements leave an AI coach out. | Only as a statement of fact: compare the person's picks with random picks from the same days. No advice and no learned rules. |
| Is a backtest that mixes currencies worth 8 to 12 days before more chat features? | Yes, for a person in the EU who holds US and European shares. Lane 4C should start before lane 4B. It waits for wave 4 because the fees and the basis must be right first. |
| Should a company page show a value range? | Later, after the company figures. It must show its inputs and refuse when one is missing. No target price. |
| May we read option chains from Yahoo, which has no official public API for them? | No. Keep to sources with clear terms. |
| Should we use FRED for macro data? | Read its terms first, they may limit storing. Until then take the figures from the bodies that publish them. This also applies to the FRED row on the [other page](open-source-adopt-or-build.md). |
| Should the assistant argue the case against a manual order? | Not before the baseline of lane 1G shows that the default model is good enough. |

## What nobody reached

- We never ran their app, tests or examples, so nothing here is about speed, stability or how the screens feel. No one saw their pages running.
- We tried no broker connector of theirs. What we say about them comes from the code.
- Our own faults marked "Read" were not reproduced by a run. The first step of each lane is a failing test.
- The volume fault was checked on four US splits. Other markets, reverse splits and special dividends are open.
- eToro's stop call was not tried on an account, demo or real.
- The terms of FRED, Yahoo, Trading 212 and SEC reuse were not read in full.
- Tax rates and exemptions were not checked against the law. Lane 2E needs a dated source for each.
- Not every document of theirs was read, above all not all of the Chinese ones.
- Stars, forks and downloads were left out of the judgement. They show interest, not quality.
- Of 187 findings from 11 parts, the writer checked the top 15 again. The rest had one reviewer and one checker.

## Sources

- [HKUDS/Vibe-Trading at the commit read](https://github.com/HKUDS/Vibe-Trading/tree/47e1b89f3c5428e65f332a5e3d38603f652bc783) (`LICENSE`, `NOTICE`, `agent/`, `frontend/`, `.github/workflows/`)
- [Runs of their weekly source check](https://github.com/HKUDS/Vibe-Trading/actions/workflows/loader-health.yml), read on 2026-12-24
- [microsoft/qlib licence](https://github.com/microsoft/qlib/blob/main/LICENSE)
- [Stonks requirements](../requirements/README.md) and [the plan to beat rivals](../requirements/lead.md)
