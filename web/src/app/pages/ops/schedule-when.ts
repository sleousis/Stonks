/**
 * The Scheduled jobs list's When column in a few words ("45 min before US
 * open", "Daily 05:30", "Every 4 h"). The full sentence from `localWhen`
 * stays in the row's detail.
 */

import { t } from '../../core/i18n/translate';

const UNITS: Readonly<Record<string, string>> = {
  hour: 'h',
  hours: 'h',
  minute: 'min',
  minutes: 'min',
  second: 's',
  seconds: 's',
};

/** Markets a trader names by country rather than by city. */
const MARKETS: Readonly<Record<string, string>> = { 'New York': 'US', Nasdaq: 'US' };

const market = (name: string) => MARKETS[name] ?? name;

const SESSION =
  /^(?:(\d+) (hours?|minutes?|seconds?) (before|after)|When) the (.+) market (opens|closes), on trading days$/;
const DAILY =
  /^(Every day|Every (.+) trading day|[A-Z][a-z]+days(?:(?:, | and )[A-Z][a-z]+days)*) at (\d{2}:\d{2})( \(\d{2}:\d{2} \S+\)| \S+)?$/;
const EVERY = /^Every (?:(\d+) )?(hours?|minutes?|seconds?)$/;

export function shortWhen(text: string): string {
  const session = SESSION.exec(text);
  if (session) {
    const [, n, unit, side, name, edge] = session;
    const m = market(name);
    const u = t(UNITS[unit]);
    if (edge === 'opens') {
      if (!n) return t('At {market} open', { market: m });
      return side === 'before'
        ? t('{n} {unit} before {market} open', { n, unit: u, market: m })
        : t('{n} {unit} after {market} open', { n, unit: u, market: m });
    }
    if (!n) return t('At {market} close', { market: m });
    return side === 'before'
      ? t('{n} {unit} before {market} close', { n, unit: u, market: m })
      : t('{n} {unit} after {market} close', { n, unit: u, market: m });
  }
  const daily = DAILY.exec(text);
  if (daily) {
    const [, days, calendar, time, zone] = daily;
    // A time in brackets is the server's zone: the time before it is the viewer's.
    const suffix = zone && !zone.startsWith(' (') ? zone : '';
    const when =
      days === 'Every day'
        ? t('Daily')
        : calendar
          ? t('{market} trading days', { market: market(calendar) })
          : days;
    return `${when} ${time}${suffix}`;
  }
  const every = EVERY.exec(text);
  if (every) {
    const [, n, unit] = every;
    const u = t(UNITS[unit]);
    return n ? t('Every {n} {unit}', { n, unit: u }) : t('Every {unit}', { unit: u });
  }
  return text;
}
