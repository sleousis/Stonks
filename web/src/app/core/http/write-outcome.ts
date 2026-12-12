import {
  HttpClient,
  HttpErrorResponse,
  HttpHeaders,
  type HttpInterceptorFn,
  HttpResponse,
} from '@angular/common/http';
import { inject } from '@angular/core';
import { catchError, of, switchMap, throwError } from 'rxjs';

import { toApiError } from './api-error';
import { IDEMPOTENCY_HEADER, SILENT_HEADERS, isApiRequest } from './interceptors';

const READS = new Set(['GET', 'HEAD', 'OPTIONS']);

/**
 * Signing in and out, the second factor and consents: nothing to look up
 * (the server keeps no answer before a session exists), and a person who
 * cannot reach Stonks there just tries again.
 */
const AUTH_ROUTES = /^\/api\/auth\//;

function pathOf(url: string): string {
  try {
    return new URL(url, window.location.origin).pathname;
  } catch {
    return url.split('?')[0];
  }
}

/** `GET /api/requests/{key}`: what became of a POST (REQ-UX-RESIL-9). */
interface RequestOutcome {
  state: 'done' | 'running' | 'unknown';
  status: number | null;
  body: unknown;
}

function outcomeError(code: string, url: string | null): HttpErrorResponse {
  return new HttpErrorResponse({
    status: 0,
    statusText: 'Unknown Error',
    url: url ?? undefined,
    error: { code },
  });
}

/**
 * A write that loses its connection is never sent again on its own
 * (REQ-UX-RESIL-9, P40). For a POST, Stonks is asked once what became of it,
 * by its `Idempotency-Key` (a read, never the write again):
 *
 * - it went through: the kept answer comes back as if the connection had
 *   held, so the page shows the result (the rail turns red, the order lists);
 * - it was refused: that refusal comes back, with its own message;
 * - it still runs: "Stonks got this and is still working on it";
 * - Stonks never got it: "This did not reach Stonks, so nothing was changed";
 * - Stonks cannot be asked either, or the write was not a POST (no key):
 *   "it is not known whether this went through", so the person checks
 *   before trying again.
 *
 * Registered inside the error interceptor, so the toast shows the outcome,
 * and outside the session interceptor.
 */
export const writeOutcomeInterceptor: HttpInterceptorFn = (req, next) => {
  if (READS.has(req.method) || !isApiRequest(req) || AUTH_ROUTES.test(pathOf(req.url))) {
    return next(req);
  }
  const http = inject(HttpClient);
  return next(req).pipe(
    catchError((err: unknown) => {
      if (!(err instanceof HttpErrorResponse) || !toApiError(err).isNetwork) {
        return throwError(() => err);
      }
      const key = req.method === 'POST' ? req.headers.get(IDEMPOTENCY_HEADER) : null;
      if (!key) return throwError(() => outcomeError('write_unknown', err.url));
      const lookup = http.get<RequestOutcome>(`/api/requests/${encodeURIComponent(key)}`, {
        headers: new HttpHeaders(SILENT_HEADERS),
      });
      return lookup.pipe(
        catchError(() => of(null)),
        switchMap((outcome) => {
          if (!outcome) return throwError(() => outcomeError('write_unknown', err.url));
          if (outcome.state === 'running') {
            return throwError(() => outcomeError('write_running', err.url));
          }
          if (outcome.state !== 'done' || outcome.status === null) {
            return throwError(() => outcomeError('write_not_received', err.url));
          }
          if (outcome.status >= 200 && outcome.status < 300) {
            return of(
              new HttpResponse({
                status: outcome.status,
                body: outcome.body ?? null,
                url: err.url ?? req.urlWithParams,
              }),
            );
          }
          return throwError(
            () =>
              new HttpErrorResponse({
                status: outcome.status ?? 0,
                error: outcome.body,
                url: err.url ?? req.urlWithParams,
              }),
          );
        }),
      );
    }),
  );
};
