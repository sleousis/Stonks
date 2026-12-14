import { DOCUMENT } from '@angular/common';
import { DestroyRef, Injectable, Injector, effect, inject, signal, untracked } from '@angular/core';

import { HealthService } from '../../api/health.service';
import type { OutageView } from '../../api/models';
import { SessionService } from '../auth/session.service';
import { ConnectivityService } from '../pwa/connectivity.service';

/** How often an open, visible console asks what is down. */
export const OUTAGE_POLL_MS = 60_000;

/**
 * What is down behind Stonks: the scheduler, the assistant model, the
 * broker, the market data vendor or the data store, from
 * `GET /api/status/outages` (REQ-UX-RESIL-8). The one place the console
 * asks; `ShellNotices` says it in one line on every page.
 *
 * Reads are quiet. A failed one keeps the last answer: when Stonks itself
 * is gone, `ConnectivityService` says that instead.
 */
@Injectable({ providedIn: 'root' })
export class OutagesService {
  private readonly api = inject(HealthService);
  private readonly session = inject(SessionService);
  private readonly connectivity = inject(ConnectivityService);
  private readonly doc = inject(DOCUMENT);
  private readonly injector = inject(Injector);
  private readonly list = signal<readonly OutageView[]>([]);

  readonly outages = this.list.asReadonly();

  /** Follow outages until `destroyRef` goes (the shell's lifetime). */
  watch(destroyRef: DestroyRef): void {
    const ref = effect(
      () => {
        this.connectivity.restored();
        const read = this.session.canRead();
        untracked(() => (read ? void this.load() : this.list.set([])));
      },
      { injector: this.injector },
    );
    const timer = setInterval(() => {
      if (this.doc.visibilityState !== 'hidden' && this.session.canRead()) void this.load();
    }, OUTAGE_POLL_MS);
    destroyRef.onDestroy(() => {
      ref.destroy();
      clearInterval(timer);
    });
  }

  private async load(): Promise<void> {
    try {
      this.list.set((await this.api.outages()).outages);
    } catch {
      // Kept as it was: the connection notice says when Stonks is gone.
    }
  }
}
