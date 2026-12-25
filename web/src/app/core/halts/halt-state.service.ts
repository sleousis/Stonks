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

import { HaltsService } from '../../api/halts.service';
import type { HaltView } from '../../api/models';
import { SessionService } from '../auth/session.service';
import { ConsoleEventsService } from '../live/console-events.service';
import { PortfolioContextService } from '../portfolio/portfolio-context.service';
import { cancelsSettling, haltCancelText } from './halt-cancels';
import {
  type HaltScope,
  haltCovers,
  haltHolding,
  haltOnPortfolio,
  haltScopeText,
  haltSummary,
  otherHaltsText,
} from './halt-view';

export { haltScopeText } from './halt-view';

/**
 * Whether the console knows the halt state: `loading` before the first
 * read answers, `known` after a good read, `unknown` once a read failed or
 * the browser went offline. Unknown is never shown as clear (REQ-PORT-UX-12).
 */
export type HaltReadStatus = 'loading' | 'known' | 'unknown';

/**
 * How often the app re-reads active halts while the console event stream is
 * down, so a halt from another device still shows within 10 s
 * (REQ-PORT-HALT-26). While the stream is up a halt arrives as an event
 * within seconds and the poll rests.
 */
export const HALT_POLL_MS = new InjectionToken<number>('HALT_POLL_MS', {
  providedIn: 'root',
  factory: () => 8_000,
});

/**
 * How often active halts are read again while cancels Stop trading sent are
 * still to be answered (REQ-PORT-HALT-9).
 */
export const HALT_SETTLE_MS = new InjectionToken<number>('HALT_SETTLE_MS', {
  providedIn: 'root',
  factory: () => 2_000,
});

/**
 * Active halts, shared by the halts page, the session strip and the Stop
 * trading sheet. Re-reads when the console event stream says halts moved
 * (another tab, Telegram, the CLI, a breaker), polls quietly (no error
 * toasts) while that stream is down, and refreshes right after any halt
 * action.
 */
@Injectable({ providedIn: 'root' })
export class HaltStateService {
  private readonly api = inject(HaltsService);
  private readonly pollMs = inject(HALT_POLL_MS);
  private readonly settleMs = inject(HALT_SETTLE_MS);
  private readonly session = inject(SessionService);
  private readonly portfolios = inject(PortfolioContextService);
  private readonly injector = inject(Injector);
  private readonly events = inject(ConsoleEventsService);

  private readonly halts = signal<readonly HaltView[]>([]);
  private readonly readStatus = signal<HaltReadStatus>('loading');
  private readonly lastRead = signal<number | null>(null);
  private readonly stopReceipt = signal<{ id: number; text: string } | null>(null);
  private timer: ReturnType<typeof setInterval> | null = null;
  /** Numbers each read; only the newest one may write (UX-52). */
  private sequence = 0;
  /** Reads in flight; a poll never stacks on top of one. */
  private reading = 0;

  /** Every active halt from the last read. */
  readonly active = this.halts.asReadonly();
  /** Loading, known, or unknown after a failed read or going offline. */
  readonly status = this.readStatus.asReadonly();
  /** When the last good read answered (epoch ms), or null before one. */
  readonly readAt = this.lastRead.asReadonly();
  /**
   * What the person's own Stop trading did, in plain words, while that halt
   * is still active (REQ-UX-SAFE-11), with what came of the cancels so far
   * (REQ-PORT-HALT-9). The rail says it; no toast competes.
   */
  readonly receipt = computed(() => {
    const r = this.stopReceipt();
    const halt = r && this.halts().find((h) => h.id === r.id && h.active);
    return halt ? [r.text, haltCancelText(halt)].filter(Boolean).join(' ') : null;
  });

  /** Does a halt cover the portfolio picked in the rail (ux-ease, Halt scope)? */
  private readonly covers = computed(() => {
    const options = this.portfolios.options();
    const ctx = {
      picked: this.portfolios.current?.() ?? null,
      mine: new Set(options.map((p) => p.id)),
      meId: this.session.me()?.user_id ?? null,
      known: options.length > 0,
    };
    return (h: HaltScope) => haltCovers(h, ctx);
  });
  /** Active halts that cover the picked portfolio: these turn the rail red. */
  readonly covering = computed(() => this.halts().filter((h) => h.active && this.covers()(h)));
  /** Active halts on other portfolios: one neutral chip, never red. */
  readonly others = computed(() => this.halts().filter((h) => h.active && !this.covers()(h)));
  /** "1 other portfolio stopped", or null. */
  readonly othersText = computed(() => otherHaltsText(this.others()));

