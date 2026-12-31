import type { RawTradesPlanView, RawTradesResult, RawTradesView } from '../../api/models';
import { formatMs, formatNumber } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import type { PillTone } from '../../shared/ui/status-pill';

type State = RawTradesView['state'];

export const STATE_LABEL: Readonly<Record<State, string>> = {
  off: msg('Not being kept'),
  waiting: msg('Waiting for the price stream'),
  keeping: msg('Keeping'),
  size_limit: msg('Stopped for today'),
  disk: msg('Stopped for today'),
};

export const STATE_TONE: Readonly<Record<State, PillTone>> = {
  off: 'neutral',
  waiting: 'info',
  keeping: 'positive',
  size_limit: 'warn',
  disk: 'warn',
};

/** What the store is doing, and what that means for the rest. */
export function stateText(v: RawTradesView): string {
  switch (v.state) {
    case 'keeping':
      return t('Every trade and quote of the price stream is kept for {tickers}.', {
        tickers: v.tickers.join(', '),
      });
    case 'size_limit':
      return t(
        'Today alone passed the size limit, so nothing more of today is kept. The price stream and its minute bars go on.',
      );
    case 'disk':
      return t(
        'The disk is nearly full, so nothing more of today is kept. The price stream and its minute bars go on.',
      );
    case 'waiting':
      return v.stream_on
        ? t('Keeping is on. The price stream has sent nothing yet.')
        : t('Keeping is on, but the price stream is off, so nothing arrives.');
    default:
      return t('New trades are not kept. You can still fetch past days below.');
  }
}

/** "1.2 GB", "340 MB": decimal steps, as the size limit counts them. */
export function sizeText(bytes: number): string {
  return bytes >= 1e9
    ? `${formatNumber(bytes / 1e9, { digits: 1 })} GB`
    : `${formatNumber(bytes / 1e6, { digits: bytes < 1e7 ? 1 : 0 })} MB`;
}

export interface PlanFact {
  label: string;
  value: string;
}

/** The size, time and calls of a fetch, before it starts (REQ-LEAD-TICK-2). */
export function planFacts(p: RawTradesPlanView): PlanFact[] {
  const count = (n: number) => formatNumber(n, { digits: 0 });
  return [
    { label: t('Trading days'), value: count(p.days) },
    { label: t('Calls to the vendor'), value: count(p.calls) },
    { label: t('Trades'), value: t('about {n}', { n: count(p.trades) }) },
    { label: t('Disk space'), value: t('about {size}', { size: sizeText(p.bytes) }) },
    { label: t('Time needed'), value: t('about {time}', { time: formatMs(p.seconds * 1000) }) },
  ];
}

/** Days of the range a fetch skips, and days whose size is a guess. */
export function planNotes(p: RawTradesPlanView): string[] {
  const notes: string[] = [];
  if (p.held) {
    notes.push(
      p.held === 1
        ? t('1 day of this range is here already and is skipped.')
        : t('{n} days of this range are here already and are skipped.', { n: p.held }),
    );
  }
  if (p.days_without_volume) {
    notes.push(
      p.days_without_volume === 1
        ? t('1 day has no stored daily price, so its size is a rough guess.')
        : t('{n} days have no stored daily price, so their size is a rough guess.', {
            n: p.days_without_volume,
          }),
    );
  }
  return notes;
}

/** Why the range is refused, or null when it can be fetched. */
export function planProblem(p: RawTradesPlanView, v: RawTradesView): string | null {
  if (p.refused_by === 'days') {
    return p.free_days === 0
      ? t('The store is full: it keeps at most {max} days. Raise the limit first.', {
          max: v.max_days,
        })
      : t(
          'The store keeps at most {max} days and has room for {free} more. Choose fewer days or raise the limit.',
          { max: v.max_days, free: p.free_days },
        );
  }
  if (p.refused_by === 'size') {
    return t(
      'The store has {free} left under its limit of {max} GB. Choose fewer days or raise the limit.',
      { free: sizeText(p.free_bytes), max: formatNumber(v.max_gb, { digits: 1 }) },
    );
  }
  if (p.days === 0) return t('Every day of this range is already here.');
  return p.refused ?? null;
}

/** The server's reasons for a fetch that ended early, so they can be translated. */
export const STOP_REASONS = [
  msg('The store reached its size limit, so the fetch stopped. The days it already has are kept.'),
  msg(
    "The data plan's calls for today are used up. The days it already has are kept. Start the same range again tomorrow and it goes on where it stopped.",
  ),
  msg('The data vendor refused the key of this install, so nothing more was fetched.'),
  msg('This data vendor has no trade by trade history for this ticker.'),
  msg(
    'The EODHD plan of this install does not include trade by trade history. Fills and charts go on with minute bars.',
  ),
] as const;

/** What a finished fetch did, in one or two sentences. */
export function fetchOutcome(r: RawTradesResult): string {
  const parts = [
    r.days === 1
      ? t('Stored {trades} trades of 1 day of {ticker}.', {
          trades: formatNumber(r.trades, { digits: 0 }),
          ticker: r.ticker,
        })
      : t('Stored {trades} trades of {days} days of {ticker}.', {
          trades: formatNumber(r.trades, { digits: 0 }),
          days: r.days,
          ticker: r.ticker,
        }),
  ];
  if (r.failed.length) {
    parts.push(
      t('These days failed, start the range again to retry them: {days}.', {
        days: r.failed.join(', '),
      }),
    );
  }
  if (r.empty.length) {
    parts.push(t('No trades on: {days}.', { days: r.empty.join(', ') }));
  }
  if (r.stopped) parts.push(t(r.stopped));
  return parts.join(' ');
}
