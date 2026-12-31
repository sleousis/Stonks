import type { TaskRunView, TaskView } from '../../../api/models';
import { formatDateTime, personZone, wordsLocale } from '../../../core/format/format';
import { msg, t } from '../../../core/i18n/translate';

export type Schedule = TaskView['schedule'];

/** The exchanges a task can follow, by market code, in words. */
const MARKETS: Readonly<Record<string, string>> = {
  XNYS: msg('New York (NYSE)'),
  XTSE: msg('Toronto'),
  XMEX: msg('Mexico City'),
  BVMF: msg('São Paulo'),
  XLON: msg('London'),
  XETR: msg('Frankfurt (Xetra)'),
  XFRA: msg('Frankfurt'),
  XPAR: msg('Paris'),
  XAMS: msg('Amsterdam'),
  XBRU: msg('Brussels'),
  XLIS: msg('Lisbon'),
  XDUB: msg('Dublin'),
  XMIL: msg('Milan'),
  XMAD: msg('Madrid'),
  XSWX: msg('Zurich'),
  XWBO: msg('Vienna'),
  XSTO: msg('Stockholm'),
  XCSE: msg('Copenhagen'),
  XHEL: msg('Helsinki'),
  XOSL: msg('Oslo'),
  ASEX: msg('Athens'),
  XTAE: msg('Tel Aviv'),
  XJSE: msg('Johannesburg'),
  XHKG: msg('Hong Kong'),
  XSHG: msg('Shanghai'),
  XKRX: msg('Seoul'),
  XBOM: msg('Mumbai'),
  XASX: msg('Sydney'),
};

/** The server's exchanges in the order above: the busiest first, then by region. */
export function marketOptions(codes: readonly string[]): { value: string; label: string }[] {
  const order = Object.keys(MARKETS);
  const rank = (code: string) => (order.indexOf(code) + order.length + 1) % (order.length + 1);
  return [...codes]
    .sort((a, b) => rank(a) - rank(b))
    .map((value) => ({ value, label: marketName(value) }));
}

export function marketName(code: string): string {
  const known = MARKETS[code];
  return known ? t(known) : code;
}

/** "Mon" to "Sun" in the console's language, Monday first (0). */
export function dayNames(style: 'short' | 'long' = 'short'): string[] {
  const f = new Intl.DateTimeFormat(wordsLocale(), { weekday: style, timeZone: 'UTC' });
  // 5 January 2026 is a Monday
  return Array.from({ length: 7 }, (_, i) => f.format(Date.UTC(2026, 0, 5 + i)));
}

function daysText(days: readonly number[] | null | undefined): string {
  if (!days || days.length === 7) return t('Every day');
  if (days.join() === '0,1,2,3,4') return t('Monday to Friday');
  const names = dayNames();
  return days.map((d) => names[d]).join(', ');
}

/** When a task runs: "Monday to Friday at 08:00", "30 min after New York closes". */
export function whenText(s: Schedule): string {
  if (s.type === 'daily') {
    const text = t('{days} at {time}', { days: daysText(s.weekdays), time: s.at.slice(0, 5) });
    const zone = s.timezone === personZone() ? '' : ` (${s.timezone.replace(/_/g, ' ')})`;
    return text + zone;
  }
  const market = marketName(s.calendar);
  const off = s.offsetMinutes ?? 0;
  const n = Math.abs(off);
  if (s.anchor === 'open') {
    if (!off) return t('When {market} opens', { market });
    return off < 0
      ? t('{n} min before {market} opens', { n, market })
      : t('{n} min after {market} opens', { n, market });
  }
  if (!off) return t('When {market} closes', { market });
  return off < 0
    ? t('{n} min before {market} closes', { n, market })
    : t('{n} min after {market} closes', { n, market });
}

const REASONS: Readonly<Record<string, string>> = {
  app_off: msg('Stonks was off at that time.'),
  off: msg('Tasks were turned off on this install.'),
  busy: msg('Other answers were running the whole time.'),
  model_down: msg('The AI model did not respond.'),
  too_long: msg('It took too long, so it was stopped.'),
  no_answer: msg('The model gave no answer.'),
  interrupted: msg('Stonks stopped while it was running.'),
  portfolio_gone: msg('Its portfolio is closed. Change the task and pick another one.'),
};

/** How a run ended, in one line. */
export function runText(run: TaskRunView): string {
  const when = formatDateTime(run.startedAt);
  switch (run.status) {
    case 'running':
      return t('Running now');
    case 'told':
      return t('Answered {when}', { when });
    case 'quiet':
      return run.reason === 'condition'
        ? t('{when}: your condition was not met', { when })
        : t('{when}: nothing new', { when });
    case 'failed':
      return t('{when}: could not finish', { when });
    case 'missed':
      return t('{when}: did not run', { when: formatDateTime(run.scheduledFor) });
    case 'stopped':
      return t('{when}: stopped', { when });
  }
}

/** Why a run failed or was missed, or null when there is nothing to explain. */
export function reasonText(run: TaskRunView): string | null {
  if (run.status !== 'failed' && run.status !== 'missed') return null;
  const known = run.reason ? REASONS[run.reason] : undefined;
  return known ? t(known) : null;
}
