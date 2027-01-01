import type { PriceAlertView, WatchlistView } from '../../api/models';
import { formatDate, formatNumber, formatPrice } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';

export type AlertCondition = PriceAlertView['condition'];

/** The condition choices, in the words the editor shows. */
export const CONDITIONS: readonly { value: AlertCondition; label: string }[] = [
  { value: 'crosses_above', label: msg('Rises above') },
  { value: 'crosses_below', label: msg('Falls below') },
  { value: 'moves_pct', label: msg('Moves by') },
];

/** What an alert is about: a price, or a date in the calendar. */
export type AlertSubject = 'price' | 'earnings_within' | 'ex_dividend_within';
export const SUBJECTS: readonly { value: AlertSubject; label: string }[] = [
  { value: 'price', label: msg('Its price') },
  { value: 'earnings_within', label: msg('Earnings') },
  { value: 'ex_dividend_within', label: msg('Ex-dividend date') },
];

/** An alert on a coming event: it has a lead time and no price. */
export function isEventAlert(a: Pick<PriceAlertView, 'condition'>): boolean {
  return a.condition === 'earnings_within' || a.condition === 'ex_dividend_within';
}

type Rule = Pick<
  PriceAlertView,
  'condition' | 'level' | 'pct' | 'window_days' | 'days_ahead' | 'currency'
>;

/** "Rises above US$250.00", "Moves 8% either way in 5 days", "Reports earnings within 7 days". */
export function conditionText(a: Rule): string {
  switch (a.condition) {
    case 'crosses_above':
      return t('Rises above {level}', { level: formatPrice(a.level, a.currency) });
    case 'crosses_below':
      return t('Falls below {level}', { level: formatPrice(a.level, a.currency) });
    case 'moves_pct': {
      const days = a.window_days ?? 1;
      const pct = formatNumber(a.pct);
      return days === 1
        ? t('Moves {pct}% either way in {days} day', { pct, days })
        : t('Moves {pct}% either way in {days} days', { pct, days });
    }
    case 'earnings_within': {
      const days = a.days_ahead ?? 1;
      return days === 1
        ? t('Reports earnings within {days} day', { days })
        : t('Reports earnings within {days} days', { days });
    }
    case 'ex_dividend_within': {
      const days = a.days_ahead ?? 1;
      return days === 1
        ? t('Goes ex-dividend within {days} day', { days })
        : t('Goes ex-dividend within {days} days', { days });
    }
    default:
      return t('Unknown condition');
  }
}

/** The ticker, or the watchlist's name ("Tech watchlist"). */
export function targetText(
  a: Pick<PriceAlertView, 'target_kind' | 'ticker' | 'watchlist_id'>,
  watchlists: readonly WatchlistView[],
): string {
  if (a.target_kind === 'ticker') return a.ticker ?? t('A ticker');
  const list = watchlists.find((w) => w.id === a.watchlist_id);
  return list ? t('Every ticker in {list}', { list: list.name }) : t('Every ticker in a list');
}

/** The alert's own name, else its target. */
export function alertTitle(a: PriceAlertView, watchlists: readonly WatchlistView[]): string {
  return a.name?.trim() || targetText(a, watchlists);
}

/** "Once", "Every time, 24 h apart", with ", ends 30 Jun 2026" when it has an end. */
export function frequencyText(
  a: Pick<PriceAlertView, 'trigger_mode' | 'cooldown_hours' | 'expires_on'>,
): string {
  const base =
    a.trigger_mode === 'every'
      ? a.cooldown_hours
        ? t('Every time, {n} h apart', { n: a.cooldown_hours })
        : t('Every time')
      : t('Once');
  return a.expires_on
    ? t('{how}, ends {date}', { how: base, date: formatDate(a.expires_on) })
    : base;
}

/**
 * "On daily closes, 40 min after the session close" (REQ-NOTIF-PRICE-11). The
 * time is the server's own schedule. Alerts of a person with real-time prices
 * are also checked while the market is open.
 */
export function checkTimeText(
  a: Pick<PriceAlertView, 'condition' | 'check_minutes_after_close' | 'checked_during_day'>,
): string {
  const minutes = a.check_minutes_after_close;
  if (isEventAlert(a)) {
    return minutes == null
      ? t('Against the calendar, but no check is scheduled')
      : t('Against the calendar, {minutes} min after the session close', { minutes });
  }
  if (a.checked_during_day) {
    return minutes == null
      ? t('While the market is open')
      : t('While the market is open, and on the close {minutes} min after it', { minutes });
  }
  return minutes == null
    ? t('On daily closes, but no check is scheduled')
    : t('On daily closes, {minutes} min after the session close', { minutes });
}

type Seen = Pick<
  PriceAlertView,
  'target_kind' | 'ticker' | 'last_seen' | 'last_close' | 'last_close_on'
>;

/**
 * The price a ticker alert last checked and, until its first check, the last
 * stored close (REQ-NOTIF-PRICE-17). A watchlist alert has one per ticker, so none.
 */
export function lastPrice(a: Seen): number | null {
  if (a.target_kind !== 'ticker' || !a.ticker) return null;
  const checked = (a.last_seen?.[a.ticker] as { price?: unknown } | undefined)?.price;
  const price = checked ?? a.last_close;
  return typeof price === 'number' && Number.isFinite(price) && price > 0 ? price : null;
}

/** "Close of 1 Apr 2026" under a price no check has read yet, else null. */
export function lastPriceNote(a: Seen): string | null {
  if (a.target_kind !== 'ticker' || !a.ticker || a.last_seen?.[a.ticker]) return null;
  return a.last_close && a.last_close_on
    ? t('Close of {date}', { date: formatDate(a.last_close_on) })
    : null;
}

/**
 * How far the price must move to reach the level, as a fraction of the last
 * price: +0.25 means the level is 25% above it. None for a move alert.
 */
export function distanceToLevel(
  a: Seen & Pick<PriceAlertView, 'condition' | 'level'>,
): number | null {
  if (a.condition === 'moves_pct' || isEventAlert(a) || a.level === null || a.level === undefined)
    return null;
  const price = lastPrice(a);
  return price === null ? null : (a.level - price) / price;
}

/** The Level column: "US$250.00", "8% in 5 days" for a move, "7 days ahead" for an event. */
export function levelText(a: Rule): string {
  if (isEventAlert(a)) {
    const days = a.days_ahead ?? 1;
    return days === 1 ? t('{days} day ahead', { days }) : t('{days} days ahead', { days });
  }
  if (a.condition !== 'moves_pct') return formatPrice(a.level, a.currency);
  const days = a.window_days ?? 1;
  const pct = formatNumber(a.pct);
  return days === 1
    ? t('{pct}% in {days} day', { pct, days })
    : t('{pct}% in {days} days', { pct, days });
}
