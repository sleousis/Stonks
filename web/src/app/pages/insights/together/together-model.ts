import type {
  HoldingRisk,
  ListedName,
  MoveGroup,
  NoFigureView,
  PairLikeness,
  TogetherView,
} from '../../../api/models';
import { formatDate, formatNumber, formatPercent } from '../../../core/format/format';
import { msg, t } from '../../../core/i18n/translate';

/** One line of the ledger: a holding, or a few that act like one. */
export interface LedgerEntry {
  tickers: string[];
  /** Set when the rows move closely together. */
  group: MoveGroup | null;
  rows: HoldingRisk[];
}

/** Holdings that act like one together, the rest alone, the most risk first. */
export function ledgerEntries(view: TogetherView): LedgerEntry[] {
  const byTicker = new Map(view.holdings.map((h) => [h.ticker, h]));
  const grouped = new Set(view.groups.flatMap((g) => g.tickers));
  const entries: LedgerEntry[] = view.groups.map((group) => ({
    tickers: group.tickers,
    group,
    rows: group.tickers.map((ticker) => byTicker.get(ticker)).filter((h) => h !== undefined),
  }));
  for (const h of view.holdings) {
    if (!grouped.has(h.ticker)) entries.push({ tickers: [h.ticker], group: null, rows: [h] });
  }
  const risk = (e: LedgerEntry) => e.group?.risk_share ?? e.rows[0]?.risk_share ?? 0;
  return entries.sort((a, b) => risk(b) - risk(a));
}

/** The share a full bar stands for, one for both sides so they compare. */
export function scaleOf(view: TogetherView): number {
  const shares = [
    ...view.holdings.flatMap((h) => [h.money_share, h.risk_share]),
    ...view.groups.flatMap((g) => [g.money_share, g.risk_share]),
    cashShare(view),
  ].map((s) => Math.abs(s ?? 0));
  return Math.max(0, ...shares) || 1;
}

/** Cash as a part of everything, null when there is no portfolio behind it. */
export function cashShare(view: TogetherView): number | null {
  return view.cash != null && view.total_value ? view.cash / view.total_value : null;
}

// ---- likeness ------------------------------------------------------------------------

export const ALIKE_WORDS = {
  very: msg('Very alike'),
  alike: msg('Alike'),
  some: msg('Somewhat alike'),
  hardly: msg('Hardly alike'),
  opposite: msg('Opposite ways'),
} as const;

/** A likeness in a word (English, marked for the catalogue). */
export function alikeWord(alike: number): string {
  if (alike >= 0.8) return ALIKE_WORDS.very;
  if (alike >= 0.6) return ALIKE_WORDS.alike;
  if (alike >= 0.3) return ALIKE_WORDS.some;
  return alike > -0.2 ? ALIKE_WORDS.hardly : ALIKE_WORDS.opposite;
}

export function pairWord(pair: PairLikeness): string {
  return t(alikeWord(pair.alike));
}

/** "0.82": two decimals, with a minus for names that move opposite ways. */
export function alikeText(alike: number | null | undefined): string {
  return formatNumber(alike, { digits: 2, fixed: true });
}

export type Shade = 0 | 1 | 2 | 3 | 4;

/** How strong a cell's tint is, by the size of the likeness. */
export function shade(alike: number): Shade {
  const size = Math.abs(alike);
  if (size >= 0.8) return 4;
  if (size >= 0.6) return 3;
  if (size >= 0.4) return 2;
  return size >= 0.2 ? 1 : 0;
}

export interface GridCell {
  pair: PairLikeness;
  shade: Shade;
  opposite: boolean;
  /** Sides of a group's outline this cell carries: "left bottom". */
  edges: string;
}

export interface GridRow {
  ticker: string;
  cells: GridCell[];
  /** Sides of a group's outline its own step carries, to close the stair. */
  edges: string;
}

/** Runs of `order` that hold one whole group, as first and last index. */
export function blocksOf(
  order: readonly string[],
  groups: readonly Pick<MoveGroup, 'tickers'>[],
): [number, number][] {
  const out: [number, number][] = [];
  for (const g of groups) {
    const at = g.tickers
      .map((ticker) => order.indexOf(ticker))
      .filter((i) => i >= 0)
      .sort((a, b) => a - b);
    const last = at.at(-1);
    if (at.length > 1 && last !== undefined && last - at[0] === at.length - 1) {
      out.push([at[0], last]);
    }
  }
  return out;
}

const pairKey = (a: string, b: string) => (a < b ? `${a}|${b}` : `${b}|${a}`);