  /** Kill switches that cover the picked portfolio, the ones the banner warns about. */
  readonly kills = computed(() => this.covering().filter((h) => h.kind === 'kill'));
  /** A kill switch covers the picked portfolio: the rail is red and Stop gives way to Resume. */
  readonly killOn = computed(() => this.kills().length > 0);

  /** Who a halt covers, with portfolio names and "Your portfolios" (UX-17). */
  readonly scopeText = computed(() => {
    const names = new Map(this.portfolios.options().map((p) => [p.id, p.name] as const));
    const meId = this.session.me()?.user_id ?? null;
    return (h: HaltScope) => haltScopeText(h, names, meId);
  });

  /** The halt that stops most in a portfolio, or null (the note on its pages). */
  readonly onPortfolio = computed(() => {
    const halts = this.halts();
    const meId = this.session.me()?.user_id ?? null;
    return (portfolioId: string) => haltOnPortfolio(halts, portfolioId, meId);
  });
  /** The halt that holds a buy or a sell in a portfolio, or null (REQ-UX-STATE-4). */
  readonly holding = computed(() => {
    const halts = this.halts();
    const meId = this.session.me()?.user_id ?? null;
    return (portfolioId: string, side: string) =>
      haltHolding(halts, { portfolio_id: portfolioId, side }, meId);
  });

  /** The banner's words for the halts that cover the picked portfolio, or null. */
  readonly summary = computed(() => haltSummary(this.covering(), this.scopeText()));

  /**
   * Follow halts until `destroyRef` goes (the shell's lifetime): on every
   * console event for halts, and by polling while the stream is down. Reads
   * start once someone may read (signed in, or open reads), never before.
   */
  watch(destroyRef: DestroyRef): void {
    destroyRef.onDestroy(this.events.on('halts', () => void this.refresh()));
    this.events.start(destroyRef);
    const ref = effect(
      () => {
        if (this.session.canRead()) untracked(() => void this.refresh());
      },
      { injector: this.injector },
    );
    destroyRef.onDestroy(() => ref.destroy());
    // The stream just went: read at once, then poll (REQ-PORT-HALT-26).
    let streamed = false;
    const lost = effect(
      () => {
        const connected = this.events.connected();
        if (streamed && !connected) untracked(() => void this.refresh());
        streamed = connected;
      },
      { injector: this.injector },
    );
    destroyRef.onDestroy(() => lost.destroy());
    // Offline, the last known state stays but is marked unknown at once,
    // and back online it is read again (REQ-UX-RESIL-2). A read still in
    // flight is dropped: its answer must not turn the state known again.
    const offline = () => {
      this.sequence++;
      this.readStatus.set('unknown');
    };
    const online = () => void this.refresh();
    globalThis.addEventListener?.('offline', offline);
    globalThis.addEventListener?.('online', online);
    destroyRef.onDestroy(() => {
      globalThis.removeEventListener?.('offline', offline);
      globalThis.removeEventListener?.('online', online);
    });
    const settle = setInterval(() => {
      const now = Date.now();
      if (this.reading === 0 && this.halts().some((h) => cancelsSettling(h, now))) {
        void this.refresh();
      }
    }, this.settleMs);
    destroyRef.onDestroy(() => clearInterval(settle));
    if (this.timer || this.pollMs <= 0) return;
    this.timer = setInterval(() => {
      if (this.reading === 0 && !this.events.connected()) void this.refresh();
    }, this.pollMs);
    destroyRef.onDestroy(() => {
      if (this.timer) clearInterval(this.timer);
      this.timer = null;
    });
  }

  /**
   * Show a halt the user just turned on at once (the strip turns red before
   * the next read), and drop any read already in flight, which predates it.
   */
  add(halt: HaltView, receipt?: string): void {
    this.sequence++;
    this.halts.update((list) => [...list.filter((h) => h.id !== halt.id), halt]);
    if (receipt) this.stopReceipt.set({ id: halt.id, text: receipt });
  }

  /**
   * Re-read active halts. A failed read keeps the last known state (marked
   * unknown), and an
   * answer that arrives after a newer read started is dropped, so a slow
   * old read never brings back a kill switch that was just resumed.
   */
  async refresh(): Promise<void> {
    if (!this.session.canRead()) return;
    const mine = ++this.sequence;
    this.reading++;
    try {
      const list = await this.api.list(false, true);
      if (mine === this.sequence) {
        this.halts.set(list);
        this.lastRead.set(Date.now());
        this.readStatus.set('known');
      }
    } catch {
      // Offline or signed out: keep what we had rather than hiding a live
      // kill switch, and say the state is unknown rather than clear.
      if (mine === this.sequence) this.readStatus.set('unknown');
    } finally {
      this.reading--;
    }
  }
}
