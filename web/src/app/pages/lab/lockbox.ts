import { ApiError } from '../../core/http/api-error';

/**
 * The lockbox (REQ-LAB-DATA-12): the last months before today, which lab
 * runs and sweeps never read. The server decides (`GET /api/lab/lockbox`).
 * These pure helpers start the forms on a window that ends the day before
 * it, say when a window reaches into it, and spot the server's refusal.
 * Kept free of Angular so they are easy to test.
 */

/** The server's default length, used until `GET /api/lab/lockbox` answers. */
export const FALLBACK_LOCKBOX_MONTHS = 12;

function isoDay(d: Date): string {
  return d.toISOString().slice(0, 10);
}

function parseDay(day: string): Date {
  const [y, m, d] = day.split('-').map(Number);
  return new Date(Date.UTC(y, m - 1, d));
}

/** The same day `months` earlier; a day the month lacks falls to its last day (as the server). */
function monthsBefore(day: Date, months: number): Date {
  let year = day.getUTCFullYear();
  let month = day.getUTCMonth() - months;
  while (month < 0) {
    month += 12;
    year -= 1;
  }
  const last = new Date(Date.UTC(year, month + 1, 0)).getUTCDate();
  return new Date(Date.UTC(year, month, Math.min(day.getUTCDate(), last)));
}

/** The lockbox's first day as the server works it out: `months` before today in UTC. */
export function fallbackLockboxStart(
  today = new Date(),
  months = FALLBACK_LOCKBOX_MONTHS,
): string | null {
  if (months <= 0) return null;
  const day = new Date(Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate()));
  return isoDay(monthsBefore(day, months));
}

export function dayBefore(day: string): string {
  const d = parseDay(day);
  d.setUTCDate(d.getUTCDate() - 1);
  return isoDay(d);
}

export function dayAfter(day: string): string {
  if (!day) return '';
  const d = parseDay(day);
  d.setUTCDate(d.getUTCDate() + 1);
  return isoDay(d);
}

/** The last day a lab run may read without opening the lockbox, or null when it is off. */
export function lockboxSafeEnd(lockboxStart: string | null): string | null {
  return lockboxStart ? dayBefore(lockboxStart) : null;
}

/**
 * A lab window of `months` that ends the day before the lockbox (two years
 * by default). With the lockbox off it ends today.
 */
export function labWindow(
  lockboxStart: string | null,
  today = new Date(),
  months = 24,
): { start: string; end: string } {
  const end = lockboxStart
    ? parseDay(dayBefore(lockboxStart))
    : new Date(Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate()));
  return { start: isoDay(monthsBefore(end, months)), end: isoDay(end) };
}

/** Does a window that ends on `end` read the lockbox? */
export function reachesLockbox(end: string, lockboxStart: string | null): boolean {
  return !!end && !!lockboxStart && end >= lockboxStart;
}

/** The server's 422 for a window that reaches into the lockbox. */
export function isLockboxRefusal(err: unknown): boolean {
  if (!(err instanceof ApiError) || err.status !== 422) return false;
  const detail = err.problem['detail'];
  return /\block ?box\b/i.test(typeof detail === 'string' ? detail : err.message);
}
