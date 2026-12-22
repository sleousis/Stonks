# Open source rivals: adopt, port or rebuild

Checked on 2026-12-15 and reviewed the same day against the live repos. This page covers nine open source projects that are ahead of Stonks in at least one place: NautilusTrader, Freqtrade, CCXT, QuantConnect LEAN (with lean-cli), vectorbt, Microsoft Qlib, zipline-reloaded, backtrader and OpenBB. For each one we read the code and checked the licence file. The requirement links point to [lead.md](../requirements/lead.md).

## The answer

None of the nine is worth adopting whole. Each one would bypass the point-in-time lake or the single `build_orders` pipeline, and those two are what make Stonks results trustworthy. We should:

- **Adopt one library now:** CCXT.
- **Adopt three more where they fit:** LightGBM as an optional extra, PyPortfolioOpt or skfolio for Black-Litterman, and pandas_market_calendars for futures sessions.
- **Port a few pieces** under permissive licences: LEAN's futures data and expiry rules, OpenBB's SEC tag maps, two of Qlib's cross-sectional processors, DoubleEnsemble and the enhanced indexing optimiser.
- **Rebuild about a dozen ideas** in our own code, behind seams we already have.

Code from Freqtrade and backtrader (GPL), NautilusTrader (LGPL) and vectorbt (Commons Clause) stays out of the repo. We take only their ideas.

## Licences

| Project | Licence | What it lets an all-rights-reserved product do | Maintenance |
|---|---|---|---|
| NautilusTrader | LGPL-3.0. Contributors sign a CLA that gives Nautech Systems a sub-licensable right to relicense. | We may import the library unchanged if we ship the LGPL text, let users swap in their own build, and offer its source with any image we distribute. Copied or translated code stays LGPL, so it cannot become ours. Ideas are free. | Very active. 2.0 release candidates about every two weeks (rc11 on 2026-12-14), with breaking changes. v2 needs Python 3.13 to 3.15. Last stable is 1.231.0 (2026-08-02). |
| Freqtrade | GPL-3.0 | Ideas only. Copying or importing its code would put all of Stonks under GPL, because we distribute it (public repo, Docker images). | Very active. Monthly releases, 2026.11 out on 2026-11-30. |
| CCXT | MIT | Use, change and sell, closed or hosted. We keep its copyright notice in what we ship. | Very active. Releases almost weekly (v4.5.97 on 2026-12-09). 864 open issues. |
| LEAN and lean-cli | Apache 2.0, no NOTICE file | Use, copy and change. We ship the licence, keep the notices and mark changed files. A patent grant is included. | Very active engine. The last GitHub release is v2.4.0.1 from August 2017. It ships through Docker and NuGet. Live trading and data modules are paid and closed. |
| LEAN brokerage repos | Mixed. IB, Binance, OANDA, Coinbase, Kraken and Tradier are Apache 2.0. Alpaca, Tastytrade and TradeStation have no licence. | Apache repos as above. A repo with no licence is all rights reserved, so we may not copy it. | Active. |
| vectorbt (open) | Apache 2.0 with the Commons Clause. Not an OSI licence. | We may use it, but we may not sell it. The clause forbids selling to third parties a product or service whose value comes entirely or substantially from vectorbt, and it names hosting and consulting or support fees. A free product with paid hosting or support is still caught. Copied code carries the clause with it. | Very active. v1.2.2 on 2026-11-28. Needs numba, plotly, ipywidgets and dill. |
| vectorbt PRO | Closed, paid | Nothing. Not studied. | n/a |
| Qlib | MIT | Copy, change and sell, hosted too. We keep the notice. `factors/library/alpha158.py` already does this. | Slow. 6 commits since June 2026, mostly security fixes. GitHub release v0.9.8 came out on 2026-10-08, but PyPI `pyqlib` stops at 0.9.7, with wheels for Python 3.8 to 3.12 only. |
| zipline-reloaded | Apache 2.0, no NOTICE file | Same as LEAN. | Active. 3.2.1 on 2026-10-25. |
| backtrader | GPL-3.0 | Ideas only, same as Freqtrade. | Dormant. The last commit on the default branch is from 2023-04-19. |
| OpenBB | Apache 2.0, no NOTICE file | Same as LEAN. | Active. OpenBB V5 (`openbb-v5.0.0`) and ODP Desktop 2.0.0 both came out on 2026-09-30. |

