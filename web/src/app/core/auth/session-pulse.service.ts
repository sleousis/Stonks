import {
  DestroyRef,
  Injectable,
  InjectionToken,
  Injector,
  effect,
  inject,
  untracked,
} from '@angular/core';
import { type ActivatedRouteSnapshot, Router } from '@angular/router';

import { FormKeeperService } from '../forms/form-keeper.service';
import { ConnectivityService } from '../pwa/connectivity.service';
import { NO_ACCESS_PATH } from './auth.guards';
import { HARD_NAVIGATE, currentUrl } from './hard-navigate';
import { SessionService, type SessionStatus } from './session.service';

/** How often an open console asks the server who is signed in. 0 turns it off. */
export const SESSION_PULSE_MS = new InjectionToken<number>('SESSION_PULSE_MS', {
  providedIn: 'root',
  factory: () => 30_000,
});

/** How often it asks while Stonks has not said yet who is signed in. */
export const SESSION_RETRY_MS = 3_000;

/**
 * Ends an open console soon after its session ended elsewhere (REQ-UX-SEC-7):
 * signed out in another place, or the person disabled by an admin.
 *
 * Every 30 seconds, and when the tab comes back into view, it asks
 * `GET /api/auth/me` again. When the answer is "signed out", the tab loads
 * the sign-in page from scratch, so no store keeps the person's data on
 * screen. A half-filled form is put aside first (REQ-ACCT-SESS-13). A network blip keeps the page: only the server's answer counts.
 *
 * It also starts the session of a console opened while Stonks was down
 * (REQ-QUAL-RES-12): until someone is known, roles, the Stop trading state and
 * the event stream do not run. It asks again as soon as Stonks answers, and
 * every few seconds until then.
 */
@Injectable({ providedIn: 'root' })
export class SessionPulseService {
  private readonly session = inject(SessionService);
  private readonly injector = inject(Injector);
  private readonly hardNavigate = inject(HARD_NAVIGATE);
  private readonly pulseMs = inject(SESSION_PULSE_MS);
  private readonly connectivity = inject(ConnectivityService);
  private ended = false;

  /** Check until `destroyRef` goes (the shell's lifetime). */
  watch(destroyRef: DestroyRef): void {
    if (this.pulseMs <= 0) return;
    const timer = setInterval(() => void this.check(), this.pulseMs);
    const doc = globalThis.document;
    const onVisible = () => {
      if (doc?.visibilityState === 'visible') void this.check();
    };
    doc?.addEventListener('visibilitychange', onVisible);
    let seen = this.connectivity.restored();
    const start = effect(
      (onCleanup) => {
        const restored = this.connectivity.restored();
        const back = restored !== seen;
        seen = restored;
        if (this.session.status() !== 'unreachable') return;
        if (back) untracked(() => void this.check());
        const again = setInterval(() => {
          if (doc?.visibilityState !== 'hidden') void this.check();
        }, SESSION_RETRY_MS);
        onCleanup(() => clearInterval(again));
      },
      { injector: this.injector },
    );
    destroyRef.onDestroy(() => {
      start.destroy();
      clearInterval(timer);
      doc?.removeEventListener('visibilitychange', onVisible);
    });
  }

  /** Ask once; a session that ended reloads on the sign-in page. */
  async check(): Promise<void> {
    const before = this.session.status();
    if (this.ended || (before !== 'signed-in' && before !== 'unreachable')) return;
    // The answer clears who was signed in, and the kept form needs to know.
    const userId = this.session.me()?.user_id;
    const status = await this.session.load(true);
    if (this.ended) return;
    if (before === 'unreachable') this.started(status);
    else if (status === 'signed-out') {
      this.leaveFor('/login?next=', userId);
    }
  }

  /**
   * Stonks said who is there after a start without an answer. The route
   * guards let the page through (or refused an admin page) without knowing,
   * so do now what they would have done.
   */
  private started(status: SessionStatus): void {
    const router = this.injector.get(Router);
    if (isPublic(router.routerState.snapshot.root)) return;
    if (status === 'signed-out') this.leaveFor('/landing?next=');
    else if (status === 'mfa-pending') this.leaveFor('/login?step=code&next=');
    else if (status === 'signed-in' && router.url === NO_ACCESS_PATH) {
      void router.navigateByUrl(currentUrl());
    }
  }

  private leaveFor(page: string, userId?: string): void {
    this.ended = true;
    this.injector.get(FormKeeperService).keep(userId);
    this.hardNavigate(`${page}${encodeURIComponent(currentUrl())}`);
  }
}

/** The page on screen is one for people who are not signed in. */
function isPublic(root: ActivatedRouteSnapshot): boolean {
  let route: ActivatedRouteSnapshot | null = root;
  while (route) {
    if (route.data['public'] === true) return true;
    route = route.firstChild;
  }
  return false;
}
