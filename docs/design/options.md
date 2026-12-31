# Options

Design for roadmap Phase 17. When it was written Stonks had no derivatives: positions were keyed by ticker, valued at `qty × price`, and every instrument lived in `instruments`.

**Status:** stages 1 to 4 are built as research, off by default (roadmap 17.1 to 17.5), and the console and MCP can read chains, draw payoffs and run options backtests (17.6, section 10). Stage 5 (live options at IBKR, 17.8, section 11) is built and off by default: it waits for stable live stock trading and the IBKR options data add-on. Nothing in the tick trades options. Section 9 lists what changed from this design.

Staging is the main decision: **read-only analytics first** (chains, implied volatility, Greeks, "what would a covered call on my holdings pay"), then backtests, then paper, and live trading last behind its own go-live.

Non-goals for now: naked short options, futures options, exotic payoffs, intraday options data, market making.

## 1. Instrument model

Options don't go in `instruments`: a single large underlying has thousands of contracts and they churn daily. They get their own table and a canonical id.

**Contract id**: `<underlying>:<expiry>:<C|P>:<strike>`, e.g. `AAPL.US:2026-01-16:C:150`. Vendor symbols (OCC `AAPL  260116C00150000`, broker variants) are mapped at parse time, like tickers today.

**`option_contracts`** (lake) `(contract_id PK, underlying, expiry, strike, right, style, multiplier, settlement, currency, exchange, first_seen, last_seen)`
- `right ∈ {call, put}`, `style ∈ {american, european}`, `settlement ∈ {physical, cash}`: normalised literals.
- `multiplier` is usually 100, but adjusted contracts after splits or mergers differ, so it is never assumed.

**Core types** (`core/options.py`):

```python
@dataclass(frozen=True)
class OptionContract:
    contract_id: str
    underlying: str
    expiry: date
    strike: float
    right: Literal["call", "put"]
    style: Literal["american", "european"]
    multiplier: float
    settlement: Literal["physical", "cash"]
```

**Valuation with multipliers.** `Portfolio.positions` stays `id -> signed quantity`; an option position is keyed by its contract id. `Portfolio.total_value(prices, multipliers=None)` and the fill cash delta use `qty × price × multiplier`, where the multiplier map defaults to empty (1.0). Long-only equity code never passes it, so nothing changes there. An `InstrumentBook` helper resolves multipliers and underlyings for any id.

## 2. Data source and lake tables

**Seam.** An optional capability on `DataSource`, duck-typed like the other hooks:

```python
def fetch_option_chain(self, underlying: str, as_of: date) -> OptionChainFrame: ...
```

`OptionChainFrame` has our columns only: `contract_id, bid, ask, last, volume, open_interest, vendor_iv, underlying_price, quoted_at`. Candidate vendors: EODHD's options add-on, Tradier, Polygon (Massive), or ORATS or CBOE for history. Yahoo has current chains only. Each is one adapter file.

**`option_quotes`** (lake) `(contract_id, as_of, bid, ask, last, volume, open_interest, vendor_iv, underlying_price, source; PK (contract_id, as_of, source))`: one end-of-day snapshot per contract.

**Size control.** 500 underlyings × ~2,000 contracts × 252 days is about 250 M rows a year. So:
- snapshot only a configured list of underlyings (watchlists plus holdings), strikes within ±30 % of spot, expiries up to 1 year;
- store the table as Parquet partitioned by underlying and year (the same layout Phase 14.2 uses for bars), queried through DuckDB;
- start collecting forward now; buy history only when a strategy needs it for validation.

**Derived tables** (recomputable, never the source of truth): `option_analytics (contract_id, as_of, iv, delta, gamma, vega, theta, rho, model)` and `vol_surface_points (underlying, as_of, expiry, moneyness, iv)`.

## 3. Pricing and Greeks seam

```python
class OptionPricer(ABC):
    name: ClassVar[str]
    def price(self, c: OptionContract, m: MarketInputs) -> float: ...
    def greeks(self, c: OptionContract, m: MarketInputs) -> Greeks: ...
    def implied_vol(self, c: OptionContract, m: MarketInputs, price: float) -> float | None: ...
    # vectorised versions over a whole chain are the main path
```