## Features where a rival is ahead

Effort is in working days, tests included. The decisions are:

- **Adopt library:** use the package unchanged behind a seam.
- **Port code:** copy or translate it and keep the licence.
- **Rebuild idea:** our own code, written from the idea alone.
- **Skip.**

### Research and ranking

| Feature | Rival | Decision | Why | Seam | Effort | Risk | LEAD requirement |
|---|---|---|---|---|---|---|---|
| Look-ahead and warm-up check: rerun on data cut at each signal and compare | Freqtrade (`lookahead-analysis`, `recursive-analysis`) | Rebuild idea | The best idea in the set. Stonks blocks look-ahead by design (P12), but a trader's own Studio or `RuleStrategy` rule can still peek, and no automatic check catches it. None of the 25 survival tests does this today. GPL means no copying. | New `SurvivalTest` module or a lab preflight check | 3 to 4 | Low | None. It serves P12. |
| Vectorised rank-bucket and parameter-grid backtests | vectorbt | Rebuild idea | This is where vectorbt really leads. Taking the library would tie any future paid hosting or support to the Commons Clause and add a second fill model. | `lab/vectorized.py`, with the same cost model and checked against the event engine | 5 to 8 | Low | [REQ-LEAD-RANK-7](../requirements/lead.md), [REQ-LEAD-RANK-11](../requirements/lead.md) |
| Grouped and masked cross-section operators (rank, z-score, demean, winsorize by sector or size) | zipline-reloaded | Rebuild idea | `factors/sql.py` already runs `CSRank` as a window over each date. A grouped version is one more `PARTITION BY`. Sector and size groups must come from the point-in-time `_versions` tables, and a group under 10 names falls back as RANK-3 says. Porting would bring numexpr, networkx and a second engine. We keep zipline's names and its rule that a masked cell gives NaN. | New OpSpecs in `factors/expression.py` and `factors/sql.py` | 3 to 4 | Low | [REQ-LEAD-RANK-3](../requirements/lead.md), [REQ-LEAD-RANK-1](../requirements/lead.md) |
| Cross-sectional processors (`CSRankNorm`, `CSZScoreNorm`, `CSZFillna`) | Qlib | Port code (MIT) | Short and well tested. These three work on one date at a time, so they cannot leak. `RobustZScoreNorm` is different: it fits on a time window (`fit_start_time` to `fit_end_time`), so it is allowed only with a fit window that ends before the first test date, checked by a test. | `factors/dataset.py` | 1 to 2 | Low | None. It closes REQ-UNIV-FAC-13. |
| Tree models (LightGBM) | Qlib wraps it | Adopt library: `lightgbm` directly, not through Qlib, as an optional extra | Qlib adds nothing over the library. `features/ml.py` leaves LightGBM out on purpose: its wheel needs `libgomp`, which the slim Docker image lacks. The `hist_gbm` kind (scikit-learn) already covers most of the need. Add a `lightgbm` kind only with `libgomp1` in the image, and keep it only if a lab run beats `hist_gbm`. | `Regressor` subclass in `features/ml.py`, Dockerfile | 1 to 2 | Low | [REQ-LEAD-RANK-19](../requirements/lead.md) |
| DoubleEnsemble model | Qlib | Port code (MIT) | A published method in 277 lines. It imports `lightgbm` directly, so the port must take its base learner through our `Regressor` seam (`hist_gbm` by default). Its feature selection must log every choice as a trial (P5). | `Regressor` in `features/ml.py` | 2 to 3 | Medium | [REQ-LEAD-RANK-19](../requirements/lead.md) |
| TopkDropout (replace at most `n_drop` names per rebalance) | Qlib | Rebuild idea | A few lines of our own beat taking on Qlib's `Exchange` and `Position` objects. It sits next to the buy and sell rank bands. | Option of the ranking strategy | 1 to 2 | Low | [REQ-LEAD-RANK-12](../requirements/lead.md) |
| IC by date, return by rank bucket, turnover reports | Qlib, alphalens-reloaded | Rebuild idea | Partly built already in `factors/tearsheet.py`. alphalens-reloaded (Apache 2.0) is a good reference for the formulas. The charts must follow DESIGN.md. | `factors/tearsheet.py` | 2 | Low | [REQ-LEAD-RANK-7](../requirements/lead.md) |
| Enhanced indexing optimiser (track a benchmark under factor limits) | Qlib | Port code (MIT) | 201 lines on cvxpy, which already sits behind `QpSolver` in `portfolio/optimizers.py`. It needs the factor risk model. | `PortfolioConstructor` in `portfolio/` | 2 to 3 | Medium | None |
| Black-Litterman constructor | LEAN, PyPortfolioOpt, skfolio | Adopt library (PyPortfolioOpt, MIT, or skfolio, BSD-3) behind `PortfolioConstructor`, or rebuild on our own `QpSolver` | LEAN's version (C# and Python) is tied to its Algorithm Framework types, so it is useful only as a reference. A maintained library already does the maths. Its types stay inside the one constructor module. | `PortfolioConstructor` in `portfolio/` | 1 to 2 | Low | None |
| Sector-weighting constructor | LEAN | Rebuild idea | A few lines on top of point-in-time sectors. The rest of LEAN's framework is already covered by `build_orders` and our risk rules. | `PortfolioConstructor` in `portfolio/` | 1 | Low | None |
| Deep model zoo (LSTM, GRU, TRA, HIST, Transformer) | Qlib | Skip for now | Each model is wired to Qlib's dataset and pickle code. Qlib's own benchmarks rarely show a clear gain over LightGBM. They need torch and GPU time. | `Regressor`, later | n/a | High | [REQ-LEAD-RANK-19](../requirements/lead.md) |

