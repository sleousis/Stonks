import { type HttpEvent, HttpErrorResponse, type HttpInterceptorFn } from '@angular/common/http';
import { Injectable, inject, signal } from '@angular/core';
import { Observable, Subject, of, retry, throwError, timeout } from 'rxjs';

import { LOAD_TIMEOUT_CODE } from './api-error';

/** A load with no answer this long shows "Still loading" with Try again (REQ-UX-PAGE-6). */
export const LOAD_SLOW_MS = 15_000;
/** A load with no answer this long turns into the error state (REQ-UX-PAGE-6). */
export const LOAD_FAIL_MS = 60_000;

const READS = new Set(['GET', 'HEAD']);

/**
 * Try again for loads that are still waiting. The loading state's button
 * calls `restart()`: every read still in flight is sent again, and every
 * loading state on the page starts its clock over. Writes are never sent
 * again (REQ-UX-RESIL-9).
 */
@Injectable({ providedIn: 'root' })
export class LoadRetryService {
  private readonly restarts = new Subject<void>();
  /** Counts restarts, so loading states can start their clock over. */
  readonly generation = signal(0);
  readonly restarted$ = this.restarts.asObservable();

  restart(): void {
    this.generation.update((n) => n + 1);
    this.restarts.next();
  }
}

/** Thrown inside the interceptor only, to send a stalled read again. */
const RESTART = Symbol('restart');

/**
 * Every API read gets an answer or an error within `LOAD_FAIL_MS`, so no
 * skeleton waits forever (REQ-UX-PAGE-6, P49), and the loading state's Try
 * again sends a stalled read again. The timeout error carries the
 * `load_timeout` code, which reads "Stonks did not answer in time".
 * Event streams do not come through here (they use EventSource).
 */
export const loadWatchInterceptor: HttpInterceptorFn = (req, next) => {
  if (!READS.has(req.method)) return next(req);
  const retries = inject(LoadRetryService);
  const attempt = new Observable<HttpEvent<unknown>>((sub) => {
    const answer = next(req)
      .pipe(
        timeout({
          each: LOAD_FAIL_MS,
          with: () =>
            throwError(
              () =>
                new HttpErrorResponse({
                  status: 0,
                  statusText: 'Timeout',
                  url: req.urlWithParams,
                  error: { code: LOAD_TIMEOUT_CODE },
                }),
            ),
        }),
      )
      .subscribe(sub);
    const restart = retries.restarted$.subscribe(() => sub.error(RESTART));
    return () => {
      answer.unsubscribe();
      restart.unsubscribe();
    };
  });
  return attempt.pipe(
    retry({ delay: (err: unknown) => (err === RESTART ? of(null) : throwError(() => err)) }),
  );
};
