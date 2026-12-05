# `investments_swing`: the owner's swing framework

`strategies/examples/investments_swing.py`, features in `features/swing.py`, market and event context in `strategies/examples/_swing_context.py`.

This strategy turns the testable rules of the owner's research notes (`INVESTMENTS.md`, kept outside the repo) into one lab strategy. The notes are a discretionary framework. Most of it is research guidance (catalysts, macro, business quality, AI value chain) that a backtest cannot judge. This page lists what was taken, how each rule became a number, and what was left out.

Every threshold the notes call "a parameter to test" or leave undefined is a parameter here. Eight are tunable by the lab (`min_rs_rank`, `base_bars`, `vol_mult`, `max_extension`, `range_bars`, `min_correction`, `min_rr`, `max_hold_bars`); the rest keep their defaults unless set by hand. Values the notes do not give are marked **assumption**.

## Setups

The notes keep each setup a separate assessment. The strategy runs them as separate branches. A ticker can be a candidate of more than one branch. Each held position remembers the branch that opened it and is managed by that branch's exits.

`setups` (comma list, default `breakout,range_breakout,oversold_rebound`) picks the branches.

### 1. `breakout`: VCP and base breakout

- **Trend Template gate** (`require_trend_template`, default true). The authentic eight conditions, 2017 edition, as the notes require: close above the 150 and 200 day SMAs, 150 above 200, 200 day SMA rising over `sma200_rising_bars` (21, one month), 50 day SMA above the 150 and 200, close above the 50, close at least `min_above_low` (0.25) above the 52 week low, within `max_below_high` (0.25) of the 52 week high, and RS rank at least `min_rs_rank` (70). Missing data fails the gate.
- **RS rank** is a cross-sectional percentile (0 to 100) of the IBD-style weighted return `0.4*r63 + 0.2*r126 + 0.2*r189 + 0.2*r252` over the strategy's universe. It is not the RS line and not RSI.
- **Base.** The window of the last `base_bars` (35) completed sessions before the signal bar. The pivot is the highest high of the base. Base depth `(pivot - base low) / pivot` must be at most `max_base_depth` (0.35).
- **Contraction.** The base is split into three equal thirds. The high-low range of each third must not grow (VCP), and the last third's depth must be at most `max_last_contraction` (0.08, Market Strength).
- **Volume dry-up.** Mean volume of the last 10 base sessions at most the mean of the last 50 (Market Strength).
- **Trigger.** The completed session closes above the pivot with volume at least `vol_mult` (1.5) times the mean of the preceding `vol_window` (20) sessions. The close must be at most `max_extension` (0.05) above the pivot. Intraday breaches do not count.
- **RS line.** RS line = close / index close on common dates. With `require_rs_high` (true) the RS line's highest value of the last 52 weeks must fall within the base window or on the signal bar. An empty `index_ticker` turns this check off; a named index with no data fails it.
- **Stop.** The low of the last contraction third (structural). **Target** for the reward check: pivot plus base height (measured move).

### 2. `range_breakout`

- **Range.** The last `range_bars` (20) completed sessions before the signal bar. Upper = highest high, lower = lowest low. Height `(upper - lower) / lower` at most `max_range_height` (0.15). Both boundaries need at least `min_touches` (2) sessions whose high (or low) is within `touch_tolerance` (0.02) of the boundary (**assumption**: the notes give no touch count or tolerance).
- **Trigger.** Completed close above upper, volume at least `vol_mult` times the preceding 20-session mean, close at most `max_extension` above upper.
- **Stop.** Not the range bottom (the notes forbid that by default). Stop = `max(lower, upper - stop_atr_mult * ATR14)` with `stop_atr_mult` 1.5 (**assumption**: the notes say a nearer structural stop, without a number).
- **Target.** Measured move: upper plus height.

### 3. `oversold_rebound`

- **KDJ** (implementation default the notes name): 9-bar RSV, K and D smoothed recursively with weight 1/3, K = D = 50 at the start, J = 3K - 2D, a zero high-low range keeps the previous K and D. At least 30 warm-up bars.
- **Bollinger**: 20-bar SMA, plus or minus 2 population standard deviations.
- **Correction first.** Close at least `min_correction` (0.10) below its 60 session high (**assumption**: the notes say "after a significant correction" without a number).
- **Priority gate** (both on the same completed bar): J < 0 and J above the previous J, and close at or below `middle * (1 + band_tolerance)` with `band_tolerance` 0.01 (**assumption** for "near the middle or lower band").
- **Trigger.** Within `trigger_window` (3) sessions after the gate bar, a completed close above the gate bar's high (the reversal-candle break the notes give as an example). A close below the gate bar's low before the trigger cancels it.
- **Stop.** Lowest low of the `stop_lookback` (5) sessions up to the trigger bar. **Target.** The 20 day middle band at the trigger bar. If the entry is already within 1% of the middle band or above it, the target is the 20 session high instead.

