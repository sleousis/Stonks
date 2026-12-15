import type {
  OptionChainRow,
  OptionQuoteView,
  OptionsBacktestRequest,
  PayoffLegView,
  PayoffPointView,
} from '../../api/models';
import {
  columnDigits,
  formatDate,
  formatMoney,
  formatNumber,
  formatPrice,
  formatPercent,
} from '../../core/format/format';
import { humanize } from '../../shared/ui/param-form/param-spec';
import { msg, t } from '../../core/i18n/translate';

/** Which side of the chain the table shows. */
export type ChainSide = 'both' | 'calls' | 'puts';

type Field = 'bid' | 'ask' | 'iv' | 'delta' | 'gamma' | 'theta' | 'vega' | 'open_interest';

/** A number for a cell; never "-0". */
function fixed(v: number | null, digits: number): string {
  return formatNumber(v !== null && Object.is(Math.round(v * 10 ** digits), -0) ? 0 : v, {
    digits,
    fixed: true,
  });
}

interface FieldSpec {
  key: Field;
  label: string;
  /** Glossary key for the column's tip, or false. */
  help: string | false;
  /** Decimals: the fewest in this range that keep the column's values apart. */
  digits: [number, number];
  /** A price in the chain's currency (named once in the header). */
  money?: boolean;
  percent?: boolean;
}

const FIELDS: readonly FieldSpec[] = [
  { key: 'bid', label: msg('Bid'), help: false, digits: [2, 2], money: true },
  { key: 'ask', label: msg('Ask'), help: false, digits: [2, 2], money: true },
  { key: 'iv', label: msg('IV'), help: 'implied_volatility', digits: [1, 1], percent: true },
  { key: 'delta', label: msg('Delta'), help: 'delta', digits: [2, 2] },
  { key: 'gamma', label: msg('Gamma'), help: 'gamma', digits: [2, 4] },
  { key: 'theta', label: msg('Theta'), help: 'theta', digits: [2, 4] },
  { key: 'vega', label: msg('Vega'), help: 'vega', digits: [2, 4] },
  { key: 'open_interest', label: msg('Open interest'), help: 'open_interest', digits: [0, 0] },
];

function fieldText(f: FieldSpec, v: number | null, digits: number): string {
  if (f.percent) return formatPercent(v, { digits });
  return fixed(v, digits);
}

/** Why a quote has no implied volatility, in one or two plain sentences. */
const IV_REASONS: Record<NonNullable<OptionQuoteView['iv_reason']>, string> = {
  no_two_sided_quote: msg(
    'Nobody quotes both a bid and an ask, so there is no price to work from.',
  ),
  below_intrinsic: msg(
    'The price is at or below what using the option now is worth, so no volatility fits it. The quote is often stale.',
  ),
  no_spot: msg('The stock has no stored price for this day.'),
  expired: msg('The option has expired, so no time is left to price.'),
  no_solution: msg('No volatility gives this price. The quote is probably wrong.'),
};

/** The reason behind a dash in the IV column, or null when there is none to give. */
export function ivReason(quote: OptionQuoteView | null | undefined): string | null {
  if (!quote || (quote.iv ?? null) !== null) return null;
  return t(quote.iv_reason ? IV_REASONS[quote.iv_reason] : IV_REASONS.no_solution);
}

/** "Call IV", "Put delta": short forms stay in capitals. */
function sideLabel(prefix: string, label: string): string {
  if (!prefix) return label;
  return `${prefix} ${label === label.toUpperCase() ? label : label.toLowerCase()}`;
}

/** One quote column of the mirrored chain. */
export interface ChainCell {
  key: string;
  side: 'call' | 'put';
  /** "Call bid": the column's full name, read by screen readers. */
  label: string;
  /** "Call" or "Put" in front of the short name, or empty for one side. */
  prefix: string;
  /** "Bid", "IV": the visible header. */
  short: string;
  help: string | false;
  /** Kept on phones: bid, ask and delta. */
  phone: boolean;
  /** Kept on tablets when both sides show: bid, ask, IV and delta. */
  tablet: boolean;
  /** A price in the chain's currency: the header names it once. */
  money: boolean;
  /** The decimals range; `chainDigits` picks one precision per column. */
  digits: [number, number];
  /** The cell's text at the column's precision (the lowest by default). */
  show: (row: OptionChainRow, digits?: number) => string;
  /** The raw number, for sorting by this column. */
  value: (row: OptionChainRow) => number | null;
  /** Why the cell is a dash, when there is a reason to read (IV only). */
  why: (row: OptionChainRow) => string | null;
}

