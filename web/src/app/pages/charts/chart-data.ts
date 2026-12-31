import type { ChartFillView, ChartSignalView, ChartView } from '../../api/models';
import { formatDate, formatPrice, formatPercent } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import type {
  Candle,
  ChartColor,
  ChartSeries,
  PriceChartData,
  PriceMarker,
} from '../../shared/chart/chart-engine';

/** The most candles any range draws. One request holds 5,000 bars: these and
 * the ones before them that the averages need. */
export const MOST_SHOWN = 4_800;

/**
 * Ranges the chart offers, in calendar months back from the last close, so
 * "1Y" is a year for a share (about 252 candles) and for crypto (365).
 * `bars` is the most daily candles a range can hold, for the request.
 */
export const RANGES = [
  { id: '3m', label: msg('3M'), months: 3, bars: 95 },
  { id: '6m', label: msg('6M'), months: 6, bars: 187 },
  { id: '1y', label: msg('1Y'), months: 12, bars: 369 },
  { id: '3y', label: msg('3Y'), months: 36, bars: 1_099 },
  { id: 'all', label: msg('All'), months: null, bars: MOST_SHOWN },
] as const;
export type RangeId = (typeof RANGES)[number]['id'];

/** Moving averages the chart can draw, each with its own line. */
export const AVERAGES: readonly { length: number; color: ChartColor; dashed: boolean }[] = [
  { length: 20, color: 'info', dashed: false },
  { length: 50, color: 'violet', dashed: false },
  { length: 200, color: 'ink', dashed: true },
];
/** Extra bars read so the longest average starts at the left edge. */
export const WARMUP = 199;

export interface ChartOptions {
  /** Calendar months back from the last close; null shows the newest `MOST_SHOWN` candles. */
  months: number | null;
  averages: readonly number[];
  fills: boolean;
  signals: boolean;
  volume: boolean;
}

/** `YYYY-MM-DD` of a bar or fill time (daily charts key on the day). */
export function dayOf(iso: string): string {
  return iso.slice(0, 10);
}

/** The day `months` calendar months before `day`; 31 May less 3 months is 28 February. */
export function monthsBefore(day: string, months: number): string {
  const [year, month, date] = day.slice(0, 10).split('-').map(Number);
  const first = new Date(Date.UTC(year, month - 1 - months, 1));
  const last = new Date(Date.UTC(first.getUTCFullYear(), first.getUTCMonth() + 1, 0));
  first.setUTCDate(Math.min(date, last.getUTCDate()));
  return first.toISOString().slice(0, 10);
}

/** The first candle a range shows: the last one on or before its first day,
 * so the change over the range starts at that day's close. */
function firstShown(candles: readonly Candle[], months: number | null): number {
  const last = candles.at(-1);
  const oldest = Math.max(0, candles.length - MOST_SHOWN);
  if (!last || months === null) return oldest;
  const from = monthsBefore(String(last.time), months);
  const after = candles.findIndex((c) => dayOf(String(c.time)) > from);
  return after < 0 ? candles.length - 1 : Math.max(oldest, after - 1);
}

/**
 * What one share made from the close of `from` to the close of `to`, splits and
 * dividends counted (the adjusted closes), the same rule as Compare. The
 * candles stay the prices as traded: a 2 for 1 split halves them and is no
 * loss. Null when either close is missing.
 */
export function shareReturn(view: ChartView, from: Candle['time'], to: Candle['time']) {
  const bar = (time: Candle['time']) =>
    view.bars.find((b) => dayOf(b.timestamp) === dayOf(String(time)));
  const [first, last] = [bar(from), bar(to)];
  const start = first?.adj_close ?? first?.close;
  const end = last?.adj_close ?? last?.close;
  return start && start > 0 && end != null ? end / start - 1 : null;
}

/** How far back the shown candles reach. `whole` is false when the history
 * is shorter than the range, so nobody reads eight months as a year. */
export function shownRange(
  data: PriceChartData,
  months: number | null,
): { start: string; whole: boolean } | null {
  const [first, last] = [data.candles[0], data.candles.at(-1)];
  if (!first || !last) return null;
  const start = dayOf(String(first.time));
  const from = months === null ? null : monthsBefore(String(last.time), months);
  return { start, whole: from !== null && start <= from };
}

/** Simple moving average; `null` until `length` values are in. */
export function sma(values: readonly number[], length: number): (number | null)[] {
  const out: (number | null)[] = [];
  let sum = 0;
  for (let i = 0; i < values.length; i++) {
    sum += values[i];
    if (i >= length) sum -= values[i - length];
    out.push(i >= length - 1 ? sum / length : null);
  }
  return out;
}

/** Bars with a full OHLC as candles, oldest first. Daily bars key on the day. */
export function toCandles(view: ChartView): Candle[] {
  const daily = !/[mh]$/.test(view.interval) || view.interval === '1mo';
  const out: Candle[] = [];
  for (const b of view.bars) {
    if (b.open === null || b.high === null || b.low === null || b.close === null) continue;
    out.push({
      time: daily ? dayOf(b.timestamp) : b.timestamp,
      open: b.open,
      high: b.high,
      low: b.low,
      close: b.close,
      volume: b.volume,
    });
  }
  return out;
}

