import {
  Injectable,
  type WritableSignal,
  computed,
  inject,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';

import type {
  FillView,
  OnboardingView,
  OrderView,
  PnlSeries,
  PortfolioView,
  StrategyFigures,
  TickRun,
} from '../../api/models';
import { OnboardingService } from '../../api/onboarding.service';
import { OrdersService } from '../../api/orders.service';
import { PortfolioService } from '../../api/portfolio.service';
import { ShadowService } from '../../api/shadow.service';
import { TicksService } from '../../api/ticks.service';
import { TodayService } from '../../api/today.service';
import { SessionService } from '../../core/auth/session.service';
import { type SubscriptionView, SubscriptionsService } from '../../api/subscriptions.service';
import { type TicketView, TicketsService } from '../../api/tickets.service';
import { OrderDraftsService } from '../../api/order-drafts.service';
import { isoDay } from '../../core/format/format';
import { msg } from '../../core/i18n/translate';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { keeping } from '../../shared/keep-resource';

const ORDERS_LIMIT = 50;
/** The tape's trading runs; the standfirst reads the newest of them. */
const RUNS_LIMIT = 10;
const FILLS_LIMIT = 50;
/** The strategy rows draw the last 30 days of paper returns. */
const SPARK_DAYS = 30;
const DAY_MS = 24 * 60 * 60 * 1000;

/** Orders that still wait for a fill. */
export const OPEN_ORDER_STATUSES: ReadonlySet<string> = new Set([
  'pending',
  'submitted',
  'partially_filled',
]);

/** The reads a section can ask the store for. */
export type HomeRead =
  | 'portfolio'
  | 'history'
  | 'orders'
  | 'follows'
  | 'paper'
  | 'waiting'
  | 'fills'
  | 'runs'
  | 'guide'
  | 'markets';

/** One followed strategy's paper record: its return and its last 30 days. */
export interface PaperRecord {
  cumulativeReturn: number | null;
  figures: StrategyFigures | null;
  points: number[];
}

/**
 * Today's shared reads. Several sections show the same data (the overview
 * and the holdings read the portfolio, the strategy rows and the paper-days
 * meter read the follows, the fills tape and the open orders figure read
 * the orders), so each is asked for once here. Provided by the Today page.
 * A read starts once a section asks for it with `need()`, so a section
 * shown on its own only asks for what it shows.
 */
@Injectable()
export class HomeStore {
  private readonly portfolioApi = inject(PortfolioService);
  private readonly ordersApi = inject(OrdersService);
  private readonly subsApi = inject(SubscriptionsService);
  private readonly shadowApi = inject(ShadowService);
  private readonly ticketsApi = inject(TicketsService);
  private readonly draftsApi = inject(OrderDraftsService);
  private readonly ticksApi = inject(TicksService);
  private readonly todayApi = inject(TodayService);
  private readonly onboardingApi = inject(OnboardingService);
  private readonly session = inject(SessionService);
  private readonly ctx = inject(PortfolioContextService);
  /** One signal per read: a section that asks later never restarts another read. */
  private readonly wanted = new Map<HomeRead, WritableSignal<boolean>>();

  /** Start these reads (each once). Call from a section's constructor. */
  need(...reads: HomeRead[]): void {
    for (const read of reads) this.want(read).set(true);
  }
  private wants(read: HomeRead): boolean {
    return this.want(read)();
  }
  private want(read: HomeRead): WritableSignal<boolean> {
    let on = this.wanted.get(read);
    if (!on) this.wanted.set(read, (on = signal(false)));
    return on;
  }

  /**
   * Null when the person has no portfolio (they follow strategies for
   * signals only): then nothing asks for holdings, so no 404 (BUG-3).
   */
  readonly portfolio = keeping(
    resource({
      params: () => (this.wants('portfolio') ? { portfolio: this.ctx.selectedId() } : undefined),
      loader: () => this.ifBook<PortfolioView>(() => this.portfolioApi.get()),
    }),
  );
  /** The figures since the start with the last three months of days, small enough for the first screen. */
  readonly pnl = keeping(
    resource({
      params: () => (this.wants('portfolio') ? { portfolio: this.ctx.selectedId() } : undefined),
      loader: () => this.ifBook<PnlSeries>(() => this.portfolioApi.pnl({ view: 'overview' })),
    }),
  );
  /** Every day since the start, read once the curve shows a range longer than that. */
  readonly pnlHistory = keeping(
    resource({
      params: () => (this.wants('history') ? { portfolio: this.ctx.selectedId() } : undefined),
      loader: () => this.ifBook<PnlSeries>(() => this.portfolioApi.pnl()),
    }),
  );
  /** The latest orders: the tape reads their sides, the overview counts the open ones. */
  readonly orders = keeping(
    resource({
      params: () => (this.wants('orders') ? { portfolio: this.ctx.selectedId() } : undefined),
      loader: async (): Promise<OrderView[]> => {
        await this.ctx.load();
        if (!this.hasPortfolios()) return [];
        return (await this.ordersApi.list({ limit: ORDERS_LIMIT })).items;
      },
    }),
  );
  /** The latest fills, for the tape (none without a portfolio). */
  readonly fills = keeping(
    resource({
      params: () => (this.wants('fills') ? { portfolio: this.ctx.selectedId() } : undefined),
      loader: async (): Promise<FillView[]> => {
        await this.ctx.load();
        if (!this.hasPortfolios()) return [];
        return (await this.ordersApi.fills({ limit: FILLS_LIMIT })).items;
      },
    }),
  );
  /** Every strategy the person follows. */
  readonly subs = keeping(
    resource({
      params: () => (this.wants('follows') ? {} : undefined),
      loader: () => this.subsApi.list(),
    }),
  );

  /** The follows as shown, updated in place from each change's response. */
  readonly follows = linkedSignal<SubscriptionView[]>(() =>
    this.subs.hasValue() ? this.subs.value() : [],
  );

  /** The followed strategy ids, changing only when the set does (not on a mode switch). */
  private readonly followedIds = computed(
    () => [...new Set(this.follows().map((s) => s.strategy_id))].sort(),
    { equal: (a, b) => a.join() === b.join() },
  );

  /**
   * Paper records of the followed strategies, from their model books. A
   * strategy without one just shows no return and no line.
   */
  readonly paper = keeping(
    resource({
      params: () => {
        if (!this.wants('paper')) return undefined;
        const ids = this.followedIds();
        return ids.length ? { ids } : undefined;
      },
      loader: async ({ params }): Promise<Map<string, PaperRecord>> => {
        const out = new Map<string, PaperRecord>();
        const summaries = (await this.shadowApi.pnlSummaries()).items;
        const wanted = summaries.filter((s) => params.ids.includes(s.strategy_id));
        const since = isoDay(new Date(Date.now() - SPARK_DAYS * DAY_MS));
        await Promise.all(
          wanted.map(async (s) => {
            let points: number[] = [];
            try {
              const series = await this.shadowApi.pnl(s.strategy_id, { since });
              points = series.rows.map((r) => r.total_value);
            } catch {
              // The return still shows without its line.
            }
            out.set(s.strategy_id, {
              cumulativeReturn: s.cumulative_return,
              figures: s.figures ?? null,
              points,
            });
          }),
        );
        return out;
      },
    }),
  );

  /**
   * The order tickets that wait for the person's OK, and how many suggested
   * orders wait too: the Waiting for you block and the tape read them.
   * A failed read is named in `missing`, never taken for nothing waiting.
   */
  readonly tickets = keeping(
    resource({
      params: () => (this.wants('waiting') ? {} : undefined),
      loader: async (): Promise<TicketView[]> =>
        (await this.ticketsApi.list('awaiting_approval')).filter(
          (t) => t.status === 'awaiting_approval',
        ),
    }),
  );
  readonly suggested = keeping(
    resource({
      params: () => (this.wants('waiting') ? {} : undefined),
      loader: (): Promise<number> => this.draftsApi.pendingCount(),
    }),
  );

  /**
   * The latest trading runs, newest first: the tape lists them and the
   * standfirst names the last one. A failed read is named in `missing`.
   */
  readonly runs = keeping(
    resource({
      params: () => (this.wants('runs') ? { done: this.ticksApi.finished() } : undefined),
      loader: async (): Promise<TickRun[]> =>
        (await this.ticksApi.list({ limit: RUNS_LIMIT })).items,
    }),
  );

  /**
   * The first-run guide, per person (only for someone signed in). Silent:
   * when it cannot load, Today shows no setup card.
   */
  readonly guide = resource({
    params: () =>
      this.wants('guide') && this.session.signedIn() && this.session.can('portfolio.manage')
        ? {}
        : undefined,
    loader: async (): Promise<OnboardingView | null> => {
      try {
        return await this.onboardingApi.get(true);
      } catch {
        return null;
      }
    },
  });

  /**
   * What moved, the exchanges, the index charts and the headlines in one
   * answer (REQ-UX-TODAY-12 to 15). It covers everything the person holds
   * and watches, whichever portfolio is picked. Its sections say when it failed.
   */
  readonly markets = keeping(
    resource({
      params: () => (this.wants('markets') ? {} : undefined),
      loader: () => this.todayApi.markets(),
    }),
  );

  /**
   * The reads that have no place of their own to say they failed: without
   * one, Today would look like nothing waits, filled or ran. The portfolio
   * and the follows show their own error state.
   */
  private readonly quietReads = [
    { name: msg('Orders waiting for you'), read: this.tickets },
    { name: msg('Suggested orders'), read: this.suggested },
    { name: msg('Trading runs'), read: this.runs },
    { name: msg('Fills'), read: this.fills },
    { name: msg('Open orders'), read: this.orders },
    { name: msg('Profit and loss'), read: this.pnl },
    { name: msg('Paper returns'), read: this.paper },
  ];
  /** The parts of Today that did not load, by name (REQ-UX-PAGE-10). */
  readonly missing = computed(() =>
    this.quietReads.filter((r) => r.read.error()).map((r) => r.name),
  );
  /** Reads whose last refresh failed: Today still shows what they had, and says so. */
  private readonly old = computed(() =>
    [
      ...this.quietReads.map((r) => r.read),
      this.portfolio,
      this.pnlHistory,
      this.subs,
      this.markets,
    ].filter((read) => read.refreshError()),
  );
  readonly stale = computed(() => this.old().length > 0);
  retryStale(): void {
    for (const read of this.old()) read.reload();
  }
  /** How many such parts Today asked for. */
  readonly askedFor = computed(
    () => this.quietReads.filter((r) => r.read.status() !== 'idle').length,
  );
  retryMissing(): void {
    for (const r of this.quietReads) if (r.read.error()) r.read.reload();
  }

  /**
   * Nobody's first visit looks broken (REQ-UX-TODAY-10): no portfolio, no
   * follow and nothing waiting, all of it known. Then Today shows the next
   * step in place of empty cards.
   */
  readonly firstUse = computed(
    () =>
      this.session.signedIn() &&
      this.ctx.noBook() &&
      this.subs.hasValue() &&
      this.follows().length === 0 &&
      this.tickets.hasValue() &&
      this.tickets.value().length === 0 &&
      this.suggested.hasValue() &&
      this.suggested.value() === 0,
  );

  /** True once the person is known to have at least one portfolio (or still loading). */
  readonly hasPortfolios = computed(
    () => !(this.ctx.state() === 'ready' && this.ctx.options().length === 0),
  );

  readonly openOrders = computed(() =>
    this.orders.hasValue()
      ? this.orders.value().filter((o) => OPEN_ORDER_STATUSES.has(o.status)).length
      : null,
  );

  /** Keep the list in step with a change the follow control made. */
  replaceFollow(updated: SubscriptionView): void {
    this.follows.update((list) => list.map((s) => (s.id === updated.id ? updated : s)));
  }

  private async ifBook<T>(read: () => Promise<T>): Promise<T | null> {
    await this.ctx.load();
    if (this.ctx.noBook()) return null;
    return read();
  }
}