/** One precision per chain column: the fewest decimals that keep its values apart. */
export function chainDigits(rows: readonly OptionChainRow[], cell: ChainCell): number {
  const [min, max] = cell.digits;
  if (min === max) return min;
  return columnDigits(
    rows.map((r) => cell.value(r)),
    min,
    max,
  );
}

const PHONE_FIELDS: readonly Field[] = ['bid', 'ask', 'delta'];
const TABLET_FIELDS: readonly Field[] = ['bid', 'ask', 'iv', 'delta'];

function chainCells(side: 'call' | 'put', prefix: string): ChainCell[] {
  return FIELDS.map((f) => ({
    key: `${side}:${f.key}`,
    side,
    label: sideLabel(t(prefix), t(f.label)),
    prefix: t(prefix),
    short: t(f.label),
    help: f.help,
    phone: PHONE_FIELDS.includes(f.key),
    tablet: TABLET_FIELDS.includes(f.key),
    money: !!f.money,
    digits: f.digits,
    show: (row: OptionChainRow, digits = f.digits[0]) => {
      const q: OptionQuoteView | null | undefined = row[side];
      return fieldText(f, q ? (q[f.key] ?? null) : null, digits);
    },
    value: (row: OptionChainRow) => {
      const q: OptionQuoteView | null | undefined = row[side];
      return q ? (q[f.key] ?? null) : null;
    },
    why: (row: OptionChainRow) => (f.key === 'iv' ? ivReason(row[side]) : null),
  }));
}

/**
 * The mirrored chain: calls on the left read outward from the strike (bid
 * nearest it), the strike in the middle, puts on the right. One side shows
 * its columns in the usual order after the strike.
 */
export function chainLayout(
  side: ChainSide,
  all = true,
): { calls: ChainCell[]; puts: ChainCell[] } {
  // F74: bid, ask, IV and delta first; the Greeks and open interest on request.
  const cells = (s: 'call' | 'put', prefix: string) =>
    chainCells(s, prefix).filter((c) => all || c.tablet);
  if (side === 'calls') return { calls: [], puts: cells('call', '') };
  if (side === 'puts') return { calls: [], puts: cells('put', '') };
  return { calls: cells('call', msg('Call')).reverse(), puts: cells('put', msg('Put')) };
}

/** One line on what an options strategy is for, in place of its own name again (F132). */
export const STRATEGY_PURPOSE: Readonly<Record<string, string>> = {
  cash_secured_put: msg('Earn premium by offering to buy shares lower.'),
  covered_call: msg('Earn premium on shares you hold.'),
  protective_put: msg('Insure shares, buying puts only in a downtrend.'),
  vertical_spread: msg('Bet on direction with the loss capped.'),
  vol_premium_condor: msg('Earn premium while the price stays in a range.'),
};

/**
 * The explained columns a phone keeps (both sides: bid, ask, delta; one
 * side adds IV), once each. The header tips do not fit on a phone, so the
 * page lists these under the chain instead.
 */
export function phoneColumnTerms(side: ChainSide): { label: string; term: string }[] {
  const keep: readonly Field[] = side === 'both' ? PHONE_FIELDS : TABLET_FIELDS;
  return FIELDS.filter((f) => keep.includes(f.key) && f.help).map((f) => ({
    label: t(f.label),
    term: f.help as string,
  }));
}

/** A chain sort: a column key (`strike` or `call:bid`) and a direction. */
export interface ChainSort {
  key: string;
  dir: 'asc' | 'desc';
}

/**
 * The chain's rows in the order picked from a column header, as the old
 * sortable table could. Empty cells go last either way. With no sort, the
 * rows keep the strike order the API sends.
 */
export function sortChainRows(
  rows: readonly OptionChainRow[],
  sort: ChainSort | null,
  cells: readonly ChainCell[],
): OptionChainRow[] {
  if (!sort) return [...rows];
  const cell = cells.find((c) => c.key === sort.key);
  const value = sort.key === 'strike' ? (r: OptionChainRow) => r.strike : cell?.value;
  if (!value) return [...rows];
  const sign = sort.dir === 'asc' ? 1 : -1;
  return [...rows].sort((a, b) => {
    const x = value(a);
    const y = value(b);
    if (x === null && y === null) return a.strike - b.strike;
    if (x === null) return 1;
    if (y === null) return -1;
    return (x - y) * sign || a.strike - b.strike;
  });
}

