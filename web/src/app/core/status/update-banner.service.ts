import { DOCUMENT } from '@angular/common';
import { DestroyRef, Injectable, Injector, effect, inject, signal, untracked } from '@angular/core';

import { DeploysService } from '../../api/deploys.service';
import type { BannerView } from '../../api/models';
import { SessionService } from '../auth/session.service';
import { ConsoleEventsService } from '../live/console-events.service';

/** How often an open console asks while no event stream is connected. */
export const UPDATE_POLL_MS = 30_000;
/** How long after the last banner Stonks being away is read as that update. */
export const UPDATE_AWAY_MS = 10 * 60_000;

/**
 * "Stonks is updating" (REQ-OPS-CD-30): the deployer puts the banner up
 * about a minute before it restarts the app. The console event stream
 * says within seconds that it moved (topic `update`), and without a stream
 * the console asks every 30 s. `ShellNotices` shows it on every page and,
 * while Stonks is away for the update, says it comes back on its own.
 *
 * Reads are quiet. A failed one keeps the last answer: the app may already
 * be gone for the update.
 */
@Injectable({ providedIn: 'root' })
export class UpdateBannerService {
  private readonly api = inject(DeploysService);
  private readonly events = inject(ConsoleEventsService);
  private readonly session = inject(SessionService);
  private readonly doc = inject(DOCUMENT);
  private readonly injector = inject(Injector);
  private readonly current = signal<BannerView | null>(null);
  private seenAt: number | null = null;

  /** The banner up now, or null. */
  readonly banner = this.current.asReadonly();

  /** An update was announced in the last ten minutes. */
  recentlyAnnounced(now = Date.now()): boolean {
    return this.seenAt !== null && now - this.seenAt < UPDATE_AWAY_MS;
  }

  /** Follow the banner until `destroyRef` goes (the shell's lifetime). */
  watch(destroyRef: DestroyRef): void {
    const ref = effect(
      () => {
        const read = this.mayAsk();
        untracked(() => (read ? void this.load() : this.clear()));
      },
      { injector: this.injector },
    );
    const off = this.events.on('update', () => void this.load());
    this.events.start(destroyRef);
    const timer = setInterval(() => {
      if (this.doc.visibilityState === 'hidden' || !this.mayAsk()) return;
      if (!this.events.connected()) void this.load();
    }, UPDATE_POLL_MS);
    destroyRef.onDestroy(() => {
      ref.destroy();
      off();
      clearInterval(timer);
    });
  }

  /** A deputy's one page has no frame to show it in, and may not ask (REQ-OPS-ABS-2). */
  private mayAsk(): boolean {
    return this.session.canRead() && this.session.me()?.role !== 'deputy';
  }

  private clear(): void {
    this.current.set(null);
    this.seenAt = null;
  }

  private async load(): Promise<void> {
    try {
      const banner = await this.api.banner();
      this.current.set(banner);
      // Gone while Stonks answers: the update was put off, or it is over.
      this.seenAt = banner ? Date.now() : null;
    } catch {
      // Kept as it was: the app may already be away for the update.
    }
  }
}
