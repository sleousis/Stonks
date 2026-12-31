import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  type ElementRef,
  computed,
  effect,
  inject,
  resource,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { Router, RouterLink } from '@angular/router';

import { TickerName } from '../../shared/ticker/ticker-name';
import type { FeedItemView, FillView, HaltView, TickRun } from '../../api/models';
import { HealthService } from '../../api/health.service';
import { NotificationsService } from '../../api/notifications.service';
import { TicksService } from '../../api/ticks.service';
import type { TicketView } from '../../api/tickets.service';
import { SessionService } from '../../core/auth/session.service';
import { ServerClockService } from '../../core/http/server-clock';
import {
  formatDate,
  formatPrice,
  formatQuantity,
  formatTime,
  formatWeekday,
  isoDay,
} from '../../core/format/format';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { NotificationFeedService, appLink } from '../../core/notify/notification-feed.service';
import { jobLabel, nextTradingRun } from '../../core/schedule/job-labels';
import { TradingDayService } from '../../core/schedule/trading-day.service';
import {
  WatchlistContextService,
  signalTicker,
} from '../../core/watchlists/watchlist-context.service';
import { autoRefresh } from '../../shared/auto-refresh';
import { LiveRegion, newKeys } from '../../shared/live-region/live-region';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { RUN_WORDS } from '../../shared/status-words';
import { BusyButton } from '../../shared/ui/busy-button';
import { countdown } from '../../shared/ui/session-strip';
import { MoveFocus } from '../../shared/ui/move-focus';
import { SideTag } from '../../shared/ui/side-tag';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { HomeStore } from './home-store';
import { runProblem } from './run-problem';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

const DAY_MS = 24 * 60 * 60 * 1000;
const FEED_LIMIT = 100;
/** The trading runs the tape reads (Today's store reads as many). */
export const TICKS_LIMIT = 10;
/** Today shows the latest signals only; the rest are in Notifications. */
export const SIGNALS_SHOWN = 8;

/**
 * Signals from the last 24 hours. Ticks run after the close, so "today" is
 * a rolling day: last night's signals still count this morning.
 */
export function todaysSignals(items: readonly FeedItemView[], now = new Date()): FeedItemView[] {
  const since = now.getTime() - DAY_MS;
  return items.filter((i) => i.category === 'signal' && new Date(i.created_at).getTime() >= since);
}

/**
 * How long until the countdown's text can change: a second in the run's last
 * hour (it shows seconds there), else until the next whole minute left. With
 * no run known the check is cheap (the card's `next` stays null, no redraw).
 */
export function nextTickDelay(
  job: { next_run_at?: string | null } | null | undefined,
  now: number,
): number {
  // No run known yet: look again in a second, so a run that loads shows at once.
  if (!job?.next_run_at) return 1000;
  const left = Date.parse(job.next_run_at) - now;
  if (!Number.isFinite(left) || left <= 0) return 60_000;
  if (left <= 3_600_000) return 1000;
  return (left % 60_000) + 1;
}

/** Trading runs started in the last 24 hours. */
export function todaysRuns(runs: readonly TickRun[], now = new Date()): TickRun[] {
  const since = now.getTime() - DAY_MS;
  return runs.filter((r) => new Date(r.started_at).getTime() >= since);
}

/**
 * The orders and fills a trading run made in the reader's own portfolios
 * (M15), or null when none of them took part. The API scopes the counts to
 * the reader's books: `orders_placed` and `fills` are null (absent) when
 * none of them traded, so another book's totals never show as the reader's.
 */
export function ownRunCounts(run: TickRun): { orders: number; fills: number } | null {
  const s = run.summary;
  if (!s || (s.orders_placed == null && s.fills == null)) return null;
  return { orders: s.orders_placed ?? 0, fills: s.fills ?? 0 };
}

/**
 * One line under a trading run: "3 orders, 3 fills" in your portfolios, or
 * the plain reason it failed. Nothing when none of your portfolios traded: the title
 * ("Trading run finished") says it all.
 */
