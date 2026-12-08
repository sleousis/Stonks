import { DestroyRef, Injectable, inject, signal } from '@angular/core';

import { COPY } from './copy';

/** The live clock ticks this often while a run is set (spec 4.9). */
export const LIVE_TICK_MS = 1000;
/** Expiry checks inside finished answers move this often, run or not. */
export const COARSE_TICK_MS = 10_000;

/**
 * Every live figure of time in one format (CHAT-PERF, spec 4.9): under 10 s
 * with one decimal ("0.4 s"), then whole seconds ("12 s"), then minutes and
 * seconds ("1 m 3 s"). Always shown in Martian Mono by the caller.
 */
export function formatDuration(ms: number): string {
  const safe = Number.isFinite(ms) ? Math.max(0, ms) : 0;
  if (safe < 10_000) return `${(Math.floor(safe / 100) / 10).toFixed(1)} s`;
  const s = Math.floor(safe / 1000);
  if (s < 60) return `${s} s`;
  return `${Math.floor(s / 60)} m ${s % 60} s`;
}

/** "1.3k" for 1300, "940" for 940: token counts on the status and ending lines. */
export function compactCount(n: number): string {
  const v = Math.max(0, Math.round(n));
  if (v < 1000) return String(v);
  if (v < 100_000) return `${(Math.round(v / 100) / 10).toFixed(1).replace(/\.0$/, '')}k`;
  return `${Math.round(v / 1000)}k`;
}

/** "1.3k tokens", or "~1.3k tokens" while the count is the client estimate (C-LIVE-tokens). */
export function tokensText(n: number, estimated: boolean): string {
  return COPY['C-LIVE-tokens'](compactCount(n), estimated);
}

/**
 * The chat's one ticker (spec 4.9, F18). `second` moves once a second, and
 * only while a run is set: the status line, running tool rows and the open
 * thinking header read it, the transcript and finished rows never do.
 * `coarse` moves every 10 s for expiries inside finished answers.
 */
@Injectable({ providedIn: 'root' })
export class LiveClock {
  /** Server time, once a second while a run is set. */
  readonly second = signal(0);
  /** Server time every 10 s (order expiry, figure age). */
  readonly coarse = signal(0);
  private source: () => number = () => Date.now();
  private timer: ReturnType<typeof setInterval> | null = null;
  private readonly coarseTimer: ReturnType<typeof setInterval> | null = null;

  constructor() {
    this.second.set(this.source());
    this.coarse.set(this.source());
    if (typeof setInterval === 'function') {
      this.coarseTimer = setInterval(() => this.coarse.set(this.source()), COARSE_TICK_MS);
    }
    inject(DestroyRef, { optional: true })?.onDestroy(() => this.dispose());
  }

  /** Read server time from here (the session's offset clock). */
  useSource(source: () => number): void {
    this.source = source;
    this.second.set(source());
    this.coarse.set(source());
  }

  /** Tick while a run is set; stop the moment it is not. */
  setLive(live: boolean): void {
    if (live && !this.timer) {
      this.second.set(this.source());
      this.timer = setInterval(() => this.second.set(this.source()), LIVE_TICK_MS);
    } else if (!live && this.timer) {
      clearInterval(this.timer);
      this.timer = null;
      this.second.set(this.source());
    }
  }

  get live(): boolean {
    return this.timer !== null;
  }

  dispose(): void {
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
    if (this.coarseTimer) clearInterval(this.coarseTimer);
  }
}