Qlib's `Slope`, `Rsquare`, `Resi`, `IdxMax` and `IdxMin` operators are already in `factors/expression.py`, so we do not need to port them.

### Simulation and execution

| Feature | Rival | Decision | Why | Seam | Effort | Risk | LEAD requirement |
|---|---|---|---|---|---|---|---|
| Richer fill models (partial fills on resting limits, probabilistic queue fills, wider spread at open and close, auction and stale-quote cases) | NautilusTrader, LEAN | Rebuild idea | Nautilus has about 12 models. We have 3 (`ImmediateFillModel`, `BarFillModel`, `MinuteFillModel`). Each new one is opt-in and can be checked against our own TCA. LGPL rules out porting Nautilus code. LEAN's Apache fill models may be read as a reference. | `FillModel` Protocol in `backtest/fills.py`, switched in the execution settings | 5 to 6 | Low | [REQ-LEAD-TICK-4](../requirements/lead.md) |
| In-flight orders and latency in simulation | NautilusTrader | Rebuild idea | Paper and backtest orders can then be pending, rejected, cancelled or unknown the way they are at IBKR, so the reconcile and drift paths get tested too. | `SimulatedBroker` | 2 to 3 | Low to medium | [REQ-LEAD-BRK-4](../requirements/lead.md) |
| Integrity checks on replayed data (timestamps in order, no crossed quotes) | NautilusTrader | Rebuild idea | Cheap, and it catches bad recordings. | `streaming` replay sources | Part of the row above | Low | None |
| Bracket and OCO orders | backtrader, LEAN | Rebuild idea, clean room for backtrader | Useful. GPL means no one reads backtrader's code while writing ours. LEAN's Apache order types are a permitted reference. | `Broker` capability flags, `SimulatedBroker` | 3 | Low | None |
| 1, 5, 15 and 30 second bars from ticks | LEAN | Rebuild idea | About 200 lines of pandas, with a property test that 60 seconds add up to the minute bar. | `streaming/bars.py`, `core/interval.py` | 3 | Low | [REQ-LEAD-TICK-3](../requirements/lead.md) |
| Order book types (L1 to L3, our own orders in the book) | NautilusTrader | Skip for now | We have no depth data. If we buy it, we write a small `OrderBook` type in `core/` ourselves (4 to 6 days). | `core/` | 0 now | n/a | None |
| Rust event core and nanosecond engine | NautilusTrader | Skip | Tick-level and low-latency trading are non-goals (`docs/design/intraday.md`). Time goes into tuning and validation, not the event loop. | n/a | 0 | High if done | None |
| Speed comparison with LEAN and NautilusTrader | LEAN, NautilusTrader | Adopt library, as a benchmark peer only | LEAN runs in its Docker image. NautilusTrader runs as an unchanged pip install in its own Python 3.13 environment, which LGPL allows because we do not ship it. Neither touches the trading path. A case counts only when trades match under the same cost rule. | `tools/benchmark.py` | 3 | Medium | [REQ-LEAD-SPEED-1](../requirements/lead.md), [REQ-LEAD-SPEED-2](../requirements/lead.md) |