export function runDetail(run: TickRun): string {
  if (run.status === 'running') return t('Deciding and placing orders now.');
  if (run.status === 'error') return runProblem(run) ?? '';
  const own = ownRunCounts(run);
  if (!own) return '';
  const orders = own.orders === 1 ? t('1 order') : t('{n} orders', { n: own.orders });
  const fills = own.fills === 1 ? t('1 fill') : t('{n} fills', { n: own.fills });
  return t('{orders}, {fills} in your portfolios.', { orders, fills });
}

/**
 * Runs that matter to the reader get their own row: one that traded in
 * their portfolios, failed, had problems or is still going. Quiet runs
 * fold into one line (FR-04).
 */
export function runIsOwnRow(run: TickRun): boolean {
  if (run.status !== 'ok') return true;
  const own = ownRunCounts(run);
  // Your portfolios took part but nothing traded: nothing for you either.
  return own !== null && (own.orders > 0 || own.fills > 0);
}

/** "10 trading runs finished, nothing for you". */
export function quietRunsTitle(n: number): string {
  return n === 1
    ? t('{n} trading run finished, nothing for you', { n })
    : t('{n} trading runs finished, nothing for you', { n });
}

/**
 * The fills of the latest trading day that had any (within a week), oldest
 * first, like a tape reads. A daily run fills at its session's date, so on
 * Monday morning the tape still shows Friday's fills.
 */
export function latestFills(fills: readonly FillView[], now = new Date()): FillView[] {
  const since = now.getTime() - 7 * DAY_MS;
  const recent = fills.filter((f) => Date.parse(f.filled_at) >= since);
  if (!recent.length) return [];
  const latest = recent.reduce((a, b) =>
    Date.parse(b.filled_at) > Date.parse(a.filled_at) ? b : a,
  );
  const day = formatDate(latest.filled_at);
  return recent
    .filter((f) => formatDate(f.filled_at) === day)
    .sort((a, b) => Date.parse(a.filled_at) - Date.parse(b.filled_at));
}

/** A second-source price check's result in words (roadmap 23.6). */
export function priceCheckWords(check: { status: string; held: readonly string[] }): {
  text: string;
  tone: 'default' | 'warn' | 'halt';
} {
  switch (check.status) {
    case 'clean':
      return { text: t('Prices agree with a second source.'), tone: 'default' };
    case 'gaps': {
      const n = check.held.length;
      return {
        text:
          n === 1
            ? t('1 ticker differs from a second source. New orders in it wait.')
            : n
              ? t('{n} tickers differ from a second source. New orders in them wait.', { n })
              : t('Some prices differ from a second source.'),
        tone: 'warn',
      };
    }
    case 'systematic':
      return { text: t('Prices differ across the board. Trading is halted.'), tone: 'halt' };
    default:
      return {
        text: t('The second source could not be read. Check the prices yourself before you trade.'),
        tone: 'warn',
      };
  }
}

const RUN_TITLE: Record<TickRun['status'], string> = {
  running: msg('Trading run going'),
  ok: msg('Trading run finished'),
  partial: msg('Trading run finished with problems'),
  error: msg('Trading run failed'),
};

const HALT_TITLE: Record<HaltView['kind'], string> = {
  kill: msg('Trading stopped'),
  day_loss: msg('Daily loss limit'),
  month_loss: msg('Monthly loss breaker'),
  week_loss: msg('Weekly loss breaker'),
  drawdown: msg('Drawdown breaker'),
  operational: msg('Operational halt'),
  runaway: msg('Runaway order halt'),
  broker_drift: msg('Broker drift halt'),
  intraday_loss: msg('Intraday loss halt'),
};

type RowKind = 'signal' | 'run' | 'fill' | 'waiting' | 'halt' | 'check' | 'quiet' | 'now' | 'next';

