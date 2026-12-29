# `investments_swing`: the owner's swing framework

Console name: **Swing framework**. Code:

- `strategies/examples/investments_swing.py`: the strategy, both engines and the presets.
- `strategies/examples/_swing_setups/`: the playbook setups, one module each, plus the shared entry discipline, levels, exits and replay.
- `strategies/examples/_swing_*.py`: market, sectors, strength, fundamentals, ownership, events, universe, sizing, portfolio, ranking, Minervini, report.
- `features/swing.py`, `features/swing_patterns.py`, `features/swing_flow.py`: the indicators.

The strategy turns the testable rules of the owner's trading playbook (`INVESTMENTS.md`, kept outside the repo because the repo is public) into one lab strategy. This page says what each rule became, which ones are on by default, and which ones were left out and why. Rule ids like `R-4004-1` point at the line of the playbook a rule comes from. The code and the tests cite them.

## Two presets

`rule_preset` picks how the strategy behaves.

| Preset | What it does |
|---|---|
| `playbook` (default) | Every rule the playbook makes a rule is on. Supplementary material from other authors is built but off. |
| `classic` | Every rule added by the full playbook extension is off. The strategy behaves exactly as it did before (three setups, close-based stop, market orders). |

The spec defaults are the playbook values, so the form shows what really runs.

- Under `playbook`, a value you set always wins. Every new rule can be switched off on its own, and the old three setups or the RS line high gate can be chosen again.
- `classic` means the strategy as it was. It forces every parameter the extension added to its classic value, whatever the set holds. To run some new rules and not others, use `playbook` and switch the others off.
- Under `classic`, `setups`, `require_rs_high` and `band_tolerance` take their old values when the set leaves them out or holds their playbook value (tuners fill every name with its spec default). Any other value you give them is kept.
- The lab tunes the same 8 parameters as before the extension, so a search does not grow (P2, P4).

### Two engines

- **Classic engine.** It runs when every new parameter holds its classic value and only the three old setups are on. It is the old code path, unchanged. A golden backtest (`tests/fixtures/strategies/investments_swing_golden.json`) pins it.
- **Playbook engine.** It runs for any other setting. A test runs it with every classic value and checks that it gives the same fills, trades and equity as the classic engine.

### Stored parameter sets

Registered strategies, lab runs, manifests and model versions store the complete parameter set. That decides how an old set loads:

| Stored set | Loads as |
|---|---|
| Has `rule_preset` | That preset |
| Exactly the 41 parameters that existed before the extension | `classic`. Old runs, `lab verify` and old model versions keep their meaning. |
| Anything else (a partial set, a console override) | `playbook`, with the playbook defaults for what it leaves out |

To keep the old behaviour in a new or partial set, add `"rule_preset": "classic"`. A lab run that pins an old stored set as fixed parameters re-tunes it: add `"rule_preset": "classic"` there too, because the tuner fills `rule_preset` with its default.

## How a decision works

```mermaid
flowchart LR
  B[Completed daily bars] --> S[Setups: plans per bar]
  S --> D[Entry discipline: max entry, close location, trend gate, 2R after costs]
  D --> R[Replay from the last flat stretch]
  C[Day context: RS rank, market exposure, eligibility, report day] --> R
  R --> T[Today: enter, hold, partial, add or exit]
  T --> A[Admit: blackout, gates, evidence, score, four verdicts]
  A --> O[decide: monthly budget, loss pause, risk sizing, limit buy at max entry]
```

Everything reads only data known at the decision (P12). Bars are those complete at the session cutoff. Statements, insiders and 13F use `known_at`. Missing facts never earn a pass (R-1330-1): a missing hard universe fact (price, volume, dollar volume, EU turnover, security type) blocks the entry and the name stays watch only, "evidence incomplete". Missing ranking evidence (fundamentals, insiders, sectors) is `unavailable` and adds nothing.

## Setups

`setups` is a comma list of setup ids. Default: `breakout,range_breakout,oversold_rebound,pivot_retest,daily_flag`. When several setups trigger on one bar, the one with the lower priority number goes first. The first that passes its day's gates opens the position, and the others are kept as alternates.

### On by default

| Setup | Family | The rule in short |
|---|---|---|
| `breakout` | breakout | A base whose contractions shrink between real swing pivots (2 to 5 of them, the last at most 8% deep, R-109-1), volume drying up, then a completed close above the pivot on 1.5 times the 20-session mean volume. Day 1 or day 2 (R-2115-1), a late volume confirmation inside that window (R-86-1). The RS line high ranks, it does not gate (R-41-1); `rs_line_leads` records whether it made its high inside the base, before price broke out. Minervini's Trend Template is a separate assessment that ranks (`minervini_mode=separate`, R-57-1, R-1154-1); `combined` makes it a gate again. |
| `range_breakout` | breakout | A tight range touched at both edges, then a close above it on volume, with the same entry discipline. A pierce that closes back inside never counts. A slide back under the range's middle cancels the opportunity and flags a held position for review, never an exit on its own (R-1138-1). |
| `oversold_rebound` | rebound | A correction over 63 sessions, the current KDJ J under zero and above the previous J (the strict 10 Nov and 26 Nov gate, R-1168-1, R-1080-1), close at or under the middle band, a rising close, and a stabilising bar (R-1176-1, R-1178-1). Then a close above the gate bar's high. A negative J followed by a positive one is a later-stage recovery, not a gate. Volume at the low and on the rebound day is recorded (R-87-1). The target exits all; a close under the prior day's low in the first two sessions exits (R-1179-1). |
| `pivot_retest` | retest | After a confirmed breakout, a pullback to the pivot on light volume within 3 sessions, then a close above the prior high on volume, still inside the original buy zone (R-1132-1, R-4004-5). The retest is optional: a valid day 1 entry never waits for it. |
| `daily_flag` | trend | A 20% to 40% thrust in 3 to 5 sessions, stacked EMAs, a tight 2 to 3 session flag on light volume, then a close above the flag on volume (R-160-1, R-162-1). Its own plan sells 1/3 at 3R and trails the rest under EMA10 (R-163-1). |

### Built but off

Add the id to `setups` to turn one on. These setups come from supplementary authors in the playbook. They are labelled and never called initial breakouts (R-1710-1).

