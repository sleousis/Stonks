import type { Figure, FigureSource } from '../../../../api/assistant-events';
import { msg, t } from '../../../../core/i18n/translate';
import { wordsLocale } from '../../../../core/format/format';
import { COPY } from '../copy';
import { dayMonth } from '../message-time';

/**
 * What the server calls each measure, in the console language. The ids are
 * those of `src/stonks/assistant/figures/measures.py`, and
 * `tests/unit/assistant/test_figures_parts.py` keeps the two lists the same.
 */
export const MEASURE_LABELS: Readonly<Record<string, string>> = {
  pe_forward: msg('Forward P/E'),
  pe: msg('P/E'),
  pb: msg('P/B'),
  ps: msg('P/S'),
  peg: msg('PEG'),
  ev_ebitda: msg('EV/EBITDA'),
  debt_to_equity: msg('Debt to equity'),
  roe: msg('Return on equity'),
  roa: msg('Return on assets'),
  net_margin: msg('Net margin'),
  gross_margin: msg('Gross margin'),
  operating_margin: msg('Operating margin'),
  broker_margin: msg('Margin at the broker'),
  margin: msg('Margin'),
  dividend_yield: msg('Dividend yield'),
  dividend: msg('Dividend'),
  market_cap: msg('Market cap'),
  eps: msg('Earnings per share'),
  net_income: msg('Net income'),
  revenue: msg('Revenue'),
  growth: msg('Growth'),
  earnings: msg('Earnings'),
  cagr: msg('Yearly return'),
  total_return: msg('Total return'),
  drawdown: msg('Drawdown'),
  implied_volatility: msg('Implied volatility'),
  volatility: msg('Volatility'),
  deflated_sharpe: msg('Deflated Sharpe'),
  pbo: msg('Chance of overfitting'),
  sharpe: msg('Sharpe ratio'),
  sortino: msg('Sortino ratio'),
  calmar: msg('Calmar ratio'),
  profit_factor: msg('Profit factor'),
  win_rate: msg('Win rate'),
  beta: msg('Beta'),
  correlation: msg('Correlation'),
  rsi: msg('RSI'),
  unrealised_pnl: msg('Unrealised profit or loss'),
  realised_pnl: msg('Realised profit or loss'),
  pnl: msg('Profit or loss'),
  loss: msg('Loss'),
  win: msg('Win'),
  weight: msg('Share of the portfolio'),
  avg_cost: msg('Average cost'),
  cost_basis: msg('Cost basis'),
  buying_power: msg('Buying power'),
  cash: msg('Cash'),
  value: msg('Value'),
  dollar_volume: msg('Traded value'),
  volume: msg('Volume'),
  trade_count: msg('Trades'),
  quantity: msg('Shares held'),
  fees: msg('Fees'),
  cost: msg('Cost'),
  advancers: msg('Stocks that rose'),
  decliners: msg('Stocks that fell'),
  new_highs: msg('New highs'),
  new_lows: msg('New lows'),
  rows: msg('Count'),
  open: msg('Open'),
  close: msg('Close'),
  high: msg('Day high'),
  low: msg('Day low'),
  limit_price: msg('Limit price'),
  stop_price: msg('Stop price'),
  target_price: msg('Target price'),
  strike: msg('Strike'),
  fill_price: msg('Fill price'),
  entry_price: msg('Entry price'),
  exit_price: msg('Exit price'),
  price: msg('Price'),
  benchmark_return: msg('Return of the benchmark'),
  return: msg('Return'),
  gain: msg('Change'),
};

/** A calendar day as "14 Dec", with its year when that is not this year. */
function calendarDay(day: string): string {
  const ms = Date.parse(`${day}T12:00:00Z`);
  if (Number.isNaN(ms)) return day;
  const year = day.slice(0, 4);
  const short = dayMonth(ms, 'UTC');
  return year === String(new Date().getFullYear()) ? short : `${short} ${year}`;
}

/** The measure's name, or the name of the field when no measure fits it. */
function measureWords(s: FigureSource): string | null {
  if (s.measure) return t(MEASURE_LABELS[s.measure.id] ?? s.measure.label);
  return s.field ? s.field.replace(/_/g, ' ') : null;
}

/**
 * "AAPL.US, P/E, 14 Dec" or "Technology, Share of the portfolio": what a
 * figure is in the data. `lead` stands first, before its ticker or row.
 */
function what(s: FigureSource, lead?: string): string {
  const day = s.day ? calendarDay(s.day) : null;
  return [lead, s.ticker, s.row, measureWords(s), day].filter((p) => p).join(', ');
}

/** "Source: Prices, AAPL.US, Close, 14 Dec, as of 15 Dec, 22:00" (CHAT-GRND-1). */
export function sourceWords(s: FigureSource, timeZone: string): string {
  if (s.file) return COPY['C-GRND-22'](what(s, s.file));
  // What the tool was asked about stands in when the row has no name of its own.
  const held = what(s, s.ticker || s.row ? undefined : s.key);
  if (!s.asOf) return COPY['C-GRND-28'](s.tool, held);
  return COPY['C-GRND-3'](s.tool, held, dayMonth(s.asOf, timeZone, wordsLocale(), true));
}

/** What the data says about a figure the answer got wrong (CHAT-GRND-2). */
export function mismatchWords(f: Figure): string | null {
  const s = f.source;
  if (!f.mismatch || !s) return null;
  if (f.mismatch.on === 'row') return COPY['C-GRND-27'];
  const held = what(s) || s.key;
  if (f.mismatch.on === 'sign' && s.value !== undefined && s.unit !== 'count')
    return s.value < 0 ? COPY['C-GRND-24'](held) : COPY['C-GRND-25'](held);
  return COPY['C-GRND-23'](held);
}