/** One line of the tape, the landing tape's columns (F21). */
export interface TapeRow {
  key: string;
  kind: RowKind;
  at: number;
  /** "14:32", or "Fri 15:31" for another day. */
  time: string;
  /** The weekday, shown before the time, for a row on another day. */
  weekday: string | null;
  title: string;
  message: string;
  link: string | null;
  unread: boolean;
  tone: 'default' | 'warn' | 'halt';
  status: { status: string; label: string } | null;
  side: string | null;
  ticker: string | null;
  qty: string | null;
  price: string | null;
}

/** The fills one reading of the tape held, for the portfolio it was for. */
export interface FillReading {
  portfolio: string | null;
  ids: ReadonlySet<string>;
}

/**
 * What the live region says about fills that landed since the last reading,
 * or null (REQ-QUAL-A11Y-6). The tape itself is never a live region: a
 * refresh would read it all again. The first reading and the first one for
 * another portfolio are the baseline. `shown` is the fills the tape shows
 * (the picked watchlist), so a hidden fill is not said.
 */
export function fillNews(
  before: FillReading | null,
  after: FillReading,
  shown: readonly FillView[],
): string | null {
  if (!before || before.portfolio !== after.portfolio) return null;
  const added = new Set(newKeys(before.ids, [...after.ids]));
  const fresh = shown.filter((f) => added.has(String(f.id)));
  if (!fresh.length) return null;
  return fresh.length === 1
    ? t('New fill: {ticker}', { ticker: fresh[0].ticker })
    : t('{n} new fills', { n: fresh.length });
}

/** The weekday for a time on another day than `now`, else null. */
function weekdayOf(at: string | number, now: number): string | null {
  const iso = new Date(at).toISOString();
  return isoDay(new Date(at)) === isoDay(new Date(now)) ? null : formatWeekday(iso);
}

/**
 * Today's tape (F21): the day as one clock-ordered list, oldest first like
 * the landing page's sample tape. It reads what ran (trading runs, the
 * price check), what it decided (signals from the strategies you follow,
 * tickets waiting for you), what filled, any halt in red, then Now and the
 * next run (or that no run will fire while the scheduler is stopped).
 * Phones read it as two lines per row; from tablet the columns line up.
 */
