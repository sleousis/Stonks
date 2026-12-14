import { DestroyRef, Injectable, Injector, computed, inject, signal } from '@angular/core';
import { Router } from '@angular/router';

import { FormKeeperService } from '../forms/form-keeper.service';
import { SessionService } from './session.service';

/** The warning shows this long before the idle sign-out (Owner UX2, ACCT1). */
export const IDLE_WARN_MS = 2 * 60_000;

/** Shared by every tab, so working in one keeps the others signed in too. */
const STORAGE_KEY = 'stonks.lastActivity';

/** Input that counts as the person being there. Moving the pointer does not. */
const ACTIVITY_EVENTS = ['pointerdown', 'keydown', 'wheel', 'touchstart'] as const;

/** Activity is written at most this often (every key press would be wasteful). */
const WRITE_EVERY_MS = 15_000;

export interface IdleState {
  phase: 'active' | 'warn' | 'expired';
  /** Milliseconds until the sign-out. */
  leftMs: number;
}

/** Where an idle session stands: `idleMs` after `lastActivity` it ends. */
export function idlePhase(lastActivity: number, now: number, idleMs: number): IdleState {
  const leftMs = Math.max(0, lastActivity + idleMs - now);
  if (leftMs <= 0) return { phase: 'expired', leftMs: 0 };
  return { phase: leftMs <= IDLE_WARN_MS ? 'warn' : 'active', leftMs };
}

/**
 * The idle sign-out with a warning first (REQ-UX-A11Y-9, WCAG 2.2.1).
 *
 * The server ends a browser session after `[auth] session_idle_hours`
 * without a request, but the console polls, so an open tab would never
 * idle out on the server. This service counts what the person does
 * (keys, taps, the wheel), shared across tabs through localStorage. Two
 * minutes before the limit it raises `warning`; the shell shows "Still
 * there?" with Stay signed in. With no answer it signs out at the limit
 * and the sign-in page says why. API tokens never idle out.
 */
@Injectable({ providedIn: 'root' })
export class IdleService {
  private readonly session = inject(SessionService);
  private readonly injector = inject(Injector);
  /** Replaced in tests. */
  clock: () => number = () => Date.now();

  private lastActivity = 0;
  private lastWrite = 0;
  private signingOut = false;
  private readonly state = signal<IdleState>({ phase: 'active', leftMs: Infinity });

  /** The session's idle limit in milliseconds, or null (tokens, signed out). */
  private readonly idleMs = computed(() => {
    const seconds = this.session.me()?.idle_sign_out_seconds;
    return typeof seconds === 'number' && seconds > 0 ? seconds * 1000 : null;
  });

  readonly warning = computed(() => this.state().phase === 'warn');
  readonly secondsLeft = computed(() => Math.ceil(this.state().leftMs / 1000));

  /** Listen for activity and check the clock, until `destroy` (the shell's lifetime). */
  watch(destroy: DestroyRef): void {
    const doc = globalThis.document;
    const onActivity = () => this.activity();
    for (const name of ACTIVITY_EVENTS) {
      doc?.addEventListener(name, onActivity, { passive: true, capture: true });
    }
    // One check a second is cheap and keeps the countdown honest after sleep.
    const timer = setInterval(() => void this.check(), 1000);
    destroy.onDestroy(() => {
      for (const name of ACTIVITY_EVENTS) {
        doc?.removeEventListener(name, onActivity, { capture: true });
      }
      clearInterval(timer);
    });
    this.activity();
  }

  /** The person did something. Ignored while the warning shows: they answer it. */
  activity(): void {
    if (this.warning()) return;
    this.mark();
  }

  /** Stay signed in: count it as activity and touch the server's session. */
  async stay(): Promise<void> {
    this.mark();
    this.state.set({ phase: 'active', leftMs: this.idleMs() ?? Infinity });
    await this.session.load(true);
  }

  /** Compare the clock with the last activity (here or in another tab). */
  async check(): Promise<void> {
    const idleMs = this.idleMs();
    if (idleMs === null) {
      this.state.set({ phase: 'active', leftMs: Infinity });
      return;
    }
    const now = this.clock();
    if (!this.lastActivity) this.lastActivity = now;
    const shared = readShared();
    if (shared !== null && shared > this.lastActivity) this.lastActivity = shared;
    const next = idlePhase(this.lastActivity, now, idleMs);
    this.state.set(next);
    if (next.phase === 'expired' && !this.signingOut) {
      this.signingOut = true;
      // The page is still there: put a half-filled form aside, and come
      // back to this page after sign-in (REQ-ACCT-SESS-13).
      this.injector.get(FormKeeperService).keep();
      const here = this.injector.get(Router).url;
      const next = here === '/' ? '' : `&next=${encodeURIComponent(here)}`;
      await this.session.logout(`/login?idle=1${next}`);
    }
  }

  private mark(): void {
    const now = this.clock();
    this.lastActivity = now;
    if (now - this.lastWrite >= WRITE_EVERY_MS) {
      this.lastWrite = now;
      try {
        localStorage.setItem(STORAGE_KEY, String(now));
      } catch {
        // Private mode or storage full: this tab still counts on its own.
      }
    }
  }
}

function readShared(): number | null {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    const value = raw === null ? NaN : Number(raw);
    return Number.isFinite(value) ? value : null;
  } catch {
    return null;
  }
}
