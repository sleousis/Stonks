/** Trading days a figure may lag before it reads as stale, as the server counts it. */
const STALE_AFTER_TRADING_DAYS = 1;
const DAY_MS = 86_400_000;

/** Whole Monday to Friday days from `from` up to, not including, `to` (day numbers). */
function weekdaysBetween(from: number, to: number): number {
  let n = Math.floor((to - from) / 7) * 5;
  // Day 0 (1 Jan 1970) was a Thursday, so (day + 4) % 7 is 0 on Sundays.
  for (let d = to - ((to - from) % 7); d < to; d++) {
    const weekday = (d + 4) % 7;
    if (weekday !== 0 && weekday !== 6) n++;
  }
  return n;
}

/**
 * Is a figure dated `day` (YYYY-MM-DD, or an instant) older than the last
 * session (REQ-UX-STATE-2)? The same rule as `stale_as_of` on the server:
 * more than one Monday to Friday day before today in UTC, so Friday's
 * figure read on Monday is fresh.
 */
export function isStaleDay(day: string | null | undefined, now = new Date()): boolean {
  if (!day) return false;
  const at = Date.parse(`${day.slice(0, 10)}T00:00:00Z`);
  if (!Number.isFinite(at)) return false;
  const from = at / DAY_MS;
  const today = Math.floor(now.getTime() / DAY_MS);
  return today > from && weekdaysBetween(from, today) > STALE_AFTER_TRADING_DAYS;
}

/** The oldest of some days, so one date covers every figure beside it. */
export function oldestDay(days: Iterable<string | null | undefined>): string | null {
  let out: string | null = null;
  for (const d of days) if (d && (!out || d < out)) out = d;
  return out;
}
