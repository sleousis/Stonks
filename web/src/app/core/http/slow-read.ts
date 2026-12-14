import { HttpErrorResponse, type HttpInterceptorFn, HttpResponse } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { retry, tap, throwError, timer } from 'rxjs';

import { t } from '../i18n/translate';
import { ToastService } from '../notify/toast.service';

/** Set by the API when a slow read answers with its last known value. */
export const AGE_HEADER = 'X-Stonks-Age-Seconds';
/** How often a read that is still being worked out is asked again. */
export const BUSY_RETRIES = 3;
const DEFAULT_WAIT_SECONDS = 5;
const MAX_WAIT_SECONDS = 15;

/** Seconds to wait before asking again, or null when the failure is not "busy". */
function busyWait(error: unknown): number | null {
  if (!(error instanceof HttpErrorResponse) || error.status !== 503) return null;
  if ((error.error as { code?: unknown } | null)?.code !== 'still_reading') return null;
  const wait = Number(error.headers.get('Retry-After'));
  return Math.min(wait > 0 ? wait : DEFAULT_WAIT_SECONDS, MAX_WAIT_SECONDS);
}

/** Says once that a page shows older figures, until they are all fresh again. */
@Injectable({ providedIn: 'root' })
export class OldFiguresService {
  private readonly toasts = inject(ToastService);
  private readonly old = new Set<string>();

  seen(url: string, age: string | null): void {
    if (age === null) {
      this.old.delete(url);
      return;
    }
    if (!this.old.size) this.toasts.info(this.sentence(Number(age) || 0));
    this.old.add(url);
  }

  private sentence(seconds: number): string {
    const minutes = Math.round(seconds / 60);
    return minutes < 1
      ? t('Stonks is busy. Some figures here are up to a minute old.')
      : t('Stonks is busy. Some figures here are {minutes} min old.', { minutes });
  }
}

/**
 * Slow reads (REQ-QUAL-RES-2). The API answers a slow read within a few
 * seconds: with its last known value and that value's age, which is said
 * once, or with 503 `still_reading` when it has none yet, which is asked again.
 */
export const slowReadInterceptor: HttpInterceptorFn = (req, next) => {
  if (req.method !== 'GET') return next(req);
  const figures = inject(OldFiguresService);
  return next(req).pipe(
    retry({
      count: BUSY_RETRIES,
      delay: (error: unknown) => {
        const wait = busyWait(error);
        return wait === null ? throwError(() => error) : timer(wait * 1000);
      },
    }),
    tap((event) => {
      if (event instanceof HttpResponse) {
        figures.seen(req.urlWithParams, event.headers.get(AGE_HEADER));
      }
    }),
  );
};