`first_pullback`, `velez_pullback`, `coiled_spring`, `third_watch`, `inside_day`, `outside_day`, `early_entry`, `landry_pullback`, `kiss_ma`, `bow_tie`, `trend_knockout`, `trend_pivot_pullback`, `first_thrust`, `moving_momentum`, `ma18_breakout`, `ema20_pivot`, `support_bounce`, `elder_divergence`, `triple_screen`, `post_earnings`. The traceability table below gives the rule ids of each.

## Entry discipline (every setup)

- **Maximum entry** (C6, R-4004-1, R-1633-1). `max_entry = min(pivot * (1 + max_entry_pct), (target + k * stop) / (k + 1))` with `k = min_rr`. The pivot plus 5% is the source's outer reference; the stop and target room usually sets the lower maximum, and range breakouts have no fixed percentage (R-1130-1). A trigger close above it is "extended" and does not trigger.
- **Close location** (R-4004-3). Breakout and retest bars close in at least the upper half of the day's range (`min_close_location` 0.5). This is an assumption: the source asks for a strong close and quotes the book's upper quarter only as a clue (R-972-1).
- **Trend gate** (R-3233-1). Setups other than rebounds and reversals need a close above the 200-day EMA.
- **Reward to risk after costs** (R-2159-1, R-55-1). `(target - max_entry - c) / (max_entry - stop + c) >= min_rr`, where `c` is `rr_cost_bps` (10 per side, assumption) of the round trip. Under 2R fails. 3R or more ranks higher.
- **Targets** (R-1142-1, R-1893-1). The measured move, capped at the nearest overhead swing high. A target beyond it counts only in price discovery.
- **Early-close sessions** (R-4032-1). A half-day bar never counts as volume confirmed.

## Exits

On every completed bar of a held position, in this order:

1. Fill check: the buy is a limit at the maximum entry, modelled as sent (C7). An open at or under it fills at the open. An open above it fills at the limit when the low comes back to it, and otherwise the order never fills ("extended, no chase"): no trade is recorded. A fill model that ignores limits can still buy such a gap; the strategy then sells it the next session.
2. Stop: the low touches the stop (`stop_trigger=intraday`), the exit fills at the next open, so a gap is modelled (R-534-1).
3. Rebound target exits everything. A rebound that closes under the prior day's low in its first two sessions has failed (R-1179-1).
4. Max hold (`max_hold_bars`, 60).
5. Earnings: sell so the fill lands before the report's reaction session (`earnings_hold=exit`, R-1768-1).
6. Impulse turns red, for Elder setups only.
7. Partial sale, once. The source makes it optional and says not to invent a universal share (R-1282-1). So only a setup whose own plan names a share sells part: the daily flag sells 1/3 at 3R. Every other setup sells nothing at its first target, and the trail starts there (`partial_policy=setup`). `classic` sells `partial_fraction` at the first target for every setup.
8. Breakeven (off by default).
9. Trail: the 21-day EMA (EMA10 for the daily flag) after the partial or the first target, or once up 1R for breakouts and retests. A stop only moves up. Never widened.
10. Failed breakout: a close back under the pivot on volume above its mean.
11. Time stop: 10 sessions at or under the entry.

Review flags never exit: a KDJ high cross, a new high on low volume, churn near the target, a close under EMA8, an exhaustion bar, and a range breakout back under its middle.

## Market, sizing and risk

- **Market exposure** (R-8-1, R-16-1, R-2995-1). The old three regimes (uptrend, mixed, correction) stay. On top, an evidence score (index trend, breadth, new highs minus new lows, leaders holding, failed breakouts, width, Nasdaq, VIX trend, rates, dollar and credit) sets an exposure level on a 0.25 grid. It falls at once and rises one step per 5 sessions.
- **VIX** (R-1022-1, R-1023-1). Rising stress (VIX over 20 and up over 5 sessions) is negative exposure evidence and is reported. No fixed cut: the source says not to invent fixed percentages (`stress_mult` 1; a lower value is an owner choice). A VIX of 30 is reported only.
- **Sectors** (R-7-2). The top three sector ETFs rank first. Others are labelled "outside the 3 leading sectors" and kept. While sector labels are missing, a stock maps to the ETF its returns follow most (a labelled proxy).
- **Universe** (R-4128-1, R-1769-1). US names need $5, 100,000 shares and $3m of mean daily turnover; European names one of five venues and GBP 2.5m or EUR 3m. Common stock only. A US scan starts from the union of the stored S&P 500, Nasdaq-100, Dow 30 and Russell 2000 members: a name outside them is admitted for a setup only when no member qualifies for that setup on the day (`index_first`, R-326-1, R-328-1). Today's exchange is not known for a past day, so the OTC check counts only from the day the profile was written (P12).
- **Sizing** (R-2998-1, R-554-1). Risk 1% of today's equity per trade, never over 2%, after costs. At most 20% of equity and 2% of the 20-day dollar volume per position. `equity_ref=month_min` is a stricter option.
- **Monthly budget** (R-3000-1). Open risk to stops plus the new risk stay under 6% of equity. A paper or live book loads a fresh strategy each day and has no record of the month's realised losses, so by default the backtest does not use one either (`risk_memory=none`, P21). `risk_memory=run` adds the in-run record of realised losses, month-start equity and losing streaks; it acts in backtests only.
- **Loss pause** (R-3162-1). After 3 losing trades in a row, no new entries for 5 sessions (assumption for the length). It needs the trade record, so it acts only with `risk_memory=run`.
- **Insiders** (R-33-1, R-1050-1). Form 4 code P is a declared purchase: open-market execution stays "unconfirmed". Size is judged against the insider's holding, never a universal dollar threshold.
- **Orders.** Buys are limit orders at the maximum entry (R-553-1). Each carries its setup, plan, gate states, four verdicts and evidence in `decision_context` (R-1641-1, R-1154-1).

## Resolved conflicts

When two rules disagree, a protective stop wins first, then the owner's latest dated instruction, then the primary framework, then "our adaptation" choices, then supplementary sources (which only rank or add labelled setups).