/** In the money: a call below the price, a put above it. */
export function inTheMoney(
  side: 'call' | 'put',
  strike: number,
  spot: number | null | undefined,
): boolean {
  if (spot === null || spot === undefined) return false;
  return side === 'call' ? strike < spot : strike > spot;
}

/** "Bull call spread" from `bull_call_spread`. */
export function structureLabel(name: string): string {
  return t(STRUCTURE_NAMES[name] ?? humanize(name));
}

const STRUCTURE_NAMES: Record<string, string> = {
  long_call: msg('Long call'),
  long_put: msg('Long put'),
  covered_call: msg('Covered call'),
  cash_secured_put: msg('Cash secured put'),
  protective_put: msg('Protective put'),
  bull_call_spread: msg('Bull call spread'),
  bear_put_spread: msg('Bear put spread'),
  bull_put_spread: msg('Bull put spread'),
  bear_call_spread: msg('Bear call spread'),
  iron_condor: msg('Iron condor'),
};

const STRATEGY_NAMES: Record<string, string> = {
  vertical_spread: msg('Vertical spread'),
  vol_premium_condor: msg('Volatility premium condor'),
};

/** An options strategy's plain name: "Covered call" from `covered_call`. */
export function optionsStrategyName(id: string): string {
  return t(STRATEGY_NAMES[id] ?? STRUCTURE_NAMES[id] ?? humanize(id));
}

const MODEL_NAMES: Record<string, string> = {
  black_scholes: 'Black-Scholes',
  black76: 'Black 76',
  american_baw: msg('Barone-Adesi Whaley (American)'),
  american_bjerksund: msg('Bjerksund-Stensland (American)'),
  american_binomial: msg('binomial tree (American)'),
};

/** A pricing model's plain name: "Black-Scholes" from `black_scholes`. */
export function pricingModelName(id: string): string {
  return t(MODEL_NAMES[id] ?? humanize(id));
}

/** "the Black-Scholes pricing model" or "the Black-Scholes and ... pricing models". */
export function pricingModelsText(ids: readonly string[]): string {
  const names = ids.map(pricingModelName);
  if (!names.length) return t('its pricing model');
  if (names.length === 1) return t('the {name} pricing model', { name: names[0] });
  const list = t('{list} and {last}', {
    list: names.slice(0, -1).join(', '),
    last: names.at(-1) ?? '',
  });
  return t('the {list} pricing models', { list });
}

const PARAM_LABELS: Record<string, string> = {
  dte: msg('Days to expiry'),
  delta: msg('Delta'),
  long_delta: msg('Long leg delta'),
  short_delta: msg('Short leg delta'),
  wing_delta: msg('Wing delta'),
};

export function paramLabel(name: string): string {
  return t(PARAM_LABELS[name] ?? humanize(name));
}

/** "Sell 1 call US$105.00, 2026-02-20" or "Hold 100 shares of AAPL.US". */
export function legText(leg: PayoffLegView, currency: string | null | undefined): string {
  const qty = Math.abs(leg.quantity);
  if (leg.kind === 'shares') {
    const values = { n: formatNumber(qty, { digits: 0 }), instrument: leg.instrument ?? '' };
    if (qty === 1)
      return leg.quantity >= 0
        ? t('Hold 1 share of {instrument}', values)
        : t('Short 1 share of {instrument}', values);
    return leg.quantity >= 0
      ? t('Hold {n} shares of {instrument}', values)
      : t('Short {n} shares of {instrument}', values);
  }
  const expiry = leg.expiry ? `, ${formatDate(leg.expiry)}` : '';
  const values = {
    n: formatNumber(qty, { digits: 0 }),
    right: leg.right ?? '',
    strike: formatPrice(leg.strike, currency),
  };
  const line =
    leg.quantity >= 0
      ? t('Buy {n} {right} {strike}', values)
      : t('Sell {n} {right} {strike}', values);
  return `${line}${expiry}`;
}

/** "Unlimited" for a missing bound, money otherwise. */
export function boundText(
  value: number | null | undefined,
  currency: string | null | undefined,
): string {
  return value === null || value === undefined ? t('Unlimited') : formatMoney(value, { currency });
}

/** "Debit $250.00" or "Credit $200.00". */
export function costText(cost: number, currency: string | null | undefined): string {
  return cost >= 0
    ? t('Debit {amount}', { amount: formatMoney(cost, { currency }) })
    : t('Credit {amount}', { amount: formatMoney(-cost, { currency }) });
}

// ---- the payoff diagram ------------------------------------------------------------

