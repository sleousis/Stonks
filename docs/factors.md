# Factors

A factor is a number per ticker per date that should rank future returns. Stonks computes factors once over a whole universe, keeps the panels in a cache, and tests them with a tear sheet before any strategy trades them.

```mermaid
flowchart LR
  L[Lake: bars, statements, membership] --> E[Engine: formula to DuckDB SQL]
  E --> P[Panel: dates x tickers]
  P --> C[(Panel cache)]
  P --> T[Tear sheet]
  P --> S[FactorStrategy]
  P --> D[Dataset for a model]
```

## The library

Every factor lives in a module of `stonks/factors/library/`. Each module is a set:

| Set | What is in it |
|-----|---------------|
| `alpha158` | 157 price and volume features ported from Qlib's Alpha158: candle shapes, price ratios and 29 rolling features at 5, 10, 20, 30 and 60 bars. |
| `classic` | Momentum (12-1, 6-1), one-month reversal, low volatility, distance from the 52-week high and size (log dollar volume), each with a hypothesis. |
| `fundamentals` | The value, quality and forensic scores (EBIT/TEV, book to market, Piotroski F, Altman Z, accruals, Beneish M and more), equities only. |
| `published` | Published anomalies that EODHD bars and statements can build: the MAX effect, Amihud illiquidity, seasonality, long-term reversal, asset growth, gross profitability and net share issuance. |
| `setups` | Named chart setups: engulfing, hammer and shooting star, morning and evening star, inside bar, NR7, the volatility contraction pattern and the squeeze. |
| `screen` | The screener's figures that say which end should earn more and why, each under its own metric id (`pe_ratio`, `dividend_yield`). Each value is the one the screener shows for the same name and day. |
| `filings` | Insider net buying from Form 4 trades (`stonks ingest edgar`). |

A new factor or set is one new module with a `factors()` function. Nothing else is edited.

Each factor has a `direction`: `+1` when higher values should earn more, `-1` when lower should (`low_vol_60`, `accruals`).

```bash
uv run stonks factors list [--set alpha158] [--family momentum] [--kind fundamental]
uv run stonks factors show mom_12_1
```

## Provenance

A factor taken from a paper carries its source: the paper, its sample years, the year it was published and what it reported. `stonks factors show` prints it.

```bash
uv run stonks factors show gross_profitability
```

Sixteen factors have a source today: the whole `published` set, and 12-1 and 6-1 momentum, one-month reversal, low volatility, the 52-week high, book to market, accruals, net operating assets, the F-score and insider net buying.

These are ports of the published definitions, not replications. The papers use CRSP and Compustat over long samples. EODHD history is shorter, so most of it falls after publication.

## Chart setups

Traders ask about candlestick patterns and breakout setups all the time. The `setups` set turns each one into a factor, so a tear sheet or the bench can answer with evidence.

- Directional setups are signed: `+1` bullish, `-1` bearish, `0` none.
- NR7, the inside bar and the squeeze have no direction of their own. They take the sign of the trend (the close against its moving average).
- The volatility contraction pattern is `1` or `0`.

Each setup is also a screener metric, `setup_<id>`, for example `setup_nr7`. Expect most to show no edge after costs. Published tests found little value in candlestick patterns.

## The expression language

A formula uses the fields `$open`, `$high`, `$low`, `$close` and `$volume` and functions such as `Ref`, `Mean`, `Std`, `Sum`, `Max`, `Min`, `Rank`, `CSRank`, `Corr`, `Slope`, `Rsquare`, `Resi`, `Quantile`, `IdxMax`, `IdxMin`, `Delta`, `Log`, `Abs`, `Sign`, `Greater`, `Less` and `If`. It compiles to DuckDB window SQL.

### Across names on each date

These work on each date's members (REQ-LEAD-RANK-3):

