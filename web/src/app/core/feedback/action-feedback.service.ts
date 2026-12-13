import { DOCUMENT } from '@angular/common';
import type { HttpInterceptorFn } from '@angular/common/http';
import { DestroyRef, Injectable, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import {
  NavigationCancel,
  NavigationEnd,
  NavigationError,
  NavigationSkipped,
  NavigationStart,
  Router,
} from '@angular/router';
import { finalize } from 'rxjs';

import { SILENT_HEADER, isApiRequest } from '../http/interceptors';
import { t } from '../i18n/translate';

/** An action longer than this says in words what it is doing (REQ-UX-PERF-4). */
export const SAY_AFTER_MS = 1_000;
/** A write this soon after a tap belongs to the tapped button. */
export const WRITE_AFTER_TAP_MS = 1_000;
/** A read only right after it: later ones may be a background refresh. */
export const READ_AFTER_TAP_MS = 100;
/** On the tapped button while its request runs; styles/_controls.scss draws the bar. */
export const WORKING_ATTR = 'data-working';

const READS = new Set(['GET', 'HEAD', 'OPTIONS']);
const MAX_LABEL = 60;

interface Work {
  id: number;
  what: string;
  slow: boolean;
}

/**
 * Feedback for every action, in one place (REQ-UX-PERF-4).
 *
 * - The button a person tapped is marked (`data-working`) the moment its
 *   request starts, and shows a moving bar until the answer. Pages need no
 *   code for it, and their own "Saving..." words still work.
 * - Opening a page shows the thin bar under the chrome while its code loads.
 * - After 1 s `saying` names the action ("Working on it: Save changes") for
 *   `WorkingLine`, which shows it and reads it out.
 *
 * Long jobs have their own progress (REQ-UX-PAGE-7): their request answers
 * at once. Background calls (`SILENT_HEADERS`) never count.
 */
@Injectable({ providedIn: 'root' })
export class ActionFeedbackService {
  private readonly doc = inject(DOCUMENT);
  private readonly router = inject(Router);
  private nextId = 1;
  private tap: { el: HTMLElement; what: string; at: number } | null = null;
  private readonly counts = new Map<HTMLElement, number>();
  private readonly work = signal<readonly Work[]>([]);
  private readonly openingSignal = signal(false);

  /** A page is on its way. */
  readonly opening = this.openingSignal.asReadonly();
  /** What the oldest action still running after 1 s does, in words, or null. */
  readonly saying = computed(() => this.work().find((w) => w.slow)?.what ?? null);

  /** Follow taps and page changes until `destroyRef` goes (the shell's lifetime). */
  watch(destroyRef: DestroyRef): void {
    const onClick = (event: Event) => this.tapped(event);
    this.doc.addEventListener('click', onClick, { capture: true });
    destroyRef.onDestroy(() => this.doc.removeEventListener('click', onClick, { capture: true }));

    let done: (() => void) | null = null;
    this.router.events.pipe(takeUntilDestroyed(destroyRef)).subscribe((e) => {
      if (e instanceof NavigationStart) {
        done?.();
        done = this.start(t('Opening the page'));
        this.openingSignal.set(true);
      } else if (
        e instanceof NavigationEnd ||
        e instanceof NavigationCancel ||
        e instanceof NavigationError ||
        e instanceof NavigationSkipped
      ) {
        done?.();
        done = null;
        this.openingSignal.set(false);
      }
    });
  }

  /** A request starts: mark the button it came from. Returns what ends it, or null. */
  request(method: string): (() => void) | null {
    const tap = this.tap;
    const within = READS.has(method) ? READ_AFTER_TAP_MS : WRITE_AFTER_TAP_MS;
    if (!tap || Date.now() - tap.at > within) return null;
    const { el } = tap;
    const end = this.start(tap.what);
    this.counts.set(el, (this.counts.get(el) ?? 0) + 1);
    el.setAttribute(WORKING_ATTR, '');
    return () => {
      end();
      const left = (this.counts.get(el) ?? 1) - 1;
      if (left > 0) {
        this.counts.set(el, left);
      } else {
        this.counts.delete(el);
        el.removeAttribute(WORKING_ATTR);
      }
    };
  }

  private start(what: string): () => void {
    const id = this.nextId++;
    this.work.update((list) => [...list, { id, what, slow: false }]);
    const timer = setTimeout(
      () => this.work.update((list) => list.map((w) => (w.id === id ? { ...w, slow: true } : w))),
      SAY_AFTER_MS,
    );
    return () => {
      clearTimeout(timer);
      this.work.update((list) => list.filter((w) => w.id !== id));
    };
  }

  private tapped(event: Event): void {
    const target = event.target instanceof Element ? event.target : null;
    const el = target?.closest<HTMLElement>('button, [role="button"], input[type="submit"]');
    if (!el) return;
    const words = (el.getAttribute('aria-label') ?? el.textContent ?? '')
      .replace(/\s+/g, ' ')
      .trim();
    const what = words.length > MAX_LABEL ? `${words.slice(0, MAX_LABEL - 1)}…` : words;
    this.tap = { el, what, at: Date.now() };
  }
}

/**
 * Connects each API call to the button that started it. Registered first,
 * before the error interceptor drops the silent mark.
 */
export const actionFeedbackInterceptor: HttpInterceptorFn = (req, next) => {
  if (!isApiRequest(req) || req.headers.has(SILENT_HEADER)) return next(req);
  const end = inject(ActionFeedbackService).request(req.method);
  return end ? next(req).pipe(finalize(end)) : next(req);
};
