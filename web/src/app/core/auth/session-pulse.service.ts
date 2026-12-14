import { DestroyRef, Injectable, InjectionToken, inject } from '@angular/core';

import { HARD_NAVIGATE, currentUrl } from './hard-navigate';
import { SessionService } from './session.service';

/** How often an open console asks the server who is signed in. 0 turns it off. */
export const SESSION_PULSE_MS = new InjectionToken<number>('SESSION_PULSE_MS', {
  providedIn: 'root',
  factory: () => 30_000,
});

/**
 * Ends an open console soon after its session ended elsewhere (REQ-UX-SEC-7):
 * signed out in another place, or the person disabled by an admin.
 *
 * Every 30 seconds, and when the tab comes back into view, it asks
 * `GET /api/auth/me` again. When the answer is "signed out", the tab loads
 * the sign-in page from scratch, so no store keeps the person's data on
 * screen. A network blip keeps the page: only the server's answer counts.
 */
@Injectable({ providedIn: 'root' })
export class SessionPulseService {
  private readonly session = inject(SessionService);
  private readonly hardNavigate = inject(HARD_NAVIGATE);
  private readonly pulseMs = inject(SESSION_PULSE_MS);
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
    destroyRef.onDestroy(() => {
      clearInterval(timer);
      doc?.removeEventListener('visibilitychange', onVisible);
    });
  }

  /** Ask once; a session that ended reloads on the sign-in page. */
  async check(): Promise<void> {
    if (this.ended || this.session.status() !== 'signed-in') return;
    const status = await this.session.load(true);
    if (status !== 'signed-out' || this.ended) return;
    this.ended = true;
    this.hardNavigate(`/login?next=${encodeURIComponent(currentUrl())}`);
  }
}
