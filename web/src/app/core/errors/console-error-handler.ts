import { HttpErrorResponse } from '@angular/common/http';
import { type ErrorDetails, ErrorHandler, Injectable, Injector, inject } from '@angular/core';

import { ApiError } from '../http/api-error';
import { t } from '../i18n/translate';
import { ToastService } from '../notify/toast.service';
import { RELOAD_PAGE } from '../pwa/app-update.service';

/** Once the toast was shown, a failure that repeats stays quiet this long. */
export const ERROR_TOAST_QUIET_MS = 30_000;

/** Writes one uncaught error to the browser's console (a seam for tests). */
export type ErrorLog = (...parts: unknown[]) => void;

/**
 * The app's last resort for errors nothing caught (REQ-UX-RESIL-3).
 *
 * Every one is logged to the browser's console. The person reads one plain
 * toast with Reload, never a stack trace and never a pile of toasts: while
 * it shows, or shortly after it was closed, another error only goes to the
 * log.
 *
 * Not a toast:
 * - an error an `@boundary` caught: that section says so in its own place
 *   (`SectionError`) and the rest of the page goes on;
 * - a failed API call nobody awaited: the error interceptor or the page
 *   already said it;
 * - a cancelled request, and the browser's harmless ResizeObserver notice.
 */
@Injectable({ providedIn: 'root' })
export class ConsoleErrorHandler extends ErrorHandler {
  // The toast service is looked up on the first error: the handler is built
  // before the rest of the app.
  private readonly injector = inject(Injector);
  private quietUntil = 0;
  private toastId: number | null = null;
  /** Replaced in tests. */
  log: ErrorLog = (...parts) => console.error(...parts);

  override handleError(error: unknown): void {
    this.log('Uncaught error', error);
    if (isExpected(error)) return;
    this.tell();
  }

  override onViewError(error: Error, details: ErrorDetails): void {
    const where = details.declarationType?.name ?? 'unknown';
    // i18n-ok: the browser console, for developers.
    this.log(`Error while showing ${where}`, error);
  }

  private tell(): void {
    try {
      const toasts = this.injector.get(ToastService);
      const showing = toasts.toasts().some((toast) => toast.id === this.toastId);
      if (showing || Date.now() < this.quietUntil) return;
      this.quietUntil = Date.now() + ERROR_TOAST_QUIET_MS;
      this.toastId = toasts.error(
        t('Reload the page to carry on. If it happens again, tell your admin.'),
        t('Something went wrong on this page'),
        { label: t('Reload'), run: () => this.injector.get(RELOAD_PAGE)() },
      );
    } catch (err) {
      // The error handler must never throw: that would hide the first error.
      this.log('Could not show the error', err);
    }
  }
}

/** Failures the person already knows about, or that are none. */
function isExpected(error: unknown): boolean {
  const all = [error, (error as { rejection?: unknown } | null)?.rejection, causeOf(error)];
  return all.some(
    (e) =>
      e instanceof ApiError ||
      e instanceof HttpErrorResponse ||
      (e as { name?: string } | null | undefined)?.name === 'AbortError' ||
      /^ResizeObserver loop/.test(String((e as { message?: string } | null | undefined)?.message)),
  );
}

function causeOf(error: unknown): unknown {
  return error instanceof Error ? error.cause : undefined;
}