`MarketInputs(spot, rate, dividend_yield | discrete_dividends, vol, as_of)`.

| Pricer | Wraps | Use |
|---|---|---|
| `black_scholes` | `py_vollib` / `py_vollib_vectorized` | European, index options, fast chain-wide IV and Greeks |
| `american` | `QuantLib` (Barone-Adesi-Whaley or binomial) | Equity options with dividends, early exercise value |

- Registry `@register_pricer(name)`; strategies and risk ask for a pricer by name, and vendor types never leave the adapter.
- Rates: Treasury yields from `bond_yield_history` interpolated to expiry; dividends from `dividends` (known future ex-dates, else trailing yield).
- `VolSurface`: per-expiry smile interpolation in moneyness, total-variance interpolation across expiries; an SVI fit can come later behind the same class.
- IV that fails to solve (price below intrinsic, stale quote) is `NULL`, never a guess.
- Cores: IV and Greeks are vectorised per chain; the per-underlying fan-out goes through `lab/parallel.run_tasks`.

## 4. Backtest handling

```mermaid
flowchart TB
  SIG[Strategy intent:<br/>structure + target delta/DTE] --> SEL[LegSelector picks contracts<br/>from the chain snapshot]
  SEL --> CO[ComboOrder: legs, ratios,<br/>net limit price]
  CO --> FILL{Quotes for<br/>every leg?}
  FILL -- no --> REJ[No fill, logged]
  FILL -- yes --> F[All-or-none fill<br/>at mid ± spread share]
  F --> POS[Leg positions +<br/>position group]
  POS --> DAY[Each day: mark, accrue,<br/>early-assignment check]
  DAY --> EXP{Expiry?}
  EXP -- ITM ≥ 0.01 --> EX[Exercise / assign:<br/>shares or cash]
  EXP -- OTM --> ZERO[Expires worthless]
```

- **Fills.** From the day's quote only: buy at `mid + f × half-spread`, sell at `mid − f × half-spread`, `f` configurable (default 1.0, i.e. at the touch). No quote, no fill: a model price never fills in v1. A closing combo that buys back a short leg may meet legs with an ask and no bid: it buys them at the ask, and gives up a long leg out of the money at zero (`one_sided_exit` in `options/chain.py`). A live order still needs a two-sided quote on every leg (section 11). Fee per contract (e.g. $0.65) through the cost model.
- **Multi-leg.** `ComboOrder(legs=[(contract_id, ratio, side)], net_limit)` fills all legs or none. Legs are ordinary positions; a `position_groups (group_id, portfolio_id, structure, legs_json, opened_at)` row ties them together for risk, P&L and exits.
- **Expiry.** At the expiry close: ITM by at least $0.01 is exercised (OCC auto-exercise); physical settlement turns into `± multiplier × qty` shares of the underlying at the strike, cash settlement credits intrinsic value. OTM expires at zero.
- **Early assignment** of short American options, via an `AssignmentModel` seam: default assigns a short call the day before ex-dividend when its extrinsic value is below the dividend, and a deep ITM short put when extrinsic value falls below a threshold. Configurable, reported.
- **Corporate actions.** Splits produce adjusted contracts (new multiplier or deliverable); v1 closes affected positions at the last quote and logs it.
- **Calendar.** Weekly and monthly expiries follow the exchange calendar from Phase 12.1.
- The engine iterates daily bars as today; option marks come from `option_quotes` of the same day.

## 5. Risk

Portfolio Greeks are summed in share-equivalents and dollars (`dollar_delta = Σ delta × multiplier × qty × spot`). New rules under `production/rules/`:

| Rule | Limit (defaults to confirm) |
|---|---|
| `greek_limits` | `max_abs_dollar_delta` (e.g. 1.0 × equity), `max_vega` (% of equity per vol point), `max_gamma`, `max_theta_decay` |
| `max_loss` | Every position group must have a defined max loss (long options, verticals, iron condors, covered calls, cash-secured puts); max loss per group ≤ `max_loss_per_group` (2 % of equity) and in total ≤ `max_loss_total` |
| `option_liquidity` | Minimum open interest and volume; maximum spread as % of mid |
| `expiry_rules` | Close or roll at `min_dte` (e.g. 5 days) to avoid pin and assignment risk; cap exposure per expiry date |
| `option_margin` | Cash-secured puts reserve `strike × multiplier`; covered calls need the shares; spreads reserve max loss; naked shorts rejected in v1 |