| Function | What it gives |
|---|---|
| `CSRank(x)` | Percentile rank, 0 to 1 |
| `CSZScore(x)` | Distance from the mean in standard deviations |
| `CSDemean(x)` | `x` minus the mean |
| `CSWinsorize(x, lo, hi)` | `x` clipped to its `lo` and `hi` quantiles, such as 0.05 and 0.95 |
| `Mask(x, cond)` | `x` where `cond` is not 0, else empty |

Each cross-section function takes an optional last argument, a group:

- `sector`: the sector known when the bar closes, from the sector versions (P12). A daily bar sees every version seen that day. An intraday bar sees only versions seen by its own close.
- `size`: small, mid or large, by the mean dollar volume of the last 20 bars, split into three equal groups each date.

```bash
uv run stonks factors check 'CSRank($close / Ref($close, 20), sector)'
```

A name with no group, or whose group has fewer than 10 names with a value that date, is compared with the whole universe instead. The engine flags those cells (`group_fallbacks` in `factors/engine.py`) and logs how many there were.

An empty cell is left out of every cross-section. So `CSZScore(Mask(x, cond))` uses the mean and spread of the names that pass `cond` only, and the rest stay empty. `CSDemean` and `CSWinsorize` need a value without units, such as a ratio, because each name's price level is in its own adjusted units.

The names follow zipline's grouped `rank`, `zscore`, `demean` and `winsorize`. They were rebuilt from the idea, and no code was copied.

```bash
uv run stonks factors check '$close / Ref($close, 20) - 1'
```

Two rules keep a formula honest:

- **No look-ahead.** A negative `Ref` offset reads the future and is refused. Only the evaluation label may do that.
- **No raw levels.** A formula that compares a price or volume level with something of another scale would change value after a later split. Use a ratio, such as `$close / Ref($close, 20)`.

Anywhere a factor id is accepted, a formula works too.

In the console the formula editor checks as you type. It waits for a pause in typing and sends at most two checks a second. The server answers a formula it has seen before from memory, so typing the same text again costs nothing. Only the API's safety ceiling of 600 requests a minute applies on the server, with no per-person limit (owner decision API3).

## Point in time