function kindOf(signal: ChartSignalView): PriceMarker['kind'] {
  if (signal.kind === 'entry') return 'entry';
  if (signal.kind === 'exit') return 'exit';
  return 'change';
}

/** Fills and signals as markers on the shown bars only. */
export function toMarkers(
  fills: readonly ChartFillView[],
  signals: readonly ChartSignalView[],
  shown: ReadonlySet<string>,
  options: Pick<ChartOptions, 'fills' | 'signals'>,
  live = false,
): PriceMarker[] {
  const marks: PriceMarker[] = [];
  if (options.fills) {
    for (const f of fills) {
      const time = dayOf(f.filled_at);
      if (!shown.has(time) || !f.side) continue;
      marks.push({
        time,
        kind: f.side === 'sell' ? 'sell' : 'buy',
        text: f.side === 'sell' ? 'S' : 'B',
        ...(live ? { live: true } : {}),
      });
    }
  }
  if (options.signals) {
    for (const s of signals) {
      if (shown.has(s.as_of)) marks.push({ time: s.as_of, kind: kindOf(s), text: '' });
    }
  }
  return marks;
}

/** What the price chart draws for the chosen range and toggles. */
export function chartData(view: ChartView, options: ChartOptions): PriceChartData {
  const all = toCandles(view);
  const closes = all.map((c) => c.close);
  const start = firstShown(all, options.months);
  const candles = all.slice(start);
  const overlays: ChartSeries[] = [];
  for (const avg of AVERAGES) {
    if (!options.averages.includes(avg.length)) continue;
    const values = sma(closes, avg.length);
    const points = [];
    for (let i = start; i < all.length; i++) {
      const v = values[i];
      if (v !== null) points.push({ time: all[i].time, value: v });
    }
    overlays.push({
      id: `ma${avg.length}`,
      label: t('MA {length}', { length: avg.length }),
      kind: 'line',
      color: avg.color,
      dashed: avg.dashed,
      format: 'money',
      currency: view.currency,
      points,
    });
  }
  const shown = new Set(candles.map((c) => c.time));
  return {
    candles,
    overlays,
    markers: toMarkers(view.fills, view.signals, shown, options, view.trading === 'live'),
    showVolume: options.volume,
    currency: view.currency,
  };
}

/** One or two sentences for screen readers and the chart's caption. */
export function chartSummary(ticker: string, view: ChartView, data: PriceChartData): string {
  const first = data.candles[0];
  const last = data.candles.at(-1);
  if (!first || !last) return t('No prices for {ticker} in this range.', { ticker });
  const change = shareReturn(view, first.time, last.time);
  const fills = data.markers.filter((m) => m.kind === 'buy' || m.kind === 'sell').length;
  const signals = data.markers.length - fills;
  const marks: string[] = [];
  if (fills) marks.push(t('{n} of your fills', { n: fills }));
  if (signals)
    marks.push(signals === 1 ? t('1 strategy signal') : t('{n} strategy signals', { n: signals }));
  const tail = marks.length
    ? ` ${t('Marked: {marks}.', { marks: marks.join(` ${t('and')} `) })}`
    : '';
  return (
    t('{ticker} closed at {price} on {date}, {change} since {start}, dividends in.', {
      ticker,
      price: formatPrice(last.close, data.currency),
      date: formatDate(last.time),
      change: change === null ? t('not available') : formatPercent(change, { signed: true }),
      start: formatDate(first.time),
    }) + tail
  );
}

/**
 * How current the chart is, in one sentence (REQ-UNIV-MKT-8): the newest
 * bar's date, and when it is older than the ticker's last closed session
 * that it is stale. A delisted name says when it stopped trading instead.
 */
export function freshness(view: ChartView): { text: string; stale: boolean } | null {
  const last = view.bars.at(-1);
  if (!last) return null;
  const newest = formatDate(dayOf(last.timestamp));
  if (view.delisted) {
    return {
      text: view.delisted_on
        ? t('Newest bar {date}. Delisted on {gone}, so no bars come after it.', {
            date: newest,
            gone: formatDate(view.delisted_on),
          })
        : t('Newest bar {date}. Delisted, so no bars come after it.', { date: newest }),
      stale: false,
    };
  }
  if (view.stale && view.last_session) {
    return {
      text: t('Stale: the newest bar is {date}, but its market last closed on {session}.', {
        date: newest,
        session: formatDate(view.last_session),
      }),
      stale: true,
    };
  }
  return { text: t('Newest bar {date}.', { date: newest }), stale: false };
}

/** The shown candles newest first, for the table under the chart (REQ-UNIV-MKT-12). */
export function barRows(data: PriceChartData): Candle[] {
  return [...data.candles].reverse();
}