export interface PayoffGeometry {
  /** The profit line, as an SVG path. */
  line: string;
  /** Shaded areas between the line and zero, above and below it. */
  gain: string;
  loss: string;
  /** The y of zero profit, and the x of the spot today. */
  zeroY: number;
  spotX: number | null;
  xTicks: { x: number; label: string }[];
  yTicks: { y: number; label: string }[];
  /** The other lines (value today, on a chosen date), in the order given. */
  others: string[];
}

export interface Box {
  width: number;
  height: number;
  left: number;
  right: number;
  top: number;
  bottom: number;
}

export const PAYOFF_BOX: Box = {
  width: 640,
  height: 280,
  left: 64,
  right: 16,
  top: 12,
  bottom: 28,
};

function ticks(lo: number, hi: number, count: number): number[] {
  if (hi <= lo) return [lo];
  const raw = (hi - lo) / count;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? raw;
  const out: number[] = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(+v.toFixed(8));
  return out;
}

function round(n: number): string {
  return n.toFixed(1);
}

/**
 * Scale payoff points into the box. The y range always includes zero, so
 * the gain and loss areas meet on the zero line.
 */
export function payoffGeometry(
  points: readonly PayoffPointView[],
  spot: number | null,
  currency: string | null | undefined,
  box: Box = PAYOFF_BOX,
  others: readonly (readonly PayoffPointView[])[] = [],
): PayoffGeometry | null {
  if (points.length < 2) return null;
  const xs = points.map((p) => p.spot);
  const ys = [...points, ...others.flat()].map((p) => p.profit);
  const x0 = Math.min(...xs);
  const x1 = Math.max(...xs);
  let y0 = Math.min(0, ...ys);
  let y1 = Math.max(0, ...ys);
  if (y1 - y0 < 1e-9) {
    y0 -= 1;
    y1 += 1;
  }
  const pad = (y1 - y0) * 0.06;
  y0 -= pad;
  y1 += pad;
  const w = box.width - box.left - box.right;
  const h = box.height - box.top - box.bottom;
  const xOf = (x: number) => box.left + ((x - x0) / (x1 - x0 || 1)) * w;
  const yOf = (y: number) => box.top + (1 - (y - y0) / (y1 - y0)) * h;
  const zeroY = yOf(0);
  const path = (pts: readonly PayoffPointView[]) =>
    pts
      .filter((p) => p.spot >= x0 && p.spot <= x1)
      .map((p, i) => `${i ? 'L' : 'M'}${round(xOf(p.spot))},${round(yOf(p.profit))}`)
      .join(' ');
  const line = path(points);
  const area = (clip: (v: number) => number) =>
    `M${round(xOf(x0))},${round(zeroY)} ` +
    points.map((p) => `L${round(xOf(p.spot))},${round(yOf(clip(p.profit)))}`).join(' ') +
    ` L${round(xOf(x1))},${round(zeroY)} Z`;
  return {
    line,
    gain: area((v) => Math.max(v, 0)),
    loss: area((v) => Math.min(v, 0)),
    zeroY,
    spotX: spot !== null && spot >= x0 && spot <= x1 ? xOf(spot) : null,
    xTicks: ticks(x0, x1, 6).map((v) => ({ x: xOf(v), label: formatNumber(v, { digits: 0 }) })),
    yTicks: ticks(y0, y1, 4).map((v) => ({
      y: yOf(v),
      label: formatMoney(v, { currency, compact: true }),
    })),
    others: others.map(path),
  };
}

// ---- volatility: term structure and skew ---------------------------------------------

/** "±4.20 (±4.1%)": the move the straddle prices in, in money and over the spot. */
export function expectedMoveText(
  move: number | null | undefined,
  pct: number | null | undefined,
  currency: string | null | undefined,
): string {
  if (move === null || move === undefined) return '–';
  const money = `±${formatPrice(move, currency)}`;
  if (pct === null || pct === undefined) return money;
  return `${money} (±${formatPercent(pct, { digits: 1 })})`;
}

/** "25.3%": an implied vol, or a dash. */
export function volText(iv: number | null | undefined): string {
  return iv === null || iv === undefined ? '–' : formatPercent(iv, { digits: 1 });
}

export const SKEW_BOX: Box = {
  width: 640,
  height: 220,
  left: 52,
  right: 16,
  top: 12,
  bottom: 28,
};