| # | Topic | `classic` | `playbook` | Why |
|---|---|---|---|---|
| C1 | RS line new high | a gate | a ranking bonus | R-41-1 calls it a priority indication |
| C2 | VCP shape | three fixed thirds | real swing contractions | R-109-1, R-2585-1 |
| C3 | Late volume | none | next session can confirm | R-86-1, R-112-1 |
| C4 | Day 1-2 window | trigger bar only | day 2 can trigger | R-2115-1, R-4004-4 |
| C5 | Retest entry | none | `pivot_retest` on | R-1132-1, R-4004-5 |
| C6 | Maximum entry | the trigger close | 5% over the pivot (outer reference) and the 2R price | R-4004-1, R-1633-1 |
| C7 | Fill above the maximum | fills anyway | limit buy at the maximum, modelled as sent | R-1851-1, R-3003-1, R-553-1 |
| C8 | Stop trigger | close | intraday low, next open | R-534-1, R-4004-6 |
| C9 | Target | measured move | capped at resistance | R-1142-1, R-1893-1 |
| C10 | 3R preference | none | ranking bonus | R-2159-1 |
| C11 | Costs in R | none | 10 bps per side | R-55-1, R-2997-1 |
| C12 | Strong close | none | upper half of the range | R-4004-3 |
| C13 | Rebound gate | 60 sessions, +1% band | 63 sessions, at or under the middle band, current J under zero | R-4128-4, R-1168-1 |
| C14 | Top three sectors | bonus | bonus plus a sector-relative leg | R-7-2 over R-4128-5 |
| C15 | VIX | over 30 halves risk | rising stress is exposure evidence, no fixed cut | R-1022-1, R-1023-1 |
| C16 | Regime | switches at once | plus a gradual exposure layer | R-16-1 |
| C17 | Earnings while held | held | sold before the reaction | R-1768-1, R-3763-1 |
| C18 | Entry on a report reaction day | allowed | waits a session | R-4004-9 |
| C19 | Trend Template | gate for breakouts | a separate assessment that ranks, each condition reported | R-57-1, R-1154-1 over R-2117-1 |
| C20 | Under the 200-day EMA | allowed | refused for non-rebound setups | R-3233-1 |
| C21 | Largest position | 20% | 20% | R-3781-1 |
| C22 | Monthly risk | none | 6% ceiling on open and new risk | R-3000-1 |
| C23 | Time stop | 10 sessions | 10 sessions | R-1899-1 |
| C24 | Minimum R | 2.0 | 2.0 plus the 3R bonus | R-2159-1 |
| C25 | Partial sale | half at the first target | only a setup's own plan (flag 1/3 at 3R) | R-1282-1, R-163-1 |
| C26 | Sizing equity | today's | today's | R-554-1 |
| C27 | Missing hard facts | pass | block, watch only | R-1330-1 |
| C28 | Index members first | no | yes, per setup and day | R-326-1, R-328-1 |
| C29 | Failed rebound | held | exits under the prior low in 2 sessions | R-1179-1 |

The Elder 2% and 6%: notes from 7 Nov call them attributions, later standing sections keep them as ceilings. A ceiling never adds risk and the owner's 1% per trade is under 2%, so both readings give the same result: 1% per trade and a 6% monthly ceiling.

Not built, because the playbook rules them out: 5% or 3-day confirmation filters, a source percentage as a personal risk budget, ADX or $6 or HV50 filters, the under-$30 screen, an RSI over 70 exit, an exit on every gap up, a star score, the 20-condition composite as a gate, a fixed correlation cap.

## Event evidence

With `event_evidence` on, each candidate's `decision_context` carries an `events` block. The playbook asks for these facts and says they decide nothing alone, so no gate and no score reads them.

| Key | What it says |
|---|---|
| `gap` | The open after the last report against the close before it, how much of the gap the close kept, and `held` (at least half, an assumption) or `sold_off`. Daily bars cannot show the first intraday trigger, so it is `unknown`. |
| `drop_cause` | Rebounds only. `documented_adverse_news` when an earnings miss or a clearly negative article (sentiment at or under -0.5, an assumption) came out during the fall. Otherwise `unknown`. |
| `peers` | Names of the same sector that reported in the last 5 sessions, with the surprise and the price change since. No direction is assumed for the candidate. |
| `put_call` | The put to call volume ratio of the last option day next to the stock's own median (at least 10 days). |
| `funds` | Funds whose last two known holdings lists changed the stock's weight, with both dates. A weight also moves with prices, so it is never called a purchase or a sale. |

Every fact counts only from the time it was known. A missing table or row shows as `unavailable`.

## Data on the live lake

The live lake has daily bars, SPY, VIX, the 11 SPDR sector ETFs, TLT, UUP, HYG, GLD, RSP, QQQ, S&P 500 members and part of the insider and 13F data. It has no statements, earnings calendar, news or options yet. So fundamentals, earnings and catalyst rules run but stay `unavailable` until the backfill loads those tables. Sector mapping uses the correlation proxy while sector labels are empty.

Two known limits of the data:

- **Earnings dates.** The calendar has no `known_at` history, so a backtest reads the latest stored report date for each past report, also for the sell-before-earnings exit and the reaction-day wait. Report dates are announced weeks ahead and rarely move, so the effect is small, but it is an assumption.
- **Profiles.** Exchange and security type are today's values. Security type is treated as fixed. The exchange counts only from the day its profile row was written, so a name that later moved to OTC is not removed from the past.

## Speed

One S&P 500 backtest with the playbook defaults should take at most 1.5 times the classic time. `tests/unit/test_investments_swing_speed.py` is a coarse guard on the golden lake (at most 2 times), and the `swing_ratio` case of the benchmark gate warns past 1.5 times on 60 names in CI.

`uv run python -m tools.benchmark swing` times both on a 500 name synthetic universe and warns past 1.5 times. On a home PC on 2026-12-21 it took 106 s classic and 149 s with the playbook, 1.41 times. Before a release, run it on the release before the extension too, on the same machine, and pass that classic time as `--classic-baseline SECONDS`: the classic time may drift at most 5% above it.

## Parameters

Every parameter, its playbook default and its classic value. "same" means the classic value equals the default. Eight are tuned by the lab, as before the extension; the rest keep their values unless set by hand, so a search stays small enough for the deflated Sharpe to correct.

