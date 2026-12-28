import {
  HttpContextToken,
  HttpErrorResponse,
  type HttpInterceptorFn,
  type HttpRequest,
} from '@angular/common/http';
import { inject } from '@angular/core';
import { catchError, throwError } from 'rxjs';

import { AuthTokenService } from '../auth/auth-token.service';
import { ToastService } from '../notify/toast.service';
import { NEEDS_JOB_CODE, UNKNOWN_OUTCOMES, toApiError } from './api-error';

/**
 * Request header that stops the error interceptor from toasting a failure
 * (for background calls with their own fallback). Stripped before sending.
 * Generated SDK calls pass it as `headers: SILENT_HEADERS`.
 */
export const SILENT_HEADER = 'X-Stonks-Silent';
export const SILENT_HEADERS = { [SILENT_HEADER]: '1' } as const;

/** See `MONEY_WRITE_HEADERS`. Stripped before sending. */
const MONEY_WRITE_HEADER = 'X-Stonks-Money-Write';
/**
 * For a write that moves money and whose page shows its failures itself:
 * silent, except when nobody knows whether it went through. That is said in a
 * toast as well, because the page may be out of sight or gone by then, and the
 * same order must not be placed twice (REQ-UX-RESIL-9).
 */
export const MONEY_WRITE_HEADERS = { ...SILENT_HEADERS, [MONEY_WRITE_HEADER]: '1' } as const;

/**
 * Set on a call marked silent: a background call with its own fallback (a
 * poll that asks again on its next turn). The retry interceptor leaves it to
 * that fallback instead of sending it again.
 */
export const BACKGROUND_CALL = new HttpContextToken<boolean>(() => false);

const SAFE_METHODS = new Set(['GET', 'HEAD', 'OPTIONS']);

/** Failures the trader already knows about (a step-up they cancelled). */
const QUIET = new WeakSet<object>();

/**
 * Mark a failure as already handled, so the error interceptor does not toast
 * it. The caller still gets the error (UX-38: a cancelled step-up).
 */
export function quietError<T extends object>(err: T): T {
  QUIET.add(err);
  return err;
}

/** The header that makes a POST run once (REQ-API-WRITE-2). */
export const IDEMPOTENCY_HEADER = 'Idempotency-Key';

/**
 * A fresh random key. `crypto.randomUUID` needs a secure context, which a
 * family install over plain http on the home network is not, so the key is
 * built from `getRandomValues` (available everywhere).
 */
export function newIdempotencyKey(): string {
  const bytes = new Uint8Array(16);
  if (typeof crypto !== 'undefined' && 'getRandomValues' in crypto) {
    crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256);
  }
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}

/**
 * Every same-origin POST carries an `Idempotency-Key`: the server refuses a
 * console POST without one, and a repeat of the same request (a retry after a
 * dropped connection) gets the first answer instead of acting twice. A caller
 * that sets its own key (the order ticket) keeps it.
 */
export const idempotencyInterceptor: HttpInterceptorFn = (req, next) => {
  if (req.method !== 'POST' || !isApiRequest(req) || req.headers.has(IDEMPOTENCY_HEADER)) {
    return next(req);
  }
  return next(req.clone({ setHeaders: { [IDEMPOTENCY_HEADER]: newIdempotencyKey() } }));
};

/** Same-origin `/api/...` only: the token must never go to another host. */
export function isApiRequest(req: HttpRequest<unknown>): boolean {
  if (req.url.startsWith('/api/') || req.url === '/api') return true;
  try {
    const url = new URL(req.url, window.location.origin);
    return url.origin === window.location.origin && url.pathname.startsWith('/api/');
  } catch {
    return false;
  }
}

/**
 * Every same-origin `/api/` request carries a credential, reads included
 * (the API only leaves health, the probes and sign-in open):
 *
 * - `withCredentials` so the browser sends the session cookie, also when the
 *   console is served from another origin in development;
 * - `Authorization: Bearer <token>` when the tab has an API token (the
 *   server prefers it over the cookie).
 *
 * Other origins get neither.
 */
export const authInterceptor: HttpInterceptorFn = (req, next) => {
  if (!isApiRequest(req)) return next(req);
  const token = inject(AuthTokenService).token();
  return next(
    req.clone({
      withCredentials: true,
      ...(token ? { setHeaders: { Authorization: `Bearer ${token}` } } : {}),
    }),
  );
};

/**
 * Toasts the problem-details message of a failed mutating request, and of an
 * auth failure on reads. Read failures otherwise stay with the page, which
 * shows them inline (error state). A silent money write is toasted only when
 * its result is not known. The error still propagates to the caller.
 */
export const errorInterceptor: HttpInterceptorFn = (req, next) => {
  const toasts = inject(ToastService);
  const silent = req.headers.has(SILENT_HEADER);
  const moneyWrite = req.headers.has(MONEY_WRITE_HEADER);
  const outgoing = silent
    ? req.clone({
        headers: req.headers.delete(SILENT_HEADER).delete(MONEY_WRITE_HEADER),
        context: req.context.set(BACKGROUND_CALL, true),
      })
    : req;
  return next(outgoing).pipe(
    catchError((err: unknown) => {
      if (err instanceof HttpErrorResponse && !QUIET.has(err)) {
        const apiError = toApiError(err);
        const say = silent
          ? moneyWrite && UNKNOWN_OUTCOMES.has(apiError.code)
          : // `needs_job` is no failure to the person: the page starts the job.
            apiError.code !== NEEDS_JOB_CODE && (!SAFE_METHODS.has(req.method) || apiError.isAuth);
        if (say) toasts.error(apiError.message, apiError.title);
      }
      return throwError(() => err);
    }),
  );
};
