import { DOCUMENT } from '@angular/common';
import {
  DestroyRef,
  Injectable,
  InjectionToken,
  Injector,
  computed,
  effect,
  inject,
  signal,
  untracked,
} from '@angular/core';

import { OrderDraftsService } from '../../api/order-drafts.service';
import { TicketsService } from '../../api/tickets.service';
import { ConsoleEventsService } from '../live/console-events.service';

/**
 * How often the Approvals badge re-reads the waiting count while the tab is
 * visible and the console event stream is down. 0 turns polling off.
 */
export const TICKET_POLL_MS = new InjectionToken<number>('TICKET_POLL_MS', {
  providedIn: 'root',
  factory: () => 30_000,
});

/**
 * How many orders wait for the signed-in person's approval, for the badge
 * on the Approvals nav item (roadmap 22.10, F9): strategy tickets plus
 * suggested orders, the two kinds the one Approvals inbox holds. Reads both
 * again when the console event stream says tickets or suggested orders
 * moved (an approval in another tab or on the command line) and the moment
 * that stream drops, polls quietly (no error toasts) while it is down and
 * the tab is visible, and takes the counts the approvals page already knows.
 */
@Injectable({ providedIn: 'root' })
export class TicketCountService {
  private readonly api = inject(TicketsService);
  private readonly drafts = inject(OrderDraftsService);
  private readonly doc = inject(DOCUMENT);
  private readonly pollMs = inject(TICKET_POLL_MS);
  private readonly events = inject(ConsoleEventsService);
  private readonly injector = inject(Injector);
  private unlisten: (() => void)[] = [];

  private readonly tickets = signal(0);
  private readonly suggested = signal(0);
  private watchers = 0;
  /** Numbers each read; counts set after a read started win over it. */
  private sequence = 0;
  private timer: ReturnType<typeof setInterval> | null = null;
  private readonly onVisibility = () => this.sync(true);

  /** Tickets and suggested orders awaiting approval, from the last read. */
  readonly waiting = computed(() => this.tickets() + this.suggested());

  /** Keep the count fresh until `destroyRef` goes. Watchers share one poll. */
  watch(destroyRef: DestroyRef): void {
    this.watchers += 1;
    if (this.watchers === 1) {
      this.doc.addEventListener('visibilitychange', this.onVisibility);
      this.unlisten = [
        this.events.on('tickets', () => void this.refresh()),
        this.events.on('drafts', () => void this.refresh()),
        this.whenStreamDrops(() => void this.refresh()),
      ];
      this.sync(true);
    }
    this.events.start(destroyRef);
    destroyRef.onDestroy(() => {
      this.watchers -= 1;
      if (this.watchers > 0) return;
      this.doc.removeEventListener('visibilitychange', this.onVisibility);
      this.unlisten.forEach((off) => off());
      this.unlisten = [];
      this.stopTimer();
    });
  }

  /** Re-read both counts. A failed read keeps that part's last known count. */
  async refresh(): Promise<void> {
    const mine = ++this.sequence;
    const [tickets, suggested] = await Promise.allSettled([
      this.api.summary(true),
      this.drafts.pendingCount(),
    ]);
    // A newer read, or counts the approvals page set since, know better.
    if (mine !== this.sequence) return;
    // Offline or signed out: keep what we had, say nothing.
    if (tickets.status === 'fulfilled') this.tickets.set(tickets.value.awaiting_approval);
    if (suggested.status === 'fulfilled') this.suggested.set(suggested.value);
  }

  /**
   * The approvals page listed or decided orders: take its counts. One
   * argument is the whole count (older callers); two split it.
   */
  set(tickets: number, suggested = 0): void {
    this.sequence++;
    this.tickets.set(Math.max(0, tickets));
    this.suggested.set(Math.max(0, suggested));
  }

  /**
   * A stream that died without a word hid what moved in its last seconds,
   * and the next poll can be 30 s away (REQ-QUAL-LIFT-5). A hidden tab reads
   * when it comes back. Returns the unsubscribe.
   */
  private whenStreamDrops(read: () => void): () => void {
    let streamed = false;
    const ref = effect(
      () => {
        const connected = this.events.connected();
        if (streamed && !connected && this.doc.visibilityState !== 'hidden') untracked(read);
        streamed = connected;
      },
      { injector: this.injector },
    );
    return () => ref.destroy();
  }

  private sync(readNow: boolean): void {
    if (this.doc.visibilityState === 'hidden') {
      this.stopTimer();
      return;
    }
    if (readNow) void this.refresh();
    if (this.timer || this.pollMs <= 0) return;
    this.timer = setInterval(() => {
      if (!this.events.connected()) void this.refresh();
    }, this.pollMs);
  }

  private stopTimer(): void {
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
  }
}
