/**
 * The landing page's session rail, on the real clock: the US market's
 * session for today (or the next one) in the visitor's own time zone, and
 * where now stands on it. The times come from the exchange calendar
 * (`GET /api/schedule/market`: holidays and early closes); until that
 * answers, or when it cannot, the regular 09:30 to 16:00 New York weekday
 * session stands in. Pure functions: the page calls them once a minute.
 */
import { formatTime, formatWeekday } from '../../core/format/format';
import { t } from '../../core/i18n/translate';

/** One session's instants (ISO, UTC), as the schedule's market view gives them. */
export interface SessionTimes {
  date: string;
  open: string;
  close: string;
}

/** Today's session (null on a day without one) and the next. */
export interface MarketHours {
  today: SessionTimes | null;
  next: SessionTimes;
}

/** The rail runs from an hour before the open to 45 minutes after the close. */
const LEAD_MS = 60 * 60_000;
const TAIL_MS = 45 * 60_000;

export interface MarketRail {
  /** True while the market is open now. */
  open: boolean;
  /** "US market open" or "US market closed". */
  state: string;
  /** What comes next: "Closes 22:00", "Opens 15:30", "Opens Mon 15:30". */
  next: string;
  openTime: string;
  closeTime: string;
  nowTime: string;
  /** Positions on the rail, 0..1: the open, the close and now (clamped). */
  at: { open: number; close: number; now: number };
  /** 0..1 of the session already traded today (0 before the open). */
  traded: number;
  /** The rail spoken in full, for screen readers. */
  aria: string;
}

/** The rail at `now` (ms) for these sessions. `zone` only names the zone for screen readers. */
export function marketRail(hours: MarketHours, now: number, zone: string): MarketRail {
  const today = hours.today ? span(hours.today) : null;
  // Today's session until its rail ends, then the next one.
  const shown = today && now < today.close + TAIL_MS ? today : span(hours.next);
  const start = shown.open - LEAD_MS;
  const end = shown.close + TAIL_MS;
  const frac = (t: number) => Math.min(1, Math.max(0, (t - start) / (end - start)));
  const open = now >= shown.open && now < shown.close;
  const sameDay = today !== null && shown === today;
  const openTime = formatTime(shown.openIso);
  const closeTime = formatTime(shown.closeIso);
  const nowTime = formatTime(new Date(now).toISOString());
  let next: string;
  if (open) next = t('Closes {time}', { time: closeTime });
  else if (sameDay && now < shown.open) next = t('Opens {time}', { time: openTime });
  else {
    const after = sameDay ? span(hours.next) : shown;
    next = t('Opens {day} {time}', {
      day: formatWeekday(after.openIso),
      time: formatTime(after.openIso),
    });
  }
  const state = open ? t('US market open') : t('US market closed');
  const traded = open
    ? (now - shown.open) / (shown.close - shown.open)
    : sameDay && now >= shown.close
      ? 1
      : 0;
  return {
    open,
    state,
    next,
    openTime,
    closeTime,
    nowTime,
    at: { open: frac(shown.open), close: frac(shown.close), now: frac(now) },
    traded,
    aria: t('{state}. {next}. Now {now}, your time ({zone}). {day}: open {open}, close {close}.', {
      state,
      next,
      now: nowTime,
      zone,
      day: sameDay ? t('Today') : formatWeekday(shown.openIso),
      open: openTime,
      close: closeTime,
    }),
  };
}

/**
 * The regular session (09:30 to 16:00 New York, Monday to Friday) for
 * today and the next weekday, without holidays: the stand-in until the
 * calendar answers.
 */
export function regularHours(now: number): MarketHours {
  const day = nyDate(now);
  const sessions: SessionTimes[] = [];
  for (let i = 0; i < 8 && sessions.length < 2; i++) {
    const d = new Date(Date.UTC(day.y, day.m - 1, day.d + i));
    const wd = d.getUTCDay();
    if (wd === 0 || wd === 6) continue;
    const ymd = { y: d.getUTCFullYear(), m: d.getUTCMonth() + 1, d: d.getUTCDate() };
    sessions.push({
      date: `${ymd.y}-${pad(ymd.m)}-${pad(ymd.d)}`,
      open: new Date(nyInstant(ymd, 9, 30)).toISOString(),
      close: new Date(nyInstant(ymd, 16, 0)).toISOString(),
    });
  }
  const todayIso = (() => {
    const t = nyDate(now);
    return `${t.y}-${pad(t.m)}-${pad(t.d)}`;
  })();
  const isToday = sessions[0].date === todayIso;
  return isToday ? { today: sessions[0], next: sessions[1] } : { today: null, next: sessions[0] };
}

/** Milliseconds to the next whole minute, so the rail turns over on the minute. */
export function msToNextMinute(now: number): number {
  return 60_000 - (now % 60_000) || 60_000;
}

// ---------------------------------------------------------------------------

interface Span {
  open: number;
  close: number;
  openIso: string;
  closeIso: string;
}

function span(s: SessionTimes): Span {
  return {
    open: Date.parse(s.open),
    close: Date.parse(s.close),
    openIso: s.open,
    closeIso: s.close,
  };
}

function pad(n: number): string {
  return String(n).padStart(2, '0');
}

const NY = 'America/New_York';
let nyParts: Intl.DateTimeFormat | null = null;

function parts(t: number): Record<string, number> {
  nyParts ??= new Intl.DateTimeFormat('en-US', {
    timeZone: NY,
    hourCycle: 'h23',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
  const out: Record<string, number> = {};
  for (const p of nyParts.formatToParts(t)) if (p.type !== 'literal') out[p.type] = Number(p.value);
  return out;
}

function nyDate(t: number): { y: number; m: number; d: number } {
  const p = parts(t);
  return { y: p['year'], m: p['month'], d: p['day'] };
}

/** The instant of a New York wall-clock time (DST from the browser's zone data). */
function nyInstant(day: { y: number; m: number; d: number }, h: number, min: number): number {
  const wall = Date.UTC(day.y, day.m - 1, day.d, h, min);
  let t = wall;
  for (let i = 0; i < 2; i++) {
    const p = parts(t);
    const seen = Date.UTC(p['year'], p['month'] - 1, p['day'], p['hour'], p['minute']);
    t += wall - seen;
  }
  return t;
}
