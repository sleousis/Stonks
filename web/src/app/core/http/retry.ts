import { HttpErrorResponse, type HttpInterceptorFn, type HttpRequest } from '@angular/common/http';
import { retry, throwError, timer } from 'rxjs';

import { LOAD_TIMEOUT_CODE } from './api-error';
import { BACKGROUND_CALL, IDEMPOTENCY_HEADER } from './interceptors';

/** How often a failed request is sent again before the page hears of it. */
export const RETRIES = 3;
/** The first wait. It doubles: 0.5 s, 1 s, 2 s. */
export const RETRY_BASE_MS = 500;
/** The longest wait, also for a longer `Retry-After`. */
export const RETRY_MAX_MS = 5_000;

const READS = new Set(['GET', 'HEAD']);

/** Failures a read may pass: no answer, or a gateway that got none. */
const PASSING_STATUS = new Set([0, 502, 504]);

/**
 * Answers that will not change by asking again soon. `still_reading` has its
 * own wait (slow-read.ts), and a load past its deadline already waited a minute.
 */
const FINAL_CODES = new Set([LOAD_TIMEOUT_CODE, 'still_reading', 'not_configured', 'start_failed']);

/**
 * A write is sent again only when it carries an `Idempotency-Key` and the
 * answer proves the repeat cannot act twice: the app was still starting and
 * turned it away at the door, or the same key still runs and the repeat gets
 * its answer. A busy store (`lake_busy`, `state_busy`) is not on the list:
 * the lock can hit in the middle of a route, after an order went to the
 * broker, and the server forgets the key of an answer with a `Retry-After`.
 */
const WRITE_RETRY_CODES = new Set(['starting', 'idempotency_key_in_flight']);

function codeOf(err: HttpErrorResponse): string | null {
  const code = (err.error as { code?: unknown } | null)?.code;
  return typeof code === 'string' ? code : null;
}

/** The wait before attempt `attempt + 1`, or null when the failure is final. */
export function retryWait(req: HttpRequest<unknown>, err: unknown, attempt: number): number | null {
  if (!(err instanceof HttpErrorResponse)) return null;
  const code = codeOf(err);
  if (code !== null && FINAL_CODES.has(code)) return null;
  const retryAfter = err.headers?.get('Retry-After') ?? null;
  if (READS.has(req.method)) {
    // A 503 passes when the server says when to come back (busy, starting,
    // stopping): every such answer from Stonks carries a `Retry-After`.
    const busy = err.status === 503 && retryAfter !== null;
    if (!busy && !PASSING_STATUS.has(err.status)) return null;
  } else {
    // A write that lost its connection is never sent again (REQ-UX-RESIL-9):
    // write-outcome.ts asks Stonks what became of it instead.
    if (!req.headers.has(IDEMPOTENCY_HEADER)) return null;
    if (code === null || !WRITE_RETRY_CODES.has(code)) return null;
    if (retryAfter === null) return null;
  }
  const after = Number(retryAfter);
  const backoff = RETRY_BASE_MS * 2 ** (attempt - 1);
  return Math.min(after > 0 ? after * 1000 : backoff, RETRY_MAX_MS);
}

/**
 * Shared retry rule (REQ-API-MOB-4). A read that fails because Stonks could
 * not be reached, a gateway failed or the server was busy (503 with a
 * `Retry-After`) is sent again up to `RETRIES` times, waiting 0.5, 1 and 2 s
 * (or the server's `Retry-After`, at most 5 s), so a phone that drops off the
 * network for a moment never sees an error. Writes follow `retryWait`: only
 * with an idempotency key, and never after a lost connection or a busy store.
 * Registered inside the error interceptor, so only the last failure is toasted.
 */
export const retryInterceptor: HttpInterceptorFn = (req, next) => {
  if (req.context.get(BACKGROUND_CALL)) return next(req);
  return next(req).pipe(
    retry({
      count: RETRIES,
      delay: (err: unknown, attempt: number) => {
        const wait = retryWait(req, err, attempt);
        return wait === null ? throwError(() => err) : timer(wait);
      },
    }),
  );
};
