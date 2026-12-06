import { DOCUMENT } from '@angular/common';
import { DestroyRef, Injectable, InjectionToken, inject, signal } from '@angular/core';

import { UsersService } from '../api/users.service';

/** How often the People badge re-reads the count while the tab is visible. 0 turns polling off. */
export const SIGNUP_POLL_MS = new InjectionToken<number>('SIGNUP_POLL_MS', {
  providedIn: 'root',
  factory: () => 60_000,
});

/**
 * How many self-service accounts wait for an admin's approval, for the
 * count on People (open sign-up, 5.12). Admins only; reads quietly while
 * the tab is visible. A failed read keeps the last count.
 */
@Injectable({ providedIn: 'root' })
export class PendingSignups {
  private readonly users = inject(UsersService);
  private readonly doc = inject(DOCUMENT);
  private readonly pollMs = inject(SIGNUP_POLL_MS);

  readonly count = signal(0);
  private watchers = 0;
  private timer: ReturnType<typeof setInterval> | null = null;
  private readonly onVisibility = () => this.sync();

  watch(destroyRef: DestroyRef): void {
    this.watchers += 1;
    if (this.watchers === 1) {
      this.doc.addEventListener('visibilitychange', this.onVisibility);
      this.sync();
    }
    destroyRef.onDestroy(() => {
      this.watchers -= 1;
      if (this.watchers > 0) return;
      this.doc.removeEventListener('visibilitychange', this.onVisibility);
      this.stop();
    });
  }

  async refresh(): Promise<void> {
    try {
      this.count.set(await this.users.pendingCount());
    } catch {
      // Offline, signed out or an older server: keep the last count.
    }
  }

  private sync(): void {
    if (this.doc.visibilityState === 'hidden') {
      this.stop();
      return;
    }
    void this.refresh();
    if (this.pollMs > 0 && this.timer === null) {
      this.timer = setInterval(() => void this.refresh(), this.pollMs);
    }
  }

  private stop(): void {
    if (this.timer !== null) clearInterval(this.timer);
    this.timer = null;
  }
}