@Component({
  selector: 'app-signals-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    TickerName,
    TranslatePipe,
    RouterLink,
    SideTag,
    LoadingState,
    EmptyState,
    ErrorState,
    StatusPill,
  ],
  template: `
    <section class="page-section" aria-labelledby="home-tape">
      <header class="section-head">
        <h2 #title id="home-tape">{{ "Today's tape" | t }}</h2>
        <span class="head-links">
          @if (unread().length) {
            <button
              type="button"
              class="btn btn-ghost btn-compact"
              [appBusy]="marking()"
              (click)="markRead()"
            >
              {{ 'Mark all read' | t }}
            </button>
          }
          <a routerLink="/notifications" class="text-link">{{ 'All signals' | t }}</a>
        </span>
      </header>
      @if (feed.error(); as err) {
        <div class="section-body">
          <app-error-state
            [title]="'Could not load signals' | t"
            [error]="err"
            (retry)="feed.reload()"
          />
        </div>
      } @else if (!feed.hasValue() || !day.settled()) {
        <!-- Waits for the schedule too, so the next run does not push the list down. -->
        <div class="section-body">
          <app-loading-state [label]="loadingLabel" [rows]="4" />
        </div>
      } @else if (rows().length === 0 && !next()) {
        <div class="section-body">
          <app-empty-state
            [title]="'No signals today' | t"
            [message]="'Signals from the strategies you follow show here after each daily run.' | t"
          >
            <a routerLink="/strategies" class="btn">{{ 'Find strategies to follow' | t }}</a>
          </app-empty-state>
        </div>
      } @else {
        <ol class="tape" [attr.aria-label]="'Today, in time order' | t">
          @for (r of tape(); track r.key) {
            <li
              class="row"
              [attr.data-kind]="r.kind"
              [attr.data-tone]="r.tone"
              [class.unread]="r.unread"
              [class.next]="r.kind === 'next'"
              [class.no-time]="!r.time"
            >
              <span class="time num">
                @if (r.weekday) {
                  <span class="weekday">{{ r.weekday }}</span>
                }
                {{ r.time }}</span
              >
              <span class="event">
                @if (r.unread) {
                  <span class="visually-hidden">{{ 'New.' | t }}</span>
                }
                @if (r.link; as href) {
                  <a [routerLink]="tree(href)" class="title">{{ r.title }}</a>
                } @else {
                  <span class="title">{{ r.title }}</span>
                }
                @if (r.status; as st) {
                  <app-status-pill class="status" [status]="st.status" [label]="st.label" />
                }
              </span>
              <span class="instr">
                @if (r.side) {
                  <app-side-tag [side]="r.side" />
                }
                @if (r.ticker) {
                  <span class="ticker-tag">{{ r.ticker }}</span>
                  <app-ticker-name [ticker]="r.ticker" inline />
                }
              </span>
              <span class="figs">
                @if (r.qty) {
                  <span class="num">{{ r.qty }}</span>
                  <span class="at">{{ 'at' | t }}</span>
                  <span class="num">{{ r.price }}</span>
                }
              </span>
              <span class="detail">{{ r.message }}</span>
            </li>
          }
          @if (signals().length > shownLimit) {
            <li class="row more">
              <span class="time"></span>
              <a routerLink="/notifications" class="title">{{
                'See all {n} in Notifications' | t: { n: signals().length }
              }}</a>
            </li>
          }
        </ol>
      }
    </section>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
      min-width: 0;
    }
    .head-links {
      display: inline-flex;
      align-items: center;
      gap: var(--space-3);
    }
    /* The landing tape's rows (F21): two lines per row on phones, columns from tablet. */
    .tape {
      --cols: 5.5rem minmax(9rem, 14rem) 9rem 8rem minmax(0, 1fr);
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .row {
      position: relative;
      display: grid;
      grid-template-columns: auto minmax(0, 1fr) auto;
      grid-template-areas:
        'time event instr'
        'detail detail figs';
      align-items: center;
      gap: 2px var(--space-3);
      min-height: var(--row-h);
      padding: 10px 0;
      border-bottom: 1px solid var(--rule);
      font-size: var(--text-md);

      @include bp.from-tablet {
        grid-template-columns: var(--cols);
        grid-template-areas: 'time event instr figs detail';
        padding-block: 6px;
      }
    }
    .time {
      grid-area: time;
      color: var(--muted);
      font-size: var(--text-sm);
      white-space: nowrap;
    }
    /* Phones: a row with no time starts at the edge. */
    @include bp.phone {
      .row.no-time {
        grid-template-areas:
          'event event instr'
          'detail detail figs';
      }
      .row.no-time .time {
        display: none;
      }
    }
    .weekday {
      margin-right: 4px;
    }
    .event {
      grid-area: event;
      display: inline-flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-1) var(--space-2);
      min-width: 0;
    }
    .title {
      font-weight: var(--weight-semibold);
      overflow-wrap: anywhere;
    }
    a.title {
      color: var(--ink);
      text-decoration: none;
    }
    /* The whole row is the link's target, 44px tall at least (FR-23). */
    a.title::after {
      content: '';
      position: absolute;
      inset: 0;
    }
    a.title:hover,
    a.title:focus-visible {
      text-decoration: underline;
    }
    .instr {
      grid-area: instr;
      display: inline-flex;
      align-items: center;
      justify-content: flex-end;
      gap: 6px;

      @include bp.from-tablet {
        justify-content: flex-start;
      }
    }
    .instr:empty,
    .figs:empty,
    .detail:empty {
      display: none;

      @include bp.from-tablet {
        display: block;
      }
    }
    .figs {
      grid-area: figs;
      display: inline-flex;
      gap: 6px;
      justify-content: flex-end;
    }
    .at {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .detail {
      grid-area: detail;
      min-width: 0;
      color: var(--ink-2);
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    /* A new signal: an accent dot before its time. */
    .row.unread .time::before {
      content: '';
      display: inline-block;
      width: 6px;
      height: 6px;
      margin-right: var(--space-1);
      border-radius: 50%;
      background: var(--accent);
      vertical-align: middle;
    }
    /* Waiting for you and a price check gap: orange words, never brass. */
    .row[data-tone='warn'] .title {
      color: var(--warn);
    }
    /* A halt: the one red band on the tape, as on the landing page. */
    .row[data-tone='halt'] {
      border-bottom-color: var(--halt-band);
      background: var(--halt-band);

      .time,
      .detail {
        color: var(--on-halt);
      }
      .title,
      a.title {
        color: var(--on-halt);
      }
    }
    /* Now: a 2px accent rule across the tape, the time in accent. */
    .row[data-kind='now'] {
      min-height: 0;
      padding-block: var(--space-1);
      border-bottom: 2px solid var(--accent);

      .time,
      .title {
        color: var(--accent);
      }
    }
    /* The next run waits below Now, in muted ink. */
    .row.next .title {
      color: var(--accent);
    }
    .row.next[data-tone='warn'] .title {
      color: var(--warn);
    }
    .row.more {
      grid-template-areas: 'time event';
      border-bottom: 0;

      .title {
        grid-area: event;
        color: var(--accent);
        font-weight: var(--weight-medium);
      }
    }
  `,
})
export class SignalsCard {
  private readonly api = inject(NotificationsService);
  private readonly ticksApi = inject(TicksService);
  protected readonly day = inject(TradingDayService);
  /** The countdown counts on the server's clock (REQ-UX-RESIL-10). */
  private readonly clock = inject(ServerClockService);
  private readonly router = inject(Router);
  /** Parsed: as plain text the router would escape a `?` or `#` in a link. */
  protected readonly tree = (link: string) => this.router.parseUrl(link);
  private readonly watch = inject(WatchlistContextService);
  private readonly counter = inject(NotificationFeedService);
  private readonly halts = inject(HaltStateService);
  private readonly health = inject(HealthService);
  private readonly session = inject(SessionService);
  /** Fills and waiting tickets come from Today's store; on its own the tape shows neither. */
  private readonly store = inject(HomeStore, { optional: true });

