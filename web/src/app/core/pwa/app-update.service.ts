import { DOCUMENT } from '@angular/common';
import { DestroyRef, Injectable, InjectionToken, type Signal, inject } from '@angular/core';
import { SwUpdate } from '@angular/service-worker';

import { t } from '../i18n/translate';
import { ToastService } from '../notify/toast.service';

/** How often an open console asks the server for a new version. */
export const UPDATE_CHECK_MS = 5 * 60_000;
/** The notice before a ready version is loaded. */
export const RELOAD_NOTICE_MS = 10_000;
/** How soon to try again while a form has unsaved changes. */
export const RELOAD_RETRY_MS = 30_000;

/** Reloads the page (a seam, so tests need not reload jsdom). */
export const RELOAD_PAGE = new InjectionToken<() => void>('RELOAD_PAGE', {
  providedIn: 'root',
  factory: () => {
    const win = inject(DOCUMENT).defaultView;
    return () => win?.location.reload();
  },
});

/** Someone is typing, or a form on the page has unsaved changes: leave the page alone. */
export function isEditing(doc: Document): boolean {
  if (doc.querySelector(EDITING)) return true;
  const active = doc.activeElement;
  return active instanceof Element && active.matches(FIELD);
}

/** Being edited: a dirty Angular form control, or the focus in a field. */
const EDITING = '.ng-dirty, [data-unsaved]';
const FIELD = 'input, textarea, select, [contenteditable]:not([contenteditable="false"])';

/**
 * Keeps an open console on the version the server serves.
 *
 * The service worker looks for a new version only when a page is loaded,
 * and that load is still served by the old version; a console left open,
 * or reopened from the HTTP cache, kept a days-old build (2026-12-08). So
 * the console asks on start, when the window gets focus and every few
 * minutes. When the new version is ready it says so, waits a few seconds
 * and reloads, but never while a form has unsaved changes or someone is
 * typing: then it tries again later, or as soon as the tab is hidden. A
 * broken cache (`unrecoverable`) is recovered the same way.
 */
@Injectable({ providedIn: 'root' })
export class AppUpdateService {
  private readonly doc = inject(DOCUMENT);
  private readonly destroyRef = inject(DestroyRef);
  private readonly updates = inject(SwUpdate, { optional: true });
  private readonly toasts = inject(ToastService);
  private readonly reloadPage = inject(RELOAD_PAGE);
  /** What a feature keeps in memory while its page is away; a reload would lose it. */
  private readonly unsaved: Signal<boolean>[] = [];
  private pending = false;
  private retry: ReturnType<typeof setTimeout> | null = null;

  start(): void {
    const win = this.doc.defaultView;
    const sw = this.updates;
    if (!win || !sw?.isEnabled) return;
    const check = () => void sw.checkForUpdate().catch(() => undefined);
    sw.versionUpdates.subscribe((e) => {
      if (e.type === 'VERSION_READY') this.ready(t('A new version of the console is ready'));
    });
    sw.unrecoverable.subscribe(() => this.ready(t('The console needs to reload')));
    const ended = new AbortController();
    win.addEventListener('focus', check, { signal: ended.signal });
    this.doc.addEventListener(
      'visibilitychange',
      () => {
        if (this.doc.visibilityState === 'visible') check();
        else if (this.pending) this.tryReload();
      },
      { signal: ended.signal },
    );
    const timer = win.setInterval(check, UPDATE_CHECK_MS);
    this.destroyRef.onDestroy(() => {
      ended.abort();
      win.clearInterval(timer);
    });
    check();
  }

  /** Never reload while `unsaved` is true, whatever page is on screen. */
  holdWhile(unsaved: Signal<boolean>): void {
    this.unsaved.push(unsaved);
  }

  /** Someone works on the page, or a feature keeps unsaved work in memory. */
  holdsWork(): boolean {
    return isEditing(this.doc) || this.unsaved.some((waits) => waits());
  }

  private ready(title: string): void {
    if (this.pending) return;
    this.pending = true;
    this.toasts.info(t('It reloads in a few seconds, never over unsaved changes.'), title, {
      label: t('Reload now'),
      run: () => this.reload(),
    });
    this.schedule(RELOAD_NOTICE_MS);
  }

  private schedule(ms: number): void {
    if (this.retry) clearTimeout(this.retry);
    this.retry = setTimeout(() => this.tryReload(), ms);
  }

  private tryReload(): void {
    if (!this.holdsWork()) void this.reload();
    else this.schedule(RELOAD_RETRY_MS);
  }

  private async reload(): Promise<void> {
    if (this.retry) clearTimeout(this.retry);
    this.retry = null;
    // The reload loads the newest version anyway; activating first only
    // helps, so a service worker that does not answer never holds it up.
    const activated = this.updates?.activateUpdate().catch(() => undefined);
    await Promise.race([activated, new Promise((done) => setTimeout(done, 3000))]);
    this.reloadPage();
  }
}
