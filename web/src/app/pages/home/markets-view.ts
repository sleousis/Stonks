import type { ExchangeState, MoveReason, Mover } from '../../api/models';
import {
  formatDate,
  formatNumber,
  formatPercent,
  formatPrice,
  formatTime,
  formatWeekday,
  isoDay,
  toneClass,
} from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { countdown } from '../../shared/ui/session-strip';

const HOUR_MS = 3_600_000;
const DAY_MS = 24 * HOUR_MS;

/** A move this many times its usual day is worth a number; below it the day is a usual one. */
const UNUSUAL = 1.5;
/** The scale ends here: a bigger move draws a broken bar. */
const SCALE = 4;

/** What trades on each exchange calendar, by its everyday name. An unknown one shows its code. */
const EXCHANGE_NAMES: Readonly<Record<string, string>> = {
  XNYS: msg('US stocks'),
  XLON: msg('London'),
  XETR: msg('Xetra'),
  XFRA: msg('Frankfurt'),
  XPAR: msg('Paris'),
  XAMS: msg('Amsterdam'),
  XBRU: msg('Brussels'),
  XLIS: msg('Lisbon'),
  XMAD: msg('Madrid'),
  XMIL: msg('Milan'),
  XSWX: msg('Zurich'),
  XWBO: msg('Vienna'),
  XCSE: msg('Copenhagen'),
  XSTO: msg('Stockholm'),
  XOSL: msg('Oslo'),
  XHEL: msg('Helsinki'),
  XDUB: msg('Dublin'),
  XTSE: msg('Toronto'),
  XASX: msg('Sydney'),
  XHKG: msg('Hong Kong'),
  XSHG: msg('Shanghai'),
  XKRX: msg('Seoul'),
  XBOM: msg('Mumbai'),
  BVMF: msg('São Paulo'),
  XMEX: msg('Mexico City'),
  XJSE: msg('Johannesburg'),
  XTAE: msg('Tel Aviv'),
  CMES: msg('Commodities'),
  '24/5': msg('Currencies and bonds'),
  '24/7': msg('Crypto'),
};

/** One exchange as Today lists it. */
export interface ExchangeRow {
  calendar: string;
  name: string;
  open: boolean;
  /** "Closes 22:00", "Holiday today. Opens Mon 15:30". */
  when: string;
  /** "2h 14m" to that moment, or null when it never comes. */
  left: string | null;
}

/**
 * The exchange as it stands at `now` (ms). The answer holds the next open
 * and the next close, so a page left on the screen turns the state over by
 * itself. Null once both have passed: only a new answer knows what follows.
 */
export function exchangeRow(state: ExchangeState, now: number): ExchangeRow | null {
  const name = t(EXCHANGE_NAMES[state.calendar] ?? state.calendar);
  if (state.always_open) {
    return { calendar: state.calendar, name, open: true, when: t('Never closes'), left: null };
  }
  let open = state.is_open;
  let at = open ? state.closes_at : state.opens_at;
  const turned = !!at && now >= Date.parse(at);
  if (turned) {
    open = !open;
    at = open ? state.closes_at : state.opens_at;
  }
  if (!at || now >= Date.parse(at)) return null;
  return {
    calendar: state.calendar,
    name,
    open,
    when: open ? closing(state, at, now) : opening(state, at, now, turned),
    left: leftText(Date.parse(at) - now),
  };
}

function closing(state: ExchangeState, at: string, now: number): string {
  if (state.early_close) return t('Closes early, at {time}', { time: formatTime(at) });
  const day = dayWord(at, now);
  const time = formatTime(at);
  return day ? t('Closes {day} {time}', { day, time }) : t('Closes {time}', { time });
}

function opening(state: ExchangeState, at: string, now: number, turned: boolean): string {
  const day = dayWord(at, now);
  const time = formatTime(at);
  const opens = day ? t('Opens {day} {time}', { day, time }) : t('Opens {time}', { time });
  // Both facts were about the session before the one that comes next.
  if (turned) return opens;
  // Past midnight here, the holiday there was yesterday: only the opening counts.
  if (state.holiday && day) return t('Holiday today. {opens}', { opens });
  if (state.early_close && state.closes_at) {
    return t('{opens}, closes early at {time}', { opens, time: formatTime(state.closes_at) });
  }
  return opens;
}

/** Nothing today, "Mon" within the week, else the date. */
function dayWord(at: string, now: number): string {
  if (isoDay(new Date(at)) === isoDay(new Date(now))) return '';
  return Date.parse(at) - now < 6 * DAY_MS ? formatWeekday(at) : formatDate(isoDay(new Date(at)));
}