  protected readonly feed = resource({ loader: () => this.api.feed({ limit: FEED_LIMIT }) });
  /**
   * Runs are the second half of the story; if they fail, signals still show.
   * On Today the store reads them once for the tape and the standfirst.
   */
  private readonly ownTicks = resource({
    params: () => (this.store ? undefined : { done: this.ticksApi.finished() }),
    loader: async () => {
      try {
        return (await this.ticksApi.list({ limit: TICKS_LIMIT })).items;
      } catch {
        return [];
      }
    },
  });
  /** The newest second-source price check; without it the tape just leaves it out. */
  protected readonly priceCheck = resource({
    params: () => (this.session.canRead() ? {} : undefined),
    loader: async () => {
      try {
        return await this.health.priceCheck();
      } catch {
        return null;
      }
    },
  });

  protected readonly ticks = this.store?.runs ?? this.ownTicks;

  constructor() {
    this.store?.need('fills', 'waiting', 'runs');
    // The countdown shows seconds only in its last hour, so the clock ticks
    // every second then and on the next minute before that: no needless redraws.
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = () => {
      const now = this.clock.now();
      this.now.set(now);
      timer = setTimeout(tick, nextTickDelay(nextTradingRun(this.day.jobs(), now), now));
    };
    const start = this.clock.now();
    timer = setTimeout(tick, nextTickDelay(nextTradingRun(this.day.jobs(), start), start));
    inject(DestroyRef).onDestroy(() => clearTimeout(timer));

    // New fills are said once through the shell's live region.
    const live = inject(LiveRegion);
    const picked = inject(PortfolioContextService);
    let last: FillReading | null = null;
    effect(() => {
      const fills = this.store?.fills;
      if (!fills || fills.status() !== 'resolved') return;
      const all = fills.value() ?? [];
      const reading = {
        portfolio: picked.selectedId(),
        ids: new Set(all.map((f) => String(f.id))),
      };
      const shown = all.filter((f) => this.watch.keeps(f.ticker));
      const text = fillNews(last, reading, shown);
      last = reading;
      if (text) untracked(() => live.say(text));
    });
  }

