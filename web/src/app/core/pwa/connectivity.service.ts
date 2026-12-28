import { DOCUMENT } from '@angular/common';
import { DestroyRef, Injectable, InjectionToken, inject, signal } from '@angular/core';

/**
 * - `ok`: Stonks answers.
 * - `unreachable`: nothing answers (Stonks restarts, the PC sleeps, Tailscale is off).
 * - `busy`: something is there, but it does not answer in time or sends an error.
 */
export type ApiState = 'ok' | 'unreachable' | 'busy';

/** A visible console that heard nothing for this long asks Stonks for a sign of life. */
export const PROBE_EVERY_MS = 3_000;
/** No answer to that question in this time counts as busy. */
export const PROBE_TIMEOUT_MS = 3_000;
/** One bad answer may be a blip: ask again after this before saying so. */
export const PROBE_AGAIN_MS = 500;

/** Asks Stonks once for a sign of life. Never throws. */
export type ApiProbe = () => Promise<ApiState>;

/**
 * `GET /api/health`: open, reads no store and sends no cookie, so it neither
 * needs a session nor keeps one alive. Not through HttpClient: it must not
 * toast, retry or wait behind the interceptors.
 */
export const API_PROBE = new InjectionToken<ApiProbe>('API_PROBE', {
  providedIn: 'root',
  factory: () => async () => {
    const abort = new AbortController();
    const timer = setTimeout(() => abort.abort(), PROBE_TIMEOUT_MS);
    try {
      const res = await globalThis.fetch('/api/health', {
        cache: 'no-store',
        credentials: 'omit',
        headers: { 'ngsw-bypass': '1' },
        signal: abort.signal,
      });
      if (res.status < 500) return 'ok';
      // Stonks' own errors are JSON; a proxy answers for it with something else.
      return /json/.test(res.headers.get('content-type') ?? '') ? 'busy' : 'unreachable';
    } catch {
      return abort.signal.aborted ? 'busy' : 'unreachable';
    } finally {
      clearTimeout(timer);
    }
  },
});

/**
 * Whether this browser is online and Stonks answers.
 *
 * Offline, the service worker still serves the app shell (never API data),
 * so the console opens. The shell then shows an offline notice over the open
 * page, which it keeps. The network coming back counts as Stonks answering
 * again: what was read before is old (`restored`).
 *
 * Online, Stonks itself can still be gone. While the tab is visible and the
 * console heard nothing from it for 3 s, it asks `GET /api/health`. Two bad
 * answers in a row set `api` to `unreachable` or `busy`, at most 9.5 s after
 * the loss (REQ-QUAL-RES-12), and `lostAt` says when Stonks last answered.
 * The shell then says that the figures on the page are from before that.
 *
 * New versions of the app: `AppUpdateService`.
 */
@Injectable({ providedIn: 'root' })
export class ConnectivityService {
  private readonly doc = inject(DOCUMENT);
  private readonly win = this.doc.defaultView;
  private readonly probe = inject(API_PROBE);

  readonly online = signal(this.win?.navigator.onLine ?? true);

  private readonly apiState = signal<ApiState>('ok');
  private readonly lostAtSignal = signal<number | null>(null);
  private readonly restoredSignal = signal(0);
  readonly api = this.apiState.asReadonly();
  /** When Stonks last answered (epoch ms) while `api` is not `ok`, else null. */
  readonly lostAt = this.lostAtSignal.asReadonly();
  /** Goes up by one each time Stonks or the network is back after a loss. */
  readonly restored = this.restoredSignal.asReadonly();

  private lastAnswer = Date.now();
  private strikes = 0;
  private asking = false;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private active: (() => boolean) | null = null;

  constructor() {
    const look = () => this.look();
    this.win?.addEventListener('online', look);
    this.win?.addEventListener('offline', look);
    inject(DestroyRef).onDestroy(() => {
      this.win?.removeEventListener('online', look);
      this.win?.removeEventListener('offline', look);
    });
  }

  /** Read again whether the browser has a network. Returns the answer. */
  look(): boolean {
    const online = this.win?.navigator.onLine ?? true;
    const back = online && !this.online();
    this.online.set(online);
    // Stonks was gone too: `answered` counts that one, once it answers.
    if (back && this.apiState() === 'ok') this.restoredSignal.update((n) => n + 1);
    return online;
  }

  /** Watch Stonks until `destroyRef` goes (the shell's lifetime), while `active()`. */
  watch(destroyRef: DestroyRef, active: () => boolean = () => true): void {
    this.active = active;
    this.lastAnswer = Date.now();
    const visible = () => {
      // Back on this tab: ask at once instead of trusting a figure from hours ago.
      if (this.doc.visibilityState !== 'hidden') this.schedule(0);
    };
    this.doc.addEventListener('visibilitychange', visible);
    this.schedule(PROBE_EVERY_MS);
    destroyRef.onDestroy(() => {
      this.doc.removeEventListener('visibilitychange', visible);
      this.active = null;
      if (this.timer) clearTimeout(this.timer);
      this.timer = null;
    });
  }

  /** Stonks answered a request: nothing to ask for now. */
  answered(): void {
    this.lastAnswer = Date.now();
    this.strikes = 0;
    if (this.apiState() === 'ok') return;
    this.apiState.set('ok');
    this.lostAtSignal.set(null);
    this.restoredSignal.update((n) => n + 1);
  }

  /** A request got no answer: ask now rather than at the next turn. */
  suspect(): void {
    if (this.active && !this.asking && this.apiState() === 'ok') this.schedule(0);
  }

  private schedule(ms: number): void {
    if (!this.active) return;
    if (this.timer) clearTimeout(this.timer);
    this.timer = setTimeout(() => void this.turn(ms === 0), ms);
  }

  private async turn(now: boolean): Promise<void> {
    this.timer = null;
    if (!this.active || this.asking) return;
    const idle = this.doc.visibilityState === 'hidden' || !this.online() || !this.active();
    const quiet = Date.now() - this.lastAnswer;
    const due = now || this.strikes > 0 || this.apiState() !== 'ok' || quiet >= PROBE_EVERY_MS;
    if (idle || !due) {
      this.schedule(due ? PROBE_EVERY_MS : PROBE_EVERY_MS - quiet);
      return;
    }
    this.asking = true;
    const asked = Date.now();
    const state = await this.probe();
    this.asking = false;
    if (state === 'ok') {
      this.answered();
    } else if (this.lastAnswer < asked) {
      // Unless another request was answered in the meantime.
      this.strikes += 1;
      if (this.strikes >= 2) {
        if (this.apiState() === 'ok') this.lostAtSignal.set(this.lastAnswer);
        this.apiState.set(state);
      }
    }
    this.schedule(this.strikes === 1 ? PROBE_AGAIN_MS : PROBE_EVERY_MS);
  }
}