export interface SkewGeometry {
  /** Put-side and call-side vols as SVG paths (either may be empty). */
  puts: string;
  calls: string;
  /** Each point, for its marker. */
  dots: { x: number; y: number; right: 'call' | 'put' }[];
  spotX: number | null;
  xTicks: { x: number; label: string }[];
  yTicks: { y: number; label: string }[];
}

/** Implied vol by strike for one expiry, scaled into the box. */
export function skewGeometry(
  points: readonly { strike: number; iv: number; right: 'call' | 'put' }[],
  spot: number | null | undefined,
  box: Box = SKEW_BOX,
): SkewGeometry | null {
  if (points.length < 2) return null;
  const sorted = [...points].sort((a, b) => a.strike - b.strike);
  const x0 = sorted[0].strike;
  const x1 = sorted[sorted.length - 1].strike;
  let y0 = Math.min(...sorted.map((p) => p.iv));
  let y1 = Math.max(...sorted.map((p) => p.iv));
  const pad = Math.max((y1 - y0) * 0.1, 0.01);
  y0 = Math.max(0, y0 - pad);
  y1 += pad;
  const w = box.width - box.left - box.right;
  const h = box.height - box.top - box.bottom;
  const xOf = (x: number) => box.left + ((x - x0) / (x1 - x0 || 1)) * w;
  const yOf = (y: number) => box.top + (1 - (y - y0) / (y1 - y0)) * h;
  const path = (right: 'call' | 'put') =>
    sorted
      .filter((p) => p.right === right)
      .map((p, i) => `${i ? 'L' : 'M'}${round(xOf(p.strike))},${round(yOf(p.iv))}`)
      .join(' ');
  return {
    puts: path('put'),
    calls: path('call'),
    dots: sorted.map((p) => ({ x: xOf(p.strike), y: yOf(p.iv), right: p.right })),
    spotX: spot !== null && spot !== undefined && spot >= x0 && spot <= x1 ? xOf(spot) : null,
    xTicks: ticks(x0, x1, 6).map((v) => ({ x: xOf(v), label: formatNumber(v, { digits: 0 }) })),
    yTicks: ticks(y0, y1, 4).map((v) => ({
      y: yOf(v),
      label: formatPercent(v, { digits: 0 }),
    })),
  };
}

// ---- the backtest form ---------------------------------------------------------------

export interface BacktestForm {
  strategy: string;
  underlyings: string;
  start: string;
  end: string;
  cash: number | null;
  validation: boolean;
}

export function defaultBacktestForm(): BacktestForm {
  return { strategy: '', underlyings: '', start: '', end: '', cash: 100_000, validation: true };
}

export function splitTickers(text: string): string[] {
  const out: string[] = [];
  for (const raw of text.split(/[\s,]+/)) {
    const t = raw.trim().toUpperCase();
    if (t && !out.includes(t)) out.push(t);
  }
  return out;
}

export const MAX_UNDERLYINGS = 10;

/** Field → what is wrong, in words, before anything is sent. */
export function backtestErrors(f: BacktestForm): Record<string, string> {
  const out: Record<string, string> = {};
  if (!f.strategy) out['strategy'] = t('Pick a strategy.');
  const tickers = splitTickers(f.underlyings);
  if (!tickers.length) out['underlyings'] = t('Name at least one underlying, such as AAPL.US.');
  else if (tickers.length > MAX_UNDERLYINGS)
    out['underlyings'] = t('At most {n} underlyings.', { n: MAX_UNDERLYINGS });
  if (!f.start) out['start'] = t('Pick the first day.');
  if (!f.end) out['end'] = t('Pick the last day.');
  else if (f.start && f.start > f.end) out['end'] = t('The last day comes after the first.');
  if (f.cash === null || !(f.cash > 0)) out['cash'] = t('Starting cash must be above zero.');
  return out;
}

export function buildBacktestRequest(
  f: BacktestForm,
  params: Record<string, unknown>,
): OptionsBacktestRequest {
  return {
    strategy: f.strategy,
    underlyings: splitTickers(f.underlyings),
    start: f.start,
    end: f.end,
    cash: f.cash ?? 100_000,
    params,
    validation: f.validation,
  };
}

const CHECK_LABELS: Record<string, string> = {
  oos: msg('Out of sample'),
  deflated_sharpe: msg('Deflated Sharpe'),
  fill_stress: msg('Wider fills'),
  missing_quotes: msg('Missing quote days'),
  cost_stress: msg('Doubled fees'),
};

/** A validation check's display name. */
export function checkLabel(id: string): string {
  return t(CHECK_LABELS[id] ?? humanize(id));
}