  /** Fresh through the session: every minute, and when a trading run starts (UX-12). */
  protected readonly auto = autoRefresh(
    () => [this.feed, this.ticks, ...(this.store ? [this.store.fills] : [])],
    { triggers: [this.day.runsPassed] },
  );

  private readonly now = signal(this.clock.now());

  /** Today's signals, narrowed to the picked watchlist (if any). */
  protected readonly signals = computed(() => {
    if (!this.feed.hasValue()) return [];
    const tickers = this.watch.tickers();
    return todaysSignals(this.feed.value().items).filter((s) => {
      const ticker = signalTicker(s.title);
      return !tickers || !ticker || tickers.has(ticker);
    });
  });
  protected readonly unread = computed(() => this.signals().filter((s) => !s.read_at));
  protected readonly shownLimit = SIGNALS_SHOWN;
  /** Translated by the loading state itself. */
  protected readonly loadingLabel = msg("Loading today's tape");
  protected readonly marking = signal(false);

  private row(
    key: string,
    kind: RowKind,
    at: string,
    title: string,
    rest: Partial<TapeRow> = {},
  ): TapeRow {
    const now = this.now();
    return {
      key,
      kind,
      at: Date.parse(at),
      time: formatTime(at),
      weekday: weekdayOf(at, now),
      title,
      message: '',
      link: null,
      unread: false,
      tone: 'default',
      status: null,
      side: null,
      ticker: null,
      qty: null,
      price: null,
      ...rest,
    };
  }

  /** What happened, oldest first (Now and the next run come after). */
  protected readonly rows = computed<TapeRow[]>(() => {
    const now = this.now();
    const since = now - DAY_MS;
    const out: TapeRow[] = [];

    const latest = [...this.signals()]
      .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))
      .slice(0, SIGNALS_SHOWN);
    for (const s of latest) {
      out.push(
        this.row(`s${s.id}`, 'signal', s.created_at, s.title, {
          message: s.message,
          link: appLink(s.deep_link),
          unread: !s.read_at,
          ticker: signalTicker(s.title),
        }),
      );
    }

    const today = todaysRuns(this.ticks.hasValue() ? this.ticks.value() : []);
    for (const r of today.filter(runIsOwnRow)) {
      out.push(
        this.row(`t${r.id}`, 'run', r.finished_at ?? r.started_at, t(RUN_TITLE[r.status]), {
          message: runDetail(r),
          link: `/orders/ticks/${r.id}`,
          status: RUN_WORDS[r.status],
        }),
      );
    }
    const quiet = today.filter((r) => !runIsOwnRow(r));
    if (quiet.length) {
      const at = quiet
        .map((r) => r.finished_at ?? r.started_at)
        .reduce((a, b) => (Date.parse(a) >= Date.parse(b) ? a : b));
      out.push(
        this.row('quiet-runs', 'run', at, quietRunsTitle(quiet.length), { link: '/orders/ticks' }),
      );
    }

    const fills = this.store?.fills.hasValue() ? (this.store.fills.value() ?? []) : [];
    for (const f of latestFills(fills, new Date(now)).filter((x) => this.watch.keeps(x.ticker))) {
      out.push(
        this.row(`f${f.id}`, 'fill', f.filled_at, t('Fill'), {
          link: `/orders/${f.order_client_id}`,
          side: f.side ?? null,
          ticker: f.ticker,
          qty: formatQuantity(Math.abs(f.quantity)),
          price: formatPrice(f.price, f.currency),
        }),
      );
    }