| Name | Playbook default | Classic | Tuned | What it does |
|---|---|---|---|---|
| `setups` | `breakout,range_breakout,oversold_rebound,pivot_retest,daily_flag` | `breakout,range_breakout,oversold_rebound` |  | Comma list of the setups to run (docs/strategies/investments-swing.md); the classic preset runs breakout,range_breakout,oversold_rebound. |
| `universe` | `""` | same |  | Comma-separated tickers ranked together; empty = the lake's. |
| `index_ticker` | `SPY.US` | same |  | Index for the RS line and the market regime; empty disables both. |
| `vix_ticker` | `VIX.INDX` | same |  | Volatility index that halves risk above vix_stress; empty disables it. |
| `require_trend_template` | `True` | same |  | Breakouts need the Trend Template. |
| `sma200_rising_bars` | `21` | same |  | Bars the 200 day average must rise. |
| `min_above_low` | `0.25` | same |  | Least rise above the 52 week low. |
| `max_below_high` | `0.25` | same |  | Most drop below the 52 week high. |
| `min_rs_rank` | `70.0` | same | yes | Least RS rank (0 to 100). |
| `base_bars` | `35` | same | yes | Sessions in the base before the signal. |
| `max_base_depth` | `0.35` | same |  | Deepest base from its pivot. |
| `max_last_contraction` | `0.08` | same |  | Deepest last third of the base. |
| `vol_mult` | `1.5` | same | yes | Signal volume over its recent mean. |
| `vol_window` | `20` | same |  | Sessions in the volume mean. |
| `max_extension` | `0.05` | same | yes | Highest close above the pivot or range top. |
| `require_rs_high` | `False` | `True` |  | Breakouts need the RS line at its high; off, the high only ranks (R-41-1). The classic preset turns it on. |
| `range_bars` | `20` | same | yes | Sessions in the range. |
| `max_range_height` | `0.15` | same |  | Tallest range over its bottom. |
| `min_touches` | `2` | same |  | Sessions touching each boundary. |
| `touch_tolerance` | `0.02` | same |  | How near a touch must come. |
| `stop_atr_mult` | `1.5` | same |  | Range stop in ATRs under the top. |
| `min_correction` | `0.1` | same | yes | Least drop from the 60 day high. |
| `band_tolerance` | `0.0` | `0.01` |  | How far over the middle band the rebound gate may close (R-4128-4); the classic preset uses 0.01. |
| `trigger_window` | `3` | same |  | Sessions after the gate bar to trigger. |
| `stop_lookback` | `5` | same |  | Sessions whose lowest low is the stop. |
| `min_rr` | `2.0` | same | yes | Least reward over risk to enter. |
| `earnings_blackout_days` | `3` | same |  | No entry with earnings this many sessions ahead; 0 disables it. |
| `partial_fraction` | `0.5` | same |  | Share sold at the target. |
| `breakeven_at_1r` | `False` | same |  | Move the stop to entry once up 1R. |
| `trail_ema` | `21` | same |  | Days in the trailing average. |
| `time_stop_bars` | `10` | same |  | Sessions before a flat trade is closed. |
| `max_hold_bars` | `60` | same | yes | Longest hold in sessions. |
| `breadth_low` | `0.4` | same |  | Breadth under this is a correction. |
| `breadth_high` | `0.6` | same |  | Breadth at least this is an uptrend. |
| `vix_stress` | `30.0` | same |  | VIX close that halves risk. |
| `sector_priority` | `0.25` | same |  | Score bonus in a top 3 sector. |
| `insider_priority` | `0.25` | same |  | Score bonus after insider buys. |
| `insider_days` | `90` | same |  | Days of insider purchases that count. |
| `risk_per_trade` | `0.01` | same |  | Equity risked per trade. |
| `max_position_weight` | `0.2` | same |  | Largest position weight. |
| `max_positions` | `8` | same |  | Most open positions. |
| `entry_window` | `2` | `1` |  | Sessions from the initial breakout that may trigger (1 = that session only). |
| `late_volume` | `True` | `False` |  | A breakout close without volume can be confirmed by a later session in the window. |
| `max_entry_pct` | `0.05` | `0.0` |  | Outer reference over the pivot (5%, R-1633-1); the stop and target room usually sets a lower maximum. 0 keeps the classic close check. |
| `min_close_location` | `0.5` | `0.0` |  | Least close location in the day's range for breakout triggers (an assumption: the source gives no number). |
| `early_close_rule` | `True` | `False` |  | A trigger on an exchange early-close session never counts as volume confirmed. |
| `rr_cost_bps` | `10.0` | `0.0` |  | Cost per side in the reward over risk. |
| `trend_gate_ema` | `200` | `0` |  | Non-rebound setups need a close above this EMA; 0 disables it. |
| `target_mode` | `resistance` | `measured` |  | First target: the measured move, capped at the nearest resistance, or Fibonacci. |
| `resistance_lookback` | `252` | same |  | Sessions searched for overhead swing highs. |
| `swing_k` | `5` | same |  | Bars on each side that make a swing pivot. |
| `stop_mode` | `tactical` | `base` |  | Breakout stop: the base's last contraction low, or the tactical structure stop. |
| `stop_buffer_atr` | `0.1` | same |  | ATRs under the structure for the stop. |
| `stop_trigger` | `intraday` | `close` |  | Stop on a low that touches it, or on a completed close under it. |
| `max_fill_policy` | `exit` | `ignore` |  | Buy as a limit at the maximum entry and drop a fill that opens above it. |
| `r_from_fill` | `True` | `False` |  | Measure R from the fill, not the trigger close. |
| `earnings_hold` | `exit` | `hold` |  | Sell before the earnings reaction session, or hold through it. |
| `partial_at` | `target` | same |  | Partial sale at the first target or at partial_r R. |
| `partial_r` | `2.0` | same |  | R multiple of the partial sale option. |
| `trail_mode` | `ema` | same |  | How the stop trails: the EMA close, higher swing lows, or the prior day's low. |
| `allow_adds` | `False` | same |  | Add on a fresh retest or flag while up 1R. |
| `partial_policy` | `setup` | `all` |  | setup: only a setup whose plan names a share sells part (daily flag 1/3 at 3R); all: every setup sells partial_fraction at its first target. |
| `rebound_fail_exit` | `True` | `False` |  | A rebound closing under the prior day's low in its first two sessions exits. |
| `vcp_mode` | `swings` | `thirds` |  | Base contractions from swing pivots, or three fixed thirds (classic). |
| `vcp_min_contractions` | `2` | same |  | Fewest contractions in a VCP. |
| `vcp_max_contractions` | `5` | same |  | Most contractions in a VCP. |
| `correction_bars` | `63` | `60` |  | Sessions whose high the correction is measured from. |
| `rebound_j_prior` | `False` | same |  | Also gate on J under zero the bar before (a later-stage recovery; off). |
| `rebound_rising_close` | `True` | `False` |  | The gate bar closes up. |
| `rebound_stabilize` | `True` | `False` |  | The gate bar shows stabilisation: K up, no lower low, no heavy down close. |
| `retest_window` | `3` | same |  | Sessions after the breakout for a retest. |
| `retest_band` | `0.02` | same |  | How near the pivot a retest low must come. |
| `flag_thrust_min` | `0.2` | same |  | Least thrust before a flag. |
| `flag_thrust_max` | `0.4` | same |  | Largest thrust before a flag. |
| `flag_thrust_bars_min` | `3` | same |  | Fewest sessions in the thrust. |
| `flag_thrust_bars_max` | `5` | same |  | Most sessions in the thrust. |
| `flag_min_atr_pct` | `0.03` | same |  | Least ATR14 over the close. |
| `flag_above_low` | `0.5` | same |  | Least rise of the close over the 52 week low. |
| `flag_zone_min` | `2` | same |  | Fewest sessions in the flag zone. |
| `flag_zone_max` | `3` | same |  | Most sessions in the flag zone. |
| `first_pullback_min_bars` | `4` | same |  | Fewest sessions since the breakout. |
| `first_pullback_max_bars` | `15` | same |  | Most sessions since the breakout. |
| `first_pullback_band` | `0.02` | same |  | How near support the low comes. |
| `velez_pullback_bars` | `3` | same |  | Bars of lower highs and lows. |
| `kiss_ma_daylight` | `10` | same |  | Sessions with lows over the SMA. |
| `support_bounce_mode` | `bounce` | same |  | Bounce off support, revert inside a range, or a spring under it. |
| `post_earnings_mode` | `continuation` | same |  | Buy the continuation of a gap up, or the reversal of a gap down. |
| `regime_layer` | `True` | `False` |  | Exposure layer: evidence score, falls at once, restores gradually. |
| `ramp_step` | `0.25` | same |  | Exposure grid step. |
| `ramp_sessions` | `5` | same |  | Sessions the score must hold before exposure rises one step. |
| `vix_mode` | `trend` | `level` |  | trend: rising VIX stress scales risk; level: a close over vix_stress halves it. |
| `vix_elevated` | `20.0` | same |  | VIX zone edge for elevated stress. |
| `vix_trend_bars` | `5` | same |  | Sessions for the VIX trend. |
| `stress_mult` | `1.0` | `0.5` |  | Risk multiplier under rising VIX stress; 1 (the default) cuts nothing: the source invents no fixed cut, and the VIX item already lowers exposure. |
| `cross_market` | `True` | `False` |  | Read rates, dollar and credit ETFs as exposure evidence. |
| `sector_source` | `auto` | `labels` |  | auto: labels, else the ETF whose returns correlate most (a proxy). |
| `sector_mode` | `rank` | same |  | rank: top three sectors are a priority; gate: only the top three may enter. |
| `sector_gate_exempt` | `""` | same |  | Comma list of tickers the sector gate never blocks. |
| `universe_gates` | `True` | `False` |  | Exclude OTC, thin, sub-$5, non-common and inherited-history names. |
| `index_first` | `True` | `False` |  | Admit a non-index name for a setup only when no index member qualifies for it that day (R-326-1, R-328-1). |
| `index_first_universes` | `sp500,nasdaq100,dow_jones_industrial,russell2000` | same |  | Stored index universes whose union comes first. |
| `min_price` | `5.0` | same |  | Least close for a US name. |
| `min_avg_volume` | `100000.0` | same |  | Least 20 session mean volume (shares). |
| `min_dollar_volume` | `3000000.0` | same |  | Least 20 session mean dollar turnover. |
| `fundamentals_mode` | `rank` | `off` |  | rank: business evidence ranks candidates; off: not read. |
| `runway_gate` | `True` | `False` |  | A small cap whose cash runs out before its next catalyst is watch-only. |
| `catalyst_mode` | `rank` | `off` |  | rank: catalyst status ranks; gate: needs a triggered or upcoming one; off. |
| `earnings_wait` | `True` | `False` |  | An entry on an earnings reaction day waits a session. |
| `equity_ref` | `current` | same |  | Size on today's equity (R-554-1), or on the lower of month-start and today's (stricter; backtests only, see risk_memory). |
| `max_trade_risk` | `0.02` | same |  | Ceiling on the risk of one trade (Elder's 2%, never routine risk). |
| `liquidity_cap` | `0.02` | `0.0` |  | Most of the 20 day dollar volume one entry may buy; 0 disables it. |
| `monthly_risk_cap` | `0.06` | `0.0` |  | Monthly risk ceiling over month-start equity (Elder 6%); 0 disables it. |
| `loss_pause_after` | `3` | `0` |  | Consecutive losing trades that pause new entries; 0 disables it. |
| `loss_pause_sessions` | `5` | same |  | Sessions a loss pause lasts. |
| `risk_memory` | `none` | same |  | none: the checks read only what a paper or live book also knows (open risk, today's equity); run: also the in-run record of realised losses, month-start equity and losing streaks (backtests only). |
| `max_per_sector` | `0` | same |  | Most positions per sector ETF; 0 disables it. |
| `rank_mode` | `playbook` | `classic` |  | playbook: capped evidence families; classic: RS rank plus two bonuses. |
| `report_evidence` | `True` | `False` |  | Put verdicts, statuses and evidence in each order's decision context. |
| `event_evidence` | `True` | `False` |  | Report the gap, drop cause, peer reports, put/call ratio and fund changes. |
| `minervini_mode` | `separate` | `combined` |  | separate: Minervini is its own assessment and only ranks; combined: the Trend Template and the RS rank gate breakouts (classic). |
| `minervini_edition` | `2017` | same |  | Trend Template edition: 2017 (25% over the low) or 2013 (30%). |
| `rule_preset` | `playbook` | `classic` |  | playbook runs every playbook rule; classic switches the full playbook rules off and behaves as before the extension. |

## Traceability

Each rule id of the playbook appears once: under the code that implements it, or under the reason it is left out. Short paths: `S/` is `strategies/examples/_swing_setups/`, `C/` is `strategies/examples/` (the `_swing_*.py` modules), `F/` is `features/`, `I` is `investments_swing.py`, `R` is `_swing_report.py`, `T` is `_swing_types.py`. "Data": **now** works on today's lake, **proxy** works through the named proxy, **data** is built and stays `unavailable` until the table is loaded. A means an assumption (the playbook gives no number).

### Setups

| Location | Default (playbook / classic) | Data | Rule ids |
|---|---|---|---|
| `S/breakout.py` | on / classic engine | now | R-29-1, R-42-1, R-86-1, R-97-1, R-109-1, R-110-1, R-2104-1, R-2585-1, R-2600-1 (weekly base, evidence), R-2642-1, R-2778-2 |
| `S/range_breakout.py` | on / classic engine | now | R-895-1, R-1114-1, R-1126-1, R-1128-1, R-1130-1, R-1134-1, R-1136-1 (sector confirmation is proxy-evidence), R-1140-1, R-2924-1, R-3428-1 |
| `S/pivot_retest.py` | on / off | now | R-951-1, R-1132-1, R-1308-1, R-1693-1 (midpoint limit option), R-1718-1, R-2469-1, R-2870-1, R-4004-5 |
| `S/oversold_rebound.py` | on (6 Nov rules) / classic engine (29 Oct rules) | now | R-87-1, R-99-1, R-110-3, R-322-1, R-952-1, R-1080-1, R-1085-1, R-1168-1, R-1175-1, R-1176-1, R-1177-1, R-1178-1, R-1179-1, R-1184-1, R-4128-4 |
| `S/daily_flag.py` | on / off | now | R-158-1, R-160-1 (US liquidity numbers: universe gate), R-161-1, R-162-1 (daily close version; the intraday version is left out), R-163-1, R-1792-1 (flags and pennants only) |
| `S/first_pullback.py` | off / off | now | R-1886-1 |
| `S/velez_pullback.py` | off / off | now | R-1825-1, R-1826-1, R-1827-1, R-1838-1, R-1847-1 |
| `S/coiled_spring.py` | off / off | now | R-924-1, R-1840-1, R-1882-1 |
| `S/third_watch.py` | off / off | now | R-1884-1 |
| `S/inside_day.py` | off / off | now | R-1701-1 |
| `S/outside_day.py` | off / off | now | R-982-1, R-1702-1 |
| `S/early_entry.py` | off / off | now | R-1258-1, R-608-1 |
| `S/landry_pullback.py` | off / off | now | R-865-1, R-980-1, R-981-1 |
| `S/kiss_ma.py` | off / off | now | R-866-1, R-868-1 |
| `S/bow_tie.py` | off / off | now | R-869-1 |
| `S/trend_knockout.py` | off / off | now | R-983-1, R-985-1 |
| `S/trend_pivot_pullback.py` | off / off | now | R-984-1 |
| `S/first_thrust.py` | off / off | now | R-867-1 |
| `S/moving_momentum.py` | off / off | now (stochastic 14,3 is A) | R-74-1 |
| `S/ma18_breakout.py` | off / off | now | R-1510-1, R-1511-1, R-1523-1, R-1524-1 |
| `S/ema20_pivot.py` | off / off | now | R-2708-1, R-2708-2, R-2708-3 |
| `S/support_bounce.py` (modes bounce, range_reversion, spring) | off / off | now | R-922-1, R-3787-1, R-3884-1 |
| `S/elder_divergence.py` | off / off | now | R-810-1 |
| `S/triple_screen.py` | off / off | now | R-805-1, R-2990-2 |
| `S/post_earnings.py` (modes continuation, reversal) | off / off | data (earnings calendar) | R-838-1, R-1104-1, R-3461-1, R-3467-1, R-3469-1, R-3470-1, R-3478-1, R-3574-1, R-4370-1 (guidance part needs data) |
| `S/_discipline.py` (shared entry discipline) | on / off (classic engine keeps max_extension and the close R check) | now | R-10-1, R-29-2, R-29-4, R-52-1, R-55-1, R-67-1, R-112-1, R-525-1, R-532-1, R-540-1, R-578-1, R-601-1, R-639-1, R-807-1, R-874-1, R-905-1, R-907-1, R-960-1, R-1199-1, R-1200-1, R-1276-1, R-1295-1, R-1307-1, R-1422-1, R-1631-1, R-1632-1, R-1633-1, R-1675-1, R-1694-1, R-1719-1, R-1720-1, R-1722-1, R-1765-1, R-1766-1, R-1809-1, R-1810-1, R-1848-1, R-1851-1, R-1894-1, R-1896-1, R-1922-1, R-1923-1, R-1984-1, R-2001-1, R-2005-1, R-2009-1, R-2022-1, R-2075-1, R-2103-1, R-2115-1, R-2159-1, R-2469-3, R-2513-1, R-2923-1, R-2997-1, R-3201-2, R-3234-1, R-3271-1, R-3338-1, R-3369-1, R-3518-1, R-3528-1, R-3532-1, R-3641-1, R-3675-1, R-3721-1, R-4004-1, R-4004-2, R-4004-3, R-4004-4 |
| `S/_levels.py` | on (`target_mode=resistance`, `stop_mode=tactical`) / off | now | R-596-1, R-811-1, R-875-1, R-1142-1, R-1226-1, R-1266-1, R-1305-1, R-1635-1, R-1731-1, R-1893-1, R-2208-1, R-2212-1, R-2480-1, R-2482-1, R-2492-1, R-2569-1, R-4004-7, R-4004-10, R-4004-11 |
| `S/_exits.py` | on / off (classic `_manage`) | now | R-29-3, R-69-1, R-88-1, R-98-1, R-111-2, R-343-1, R-534-1, R-808-1, R-842-1, R-880-1, R-882-1, R-898-1, R-899-1, R-996-1, R-1001-1, R-1087-1, R-1138-1, R-1150-1, R-1180-1, R-1252-1, R-1282-1, R-1309-1, R-1311-1, R-1425-1, R-1440-1, R-1677-1, R-1678-1, R-1726-1, R-1770-1, R-1811-1, R-1828-1, R-1842-1, R-1852-1, R-1853-1, R-1855-1, R-1897-1, R-1898-1, R-1899-1, R-2493-1, R-2668-1, R-2854-1, R-2871-1, R-2925-1, R-2934-1, R-2993-1, R-3004-1, R-3160-1, R-3161-1, R-3235-1, R-3426-1, R-3444-1, R-3507-1, R-3531-1, R-3533-1, R-3682-1, R-3791-1, R-3823-1, R-3859-1, R-3953-1, R-4004-8 |
| `S/_replay.py` | on / classic `_replay` | now | R-8-2, R-555-1, R-556-1 (adds off by default), R-668-1, R-840-1, R-897-1, R-1643-1, R-1900-1, R-2767-1, R-2963-1, R-3310-1, R-3665-1, R-3808-1, R-3898-1, R-3988-1, R-3996-1, R-4004-6, R-1723-1 (gap above the maximum entry: no chase) |
| `S/_indicators.py` | on / classic `_indicators` | now | R-935-1, R-1088-1, R-1878-1, R-4128-6 |
| `F/swing_patterns.py` | on where a setup or the report needs it | now | R-806-1, R-809-1, R-933-1, R-972-1, R-973-1, R-987-1, R-1082-1, R-1089-1, R-1704-1, R-1714-1, R-1824-1, R-2220-1, R-2991-1, R-2996-1, R-3194-1, R-3224-1, R-2205-1 (Fib retracement levels, report only) |

### Context

| Location | Default (playbook / classic) | Data | Rule ids |
|---|---|---|---|
| `C/_swing_market.py` | on (`regime_layer`, `vix_mode=trend`, `cross_market`) / off (today's regime) | now (TLT, UUP, HYG, RSP and QQQ as proxies for rates, dollar, credit, width and the Nasdaq) | R-8-1, R-16-1, R-108-1, R-115-1, R-318-1, R-319-1, R-595-1, R-839-1, R-873-1, R-894-1, R-917-1, R-921-1, R-923-1, R-927-1, R-1021-1, R-1022-1, R-1023-1, R-1024-1, R-1026-1, R-1064-1, R-1065-1, R-1621-1, R-1764-1, R-2777-1, R-2995-1, R-3033-1, R-3157-1, R-3209-1, R-3232-1, R-3425-1, R-4348-1 |
| `C/_swing_strength.py` + `C/_swing_sectors.py` | on (`sector_source=auto`) / classic sector bonus only | proxy (sector by return correlation while labels are null) | R-7-1, R-7-2, R-18-1, R-40-1, R-41-1, R-68-1, R-110-2, R-186-1, R-234-1 (US only; EU sector ETFs: data), R-950-1, R-1036-1, R-1066-1, R-1657-1, R-1659-1, R-1661-1, R-1789-1, R-2105-1, R-2190-1, R-2254-1, R-2255-1, R-2256-1, R-2257-1, R-2267-1, R-2442-1, R-2456-1, R-2457-1, R-3301-1, R-4125-1, R-4128-5, R-4717-1 |
| `C/_swing_fundamentals.py` | on (rank; runway gate watch-only) / off | data (statements, shares, earnings EPS) | R-28-1, R-190-1, R-212-1, R-213-1, R-214-1, R-215-1, R-218-1, R-658-1, R-1246-1, R-1548-1, R-1565-1, R-1607-1, R-1615-1, R-1616-1, R-1618-1, R-1623-1, R-1920-1, R-2051-1, R-2055-1, R-2061-1, R-2063-1, R-2101-1, R-2243-1, R-2246-1, R-2757-1, R-2780-1, R-2781-1 (estimate part left out: no estimate history), R-2782-1 (IBD ratings left out), R-2787-1, R-3124-1, R-3249-1, R-3255-1, R-3256-1, R-3257-1, R-3258-1 (peer median by sector proxy), R-3259-1, R-3260-1, R-3261-1, R-3262-1, R-3263-1, R-3267-1, R-3296-1, R-3312-1, R-3357-1, R-3358-1, R-3366-1, R-3401-1, R-3422-1, R-3704-1, R-4433-1 |
| `C/_swing_ownership.py` | on (rank) / classic insider bonus only | data (EDGAR Form 4 and 13F, partly loaded) | R-27-1, R-33-1, R-146-1, R-1044-1 (Form 144 left out: not ingested), R-1050-1 (10b5-1 flag left out), R-1052-1, R-1391-1, R-1449-1, R-1478-1, R-1620-1, R-1673-1, R-1919-1, R-1936-1, R-1937-1, R-1938-1, R-1939-1, R-1940-1, R-1941-1, R-2083-1, R-2091-1, R-3203-1, R-3294-1, R-3833-1, R-4359-1 |
| `C/_swing_events.py` | on (`earnings_hold=exit`, `earnings_wait`, `catalyst_mode=rank`) / blackout only | data (earnings calendar); early closes now; index inclusion now | R-19-1, R-229-1 (macro event flag stays unavailable until `economic_events` loads), R-320-1, R-1100-1, R-1102-1, R-1106-1, R-1240-1, R-1617-1, R-1636-1, R-1725-1, R-1768-1, R-1854-1, R-1921-1, R-2028-1, R-2043-1, R-2045-1, R-2119-1, R-3236-1, R-3459-1, R-3460-1, R-3504-1, R-3585-1, R-3709-1, R-3763-1, R-4004-9, R-4032-1 |
| `C/_swing_evidence.py` | on (`event_evidence`, report only, never ranks) / off | data (earnings calendar, news, option quotes, fund holdings) | R-53-1 (cause `unknown` unless a report or an article documents it), R-54-1 (first intraday trigger stays `unknown`), R-100-1 and R-140-1 (fund weights, not share counts), R-1363-1, R-3476-1 |
| `C/_swing_universe.py` | on (`universe_gates`) / off | now (EU FX turnover: data) | R-95-1, R-326-1, R-328-1, R-714-1, R-781-1, R-971-1, R-974-1, R-1096-1, R-1160-1, R-1756-1, R-1769-1, R-2776-1, R-3233-1, R-3400-1, R-3949-1, R-4128-1, R-4128-2, R-4128-3, R-4128-7 |
| `C/_swing_sizing.py` | on (`equity_ref=current`, costs, `liquidity_cap`) / `position_shares` | now | R-111-1, R-554-1, R-558-1, R-677-1, R-795-1, R-816-1, R-843-1, R-876-1, R-896-1, R-958-1, R-1144-1, R-1310-1, R-1634-1, R-1637-1, R-1721-1, R-1767-1, R-1808-1, R-1849-1, R-1895-1, R-2481-1, R-2922-1, R-2926-1, R-2998-1, R-3003-1, R-3006-1 (in-run ledger), R-3204-1, R-3402-1, R-3418-1, R-3424-1, R-3654-1, R-3680-1, R-3781-1, R-3911-1, R-3948-1 (in-run ledger), R-3970-1, R-4411-1, R-4455-1 |
| `C/_swing_portfolio.py` | on (`monthly_risk_cap` 0.06 on open and new risk; the loss pause and realised losses need `risk_memory=run`, backtests only; sector count off) / off | now | R-9-1, R-17-1 (proxy: return correlation, no real-yield factor), R-116-1, R-557-1, R-816-2, R-1067-1, R-1585-1, R-1596-1, R-1601-1, R-2815-1, R-2894-1, R-3000-1, R-3162-1, R-3184-1, R-3202-1, R-3427-1, R-4395-1, R-4421-1 |
| `C/_swing_rank.py` (+ `F/swing_flow.py`) | on (`rank_mode=playbook`) / classic score | now; ownership and business families: data | R-41-3, R-43-1, R-66-1, R-85-1, R-96-1, R-341-1, R-837-1, R-1025-1, R-1086-1, R-1420-1, R-1421-1, R-1423-1, R-1432-1, R-1619-1, R-1651-1, R-1797-1, R-1888-1, R-2093-1, R-2116-1, R-2222-1, R-2223-1, R-2224-1, R-2491-1, R-2554-1, R-2778-1, R-2779-1, R-2779-2, R-2779-3 (fund counts: data; IBD ratings left out), R-2861-1, R-2868-1, R-3156-1, R-3188-1, R-3314-1, R-3386-1, R-3389-1, R-3390-1, R-3398-1, R-3947-1, R-3963-1, R-2221-1 (RSI 40-50 bull-zone hold, supporting evidence only) |
| `C/_swing_minervini.py` | on (`minervini_mode=separate`: its own assessment that ranks, every condition reported) / gate for breakouts | now (EPS, float and sponsorship items of the composite: data) | R-41-2, R-884-1, R-953-1, R-1498-1, R-2117-1, R-2124-1, R-2124-2, R-2124-3, R-2124-4, R-2153-1, R-2157-1, R-3239-1, R-3520-1, R-4655-1 |

### Integration

| Location | Default (playbook / classic) | Data | Rule ids |
|---|---|---|---|
| `I` (plan fields, limit orders at the maximum entry) | on / market orders | now | R-553-1, R-1676-1 |
| `R` (four verdicts, statuses, gate states, `decision_context`) | on (`report_evidence`) / off | now | R-51-1, R-57-1, R-89-1, R-164-1, R-822-1, R-1154-1, R-1313-1, R-1321-1, R-1330-1, R-1641-1, R-1674-1, R-1924-1, R-1974-1, R-1986-1, R-2118-1, R-2271-1, R-2458-1, R-2541-1, R-2775-1, R-3005-1, R-3201-1, R-3587-1, R-3647-1 |
| `T` (family labels: supplementary setups are never initial breakouts) | always | now | R-1710-1, R-1805-1, R-1835-1 |

### Left out, and why

| Reason | Rule ids |
|---|---|
| **Reference or precedence only**: no testable rule, or the source says it is not adopted. The precedence itself is applied in design section 1 | R-21-1, R-36-1, R-49-1, R-70-1, R-78-1, R-106-1, R-112-2, R-200-1, R-266-1, R-344-1, R-615-1, R-630-1, R-703-1, R-835-1, R-841-1, R-848-1, R-940-1, R-954-1, R-989-1, R-1010-1, R-1029-1, R-1148-1, R-1515-1, R-1627-1, R-1663-1, R-1680-1, R-1727-1, R-1735-1, R-1753-1, R-1901-1, R-1907-1, R-2163-1, R-2197-1, R-2214-1, R-2245-1, R-2465-1, R-2469-2, R-2479-1, R-2483-1, R-2494-1, R-2810-1, R-2859-1, R-2873-1, R-2928-1, R-2990-1, R-3012-1, R-3037-1, R-3085-1, R-3151-1, R-3166-1, R-3186-1, R-3205-1, R-3275-1, R-3331-1, R-3394-1, R-3436-1, R-3438-1, R-3472-1, R-3482-1, R-3500-1, R-3537-1, R-3849-1, R-3873-1, R-3889-1, R-3977-1, R-4034-1, R-4142-1, R-4427-1, R-4455-2 |
| **Day-trading or intraday only** (the source says not for swing, or it needs intraday bars) | R-686-1, R-742-1, R-1696-1, R-1698-1, R-1724-1, R-2502-1 |
| **Needs data the lake lacks** (news, themes, ETF daily rosters, DJUS, macro cycle, estimate history, options, proprietary ratings, shorts) | R-18-2, R-133-1, R-178-1, R-276-1, R-377-1, R-926-1, R-1340-1, R-1408-1, R-2191-1, R-2277-1, R-2459-1, R-3302-1, R-3387-1, R-3388-1, R-3391-1, R-3393-1, R-3432-1, R-152-1 (daily issuer holdings files of a fixed ETF group), R-4681-1 (a third-party ETF list), R-1703-1 (a gap play needs a fresh dated catalyst) |
| **Live only, needs a versions table** (analyst estimate revisions are stored without `known_at` history, so a backtest would leak) | R-1108-1, R-3385-1, R-3392-1 |
| **Discretionary judgement** (thesis text, four-question answers, owner declines, research routines) | R-342-1, R-836-1, R-844-1, R-900-1, R-1068-1, R-1218-1, R-1236-1, R-1665-1, R-1695-1 (ambush: the source says use sparingly, prefer confirmation), R-1754-1, R-1771-1, R-2741-1, R-2862-1 (no neckline definition), R-3203-2, R-3614-1, R-3956-1, R-4317-1, R-4348-2, R-4384-1, R-2069-1 (an unverified starting pool; the lab run picks the universe, and no ticker list from the playbook goes into the repo) |
| **Not reproducible faithfully** (inputs undefined in the source) | R-812-1 (Trade Apgar questions not listed), R-1697-1 (PEMA input undefined), R-1699-1, R-1700-1 (pivot-range construction unverified), R-925-1 and R-934-1 (KAMA branch: the source requires a tested turn filter it never defines; a bare price/KAMA cross is ruled out) |
| **Separate system** (the source calls it a separate candidate method; the lab already has `donchian_breakout`) | R-565-1, R-936-1 |
| **Pending source content** | R-225-1, R-2528-1, R-2615-1, R-3569-1, R-3927-1 |
| **Separate framework** (long-term 12-18 months) | R-220-1, R-4704-1 |

Count check: 742 distinct ids appear in the tables above, each once. That equals the 746 extracted entries minus the 4 ids the source list repeats. `tests/unit/test_swing_traceability.py` checks the count, that no id is listed twice and that every id the code cites is here.

The lab's survival suite is the judge. The playbook itself says none of these rules has a verified edge after costs.