/** The lower triangle: row i holds its pairs with the names before it. */
export function gridRows(view: TogetherView): GridRow[] {
  const pairs = new Map(view.pairs.map((p) => [pairKey(p.a, p.b), p]));
  const blocks = blocksOf(view.order, view.groups);
  return view.order.map((ticker, i) => {
    const block = blocks.find(([from, to]) => i >= from && i <= to);
    const sides = (left: boolean, bottom: boolean) =>
      [left ? 'left' : '', bottom ? 'bottom' : ''].filter(Boolean).join(' ');
    const cells = view.order.slice(0, i).flatMap((other, j) => {
      const pair = pairs.get(pairKey(ticker, other));
      if (!pair) return [];
      const edges = block && j >= block[0] ? sides(j === block[0], i === block[1]) : '';
      return [{ pair, shade: shade(pair.alike), opposite: pair.alike < 0, edges }];
    });
    return { ticker, cells, edges: block ? sides(i > block[0], i < block[1]) : '' };
  });
}

// ---- sentences -----------------------------------------------------------------------

const pct = (value: number, digits = 1) => formatPercent(value, { digits });

/** "2.4": how many unrelated holdings it is worth. */
export function betsText(bets: number | null | undefined): string {
  return formatNumber(bets, { digits: 1, fixed: true });
}

/** The standfirst, null when nothing has a figure. */
export function verdict(view: TogetherView): string | null {
  const { whole } = view;
  if (!view.holdings.length) return null;
  if (whole.independent_bets == null) {
    return t(
      'Only {share} of the invested money has enough price history, too little for one figure.',
      {
        share: pct(whole.measured_share, 0),
      },
    );
  }
  const values = { n: whole.holdings, bets: betsText(whole.independent_bets) };
  const mine = view.source === 'portfolio';
  // Never "your 13 holdings" to somebody who has 14.
  const own = view.left_out.length
    ? t('The {n} holdings with a figure spread risk like {bets} unrelated ones.', values)
    : t('Your {n} holdings spread risk like {bets} unrelated ones.', values);
  let head = mine
    ? own
    : t('These {n} names spread risk like {bets} unrelated ones.', values);
  if (whole.holdings === 1) {
    head = mine
      ? t('There is 1 holding with a figure, so everything rests on it.')
      : t('Only 1 name has a figure, so there is nothing to compare it with.');
  }
  const top = view.holdings.find((h) => h.ticker === whole.largest);
  if (whole.holdings === 1 || !top || top.risk_share == null || top.money_share == null) {
    return head;
  }
  const tail = t('{ticker} carries {risk} of the risk with {money} of the money.', {
    ticker: top.ticker,
    risk: pct(top.risk_share),
    money: pct(top.money_share),
  });
  return `${head} ${tail}`;
}

type NoFigure = Pick<NoFigureView, 'reason'> &
  Partial<Pick<NoFigureView, 'days' | 'needed' | 'first_day' | 'last_day' | 'currency'>>;

/** Why a name has no figure, with the numbers behind it. */
export function noFigureText(row: NoFigure): string {
  switch (row.reason) {
    case 'no_prices':
      return t('Stonks has no prices for it.');
    case 'short_history':
      return row.days === 1
        ? t('1 day of returns in this period, {needed} are needed.', { needed: row.needed })
        : t('{n} days of returns in this period, {needed} are needed.', {
            n: Math.max(row.days ?? 0, 0),
            needed: row.needed,
          });
    case 'starts_late':
      return t(
        'Its first price is of {day}, past the middle of this period. A shorter period can include it.',
        { day: formatDate(row.first_day) },
      );
    case 'stopped':
      return t('Its last price is of {day}, long before the others.', {
        day: formatDate(row.last_day),
      });
    case 'few_shared_days':
      return t('It trades on other days than the rest, so too few days can be compared.');
    case 'no_rate':
      return row.days
        ? t('Too few of these days have an exchange rate from {currency}.', {
            currency: row.currency,
          })
        : t('There is no exchange rate from {currency}.', { currency: row.currency });
    case 'no_ticker':
      return t('Stonks knows no ticker for it, so it has no prices.');
    case 'no_value':
      return t('It has no price to value it with.');
  }
}

// ---- the address ---------------------------------------------------------------------

export type TypedName = Pick<ListedName, 'ticker'> & { amount?: number };

const TICKER = /^[A-Z0-9][A-Z0-9.\-_^=]{0,39}$/;

/** "AAPL.US:500,MSFT.US" from typed names. */
export function serializeNames(names: readonly TypedName[]): string {
  return names.map((n) => (n.amount ? `${n.ticker}:${n.amount}` : n.ticker)).join(',');
}

/** Typed names from the address. What is no ticker is dropped, a repeat too. */
export function parseNames(text: string | null | undefined): TypedName[] {
  const out = new Map<string, TypedName>();
  for (const part of (text ?? '').split(',')) {
    const [raw, sum] = part.trim().split(':');
    const ticker = raw.trim().toUpperCase();
    if (!TICKER.test(ticker) || out.has(ticker)) continue;
    const amount = Number(sum);
    out.set(ticker, amount > 0 ? { ticker, amount } : { ticker });
  }
  return [...out.values()];
}