    const tickets = this.store?.tickets.hasValue() ? (this.store.tickets.value() ?? []) : [];
    for (const group of groupTickets(tickets)) {
      const n = group.tickets.length;
      out.push(
        this.row(`w${group.key}`, 'waiting', group.at, t('Waiting for you'), {
          message:
            n === 1
              ? t('1 order waits for your OK in {portfolio}.', { portfolio: group.name })
              : t('{n} orders wait for your OK in {portfolio}.', { n, portfolio: group.name }),
          link: '/orders/approvals',
          tone: 'warn',
        }),
      );
    }

    for (const h of this.halts.active()) {
      if (!h.active || Date.parse(h.tripped_at) < since) continue;
      out.push(
        this.row(`h${h.id}`, 'halt', h.tripped_at, t(HALT_TITLE[h.kind] ?? msg('Trading halted')), {
          message: h.reason,
          link: '/ops/halts',
          tone: 'halt',
        }),
      );
    }

    const check = this.priceCheck.hasValue() ? this.priceCheck.value() : null;
    if (check && Date.parse(check.checked_at) >= since) {
      const words = priceCheckWords(check);
      out.push(
        this.row(`c${check.id}`, 'check', check.checked_at, t('Price check'), {
          message: words.text,
          tone: words.tone,
        }),
      );
    }

    return out.sort((a, b) => a.at - b.at);
  });

  /** The next trading run, or the stopped scheduler that means none will fire (F5). */
  protected readonly next = computed<TapeRow | null>(() => {
    const now = this.now();
    if (this.day.schedulerStopped()) {
      return {
        ...this.row('next', 'next', new Date(now).toISOString(), t('Scheduler stopped'), {
          message: t('No trading run will fire until it starts again.'),
          link: this.session.isAdmin() ? '/ops/schedule' : null,
          tone: 'warn',
        }),
        time: '',
        weekday: null,
      };
    }
    // The run that trades, never the earliest system job (UX-08).
    const job = nextTradingRun(this.day.jobs(), now);
    if (!job?.next_run_at) return null;
    return this.row('next', 'next', job.next_run_at, t('Next: {job}', { job: jobLabel(job) }), {
      message: t('Runs in {time}', { time: countdown(Date.parse(job.next_run_at) - now) }),
    });
  });

  /** The rows, then Now, then the next run. */
  protected readonly tape = computed<TapeRow[]>(() => {
    const nowAt = new Date(this.now()).toISOString();
    const rows = [...this.rows()];
    if (rows.length === 0) {
      rows.push({
        ...this.row('quiet', 'quiet', nowAt, t('Nothing yet today'), {
          message: t('Signals, runs and fills show here as they happen.'),
        }),
        time: '',
      });
    }
    rows.push(this.row('now', 'now', nowAt, t('Now')));
    const next = this.next();
    if (next) rows.push(next);
    return rows;
  });

  private readonly moveFocus = inject(MoveFocus);
  private readonly title = viewChild<ElementRef<HTMLElement>>('title');

  protected async markRead(): Promise<void> {
    this.marking.set(true);
    try {
      // Through the feed service, so the bell's count follows (UX-32).
      await this.counter.markRead(this.unread().map((s) => s.id));
      this.feed.reload();
      // The button goes with the last unread one: the list's title takes the focus.
      this.moveFocus.to(() => this.title()?.nativeElement);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.marking.set(false);
    }
  }
}

/** Waiting tickets by portfolio and trading day, each at its first ticket's time. */
export function groupTickets(
  tickets: readonly TicketView[],
): { key: string; name: string; at: string; tickets: TicketView[] }[] {
  const groups = new Map<
    string,
    { key: string; name: string; at: string; tickets: TicketView[] }
  >();
  for (const ticket of tickets) {
    if (ticket.status !== 'awaiting_approval') continue;
    const key = `${ticket.portfolio_id}-${ticket.as_of}`;
    const group = groups.get(key) ?? {
      key,
      name: ticket.portfolio_name,
      at: ticket.created_at,
      tickets: [],
    };
    group.tickets.push(ticket);
    if (Date.parse(ticket.created_at) < Date.parse(group.at)) group.at = ticket.created_at;
    groups.set(key, group);
  }
  return [...groups.values()];
}