### Futures

| Feature | Rival | Decision | Why | Seam | Effort | Risk | LEAD requirement |
|---|---|---|---|---|---|---|---|
| Contract reference data (multiplier, tick size, currency) | LEAN | Port code (data, Apache) | LEAN's `symbol-properties-database.csv` has 10,862 rows, but most are crypto, forex and CFDs. Only 219 are futures. We take only the futures rows for our allow-list. They are loaded with `known_at` and refreshed from upstream on a schedule, with a diff alert. | Lake reference table | 1 | Low | [REQ-LEAD-FUT-1](../requirements/lead.md) |
| Expiry rules (last trade day, first notice day) | LEAN | Port code (translated from C#) | Only for the 10 to 20 contracts we allow (micro index, rates, gold). LEAN's tests become our fixtures, plus a drift test against upstream. | `FuturesCalendar` behind the calendar seam in `scheduling/calendar.py` | 4 | Medium | [REQ-LEAD-FUT-1](../requirements/lead.md), [REQ-LEAD-FUT-4](../requirements/lead.md) |
| Futures sessions | LEAN, pandas_market_calendars | Adopt library (pandas_market_calendars, MIT) or port data (LEAN `market-hours-database.json`) | `exchange_calendars` already has exchange-level `CMES`, `IEPA`, `XCBF` and `us_futures` calendars. It lacks per-product Globex hours and settlement times. pandas_market_calendars has CME product calendars (equity, rates, energy, agriculture). Use whichever matches LEAN's fixtures for our allow-list. | `scheduling/calendar.py` | 1 | Low | [REQ-LEAD-FUT-1](../requirements/lead.md) |
| Margin, rollover and continuous series | LEAN, backtrader | Rebuild idea (clean room for backtrader) | Our design is stricter: signals on a continuous series, fills on dated contracts, roll cost on its own line, and a P12 test. | Continuous-contract `BarStore` view, `accounts/rules/margin.py` | 8 to 12 | Medium | [REQ-LEAD-FUT-3](../requirements/lead.md), [REQ-LEAD-FUT-4](../requirements/lead.md) |

### Crypto exchanges

| Feature | Rival | Decision | Why | Seam | Effort | Risk | LEAD requirement |
|---|---|---|---|---|---|---|---|
| One API for about 100 exchanges | CCXT (used by Freqtrade) | Adopt library | MIT, maintained, and the industry default. CCXT types stay inside one `execution/brokers/ccxt/` package, with one profile module per exchange. Pin the version and run contract tests before each bump. Strip every default broker or partner tag. CCXT sets them for at least OKX, Binance, Bybit, KuCoin and Coinbase. A test asserts that no order carries one. | `Broker`, `BrokerConnection`, optional `DataSource` | 10 to 15 | Medium (real money, exchange quirks) | [REQ-LEAD-COIN-5](../requirements/lead.md), [REQ-LEAD-COIN-6](../requirements/lead.md), [REQ-LEAD-BRK-4](../requirements/lead.md) |
| Per-exchange quirks (precision, retries, stops on the exchange, fees) | Freqtrade | Rebuild idea | Its 4,409-line `exchange.py` is a checklist of traps. GPL means we read it for the list and copy nothing. Whoever writes the code should work from that list, not with the file open. | Inside the CCXT package | 2 | Low | [REQ-LEAD-COIN-5](../requirements/lead.md) |
| Practice fills that walk the live order book | Freqtrade | Rebuild idea | Kraken spot has no test account, so practice must fill from live quotes with real fees and minimums. | Fill model behind the simulated broker, reading books through the CCXT adapter | 3 to 5 | Low | [REQ-LEAD-COIN-18](../requirements/lead.md) |
| Pair filters (days listed, coming delisting, spread, price precision) | Freqtrade | Rebuild idea | Small, and it fits our screener. | Screener metrics | 2 to 3 | Low | None |
| Venue adapters built into the Nautilus kernel | NautilusTrader | Skip | They cannot run behind our `Broker` without the whole Nautilus node. CCXT covers the same need. | n/a | 0 | n/a | None |

### Data

| Feature | Rival | Decision | Why | Seam | Effort | Risk | LEAD requirement |
|---|---|---|---|---|---|---|---|
| SEC company facts and as-filed statement maps | OpenBB | Port code (Apache): the XBRL tag maps and the CIK merge logic only | OpenBB returns the current view, not point in time. We write our own versioning, keyed on the accession number and acceptance time, which `ingest/sources/edgar.py` already uses for filings. We do not depend on the package, because it pulls in fastmcp and its own API stack. edgartools (MIT) is a second reference for the tag maps. Built: the tag map in `ingest/sources/sec_facts.py` was written from the public US GAAP taxonomy, so no code was ported and `third_party/` needs no entry for it. | `ingest/sources/edgar.py`, `_versions` tables | 6 to 8 | Medium (tag maps drift) | [REQ-LEAD-HIST-8](../requirements/lead.md), [REQ-LEAD-HIST-10](../requirements/lead.md) |
| Free macro sources (FRED, ECB, OECD, IMF) | OpenBB | Rebuild idea: our own thin sources, using OpenBB's models as a field map | openbb-core brings FastAPI, uvicorn, pyjwt and even ruff at runtime. A direct source is about as small. FRED stores revisions (ALFRED vintages), so its source should fill `known_at` from them. | `DataSource` under `ingest/sources/` | 2 to 4 | Low | None |
| Import of LEAN-format data zips | LEAN | Rebuild idea, optional | It helps people who own QuantConnect data. Parquet stays our storage. | `DataSource` | 2 | Low | None |

### Totals

| Block | Days |
|---|---|
| Research and ranking (without the deep model zoo) | 21 to 32 |
| Simulation and execution | 16 to 18 |
| Futures | 14 to 18 |
| Crypto exchanges | 17 to 25 |
| Data | 10 to 14 |
| All of it | about 80 to 105 |

### Where Stonks is already equal or ahead

There is nothing to take from these:

- Freqtrade's hyperopt, protections, FreqAI, Telegram and FreqUI.
- LEAN's indicators, execution models and lean-cli.
- Qlib's online retraining, data layer, RL execution and expression operators.
- zipline's data bundles and empyrical.
- backtrader's broker stores.

Stonks leads on validation (trial ledger, deflated Sharpe, PBO, lockbox, `lab verify`), on point-in-time data and on governed model swaps. None of the nine has those.

## What we must never copy

| Never copy | Why |
|---|---|
| Any Freqtrade or backtrader code, even one function | GPL-3.0. The public repo and the Docker images count as distribution, so all of Stonks would have to become GPL. Whoever builds a clean-room row should not have that project's source open. |
| NautilusTrader code, Rust or Python, even translated | LGPL keeps ported code LGPL. The CLA lets the vendor relicense its own code, and we have no such right. |
| LEAN brokerage repos with no licence (Alpaca, Tastytrade, TradeStation) | No licence means all rights reserved. |
| vectorbt code or a vectorbt dependency | The Commons Clause travels with copied code and blocks paid hosting or support built on it. vectorbt PRO is closed. |
| Qlib's pickle and dill config and model files | Loading them can run code, and three security fixes in late 2026 confirm the risk. Stonks saves its own models with joblib through `_dump_blob` and loads only files that pass the name, containment and SHA-256 checks in `_load_blob`. It never loads a third-party model file. |
| Any rival engine on the trading path (LEAN, Nautilus, Qlib, zipline) | A second simulator splits sizing, risk rules and costs from `build_orders` and bypasses the point-in-time lake. |
| Vendor types in `core/` or outside their wrapper (Nautilus order books, CCXT objects, OpenBB models, PyPortfolioOpt or skfolio objects, LightGBM boosters) | The seam rule. Vendor types stay in the one package that wraps them. |
| Tags and defaults inside libraries, such as CCXT's broker ids for OKX, Binance, Bybit, KuCoin and Coinbase | They would send referral credit for our users' orders to a third party ([REQ-LEAD-COIN-6](../requirements/lead.md)). |

Every ported file keeps its licence header and copyright notice. Under Apache 2.0, each changed file also says that it was changed and what it was changed from. Each port is listed in a `third_party/` folder with the licence text. Data files ported from LEAN, such as the futures rows and the market hours, follow the same rule.

## Owner questions

| Question | Recommendation |
|---|---|
| Should Stonks trade crypto through CCXT, given that live trading is meant to go through IBKR? | Answered on 2026-12-22 by Claude at the owner's request: yes, Kraken first (LEAD6 in [decisions.md](../requirements/decisions.md#ten-open-questions-answered-by-claude)). Kraken starts in the read-only stage, then the practice stage, and real money waits for the gates of COIN-18 (LEAD24). |
| Will Stonks ever charge for hosting or support? | Assume yes. Do not depend on vectorbt. Rebuild its vectorised ideas instead, so the question never blocks a price. |
| May we port LEAN's futures data and expiry rules under Apache, with notices in `third_party/lean/`? | Yes, for a short allow-list of 10 to 20 contracts. It unblocks FUT-1 and FUT-4. |
| May we add `libgomp1` to the Docker image so an optional LightGBM kind can run? | Only if a lab run shows LightGBM beating the existing `hist_gbm` kind. Otherwise keep `hist_gbm` and port DoubleEnsemble onto it. |
| Should we add a third-party notices file and a CI licence check? | Yes. Fail the build on GPL, AGPL, SSPL or Commons Clause packages, and on LGPL code inside `src/`. Ship the notices in the Docker image. It takes about 1 day. |
| May the speed benchmark install LEAN (Docker) and NautilusTrader (pip, Python 3.13) in their own environments? | Yes. They are benchmark peers only, never on the trading path, and results are published only when trades match. |
| Should we buy order book depth data? | Not now. Bar and minute fills match our daily and minute-bar scope. Revisit if intraday results show that the fills are the weak point. |
| Should we try Qlib's deep models? | Not now. Try one model (TRA) behind `Regressor` only if a lab run shows the tree models leaving a clear gap over the equal-weight baseline. |
| What do we build first? | The look-ahead check, grouped operators, vectorised rank tests and SEC company facts. They need no other owner decision, carry low risk and close the most LEAD rows. Crypto may follow now. Futures follow once the question on LEAN's data is answered, for research and paper only (LEAD6). |

## Sources

- https://github.com/nautechsystems/nautilus_trader (LICENSE, CLA.md, python/pyproject.toml)
- https://github.com/freqtrade/freqtrade
- https://github.com/ccxt/ccxt (python/ccxt/okx.py, binance.py, bybit.py, kucoin.py, coinbase.py for broker ids)
- https://github.com/QuantConnect/Lean (Data/symbol-properties, Data/market-hours, Algorithm.Framework/Portfolio) and https://github.com/QuantConnect/lean-cli
- https://github.com/polakowo/vectorbt (LICENSE.md)
- https://github.com/microsoft/qlib (qlib/data/dataset/processor.py, contrib/model/double_ensemble.py, contrib/strategy/optimizer/enhanced_indexing.py) and https://pypi.org/project/pyqlib/
- https://github.com/stefan-jansen/zipline-reloaded and https://github.com/stefan-jansen/alphalens-reloaded
- https://github.com/mementum/backtrader
- https://github.com/OpenBB-finance/OpenBB
- https://github.com/rsheftel/pandas_market_calendars, https://github.com/robertmartin8/PyPortfolioOpt, https://github.com/skfolio/skfolio, https://github.com/dgunning/edgartools

## Review notes

The licences, release dates and line counts were checked through the GitHub API and raw files on 2026-12-15. The Stonks claims were checked against `C:\Git\Stonks` (feat/roadmap) and `origin/main` for `docs/requirements/lead.md`. Nothing in the repo was changed.

**Confirmed as written:**
- All the licences: LGPL-3.0, GPL-3.0 twice, MIT for CCXT and Qlib, Apache 2.0 for LEAN, lean-cli, zipline-reloaded and OpenBB, and Apache 2.0 with the Commons Clause for vectorbt.
- No NOTICE files in LEAN, OpenBB or zipline-reloaded.
- The brokerage repo licences, Apache or none, as listed.
- The Nautilus CLA.
- Freqtrade 2026.11, CCXT v4.5.97 and its 864 open issues, vectorbt v1.2.2, zipline 3.2.1, Nautilus 1.231.0 stable.
- Freqtrade's `exchange.py` is 4,409 lines, DoubleEnsemble is 277 and enhanced indexing is 201.
- LEAN's Black-Litterman and sector-weighting models exist in Python.
- Every LEAD requirement id cited exists in `lead.md` on main. (The file is not on feat/roadmap yet, so the links break until feat/roadmap syncs with main.)
- `FillModel`, `QpSolver`, `Regressor`, `_dump_blob` and the file paths all exist, and Stonks has exactly 3 fill models.

**Wrong facts, now corrected:**
1. **Qlib operators.** The row "Missing expression operators (`Slope`, `Rsquare`, `Resi`, `IdxMax`)" was wrong. All of them, and `IdxMin`, are already in `factors/expression.py`. I removed the row and noted it.
2. **`RobustZScoreNorm`.** It is not cross-sectional. It fits on a `fit_start_time` to `fit_end_time` window, so "fitted per date only" was wrong for it. It is now split out with a leak guard.
3. **LightGBM.** `features/ml.py` excludes LightGBM on purpose, because its wheel needs `libgomp` and the slim Docker image lacks it, and a `hist_gbm` kind already exists. The row now says optional extra, Docker change, keep only if it beats `hist_gbm`. Effort went from 1 day to 1 to 2. There is a new owner question.
4. **DoubleEnsemble.** Its Qlib code imports `lightgbm` directly. The port now goes through the `Regressor` seam.
5. **LEAN reference data.** "10,862 rows" is the whole symbol-properties file, mostly crypto, forex and CFDs. Only 219 rows are futures. Effort went from 2 days to 1, and "saves weeks" was dropped.
6. **Futures sessions.** The claim that `exchange_calendars` lacks futures sessions was overstated. It has `CMES`, `IEPA`, `XCBF` and `us_futures`, but not per-product hours.
7. **CCXT broker tags.** These are not only OKX. Binance, Bybit, KuCoin and Coinbase also carry default broker or partner ids. The row now strips all of them and adds a test.
8. **OpenBB release.** The headline release on 2026-09-30 is OpenBB V5 (`openbb-v5.0.0`). ODP Desktop 2.0.0 came out alongside it.
9. **Qlib release.** Added GitHub v0.9.8 (2026-10-08) and noted that PyPI stops at 0.9.7.
10. **Nautilus v2 Python.** It needs Python 3.13 to 3.15 (`>=3.13,<3.16`). I added the date of the latest release candidate.
11. **The `_dump_blob` wording.** It implied our models are not pickled. They are joblib, so pickle, protected by digest and containment checks. The safety is that we never load third-party model files.
12. **vectorbt.** "Use is allowed while Stonks is free" was misleading. Paid hosting or support of a free product is still "Sell" under the clause.
13. **backtrader.** "Last commit April 2023" now says 2023-04-19 on the default branch. The repo shows a push in 2024-08 on another ref.

**Decision and seam fixes:**
- Black-Litterman: LEAN's model is tied to its framework types. The row now adopts PyPortfolioOpt (MIT) or skfolio (BSD-3) behind `PortfolioConstructor`, with sector weighting split into its own small rebuild row.
- Grouped operators must use point-in-time sector and size data from the `_versions` tables (P12), which the old row did not say. The row also now names `factors/sql.py`, where `CSRank` already runs as a window.
- I extended the "Vendor types" never-copy row to the new libraries.
- I added an Apache rule: changed files must say what changed, and ported data files follow the same rule.
- I added SSPL to the CI licence block list.

**Missing options I added:**
- pandas_market_calendars (MIT) for futures sessions.
- PyPortfolioOpt and skfolio for Black-Litterman.
- alphalens-reloaded (Apache) as the tearsheet reference.
- edgartools (MIT) as a second SEC tag map reference.
- LEAN's Apache order and fill code as a permitted reference next to the clean-room rows.
- ALFRED vintages for point-in-time FRED data.

**Totals** were recomputed: research went from 23-34 to 21-32 days, futures from 15-19 to 14-18, and the whole plan from about 80-110 to about 80-105.
