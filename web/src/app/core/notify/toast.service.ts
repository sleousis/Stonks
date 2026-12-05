import { Injectable, signal } from '@angular/core';

export type ToastTone = 'success' | 'info' | 'error';

/**
 * One optional action on a toast (F137): "Undo" runs a function, "View
 * halts" opens a page. The toast closes when it is used.
 */
export interface ToastAction {
  /** The verb on the button: "Undo", "View halts", "Show". */
  label: string;
  /** A console path to open ("/ops/halts"). */
  link?: string;
  /** Or a function to run (an undo). */
  run?: () => void | Promise<unknown>;
}

export interface Toast {
  id: number;
  tone: ToastTone;
  title?: string;
  message: string;
  action?: ToastAction;
}

/** Why a toast's timer is held: the pointer is over it, or focus is inside it. */
export type ToastHold = 'hover' | 'focus';

/** How long a toast stays. Errors have none: they stay until dismissed. */
const DURATION_MS: Record<ToastTone, number | null> = {
  success: 5000,
  info: 6000,
  error: null,
};
/** A toast with an action stays longer, so there is time to use it. */
const ACTION_MS = 10_000;
const MAX_TOASTS = 4;

interface Timer {
  handle: ReturnType<typeof setTimeout> | null;
  /** Time left when paused, or the full duration before the first start. */
  remaining: number;
  startedAt: number;
  holds: Set<ToastHold>;
}

/**
 * Transient notifications, rendered by <app-toast-outlet> in the shell.
 * Name the outcome with the action's verb: "Promoted momentum-v3".
 *
 * Success and info toasts go after a few seconds; the countdown pauses
 * while the pointer is over a toast or focus is inside it, so a toast being
 * read never vanishes. Errors stay until the trader dismisses them.
 */
@Injectable({ providedIn: 'root' })
export class ToastService {
  private nextId = 1;
  private readonly timers = new Map<number, Timer>();
  private readonly items = signal<readonly Toast[]>([]);
  readonly toasts = this.items.asReadonly();

  success(message: string, title?: string, action?: ToastAction): number {
    return this.show('success', message, title, action);
  }

  info(message: string, title?: string, action?: ToastAction): number {
    return this.show('info', message, title, action);
  }

  error(message: string, title?: string, action?: ToastAction): number {
    return this.show('error', message, title, action);
  }

  dismiss(id: number): void {
    const timer = this.timers.get(id);
    if (timer?.handle) clearTimeout(timer.handle);
    this.timers.delete(id);
    this.items.update((list) => list.filter((t) => t.id !== id));
  }

  /** Stop a toast's countdown (pointer over it, or focus inside it). */
  pause(id: number, why: ToastHold): void {
    const timer = this.timers.get(id);
    if (!timer) return;
    timer.holds.add(why);
    if (timer.handle) {
      clearTimeout(timer.handle);
      timer.handle = null;
      timer.remaining = Math.max(0, timer.remaining - (Date.now() - timer.startedAt));
    }
  }

  /** Let the countdown carry on once nothing holds the toast any more. */
  resume(id: number, why: ToastHold): void {
    const timer = this.timers.get(id);
    if (!timer) return;
    timer.holds.delete(why);
    if (timer.holds.size === 0 && !timer.handle) this.start(id, timer);
  }

  private show(tone: ToastTone, message: string, title?: string, action?: ToastAction): number {
    // Drop an identical toast already on screen (e.g. the same failure twice).
    const dup = this.items().find((t) => t.message === message && t.tone === tone);
    if (dup) this.dismiss(dup.id);
    const id = this.nextId++;
    const next = [...this.items(), { id, tone, title, message, ...(action ? { action } : {}) }];
    // Over the limit: the oldest go, and their timers with them.
    for (const old of next.slice(0, Math.max(0, next.length - MAX_TOASTS))) {
      this.dismiss(old.id);
    }
    this.items.set(next.slice(-MAX_TOASTS));
    const base = DURATION_MS[tone];
    const duration = base !== null && action ? Math.max(base, ACTION_MS) : base;
    if (duration !== null) {
      const timer: Timer = { handle: null, remaining: duration, startedAt: 0, holds: new Set() };
      this.timers.set(id, timer);
      this.start(id, timer);
    }
    return id;
  }

  private start(id: number, timer: Timer): void {
    timer.startedAt = Date.now();
    timer.handle = setTimeout(() => this.dismiss(id), timer.remaining);
  }
}