/** "2d 4h", "2h 14m", "9 min": whole minutes, as the list is redrawn once a minute. */
function leftText(ms: number): string {
  const whole = Math.ceil(ms / 60_000) * 60_000;
  return whole >= HOUR_MS ? countdown(whole) : t('{n} min', { n: whole / 60_000 });
}

/** The bar of a move, in parts of its usual day: the lane is one usual day each way. */
export interface MoveGauge {
  /** Percent of the width, from the left edge. */
  start: number;
  width: number;
  up: boolean;
  /** The move goes past the end of the scale. */
  broken: boolean;
}

/** The usual lane on the gauge: from here, this wide (percent). */
export const USUAL_LANE = { start: 50 - 50 / SCALE, width: 100 / SCALE };

export function moveGauge(m: Pick<Mover, 'change_pct' | 'usual_pct'>): MoveGauge | null {
  if (!m.usual_pct) return null;
  const ratio = Math.abs(m.change_pct) / m.usual_pct;
  const width = (Math.min(ratio, SCALE) / SCALE) * 50;
  const up = m.change_pct >= 0;
  return { start: up ? 50 : 50 - width, width, up, broken: ratio > SCALE };
}

/** How the move compares with this instrument's own days, in words. */
export function compareText(m: Pick<Mover, 'change_pct' | 'usual_pct'>): string {
  if (m.usual_pct == null) return t('Too few days to compare');
  if (m.usual_pct === 0) return m.change_pct === 0 ? t('A usual day') : t('It rarely moves');
  const ratio = Math.abs(m.change_pct) / m.usual_pct;
  if (ratio < UNUSUAL) return t('A usual day');
  return t('{n} times its usual day', {
    n: formatNumber(ratio, { digits: ratio < 10 ? 1 : 0 }),
  });
}

/** Said in place of a part whose read broke: the data may well be there. */
export const UNREAD = msg('Could not read this just now. Reload the page to try again.');

/** A dated fact between the two closes, ready to show. */
export interface FactLine {
  kind: MoveReason['kind'];
  text: string;
  /** Where it was read (news only). */
  source: string | null;
  /** An https address, or null: then the text is plain. */
  url: string | null;
}

/** Only https links leave Today, whatever the answer holds. */
export function httpsUrl(url: string | null | undefined): string | null {
  return url && /^https:\/\//i.test(url) ? url : null;
}

export function factLine(r: MoveReason): FactLine | null {
  // A filing late in New York can be the next day here: its time decides.
  const day = formatDate(r.at ?? r.day);
  const line = (text: string): FactLine => ({
    kind: r.kind,
    text,
    source: r.source_name ?? null,
    url: httpsUrl(r.url),
  });
  switch (r.kind) {
    case 'earnings': {
      const beat = surpriseText(r.surprise_percent);
      const out = reportText(r, day);
      return line(beat ? t('{report}, {result}', { report: out, result: beat }) : out);
    }
    case 'dividend':
      return line(
        r.amount == null
          ? t('Ex-dividend date {day}', { day })
          : t('Ex-dividend date {day}, {amount} a share', {
              day,
              amount: formatPrice(r.amount, r.currency),
            }),
      );
    case 'filing':
      return line(
        r.items?.length
          ? t('SEC filing {day}: {items}', { day, items: r.items.join(', ') })
          : t('SEC filing {day}', { day }),
      );
    case 'news':
      return r.title ? line(r.title) : null;
  }
}

/** "Results after the close on 2026-12-18", or that they were only planned for it. */
function reportText(r: MoveReason, day: string): string {
  if (!r.reported) return t('Results were planned for {day}', { day });
  switch (r.timing) {
    case 'before':
      return t('Results before the open on {day}', { day });
    case 'during':
      return t('Results during the session on {day}', { day });
    case 'after':
      return t('Results after the close on {day}', { day });
    default:
      return t('Results on {day}', { day });
  }
}

function surpriseText(percent: number | null | undefined): string {
  if (percent == null) return '';
  const pct = `${formatNumber(Math.abs(percent), { digits: 1 })}%`;
  if (Math.abs(percent) < 0.05) return t('in line with the estimate');
  return percent > 0
    ? t('{pct} above the estimate', { pct })
    : t('{pct} below the estimate', { pct });
}

/** One row of What moved. */
export interface MoveRow {
  ticker: string;
  name: string;
  change: string;
  tone: 'gain' | 'loss' | '';
  last: string;
  gauge: MoveGauge | null;
  compare: string;
  facts: FactLine[];
}

export function moveRow(m: Mover): MoveRow {
  return {
    ticker: m.ticker,
    name: m.name ?? '',
    change: formatPercent(m.change_pct, { signed: true }),
    tone: toneClass(m.change_pct),
    last: formatPrice(m.last, m.currency),
    gauge: moveGauge(m),
    compare: compareText(m),
    facts: m.reasons.map(factLine).filter((f): f is FactLine => f !== null),
  };
}
