import { DOCUMENT } from '@angular/common';
import { DestroyRef, Injectable, InjectionToken, computed, inject, signal } from '@angular/core';

import { WhatsNewService } from '../../api/whats-new.service';

/** How often the dot is read again while the tab is visible. 0 turns polling off. */
export const WHATS_NEW_POLL_MS = new InjectionToken<number>('WHATS_NEW_POLL_MS', {
  providedIn: 'root',
  factory: () => 5 * 60_000,
});

/**
 * Whether What's new holds notes this person has not seen: the small dot in
 * the menu (REQ-UX-NEWS-4). The account keeps what was seen, so the dot is
 * read again whenever the tab comes back, and a page opened on the phone
 * clears it on the PC. A failed read keeps the last answer and says nothing.
 */
@Injectable({ providedIn: 'root' })
export class WhatsNewDot {
  private readonly api = inject(WhatsNewService);
  private readonly doc = inject(DOCUMENT);
  private readonly pollMs = inject(WHATS_NEW_POLL_MS);

  private readonly unseen = signal(0);
  readonly show = computed(() => this.unseen() > 0);

  private watching = false;
  private timer: ReturnType<typeof setInterval> | null = null;
  /** Numbers each change; an answer that started earlier never undoes a later one. */
  private sequence = 0;

  watch(destroyRef: DestroyRef): void {
    if (this.watching) return;
    this.watching = true;
    const onVisibility = () => this.sync();
    this.doc.addEventListener('visibilitychange', onVisibility);
    this.sync();
    destroyRef.onDestroy(() => {
      this.watching = false;
      this.doc.removeEventListener('visibilitychange', onVisibility);
      this.stop();
    });
  }

  async refresh(): Promise<void> {
    const mine = ++this.sequence;
    try {
      const unseen = await this.api.unseen();
      if (mine === this.sequence) this.unseen.set(unseen);
    } catch {
      // Offline, signed out or an older server: keep the last answer.
    }
  }

  /**
   * The page showed these notes: the dot clears at once, here and on every
   * device. None to save means they were all read on another device since the
   * dot was last read, so it clears here too.
   */
  async markSeen(ids: readonly string[]): Promise<void> {
    const mine = ++this.sequence;
    this.unseen.set(0);
    if (!ids.length) return;
    try {
      const left = await this.api.markSeen(ids);
      if (mine === this.sequence) this.unseen.set(left);
    } catch {
      // Not saved: the next read brings the dot back, and the next visit tries again.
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
