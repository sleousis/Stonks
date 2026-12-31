# Strategies

Every strategy the lab can name, grouped by family. The list comes from `stonks.lab.catalog`: each public class in `strategies/examples/` plus the wrappers, 49 in all. All are long-only by default, so short signals mean "flat".

Four strategies can short: `ewmac_trend`, `tsmom` and the two long/short strategies below. Set `"short_mode": "short"` in their params. A short then opens only in a book that allows shorts (a portfolio with `allow_short`, or a lab dataset with `shorting`). Anywhere else the short legs are dropped. See [short selling](../design/shorting.md).

Ready-made ideas with their stored results: [built-in ideas](ideas.md).

## Run one

```bash
uv run stonks lab run momentum --start 2023-01-01 --end 2025-01-01 --tickers AAPL.US,MSFT.US
uv run stonks lab run quant_momentum --start 2020-01-01 --end 2025-01-01 --preset promotion --register
```

`--params '{"lookback_days": 126}'` sets parameters. `--params '{"asset_classes": ["equity"]}'` runs a strategy on asset classes outside its default set. Wrappers take the inner strategy in their params (`inner_class_path`, `inner_params`).

## When a backtest trades nothing

A backtest that fills no order says why, in its result (`no_trades`), its job line and the console. The causes it checks, in order:

| Code | What it means | What to do |
|------|---------------|------------|
| `not_fitted` | A model strategy (`learning_ranker`, `pip_miner`, `rsi_pca`, `trendline_meta_label`) that was never fitted holds nothing. | Run it in the lab, which fits it on the training window, or backtest a version put on trial. A plain backtest does not fit it: it has no training window, and fitting on the tested window would be look-ahead (P9, P12). |
| `outside_universe` | The strategy trades fixed tickers (`traded_tickers()`) and none is in the universe. | Backtest it on its own tickers. |
| `no_bars` | No bars of the interval the strategy reads for the names it trades. | Update the data, or set the strategy's `interval` to one the lake holds. |
| `short_history` | No name has the strategy's `required_history_bars` by the end. | Load history further back, or shorten the lookback. |
| `missing_data` | A table the strategy reads (`data_tables`) is empty. | Fill it. |
| `no_earnings`, `earnings_unranked` | `earnings_drift` found no usable reports in the window. | Load past reports (see [below](#earnings-drift)). |
| `no_signals`, `no_orders`, `no_fills` | The data was there, but the strategy gave no signal, its rules placed no order, or no order filled. | Look at the strategy's settings and the window. |

An API or MCP backtest whose strategy is `not_fitted` or `outside_universe` is refused before its job starts.

A backtest reads the history before its window through the point-in-time view, so a strategy with a long lookback acts from the first day. Nothing trades before the start.

A strategy that chooses among names gives no score to one whose last daily bar is more than 11 days old: it was taken over, delisted or halted, and its last prices say nothing about today. The one rule is `is_fresh` in `strategies/_common.py`. The rules built in the Studio do not use it yet. When a production run covers several names and none has a recent price, the price update failed: the run scores nothing and holds every position.

## Checked again every week

Stored prices are sometimes corrected later. Every Saturday the `trial_reruns` job runs each strategy on trial again, with its exact version, over the days since it went on trial. The Results tab draws the rerun next to the test book.

- It counts no look at the data and changes no strategy.
- A past day whose return moved is named under the chart with its old and new value, and kept for good. Only the day that moved is named, not the days after it that carry the change along.
- With a stored universe each name trades only on the days it was a member, so one that joins later moves no past day.
- After a change of the strategy's settings or fitted model, of the universe or the costs in the settings, or of the Stonks code, the next rerun starts a new comparison. So none of them is ever taken for corrected data.
- A rerun that fails keeps the last line and says so.

## Reference

| Id | What it does |
|----|--------------|
| `buy_and_hold` | Buys one ticker at a set allocation and holds it. |
| `fixed_mix` | Holds typed shares, such as `SPY.US 60%, AGG.US 40%`, keeps the rest in cash and trades back to them on a rhythm or past a drift limit. [Details](book-strategies.md#fixed-mix-and-market-switch). |
| `momentum` | Holds the ticker with the best six-month return, skipping the last month. Sells what drops out of the ranking. When the best one has no price, it buys the next best. |
| `donchian_breakout` | Long above the prior N-bar high, flat below the prior N-bar low. Commodity, crypto and bond by default (equity is opt-in). |
| `trendline_breakout` | Long when the close breaks a fitted, sloped resistance line, flat below support. Commodity, crypto and bond by default (equity is opt-in). |

## Fundamentals

| Id | What it does |
|----|--------------|
| `quality_value` | Point-in-time value (earnings and FCF yield) plus quality (ROE, margin, leverage); holds the top K. |

## Factors ([details](../factors.md))

| Id | What it does |
|----|--------------|
| `factor` | Holds the top slice of a universe by any library factor or formula, equal weight, month-end rebalance. |
| `low_vol_defensive` | Calm stocks: `factor` fixed to `low_vol_60`. Holds the fifth of the universe with the lowest 60-day volatility. |
| `seasonality` | Same month last year: `factor` fixed to `seasonality_12m`. Holds the names that rose most in the coming calendar month a year ago. |
| `learning_ranker` | A gradient-boosting model ranks the universe from many factors (Alpha158 by default), trained on purged windows, retrained through the model lifecycle ([details](learning-ranker.md)). |
| `filing_events` | Holds a stock for a few days after a chosen kind of 8-K filing (earnings by default), read by SEC acceptance time. Built for the event study. See [EDGAR filings](../edgar.md). |
| `earnings_drift` | Post-earnings drift: buys a company whose earnings surprise is in the top bucket against other recent reports and holds it 40 weekdays. Reads the earnings calendar point in time. See [below](#earnings-drift). |

## Mean reversion

| Id | What it does |
|----|--------------|
| `rsi2_reversion` | Connors: buys when the close is above its 200-day average and the 2-day RSI is below 10, sells at the first close above the 5-day average or an RSI above 70. Made for equity index ETFs. |

```bash
uv run stonks lab run rsi2_reversion --start 2015-01-01 --end 2025-01-01 --tickers SPY.US,QQQ.US,IWM.US,DIA.US
```

The position is rebuilt from the bars on every call, so a restart holds what the rules say. Tunable: `entry_rsi`, `exit_rsi` and `exit_ma_bars`. The 200-day and 2-day lengths are fixed, as Connors set them.

## Earnings drift

`earnings_drift` reads `earnings_calendar`, so load past reports first: `uv run stonks calendars refresh --start 2018-01-01`. The daily refresh only fetches from a week back to five weeks ahead. A report is ranked only with 4 earlier reports of its company, so the calendar must start at least a year before the backtest. Without that it trades nothing and says so (`no_earnings` or `earnings_unranked`).

1. The surprise is reported EPS less the estimate, divided by the spread of the company's last 8 surprises (at least 4). This is the standardized surprise.
2. It is ranked against every report from the 90 days before, from the companies in `universe` (or the whole calendar when it is empty). The top of 10 buckets, with a positive surprise, is a pick. It needs at least 20 such reports.
3. A report counts from the latest moment its timing allows (P12). A daily decision on the report day sees it and fills at the next open. Mid-session, a report due in the session or after the close is not known yet.
4. The hold of `hold_days` (40) weekdays starts at the first session that can react: the report day for a report before the open, the next weekday for one after the close.

Set `universe` to the run's tickers in the lab, so the tests on modified bars rank against the same reports.

## Book strategies ([details](book-strategies.md))

| Id | What it does |
|----|--------------|
| `quant_momentum` | Gray and Vogel: 12-2 momentum, top decile, frog-in-the-pan filter, quarterly rebalance. |
| `stocks_on_the_move` | Clenow: regression slope times R², moving-average and gap filters, ATR-parity sizing. |
| `quant_value` | Gray and Carlisle: EBIT/TEV value after forensic screens, with quality; Piotroski and magic-formula modes. |

## Swing framework ([details](investments-swing.md))

| Id | What it does |
|----|--------------|
| `investments_swing` | Swing framework: the owner's playbook as one strategy. Base, range and flag breakouts, pivot retests and KDJ oversold rebounds, each with a structural stop, a maximum entry and 2R after costs, sized by risk under a market exposure layer and a 6% monthly budget, with partial, trailing, earnings and time exits. `rule_preset=classic` keeps the earlier three-setup rules. |

## Trend following ([details](book-strategies.md#cross-asset-trend-following-bl-40))

| Id | What it does |
|----|--------------|
| `ewmac_trend` | Carver's EWMAC forecasts at several speeds, per instrument. Equity, crypto, commodity. |
| `tsmom` | Time-series momentum: each instrument against its own past return. Equity, crypto, commodity. |
| `ath_trend` | Buys weekly closes at all-time highs, exits on a wide ATR trailing stop. Equity and crypto. |
| `dual_momentum` | Antonacci's Global Equities Momentum. Holds US stocks (SPY) or world stocks (EFA), whichever rose more over 12 months, while it beats cash (BIL). Holds bonds (AGG) otherwise. Month-end switch, lookback tunable. It trades only its four ETFs, so backtest it on them (`SPY.US,EFA.US,BIL.US,AGG.US`), not on a stock index. |
| `market_switch` | One yes or no about the market picks one of two sets of names. [Details](book-strategies.md#fixed-mix-and-market-switch). |
| `forecast_blend` | EWMAC and TSMOM rules combined with weights fitted after costs, and rules too costly for an instrument dropped ([details](forecast-weights.md)). Equity, crypto, commodity. |

## Forecasting models ([details](../forecasting.md))

| Id | What it does |
|----|--------------|
| `forecast_signal` | Buys when a forecaster (the Theta baseline, Chronos, TimesFM or Kronos) expects a rise over the next bars. The model is fixed per run and must pass `forecast_skill`. Equity, crypto, commodity. |

## Intraday ([details](intraday.md))

They decide on minute bars inside the regular session of the ticker's exchange, read closed bars only, and are flat before every close. The lab splits their windows by whole sessions.

| Id | What it does |
|----|--------------|
| `intraday_orb` | Opening range breakout: buys the first close above the high of the first 30 minutes, stops at the range low, one trade a session. Equity and commodity. |
| `intraday_vwap_reversion` | Buys a stretch below the session VWAP, sells back at VWAP, with a stop further below. Equity. |
| `intraday_momentum` | Gao, Han, Li and Zhou: holds the last half hour when the first half hour's return from the previous close is positive. Equity and commodity. |

## Long/short

Both are long-only until `short_mode` is `short`.

| Id | What it does |
|----|--------------|
| `ls_momentum` | Jegadeesh and Titman: long the top 12-1 momentum names, short the bottom ones, half the gross on each leg, monthly rebalance. |
| `pairs_reversion` | Pairs trading after Gatev, Goetzmann and Rouwenhorst, and Chan. Long the cheap leg and short the rich one when a mean-reverting spread stretches past its entry z-score. Pairs are set as `A.US:B.US`. |

## neurotrader888 indicators ([details](nt888-indicators.md))

These and the chart patterns below each trade one `ticker` (BTC-USD.CC or ETH-USD.CC by default) on 1h bars by default. Backtest them on that ticker, and set `interval` to `1d` when the lake holds only daily bars.

| Id | What it does |
|----|--------------|
| `volatility_hawkes` | Breakout when a Hawkes-process volatility measure spikes. |
| `visibility_graph_path` | Signal from the path length of a price visibility graph. |
| `vsa` | Volume spread analysis: volume against range. |
| `market_profile_sr` | Trades penetrations of market-profile support and resistance. |
| `intramarket_difference` | Trades one market on its trend relative to another. |
| `ma_crossover` | Long while the fast moving average is above the slow one. |

## Chart patterns ([details](nt888-patterns.md))

| Id | What it does |
|----|--------------|
| `head_shoulders` | Long the breakout of an inverse head and shoulders. |
| `flag_pennant` | Long the breakout of a bull flag or pennant. |
| `harmonic_xabcd` | Long bullish harmonic XABCD patterns. |
| `market_structure_break` | Long a break of hierarchical market structure. |

## Machine learning ([details](nt888-filters-ml.md))

| Id | What it does |
|----|--------------|
| `pip_miner` | Mines perceptually important point patterns and trades the best cluster. |
| `trendline_meta_label` | Trendline breakouts filtered by a random-forest meta-label model. Takes a trade only above the barriers' break-even probability plus a margin, weights trades by uniqueness, fits each CV segment separately and reports a purged CV score. Optional bet sizing. |
| `rsi_pca` | PCA over many RSI periods and a linear read-out with quantile thresholds (see its module docstring). |

## DeFi ([details](nt888-tvl.md))

| Id | What it does |
|----|--------------|
| `tvl_deviation` | Mean reversion of a crypto price against its DeFi-TVL-implied price. Needs `stonks ingest tvl`. |

## Wrappers

A wrapper gates an inner strategy. It takes the inner strategy's asset classes. A strategy sits inside at most 3 wrappers, and a wrapper never sits inside a copy of itself: a deeper or looping chain is refused with a plain message before anything runs. The strategy page says the chain in words, for example "Momentum, only when the market is above its 200-day average": each wrapper writes its own part in `clause_words`.

| Id | What it does |
|----|--------------|
| `macro_regime_filter` | Goes flat when a point-in-time macro series (from `macro_indicators`) says risk off. |
| `feature_regime_filter` | Goes flat per ticker when a complexity feature (permutation entropy, reversibility, runs) says risk off. [Details](nt888-filters-ml.md). |
| `last_trade_filter` | Takes the inner strategy's entry only after its previous trade lost (or won). [Details](nt888-filters-ml.md). |
| `regime_filter` | Blocks buys, exits or scales down when at least k of n regime conditions (macro, benchmark trend, volatility, yield curve, weekly trend, VIX term structure) say risk off. [Details](book-strategies.md#regimefilter-bl-42). |
| `latent_regime_filter` | Blocks buys (or exits) when a Markov-switching model of a reference market's returns puts the high-volatility state above a threshold. Fitted on the train window only, filtered probabilities only (BL-46). |
| `trailing_stop` | A volatility-scaled trailing stop around any strategy. After a stop-out the ticker waits for a fresh entry. [Details](book-strategies.md#trailingstopwrapper). |

The `vix_term_structure` regime condition triggers when spot VIX is above 3-month VIX (an inverted curve). It reads `vix_spot` and `vix_3m` from `macro_indicators`. Load them with `stonks ingest macro --source yahoo --countries USA --indicators vix_spot,vix_3m`.

## Options (roadmap 17.5)

Options strategies have their own catalog (`stonks.options.strategies`) and their own backtest, so the lab list above does not include them. They are research only: off by default, never in the tick. Each one returns intents such as "sell a 0.30 delta call 35 days out", and the structure registry picks the contracts from the day's chain. See [the options design](../design/options.md).

| Id | What it does |
|----|--------------|
| `covered_call` | Holds round lots and writes one call per 100 shares near 0.30 delta, 35 days out. Buys back at half the credit or near expiry. |
| `cash_secured_put` | Sells puts near 0.25 delta secured by cash, with an optional trend filter. Assigned shares get covered calls (the wheel). |
| `protective_put` | Holds round lots and buys puts only while the close is below its moving average. |
| `vertical_spread` | Debit spreads in the direction of time-series momentum: a bull call spread when the trend is up, a bear put spread when it is down. |
| `vol_premium_condor` | Sells an iron condor when at-the-money implied vol is rich against realized vol. |

```bash
uv run stonks options strategies
uv run stonks options backtest covered_call --underlyings AAPL.US --start 2025-01-01 --end 2025-12-31 --validate
```

`--validate` runs the survival tests that apply to an options equity curve: out of sample PSR, deflated Sharpe, wider fills, missing quote days and doubled fees.

## Not in the catalog

- **`RuleStrategy`** (`strategies/rule_based.py`): a strategy defined by a JSON spec (indicators including efficiency ratio and KAMA, entry and exit rules, sizing, percentage stops and vol or ATR trailing stops). The indicators also cover five company figures (earnings yield, free cash flow yield, return on equity, gross margin, leverage) for equities, read from the reports known at the decision (P12). A company without a figure gives no signal. Its stops count from the average price the portfolio really paid, read from its fills, and a trailing stop from the highest close since that buy, so the daily run, a model book, the intraday engine and a backtest stop at the same place (`core/entries.py`). A split moves that price, a dividend and a partial sale do not. When no fill explains a holding, the strategy guesses the entry from its own signal, logs `rule_strategy.entry_unknown`, and the run summary names the ticker (`entry_price_unknown`). Its score keeps the order of the ranking value but stays under 1% (`RULE_SCORE_CAP`), because a rule forecasts no return. A raw price or volume can never take a shared `single_winner` book by its size alone (P32). Built, backtested and put on trial from **Build a strategy** (the Studio) in the console.

## Add your own

The lab grows one module at a time. No list is edited anywhere. A test fails when a catalog id is missing from the reference tables above, so add a row with one plain sentence for every new id.

| To add | Write | It is found by |
|---|---|---|
| A strategy | a `BaseStrategy` subclass with an `id` in `strategies/examples/` | `lab/catalog.py` |
| A wrapper | an `InnerStrategyWrapper` subclass with an `id` in a new `strategies/` module | `lab/catalog.py` |
| A Studio template | a module in `strategies/rules/templates/` with `TEMPLATE = RuleTemplate(...)` | `strategies/rules/templates/__init__.py` |
| An objective | a class with `@register_objective("name")` in `lab/objectives.py` (or any module it imports). `cv=True` also offers `cv_name`, the same score on purged folds | `lab/objectives.py` |
| A tuner | a class with `@register_tuner("name")` in a new `lab/tuning/` module, with an `Options` model for its settings | `lab/tuning/registry.py` |
| A survival test | a class with an `id` and a `run` method in a new `lab/survival/` module | `lab/survival/registry.py` |

The API, the CLI, MCP and the console then accept the new name with no other change. `GET /api/lab/objectives` and `GET /api/lab/tuners` (`stonks lab objectives`, `stonks lab tuners`) list them. The first line of a class's docstring is its label in the console, the next paragraph its description. A lab request sets a tuner's settings in `tuner_options`, checked by the tuner's `Options` model. The old flat `grid_size`, `sampler` and `prune` fields still work.

### Plugins from a pip package

An outside package can add the same four things without a change to Stonks. It names its classes under these entry point groups:

| Group | Adds |
|---|---|
| `stonks.strategies` | strategies, keyed by their `id` |
| `stonks.objectives` | objectives, named by the entry point (`cv = True` on the class adds the `cv_` variant) |
| `stonks.tuners` | tuners, named by the entry point |
| `stonks.survival_tests` | survival tests, keyed by their `id` |

```toml
# pyproject.toml of the outside package
[project.entry-points."stonks.strategies"]
my_trend = "my_pkg.trend:MyTrend"

[project.entry-points."stonks.objectives"]
omega = "my_pkg.objectives:OmegaObjective"
```

After `uv pip install my-pkg`, `stonks lab run my_trend ...` works. Each group is read once per process (`lab/plugins.py`) and every plugin is logged by name with its package. A plugin that fails to load is logged and skipped. A plugin never replaces a built-in of the same name. The catalog stays the allow-list: only classes named by an installed entry point are imported, never a `module:Class` sent in a request.

## Portfolio constructors

A constructor turns the strategies' signals into target weights (`portfolio/`). Registered ones:

| Name | Sizing |
|------|--------|
| `single_winner` (default) | The strategy with the best pick takes the book and its own `decide` makes the orders. |
| `equal_weight_top_n` | Equal weight across the N best positive scores. In long/short mode also shorts the `n_short` lowest z-scores. |
| `inverse_vol` | Weight proportional to 1/volatility across the top N, scaled to a gross limit. |
| `vol_target` | Carver's position sizing from forecasts to a volatility target. In long/short mode a negative forecast is a short. |
| `atr_parity` | Equal daily risk per position: weight = risk factor x price / ATR. |
| `hrp` | Hierarchical risk parity: clusters names by correlation, then splits weight by inverse variance. Never inverts the covariance. |
| `erc` | Equal risk contribution: each name adds the same share of portfolio variance. |
| `mean_variance_costs` | Mean-variance on expected returns from the scores, net of spread and impact costs, with a turnover cap (cvxpy). |

`hrp`, `erc` and `mean_variance_costs` read a covariance estimator, including the `pca` and `style` factor risk models.

Every constructor takes `long_only`, `max_gross`, `min_net`, `max_net` and `neutral` (`none`, `dollar` or `beta`). A book that may short runs its constructor with `long_only = false`. Gross may then go above 1.0 (up to 4.0, and never above the global `max_gross`, which defaults to 1.0), net stays inside `[min_net, max_net]`, and `dollar` or `beta` shrinks the bigger leg until the legs match. `beta` works on `equal_weight_top_n` and `vol_target`. A book that cannot short always runs long-only at no more than 1.0 gross.

`[production.construction]` sets the constructor for every book. A portfolio's `portfolios.construction_json` is merged on top, and a backtest picks one in `BacktestConfig.construction`.

## Rebuilt from blocks

These examples can be drawn in the Studio and hold the same names on the same days. `tests/integration/test_examples_as_flows.py` rebuilds each one and compares the two backtests. That is 9 of 49. The others need something no block does yet, and the table names it.

`momentum` is compared on one name, and `tsmom` with a daily decision. `factor` is compared with its default figure. One more limit: a strategy made of blocks sizes with its How much block, so the amounts can differ where the example sizes in its own way.

| Example | Block that is missing |
|----|--------------|
| `ath_trend` | an all-time high over the whole history of a name |
| `buy_and_hold` | Rebuilt |
| `donchian_breakout` | Rebuilt |
| `dual_momentum` | pick between names by a rule about other names |
| `earnings_drift` | earnings surprise |
| `ewmac_trend` | several forecasts added up, with sizes that aim at one level of swing for the whole portfolio |
| `factor` | Rebuilt |
| `feature_regime_filter` | a filter around another strategy |
| `filing_events` | company filings as an event |
| `fixed_mix` | a typed share per name, traded back to when it drifts |
| `flag_pennant` | chart patterns |
| `forecast_blend` | weights fitted after costs |
| `forecast_signal` | the chance of a rise that a forecast gives |
| `harmonic_xabcd` | chart patterns |
| `head_shoulders` | chart patterns |
| `intraday_momentum` | the time of day in a session |
| `intraday_orb` | the time of day in a session |
| `intraday_vwap_reversion` | the average price paid in the session (VWAP) |
| `intramarket_difference` | a figure of one named market subtracted from another |
| `investments_swing` | chart patterns, selling in parts, and a monthly risk budget |
| `last_trade_filter` | a filter around another strategy |
| `latent_regime_filter` | a trained model of market states |
| `learning_ranker` | a model trained on your own data |
| `low_vol_defensive` | Rebuilt |
| `ls_momentum` | going short on a ranked list (only pairs can short) |
| `ma_crossover` | Rebuilt |
| `macro_regime_filter` | interest rates and other economy figures |
| `market_profile_sr` | the volume traded at each price |
| `market_structure_break` | swing highs and lows |
| `market_switch` | two sets of names, picked by one answer about the market |
| `momentum` | Rebuilt |
| `pairs_reversion` | a hedge ratio fitted to the two stocks (the pair block compares averages) |
| `pip_miner` | a model trained on your own data |
| `quality_value` | figures clipped to a range before they are added up |
| `quant_momentum` | a second ranking among the names the first one kept |
| `quant_value` | the accounting screens for fraud and distress |
| `regime_filter` | a filter around another strategy |
| `rsi2_reversion` | Rebuilt |
| `rsi_pca` | a model trained on your own data |
| `seasonality` | Rebuilt |
| `stocks_on_the_move` | a second trading rhythm that only resizes what is held |
| `trailing_stop` | a filter around another strategy |
| `trendline_breakout` | a line fitted to recent highs or lows |
| `trendline_meta_label` | a model trained on your own data |
| `tsmom` | Rebuilt |
| `tvl_deviation` | the money locked in a crypto network (TVL) |
| `visibility_graph_path` | the path length of a price graph |
| `volatility_hawkes` | a memory of past swings that fades (Hawkes process) |
| `vsa` | the size of the day's range against its volume, fitted day by day |