The generic property test still applies: rules never increase max loss or gross Greeks, and closing orders are never blocked.

## 6. Strategy contract and examples

Option strategies usually reuse an equity view, then choose a structure. So the contract splits in two:
1. The strategy returns **intents**: `OptionIntent(underlying, structure, params)`, e.g. `("AAPL.US", "covered_call", {"delta": 0.30, "dte": 35})`.
2. A **structure registry** (`options/structures/*.py`, `@register_structure`, which also takes the settings a structure reads and whether it stands on shares held) turns an intent into legs with a `LegSelector` over the chain snapshot (nearest delta, nearest DTE, liquidity filters).

This keeps selection logic in one place and lets any equity strategy drive an options overlay.

| Strategy | Idea |
|---|---|
| Covered call overlay | Sell ~0.30 delta, 30-45 DTE calls on held shares; roll at 50 % profit or 21 DTE |
| Cash-secured put (wheel) | Sell puts on names an equity strategy wants to own; assigned shares then get covered calls |
| Protective put / collar | Buy puts on large holdings when a regime filter (BL-42) turns risk-off |
| Vertical spreads | Defined-risk directional bets from existing momentum or trend signals |
| Volatility risk premium | Iron condors when IV rank is high and implied exceeds forecast realised volatility (BL-48 `VolForecaster`), per Sinclair and Natenberg |

Validation reuses the lab: survival tests run on the equity curve; options add a check that results survive wider fills (`f` from 1.0 to 1.5) and missing-quote days.

## 7. Staging

| Stage | WP | Delivers | Trades? |
|---|---|---|---|
| 1 Read-only analytics | 17.1, 17.2 | Contract model, chain adapter, daily snapshots, pricers, IV and Greeks, vol surface; UI pages for IV rank, term structure, skew, expected move; insight "covered-call yield on my holdings" | No |
| 2 Backtests | 17.3 | Multipliers in valuation, combo fills, expiry, assignment, position groups | Simulated only |
| 3 Risk and paper | 17.4 | Greek and max-loss rules, option margin; paper subscriptions | Paper |
| 4 Strategies | 17.5 | The examples above through the lab and go-live | Paper, then auto |
| 5 Live | 17.8 | Built, off in every portfolio until its trader sets a level (section 11). Opens only at a `live_small` stage with a per-portfolio approval level (none, covered, spreads, naked) that caps the structures, and while no admin has set `[production.options] live` to false. Every option order is a held ticket. | Approve by default |

Owns, by stage: `core/options.py`, `ingest/sources/<vendor>_options.py`, lake migrations for `option_contracts`, `option_quotes` and analytics; `options/{pricing,surface,structures,selector}/*`; `backtest/{options_fills,expiry}.py` and multiplier support in `core/types.py` and `backtest/engine.py`; `production/rules/{greek_limits,max_loss,option_liquidity,expiry_rules,option_margin}.py`; `strategies/examples/options/*`.

Depends on: shorting's `position_effect` and margin seam (Phase 16) for short legs; accounts design step S3 for connection capabilities.

## 8. Open questions

1. Which options data vendor, and do we buy history or collect forward only?
2. Which underlyings to snapshot (size and cost)?
3. Is QuantLib acceptable as a dependency (large wheel), or py_vollib only and European approximations at first?

## 9. What changed from this design

The build follows the sections above, with these differences.

**Data and vendor.**
- Vendor: EODHD's US options API. It is a separate Marketplace subscription (about $30 to $40 a month), not part of All-In-One. It covers about 6,000 US underlyings with two years of end-of-day history, bid, ask, last, volume, open interest, implied vol and the five Greeks. Live quotes will come from IBKR (OPRA top of book) with Phase 19.
- The seam is `DataSource.fetch_option_quotes(underlying, since, until)`, a date range, so one call can load history. `since == until` is one day's chain.
- `option_quotes` keeps the vendor's IV and Greeks as `vendor_*` columns. There are no `option_analytics` or `vol_surface_points` tables: our own IV and Greeks are computed when needed (`options/analytics.py`). The tables are plain DuckDB tables with indexes. Parquet partitions can come when the size needs them.
- A synthetic source (`options/synthetic.py`) prices chains from closes for hermetic tests. Its results are never evidence.