- A value on date `t` uses only data known at the close of `t` (P12). An intraday decision sees only closed daily bars.
- Bars are adjusted for splits and dividends as they were known on each date.
- With a stored universe, a ticker counts only while it was a member (from `start_date` up to the day before `end_date`). History before it joined still feeds rolling windows.
- Fundamentals count from the day after their filing.
- A US company's statement figures are the ones it filed with the SEC, known by the decision. The vendor's values fill only what the SEC data lacks.
- Insider trades count from the acceptance time of the Form 4 that reported them, every lot of a report once. An amended trade counts from its amendment ([edgar.md](edgar.md#insider-trades-and-amendments)).

## Panel cache

A panel is keyed by the factor, universe, window and interval plus a fingerprint of the rows it read. When bars, corporate actions, statements or membership change, the fingerprint changes and the old panel is dropped. A hit is always the panel today's data would give.

```toml
[factors]
cache = "parquet"                  # or "memory", or "off"
# cache_dir = "data/factor_panels" # default: factor_panels next to the lake
cache_max_gb = 5.0                 # disk space for the Parquet panels
```

A write over `cache_max_gb` deletes the panels nobody used for the longest time. The folder is safe to delete at any time.

## Tear sheets

```bash
uv run stonks factors tearsheet mom_12_1 --universe-id sp500 \
  --start 2018-01-01 --end 2025-01-01 --horizons 1,5,21 --html mom.html
```

A tear sheet shows, for any factor:

| Part | What it answers |
|------|-----------------|
| IC per horizon | Does the factor rank returns 1, 5 or 21 bars ahead? Mean IC, ICIR, hit rate and a Newey-West t-stat. |
| IC by sector, asset class and size | Does it work everywhere, or only in one corner? Size is market cap when the lake has it, else dollar volume. |
| Returns per quantile | Mean forward return of each bucket, the top minus bottom spread, and cumulative returns. Names with the same value share the buckets between them. |
| Alpha and beta | The long-short book on the equal-weight universe. |
| Monthly IC heatmap | Is the edge steady, or a few good months? |
| Turnover | How fast the ranking and the top bucket change. |
| After costs | The book that buys the best bucket and sells the worst, held `every_bars` bars at a time, before and after the cost of its turnover. |

Returns start at the next open and never read past the window end. The whole universe shares one clock: a date is sampled every `every_bars` steps, and a horizon counts the same steps, so the periods follow each other and never overlap. In a universe that mixes stocks and crypto the clock ticks when the stocks trade, and each name earns what it did between its own next opens after two ticks. A crypto name then earns seven days in five steps. Intraday bars of the two that never start at the same time cannot be ranked together, and the sheet says so. The factor bench and `stonks lab ic` use the same rule. Universes under 10 tickers come back `n/a`. Values are raw: a `-1` factor that works shows a negative IC. The sector of each name is the one known on each date, read from `instrument_sector_versions` (P12). Asset class is today's label: it has no history.

**Names with the same value.** A setup is -1, 0 or 1 and an F-score is 0 to 9, so many names tie. Each tied name gets the same share of every bucket its ranks cover (`stats/buckets.py`), so the order of the tickers never changes a result. The IC by size cannot split a name, so names of the same size go to one group together. When a bucket holds nothing but shared names, the sheet counts the date (`tied_dates`) and says so. Signal checks and rank tests use the same rule.

**One read.** The formulas of a bench, a dataset, a ranking system or a screen share one read of the bars, and each one still gets the values it has alone.

**Statement factors.** The factors that read one strategy's scorecard (ten of the eleven in `fundamentals`) share one pass over the names and dates in a bench, a dataset or a ranking system. A tear sheet job can be stopped while it works, also in the middle of a query.

**After costs.** Each period both legs of the book replace a share of their names. Selling the old ones and buying the new ones is two trades, so a period costs `2 x (long turnover + short turnover) x one-way cost`. The one-way cost is the half spread plus the fees in bps of `[backtest.costs]` for the universe's most common asset class. Market impact and flat fees per trade are left out, because a tear sheet has no book size. The section shows the mean per period before and after costs, its t-stat and the yearly figure. The HTML report and the console show it.

For a factor with a source, the tear sheet adds **Source and decay**: the IC and the top minus bottom spread split into the paper's sample, the years after it and before publication, and the years after publication. McLean and Pontiff found returns about a third lower after publication.

## Rank tests

A rank test asks what a factor would have earned as a portfolio, after costs. On each decision bar it splits the scored names into 5, 10 or 20 equal buckets (bucket 1 holds the lowest values) and holds each bucket at equal weight until the next decision. A name whose value ties across several buckets sits in each of them at its share, so its number of names can be higher than an equal split.

```bash
uv run stonks factors ranktest mom_12_1 --universe-id sp500 \
  --start 2015-01-01 --end 2025-01-01 --buckets 10 --every-bars 21 --benchmark SPY.US
```

```mermaid
flowchart LR
  S[Scores at each decision] --> K[Buckets 1 to N]
  K --> B[One book per bucket]
  U[Every scored name] --> E[Equal-weight book]
  B --> C[Fill at the next open, priced by backtest.costs]
  E --> C
  C --> R[Yearly return, excess, names, turnover, cost]
  R --> H[Whole window, first half, second half]
```

Each bucket is simulated by `lab/vectorized.py` with the backtest's own cost model, so its return is after spread, impact, fees and commissions. The equal-weight universe gets the same costs, so the excess over it is fair. The benchmark is a buy and hold of a ticker, `EW` or `auto`. A test checks the books against the event engine on the same cases. Two simplifications: buys that cash cannot pay shrink together, and every order fills in full at the open. Prices are total return, so dividends are reinvested.

The result also names the money at which the top bucket's costs double (`capacity`). `lab/capacity.py` runs the same book with the same cost model and more money, multiplying by 4 until the yearly cost is twice what it paid at the tested amount (`--cash`), then narrowing the gap to within 25%. With no market impact in the cost model the costs never double, and the result says so.

A test takes up to 5,000 names on daily bars and 1,000 on any other interval (`[lab.limits]`). In the app it is a queued job (`factor_rank_test`) that waits while the PC is short of memory. From the shell a test of more than 1,000 names waits for 4 GB of free memory first.

The factor can also be one of your ranking systems, by its id:

```bash
uv run stonks factors ranktest rks_1a2b3c --universe-id sp500 --start 2015-01-01 --end 2025-01-01
```

Every tested change of a system's factors, weights, scope or buckets is a trial of that system **and of its copies**, so the count beside the return is the number of tries behind the idea and not behind one name (REQ-LEAD-RANK-8). A copy is a system saved with `--copy-of`, or any tree you saved before.

Each test is one trial in the `factor_bench` family (P2), scored by the top bucket's yearly return less the bottom bucket's. `--no-record` skips the ledger for a dry look. The result shows how many rank tests of the factor the ledger holds next to the return, so a good figure after many tries reads as what it is (REQ-LEAD-RANK-8). A window that reaches into the lab's lockbox (REQ-LAB-DATA-12) stops the day before it starts, and the result says so. A window that starts inside it is refused.

`--compare-universe ID` runs the same test, unchanged, on a second stored universe and prints both side by side, bucket by bucket (REQ-LEAD-RANK-9). Each run is a trial of its own.

```bash
uv run stonks factors ranktest mom_12_1 --universe-id sp500 --compare-universe stoxx600 \
  --start 2015-01-01 --end 2025-01-01 --buckets 10
```

Large universes are read 250 names at a time, and the formulas of a ranking system share that read. The price tables of the last two universes tested stay next to the factor panels (`[factors] market_panels`), so another test on the same names and dates skips the read. They are used only while the bars, corporate actions and code are unchanged.

`uv run python -m tools.rank_test_bench` times the bucket books on synthetic prices, and `--end-to-end` the whole test of ten factors on a scratch lake, first with no cache and then with it.

### Run a stored rank test again

A recorded test keeps its request, a fingerprint of the bars, corporate actions and statement versions it read, the code version and every figure. Run it again on today's data:

```bash
uv run stonks factors ranktest-verify lab_1a2b3c [--tolerance 1e-9 --json check.json]
```

On unchanged data and code it prints `same numbers`. When a vendor changed its data, it names the tickers whose data changed and lists each figure that moved (spread, and each bucket's yearly return, turnover and cost per period) with its size, and exits with code 1. The rerun is not a new trial. Tests recorded before this check existed have no fingerprint and are refused.

## The factor bench

The bench scores many factors at once on one universe and window, and says which still work. In the console it is **Compare factors** (`/lab/factors/bench`), where it runs as a job with progress and Cancel.

```bash
uv run stonks factors bench classic,published,setups --universe-id sp500 \
  --start 2015-01-01 --end 2025-01-01 --horizon 21 --q 0.1
```

```mermaid
flowchart LR
  F[Every named factor] --> I[IC and HAC t-stat at one horizon]
  I --> B[Benjamini-Hochberg at q]
  B --> A[alive]
  B --> R[reversed]
  B --> D[dead]
  I --> L[(Trial ledger: one trial per factor)]
```

| Label | Meaning |
|-------|---------|
| `alive` | Significant after the false discovery rate control, with the sign its hypothesis predicts. |
| `reversed` | Significant, but with the opposite sign. |
| `dead` | Not significant after the control. |
| `n/a` | No IC: no values or too few names. |

The default factors are `classic,fundamentals,published,setups`. `all` benches the whole library. For a factor with a source the bench also shows its IC after publication.

The result also shows, for every factor:

- **The score by horizon** (`--horizons`, default 1, 5, 21 and 63 bars). A score is the mean IC turned by the factor's direction, so above 0 it worked as it claims. Only the main horizon is tested and labelled. The others are there to read, not to pick from.
- **The score by year**, at the main horizon.
- **The yearly return before and after costs** of the best fifth of the names less the worst fifth, with the backtest's own spread and fees.
- **The factors most like it.** Likeness is the mean correlation of two factors' ranks on up to 60 dates. Factors at 0.7 or more stand under the best of them, because they make the same bet.

A factor that cannot be computed on these names gets `n/a` with a reason, and the rest still run. One bench takes at most 400 factors.

**It stops at the lockbox.** The window is cut to end the day before the lab's lockbox, and the result says so. A window that starts inside it is refused. The command line keeps to the same rule.

Every factor benched is one trial in the trial ledger, in the research family `factor_bench` (P2). The count of factors ever looked at survives across runs, so a later test can deflate for it. `--no-record` skips the ledger for a dry look. When the ledger cannot be written, the result still returns and says that its tries were not counted. A cancelled bench counts nothing.

## Values at a date

```bash
uv run stonks factors values low_vol_60 --universe-id sp500 --as-of 2025-01-02
```

Names come back best first in the factor's direction.

### Where a value comes from

A factor on statements reads each figure from the company's SEC filing where Stonks holds one, and from the data vendor where it does not. One figure never mixes the two. Payments the SEC reports as positive figures (capital expenditure, dividends paid) are read as negative cash flows, as the lake stores them.

Four rules keep the two sources apart:

- **One period.** A company whose year ended on 24 September and a vendor that stamps 30 September mean the same year. Period ends up to 10 days apart are one period, and the row keeps the vendor's date.
- **Annual rows come from annual reports.** A balance at the end of June, or the twelve months to June in a quarterly report, never becomes a fiscal year.
- **Dollars only.** A company whose vendor statements are in another currency keeps the vendor's values, because its dollar figures at the SEC are a convenience translation.
- **Share counts as first filed.** A report after a split restates last year's count in new shares. Stonks reads the count as it was first filed and applies the split itself, so the split counts once.

```bash
uv run stonks factors sources piotroski_f --ticker AAPL.US --as-of 2025-01-02
```

For the newest two periods of each frequency (`--periods`), each figure shows its source (`sec` or `vendor`), the filing's accession number for an SEC figure, the filing date and the evidence grade. On a factor's page in the console, **Where the figures come from** under the values shows the same table for one name.

## FactorStrategy

The `factor` strategy holds the top slice of a universe by any factor or formula, equal weight, rebalanced on month ends. The ranking of a month end stands until the next one, also in a portfolio that sizes from the scores.

```bash
uv run stonks lab run factor --start 2020-01-01 --end 2025-01-01 --universe-id sp500 \
  --params '{"factor": "mom_12_1", "top_pct": 0.2}'
```

`max_per_sector` (0 is off) holds at most that many names from one sector, by the sector known on the day. The free places go to the next best names of other sectors, and a name with no sector is never capped (`factors/selection.py`). The `sector_cap` risk rule still cuts orders later by weight, without refilling.

The factor strategy is a ranking strategy. Its signals carry each name's rank among all names scored on the last rebalance day (`universe_rank` of `universe_size`), and a follower in Alerts only gets each rebalance as one alert: every name to buy and to sell, each with its rank, for example `Buy NVDA.US #1, AAPL.US #4. Sell XOM.US #212. Ranks out of 480.` An alert names five of each and counts the rest. A day with no name bought or sold sends nothing.

A formula has no hypothesis of its own. Write one in the lab trial before you trust it (P1). Through the API, `strategy.params` of a lab run stay fixed while the tuner searches the rest, so `{"factor": "mom_12_1"}` keeps the factor.

### A separate sell rank

`sell_pct` keeps a held name until it falls out of a wider top slice (REQ-LEAD-RANK-12). With `top_pct` 0.2 and `sell_pct` 0.4 the strategy buys only names in the top 20%, and sells a held name once it falls out of the top 40%. Names near the edge stop being sold and bought back each month. `0` (the default) sells a name as soon as it leaves the top slice.

A portfolio that sizes several strategies from their scores keeps the band too: a held name stays while it is inside the wider slice, and no name is ever bought from it.

A lab run of a strategy with a gap also runs it without one, on the same window and costs, as one more trial. Its result shows turnover, cost and return both ways (the `rank_gap` test, for information only). Every ranked strategy's result also states the money at which its trading costs double (`capacity`, REQ-LEAD-RANK-15), from the impact model the backtest uses.

```bash
uv run stonks factors rank-gap mom_12_1 --universe-id sp500 --start 2020-01-01 --end 2025-01-01 \
  --top-pct 0.2 --sell-pct 0.4 --cost-bps 10
```

`rank-gap` trades the factor monthly both ways on the fast vectorised book and shows names held, turnover, cost and return before and after cost for each. Both runs count as trials of the `factor` strategy (P2). `--no-record` skips the ledger.

## Ranking systems

A ranking system is a tree of up to 50 factors or formulas (REQ-LEAD-RANK-1). Each factor has a weight and a direction (`higher` or `lower`, empty for the factor's own). Groups hold factors and smaller groups, with a weight of their own, up to 5 levels deep.

On each day every name gets one score from 0 to 100:

1. Each factor's values become a rank from 0 (worst) to 1 (best) across the names of the day. Ties share the average rank. A name with no value takes the system's `missing` rank: `middle` (0.5, the default) or `lowest` (0).
2. A group's rank is the weighted mean of its children.
3. The top group's ranks across the names become the score: 0 for the worst name, 100 for the best.

A name with no value for any factor gets no score that day. Each score also says how many factors the name lacked.

```json
{"root": {"children": [
  {"factor": "mom_12_1", "weight": 2},
  {"kind": "group", "name": "Value", "children": [
    {"factor": "$close / Ref($close, 252)", "direction": "lower"}]}]},
 "missing": "middle"}
```

```bash
uv run stonks factors ranking save "Trend and value" --file tree.json
uv run stonks factors ranking list
uv run stonks factors ranking scores rks_1a2b3c --universe-id sp500 --as-of 2025-01-02
```

### Why a name has its score

```bash
uv run stonks factors ranking explain rks_1a2b3c AAPL.US --universe-id sp500 --as-of 2025-01-02
```

It lists each factor's value, its rank across the names, its weight, the evidence grade and the filing date of the figures behind it, and the part of the score it adds. The parts add up to the score (REQ-LEAD-RANK-5).

### A trained model as one factor

A ranking model learns from many factors which names did best over the next bars, and can stand as one factor in a ranking system (REQ-LEAD-RANK-18). Save its recipe, train it, then use its id (`rkm_...`) as a factor.

```json
{"factors": "alpha158", "universe_id": "sp500", "first_cutoff": "2015-12-31",
 "last_cutoff": "2024-12-31", "every_months": 12, "train_years": 5, "horizon_bars": 21}
```

```bash
uv run stonks factors ranking-model save "Yearly model" --recipe recipe.json
uv run stonks factors ranking-model train rkm_1a2b3c
```

Training makes one version per cutoff. Each version reads no price after its cutoff, and scores only dates that lie at least the label's length after it. A date before the first usable version has no score, so a backtest never sees a model that knew the future.

### Use a ranking by its id

The id of a ranking system works wherever a factor id does: values, sources, tear sheets, datasets, the factor bench, `rank-gap`, a rank test, the `factor` strategy and a screen (`factor:rks_1a2b3c`). The value of a name on a day is the same everywhere (REQ-LEAD-RANK-2).

```bash
uv run stonks lab run factor --user you@example.com --params '{"factor": "rks_1a2b3c"}' ...
uv run stonks factors ranking versions rks_1a2b3c --user you@example.com
```

Every edit of the factors, weights or rules is a new numbered version, and the old ones stay (REQ-LEAD-RANK-6). `rks_1a2b3c@2` names one version, and the bare id means the newest.

A test, a strategy, a job and a saved screen do not keep the id. They keep that version written out whole, so a later edit or delete never changes what was tested or what trades. To move a strategy to a newer version, test the new version and put that on trial. The versions list says which strategies still hold an older one.

```mermaid
flowchart LR
  r[Ranking rks_1a] -->|edit| v2[Version 2]
  r --> v1[Version 1]
  v1 -->|lab run| s1[Strategy keeps version 1]
  s1 -->|put on trial| p[Paper]
  v2 -->|new lab run| s2[New strategy with version 2]
```

A ranking with a trained model (`rkm_...`) inside can be scored and rank tested, but not used in a strategy or a screen yet: those run without the database that holds the model.

Ranking systems are kept per person, like saved screens. A ranking system is a factor in the code (`RankingFactor` in `src/stonks/factors/ranking.py`), so the tools that take a factor can take it too (decision LEAD22).

## Datasets for models

```bash
uv run stonks factors dataset alpha158 --universe-id sp500 \
  --start 2020-01-01 --end 2025-01-01 --out alpha158.parquet
```

One row per date and ticker, one column per factor, and a `label` column: the return from the next open over `--label-horizon` bars (`O[t+1+h] / O[t+1] - 1`), the way the backtest fills. The values are the ones a tear sheet of the same factor reads, also for a formula that ranks within a sector or a size group.

`--normalize rank` or `--normalize zscore` rescales each factor across the names of each date. `rank` is the percentile rank, from just above 0 to 1. `zscore` is `(x - mean) / std` of that date, and 0 on a date where every name has the same value. Each date uses only its own values, so nothing from a later date leaks in. The label is never rescaled.

## Factor risk model

A factor model writes the covariance of many names as a few shared factors plus what is left per name. It is stable where a sample covariance is noise.

```mermaid
flowchart LR
  L[Factor library] --> X[Style exposures at the decision]
  R[Daily returns up to the decision] --> M[Style model: B F B' + D]
  X --> M
  M --> O[hrp, erc, mean_variance_costs]
  X --> K[style_exposure rule]
  F[Style factor returns] --> A[Factor attribution in tear sheets]
```

### Styles

| Style | Library factor |
|-------|----------------|
| momentum | `mom_12_1` |
| size | `size_dv_60` (log of 60-bar dollar volume) |
| value | `book_to_market` (equities only) |
| volatility | `low_vol_60` |
| sector | `instruments.sector`, one dummy per sector |

Each style is clipped at 3 robust standard deviations and z-scored across the names. A name with no value sits at the average. A style that fails (no statements for value) is left out and logged.

### Covariance estimators

Two estimators join `sample`, `ledoit_wolf`, `ewma` and `denoised`:

- `pca`: the top `n_factors` principal components plus specific variance.
- `style`: each day's returns regressed on the market and the styles, the covariance of those factor returns, plus specific variance. `residual_pcs` adds principal components of what the styles leave.

```toml
[production.construction]
method = "erc"

[production.construction.params]
estimator = "style"
estimator_params = { residual_pcs = 1 }   # or estimator = "pca" with { n_factors = 3 }
```

A portfolio's `construction_json` takes the same knobs flat: `{"method": "erc", "estimator": "style"}`.

The tick and the backtest read style exposures with `values_at` at the decision, through the point-in-time view in a backtest. Returns stop at the decision too (P12). Without exposures the `style` model reads momentum and volatility from the returns themselves.

### Style exposure rule

`style_exposure` keeps the book's net lean to each style inside a cap. The lean is the sum of weight times z-score. A lean of 0.5 is half a standard deviation towards that style.

```toml
[production.risk.rules.style_exposure]
max_abs_exposure = 0.5
styles = ["momentum", "size", "value", "volatility"]
```

It is off by default. Opening orders are scaled down until every style fits. When the holdings are already over the cap, new orders may still go if they leave no style further out. Sells and covers always pass. Portfolio and subscription overrides can only tighten it: a lower cap, or more styles.

### Factor attribution

Every backtest tear sheet (`stonks report --backtest`) ends with a factor attribution. The book's daily returns are regressed on the style factor returns of its universe. Each line shows how much of the return came from the market, each style and the sectors, and what is left is specific. Returns are summed, so the lines add up to the total. The factor returns are point in time: each day's move is explained by the exposures known the day before.

Two more rules keep it point in time (22.10):

- **Sectors as known then.** Each profile ingest that changes a sector adds a row to `instrument_sector_versions` with the time Stonks saw it. A day uses the latest label known by then. The first label of a name counts on earlier days too, since it is the oldest one there is. A name with no rows keeps its `instruments.sector`.
- **Members only.** With a stored universe (`--universe-id`), a name counts on a day only while it was a member, on that day and the day before.

## API and MCP

| Route | MCP tool |
|-------|----------|
| `GET /api/factors`, `GET /api/factors/{id}` | `list_factors`, `get_factor` |
| `POST /api/factors/check` | `check_factor_expression` |
| `POST /api/factors/values` | `get_factor_values` |
| `POST /api/factors/sources` | `get_factor_value_sources` |
| `POST /api/factors/values/jobs`, `GET /api/factors/values/jobs/{job_id}/result` | `get_factor_values` starts it when needed |
| `POST /api/factors/tearsheets`, `GET /api/factors/tearsheets/{job_id}/result` | `run_factor_tearsheet` |
| `GET`, `POST /api/factors/rankings`, `GET`, `PATCH`, `DELETE /api/factors/rankings/{id}` | `list_ranking_systems`, `create_ranking_system`, `get_ranking_system`, `update_ranking_system`, `delete_ranking_system` |
| `GET /api/factors/rankings/{id}/versions` | `list_ranking_versions` |
| `POST /api/factors/rankings/{id}/scores` | `get_ranking_scores` |
| `POST /api/factors/rankings/{id}/scores/jobs`, `GET /api/factors/rankings/{id}/scores/jobs/{job_id}/result` | `get_ranking_scores` starts it when needed |
| `POST /api/factors/rankings/{id}/explain`, and `.../explain/jobs` for a big universe | `explain_ranking_score` |
| `POST /api/factors/bench`, `GET /api/factors/bench/{job_id}/result` | `run_factor_bench` |
| `POST /api/factors/rank-tests`, `GET /api/factors/rank-tests/{job_id}/result` | `run_rank_test` |
| `GET`, `POST /api/factors/ranking-models`, `GET`, `DELETE /api/factors/ranking-models/{id}`, `POST /api/factors/ranking-models/{id}/train` | `list_ranking_models`, `create_ranking_model`, `delete_ranking_model`, `train_ranking_model` |

Reads need `data.read`. Tear sheets, the bench, rank tests and model training are jobs and need `lab.run`, and so does saving, changing or deleting a ranking system or a ranking model.

Values on a date cover at most 5,000 names. Above `[factors] values_job_tickers` (1,000) names, or after `request_seconds` (2), the request answers 409 `needs_job`. The same values then run as the `factor_values` job, which shows progress and can be cancelled. The console and the MCP tool do this by themselves.

In the console, **Lab, More tools, Factors** has the library, a page per factor and a formula editor. Each shows values on a date, runs a tear sheet and starts a lab run of the `factor` strategy. See `docs/ui.md`.

**Lab, More tools, Rankings** goes from factors to a strategy on one page: pick factors and weights, see who comes first and why, test the groups on past prices, run it as a strategy, then put it on trial and follow it on paper.