When one bar qualifies for several branches, the position takes the first branch that passes that day's RS rank and regime gate.

## Reward to risk and entry discipline

- R = entry - stop, from the trigger bar's close (the backtest fills at the next open, the TCA cost model handles the rest).
- An entry is taken only when `(target - entry) / R >= min_rr` (2.0, the owner's current rule: 2R to 3R is acceptable, under 2R is not).
- No new entry when an earnings report falls within the next `earnings_blackout_days` (3) sessions (gap risk the notes ask to weigh). The earnings calendar is read point in time. A report on the decision day counts unless it is before or during the session. The schedule is read by report date only. With no calendar data the check passes and the run logs it once.

## Exits (every branch)

The exits are checked in this order: stop, the rebound target, max hold, then the partial sale, so a position never outlives `max_hold_bars`.

1. **Stop.** A completed close below the stop exits at the next open.
2. **Partial profit.** At a close at or above the target, sell `partial_fraction` (0.5) of the position once. For `oversold_rebound` the target exits the whole position (it is a short-term recovery trade).
3. **Breakeven.** With `breakeven_at_1r` (false by default, the notes warn that it can stop out a normal retest), the stop moves to the entry once a close reaches entry + 1R.
4. **Trail.** After the partial, the rest exits on a close below the `trail_ema` (21) day EMA. For `breakout` and `range_breakout` this trail also applies before the partial once the position is up 1R.
5. **Failed breakout.** For `breakout` and `range_breakout`, a close back below the pivot (upper boundary) on volume above its 20 session mean exits.
6. **Time stop.** After `time_stop_bars` (10) sessions with the close at or below the entry, exit.
7. **Max hold.** `max_hold_bars` (60) sessions.

## Market regime (sizing, never a stock signal)

Read from `index_ticker` (SPY.US), the universe and the optional `vix_ticker` (VIX.INDX, empty disables):

| Regime | Rule | New breakout and range entries | New rebound entries |
|---|---|---|---|
| `uptrend` | index above its 200 day SMA and breadth at least 0.60 | full risk | full risk |
| `mixed` | anything else | half risk | full risk |
| `correction` | index below its 200 day SMA and breadth under 0.40 | none | half risk |

Breadth is the share of the universe closing above its 50 day EMA (Market Strength's 40% and 60% levels, which the notes call parameters to test: `breadth_low`, `breadth_high`). A VIX close above `vix_stress` (30) halves risk again. Missing index data means `mixed`. Held positions are always managed by their exits whatever the regime.

## Ranking (which candidates get the cash first)

Score = RS rank / 100 + 0.25 if the ticker's GICS sector is one of the 3 best of the 11 SPDR sector ETFs over the last 5 sessions (`sector_priority`, the notes' mandatory top-three sector scan) + 0.25 if insiders bought (`insider_priority`). Insider buying is open-market purchase code `P` filed (by `known_at`) within the last `insider_days` (90) days, by at least one insider. It only ranks. It is never a gate, as the notes say.

## Sizing

`shares = floor(equity * risk_per_trade * regime_multiplier / R)` with `risk_per_trade` 0.01, capped so no position is above `max_position_weight` (0.20) of equity, and at most `max_positions` (8) open. Bought best score first while cash lasts. The existing risk rules (sector cap, liquidity, drawdown) still apply on top in production.

## Left out, and why

- Catalyst quality, guidance, financing, AI value chain, macro course notes, valuation and business-quality reviews: judgement calls with no point-in-time numeric definition here.
- Institutional flows (13F) as a gate: the notes forbid inferring them from price and volume, and 13F data lags by 45 days.
- Cheat entries, retest entries, staged buying, intraday triggers and short swing: possible later branches.
- Turtle S1/S2, the 18 day MA breakout and the Daily Flag: separate methods in the notes, several already in the lab (`donchian_breakout`, `ath_trend`).
- The 20-condition composite checklist: the notes say not to treat it as Minervini's. Only the authentic eight-condition template is used.

The lab's survival suite is the judge. The notes themselves say none of these rules has a verified edge after costs.