**Contracts and valuation.**
- Contracts are one case of a general `InstrumentSpec` (`core/instruments.py`), the model every instrument uses, with broker ids for the IBKR contract cache. Combo orders are general too (`core/combos.py`).
- The contract id adds the multiplier only when it is not 100 (`AAPL.US:2026-01-16:C:100:150`). Style and settlement travel with the contract, not in the id.
- `core/types.py` is unchanged. `Portfolio.total_value` gets no multiplier map. Instead the options ledger hands risk code a portfolio whose option prices are per contract (mark times multiplier), so the equity comes out right.
- Splits adjust contracts by OCC rules (whole-number splits multiply contracts, other ratios change the deliverable) instead of closing the position.

**Pricing.**
- The seam is `PricingModel` over plain `PricingInputs` (right, spot, strike, time, rate, dividend yield, vol). `inputs_for` builds them from a contract.
- QuantLib alone covers every model (question 3): Black-Scholes with a dividend yield, Black-76, Barone-Adesi-Whaley, Bjerksund-Stensland and a binomial tree, plus implied vol. py_vollib is not used.
- Rates and dividends come from a `PricingMarket` (`options/market.py`, roadmap 17.7). It pairs a `RateCurve` with a `DividendForecast` and builds the `PricingInputs` of a contract on a pricing day. Chains (`analyze`, `analyze_chain`), Greeks, implied vol, the leg selector, the risk view and the options backtest all take one. `PricingMarket.flat(rate)` is the old flat behaviour.
- `TreasuryRateCurve` (`options/rates.py`) reads constant maturity Treasury yields from `bond_yield_history` (`US1M.GBOND` to `US30Y.GBOND`, set in `RateCurveSettings`). For each tenor it takes the latest yield dated on or before the pricing day, drops a yield older than `max_age_days` (10), turns the bond equivalent percent into a continuous rate and interpolates linearly in time to each expiry, flat beyond the ends. With no usable yield it uses `fallback_rate` and logs `options.rate_curve.flat_fallback` with the reason, once per day.
- `KnownDividendForecast` (`options/dividends.py`) reads `dividends`. A future ex-date counts only when its `declaration_date` is on or before the pricing day. A row with no declaration date is not known before its ex-date. After the last known ex-date, or over the whole tenor when none is declared, the trailing year's cash over the spot fills in as a yield. Payments are stored per share of their ex-date, so each is divided by the splits since then, up to the pricing day (`split_adjusted_cash` in `core/corporate_actions.py`, which the screener's dividend yield uses too).
- The models still take one continuous dividend yield. Known cash dividends become the yield with `S exp(-qT) = S - PV(dividends)`, so a European price equals the escrowed dividend model (QuantLib's `AnalyticDividendEuropeanEngine`, checked in the tests). For American options this is an approximation: the early exercise just before an ex-date is not modelled exactly.
- A quote with no implied vol says why in `iv_reason`: `no_two_sided_quote`, `below_intrinsic`, `no_spot`, `expired` or `no_solution`. The console shows a dash with the reason behind a tap. A vendor vol of 0 counts as no vol, and a price at exactly intrinsic shows no vol but keeps its delta for risk.
- Point in time (P12): a test shocks every yield dated after the pricing day and every dividend declared after it, and checks that prices, Greeks and implied vols do not move. The backtest has the same test end to end.

**Backtest.**
- A separate engine, `backtest/options_engine.py`, so the stock backtest and its golden results are untouched.
- Combos fill against the next day's quotes, not the decision day's (P12).
- Signals read the adjusted closes (`ctx.closes`). Share sizes, strikes and the at-the-money vol use the real close of the day (`ctx.spot`), the price that fills use (P13).
- The next dividend, used for early assignment and `ctx.next_dividends`, is the next ex-date among dividends declared on or before the day (`declaration_date` in `dividends`, roadmap 17.9). A dividend with no declaration date is not known before its ex-date (P12).
- Position groups live in the backtest ledger. There is no SQLite table: a live combo is one ledger order per leg that carries its combo id (section 11).

**Risk.**
- Four rules at order 9: `option_greek_limits`, `option_max_loss`, `option_margin` (Reg T strategy-based or a risk-based estimate) and `short_option_guard` (approval levels 1 to 4, no naked calls, cash-secured puts). A long option covers a short one of the same right only when it expires on or after it (`uncovered_shorts` in `options/risk.py`, one pairing for the guard, the loss cap and the margin). `max_loss_total` reads the loss of the whole book from its positions, so it counts the combos kept earlier in the same run and holds for live books too. A position with no price makes that loss unknown, and an unknown loss opens nothing. Liquidity is a leg selector filter and expiry handling is each strategy's `roll_dte`, not separate rules.
- The rules read the day's option market from a new `RiskContext.options` field and keep or drop a combo as one unit.

**Strategies and validation.**
- The volatility strategy sells iron condors when at-the-money implied vol is rich against realized vol. Since the option data lane, each option ingest stores the day's at-the-money vol at 30, 60, 90 and 180 days in `option_iv_history`, and `stonks options iv-history` shows IV rank and IV percentile from rows known on the day (20 days at least). The strategy does not read them yet.
- Data care (`src/stonks/options/data/`). A crossed, one-sided or below-intrinsic quote is stored as sent but never solved for a vol, and each run counts them on its `ingest_runs` row with the rows written. An EODHD option ingest uses the backfill's daily call budget: it asks for room before it starts, meters each request and stops softly when the allowance runs out or the vendor answers HTTP 402. A long range loads one week at a time (`options/data/windows.py`), each week stored before the next is asked for. A load that breaks off keeps the stored weeks, counts as failed for that stock and says which day to go on from. A vendor that holds more pages than the cap fails the load instead of ending it early. A chain view is stale after 3 US trading days, views say in one line when they priced at the flat fallback rate, and an options backtest is evidence only with 60 days of real quotes per underlying.
- Options strategies have their own catalog and are not tuned in the lab. `stonks options backtest --validate` runs the tests that apply to any equity curve: out of sample PSR, deflated Sharpe, wider fills, missing quote days and doubled fees.
- Every options backtest (console, MCP or CLI) is one trial of its strategy in the lab's trial ledger: a `lab_runs` row with one trial scored by the window's Sharpe, budget 1, so a cancelled or failed run still counts (P2). The deflated Sharpe check counts every run of the strategy so far, or the request's `trials` when larger. The run's manifest (`options/reproduce.py`) keeps the git sha, source hash, config hash, the underlyings' bars and a fingerprint of the option chains in the window, and `stonks lab verify <run>` backtests it again and names changed chains under `option_quotes`. Each result also shows buy and hold of the underlyings over the same days from the same cash (`options/benchmark.py`, P15). The job can be cancelled while it runs and shares the lab's queue, worker cap and per-person cap.
- The CLI is `stonks options ingest|chain|strategies|backtest`. The console and MCP came with 17.6 (section 10). Operators load chains with the CLI. The `options_chain_snapshot` job (off by default, needs the EODHD options data) stores each trading day's chains of every underlying held in a portfolio or on a watchlist, after the close, with an `ingest_runs` row of the underlyings that loaded and failed (ADV3). Live option books: any Stop trading, circuit breaker or operational halt blocks option opens and the planned rolls, while closes still go out, and the start and end of day reconcile compares option positions at IBKR with the ledger like stock (ADV9).

## 10. Console and MCP (17.6)

Nothing in this section places an order or writes to the lake. The strategies that run on paper each day are in section 12.

```mermaid
flowchart LR
  L[(option_quotes)] --> S[OptionsService<br/>app/options.py]
  S --> A["/api/options/*"]
  A --> C[Console: Options page]
  A --> M[MCP tools]
```

| Route | Permission | What it returns |
|---|---|---|
| `GET /api/options/underlyings` | `data.read` | Underlyings with stored chains: first and last day, days, contracts, sources |
| `GET /api/options/chains/{underlying}` | `data.read` | One expiry of a chain with our IV and Greeks, calls and puts by strike |
| `GET /api/options/strategies` | `data.read` | The options strategy catalog with hypotheses and parameters |
| `GET /api/options/structures` | `data.read` | Structures a payoff can be drawn for, with the parameters each reads |
| `POST /api/options/payoff` | `data.read` | One unit of a structure picked from a chain, its legs, its payoff at expiry, its value today and on an optional `priced_on` |
| `GET /api/options/volatility/{underlying}` | `data.read` | The at-the-money term structure, the expected move to each expiry and one expiry's skew |
| `POST /api/options/backtests` | `lab.run` | Queues an `options_backtest` job |
| `GET /api/options/backtests/{job_id}/result` | `data.read` | The equity curve, figures, validation checks and a verdict |

- **Chains.** `as_of` picks the last stored day on or before it, so a weekend shows Friday. The expiry defaults to the one nearest 30 days out. Greeks come from the `PricingModel` seam through `options/analytics.py`: theta per share per day, vega per share per vol point.
- **Payoff.** `options/payoff.py` builds one unit of the structure with the structure builders the backtest uses (over expiries up to 400 days out), then values the legs at expiry. The payoff is piecewise linear with kinks at the strikes, so max loss, max gain and breakevens are exact. Covered calls and protective puts include one contract's worth of shares. `null` means no bound. `today` and `dated` (with `priced_on`, after the chain's day and on or before the first leg's expiry) value the same legs before expiry with each option's default pricing model at its own implied vol, vol held and time passed (`dated_payoff`, REQ-ADV-OPTVIEW-5). A leg with no vol gives no line, never a guess.
- **Volatility.** `options/term.py` reads the at-the-money vol of each expiry off the chain's surface (log-moneyness 0), the expected move from the straddle (call mid plus put mid at the strike nearest the spot), and one expiry's skew from the out-of-the-money vols (REQ-ADV-OPTVIEW-6). IV rank and IV percentile read the stored daily at-the-money IV history of REQ-ADV-OPTDATA-10 (`options/data/iv_history.py`) for the 30 day bucket over a stated lookback, 365 days by default (REQ-ADV-OPTVIEW-7).
- **Backtest.** The job runs `OptionsBacktester` and, unless `validation` is false, the checks in `options/validation.py`. The verdict is `passed` only when every check passes. A request is checked before it queues: a known strategy, valid parameters, and stored chains in the window.
- **Synthetic chains.** Every view says `synthetic: true` when all quotes came from the synthetic source. The console then warns that the result is never evidence.
- **MCP.** `list_option_underlyings`, `get_option_chain`, `list_option_strategies`, `list_option_structures`, `get_option_payoff`, `get_option_volatility` and `run_options_backtest`. The job tool follows the other research jobs: no confirm, and `wait_for_job` returns the typed result.
- **Console.** The Options page in the Advanced menu, once option chains are stored (`/options`). See `docs/ui.md`.

## 11. Live options at IBKR (17.8)

Built, and off in every portfolio until its own trader turns it on. Do that only after live stock trading is stable and the IBKR options data add-on (OPRA) is bought. Setup and the daily steps are in `docs/operations.md` (Live options).

### The gate

Every live option path asks one gate (`options/live/gate.py`). An option order may **open** only when:

1. `[production.options] live` is true, the default. An admin can set it to false, which only stops opens (REQ-LEAD-OPT-5).
2. the portfolio's live stage is `live_small` or higher.
3. its options approval level is above `none`.

A **close** never needs the gate (P28): a demoted book, or one whose switch was turned off, can still wind down. The broker checks a close against IBKR's positions. A "close" that holds nothing counts as an open.

| Level | May open | Guard level |
|---|---|---|
| `none` | nothing (the default) | none |
| `covered` | covered calls, cash-secured puts, long calls and puts, protective puts | 2 |
| `spreads` | plus verticals and iron condors | 3 |
| `naked` | plus uncovered short puts. Naked short calls stay refused. | 4 |

The level lives in `option_approvals` (SQLite 046). The owner sets it with a reason and a fresh second factor (`PUT /api/portfolios/{id}/live/options/approval`, `live.manage`), and each change writes an `audit_log` row. MCP and the CLI can read it but not set it.

### The IBKR adapter

```mermaid
flowchart LR
  J[options_live job] --> Q[option_quotes and option_chain]
  J --> R[option rules on the live book]
  R --> T[held tickets, one per leg]
  T --> S[live_submit]
  S -->|one leg| O[OPT day limit]
  S -->|two or more legs| B[BAG day limit at the net mid]
  O --> G[IB Gateway]
  B --> G
  G --> X[executions per leg]
  X --> L[ledger, by leg client id]
  F[Flex OptionEAE] --> E[assignments into the ledger]
```

- **Contracts.** A contract id resolves to an `OPT` conId by underlying symbol, expiry, right, strike and multiplier, `SMART` routed. Exactly one match whose fields agree is kept, else the contract is refused. The answer is cached in `broker_contracts` under the contract id. US listed options only.
- **Orders.** Never market orders. A leg is a day limit on the contract's tick grid (a buy rounds down, a sell up), whole contracts. A combo (`ComboOrder`, `core/combos.py`) is one `BAG` order: the legs in order with their own actions and whole ratios, `BUY` at the net limit per unit (positive a debit, negative a credit, rounded down). A one-leg combo goes out as a plain option order.
- **Idempotency.** A combo's `orderRef` is its client id. Its legs are ledger orders `<combo>:<i>`. IBKR reports one execution per leg under the combo's reference, matched to leg `i` by conId. So a leg's state and fills come from the `BAG` order, and reconciliation books them on the leg. A second send is refused when IBKR already knows the reference.
- **No answer.** A combo whose send times out may or may not be at IBKR, so its legs are `unknown`. No other option order goes out for that underlying, in the same submit run or later, until reconciliation settles it (REQ-ADV-OPTLIVE-17). Combos on other underlyings still go out in that run. The held tickets stay approved until their deadline.
- **Quotes and Greeks.** `option_quotes` and `option_chain` read IBKR snapshots with IBKR's model Greeks (theta per day, vega per vol point, per share). The chain asks `reqSecDefOptParams` for the expiries, then one contract lookup per expiry, and keeps strikes within a band of spot. `BrokerOptionChainSource` puts it behind the `DataSource.fetch_option_quotes` seam: today only, in the same columns as EODHD. Without the data add-on IBKR answers 354 and the quotes are empty. The plan run then records that no option quotes came back, refuses every open with the reason "no option quotes", and the gate and the Going live card show that reason until quotes come back. Closes are not refused.
- **What-if.** `what_if_combo` previews a combo's margin as one `BAG` what-if. A failure is written on the ticket.
- **Events.** Assignments, exercises and expiries come from the Flex statement's `OptionEAE` rows (`option_event_source`), or from the fake gateway in tests.

The adapter's option code is `execution/brokers/ibkr/options.py` (mapping) and `option_broker.py` (the calls). `IbkrBroker` delegates to them and offers the `OptionBroker` capability (`options/live/broker.py`).

### Pricing, risk and tickets

- **Mid.** Each leg is priced at its mid, moved by `collar_share` of the half spread toward the far side (`options/live/pricing.py`). No two-sided quote, or a spread wider than `max_spread_pct` of the mid, makes no order.
- **Rules.** Live option combos run the four option rules on the account as IBKR reports it and the live quotes (`options/live/risk.py`). The guard is always on and capped at the approval level. `option_margin` is always on. `option_max_loss` takes the tighter of its own limits and `[production.options]`'s, so every live group has a defined max loss. A roll's closing leg is judged as its own exit, so a rolled cash-secured put stays level 2.
- **Tickets.** Each leg is a ticket with hold `options`: it waits for a person by default. `auto_approve_closes` lets a closing combo go out approved by the system. The ticket shows the leg's limit, the notional with the multiplier, the net limit and the what-if. `live_submit` sends a combo only when every leg's ticket is sendable, as one order. Option tickets skip the pre-open gap check: the limit already bounds the price.

### Expiry and assignment

- **Plan** (`options_live`, close plus 55 minutes): an option with `close_sessions` sessions or fewer left gets a closing combo, a long too when `close_longs`. With `action = "roll"` a short is rolled: one combo that buys it back and sells the same right at the strike nearest the old one, on the expiry nearest `roll_target_days`. No roll target falls back to a close. A roll opens, so it needs the gate.
- **Watch** (`options_expiry_watch`, close minus 60 minutes): a short option that expires today, still held and in the money or within `watch_band` of its strike, sends a high urgency alert. No spot means it is reported. It never sends an order.
- **Assignment.** Each event is booked once (`option_events`, unique per portfolio and event id): the option leg leaves at price 0, and physical settlement moves `contracts x multiplier` shares at the strike. A short call assigned sells shares, a short put assigned buys them, a long call exercised buys and a long put exercised sells. The owner hears of every assignment, exercise and expiry.
- **Premium.** An assigned or exercised option is no gain of its own. Its premium moves into the cost or the proceeds of the shares, in the tax files, the average cost and the journal (`settled_fills` in `options/live/events.py` pairs the two fills). `docs/tax.md` has the table.

### Notices

`options/live/notices.py` tells the owner about each option order once per step: waiting, filled, rejected, refused by the broker, not filled, cancelled or expired. The legs of a combo share one notice. The title says PAPER or LIVE, and the link opens the ticket on Approvals (`/orders/approvals?ticket=<id>`). An assignment, exercise or expiry links to the order that booked it. No ticker or amount leaves the server, except that a fill is the normal fill alert: real money only, with the side and the contract.

### Tests

Hermetic, on `FakeIbGateway` with option contracts, chain parameters, option quotes with Greeks, `BAG` orders filled leg by leg and scripted assignments: `tests/unit/test_ibkr_options.py`, `tests/unit/test_options_live.py`, `tests/integration/test_options_live_flow.py`, `tests/integration/test_options_live_gate.py`. The live contract test, `tests/integration/live/test_ibkr_options_live.py`, is written and runs once the data add-on is bought: on a paper gateway with `STONKS_RUN_LIVE_TESTS=1` and `STONKS_IBKR_OPTIONS_DATA=1`, in US market hours. It reads a chain, live quotes with Greeks and the what-if of one call spread, and never sends an order. Its checks also run hermetically in `tests/unit/test_ibkr_options_contract_checks.py`.

## 12. Strategies that run each day (REQ-LEAD-OPT-1 to -5)

```mermaid
flowchart LR
  R[Paper run] --> D[One day after the chains are stored]
  D --> S[Submit yesterday's tickets] --> F[Fill on today's quotes]
  F --> P[Expiries, closes, the strategy's orders] --> T[Tickets]
  T --> E{Backtest, 20 days, one expiry}
  E -- all done --> L[The trader starts it with real money]
  L --> W[Each order waits as a ticket]
```

One day is one pass of `options/live/strategies.py`. It uses the live path for everything that decides whether an order may exist: `run.py` prices it, asks the gate, runs the risk rules and writes the tickets, and `production/submit.py` sends them. Only the broker differs.

| Module | What it does |
|---|---|
| `strategy_runs.py` | The runs, their days and their orders. A fingerprint names a strategy with its settings and underlyings |
| `book.py` | Rebuilds the strategy's book from the ledger |
| `decide.py` | Asks the strategy with the backtest's own code, on chains and prices known by that day (P12) |
| `paper.py` | The paper broker: fills a combo whole, at its limit, when the next stored quotes reach it |
| `known_loss.py` | The worst loss before entry, in euro, and what covers it |
| `documents.py` | What is known about key information documents |
| `evidence.py` | The three things a strategy must have shown |
| `submit_checks.py` | The last look before an order is sent |

- **Why the evidence is per fingerprint.** Another delta or another stock is another strategy. Changing a setting starts the count again.
- **Why chains must be real.** Generated chains come from our own pricer, so a strategy that sells what the pricer likes always looks good on them.
- **What a day is.** A closed US session since the strategy started, done once. A run by hand at noon is skipped, so it does not use the day up, and past days cannot be run in a row to make up the 20.
- **After a stop.** Nothing new opens. A real account's options still close before expiry in the `options_live` job. A paper portfolio stays in this job until its last option is closed, and those days are no evidence.
- **What it does not do.** It never opens index options settled in cash, never sells a naked option and never buys shares in a real account.
- **State.** Migration 159: `option_strategy_runs`, `option_strategy_days`, `option_strategy_combos`, `option_backtests`, `option_documents`. Days, orders, backtests and documents are append-only.
- **Tests.** `tests/integration/test_options_strategies_paper.py`, `tests/integration/test_options_strategies_real.py`, `tests/integration/app/multiuser/test_option_strategies_api.py`.
