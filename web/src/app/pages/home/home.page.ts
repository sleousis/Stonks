import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { RouterLink } from '@angular/router';

import { SessionService } from '../../core/auth/session.service';
import { isStaleDay, oldestDay } from '../../core/format/data-day';
import { dayChangeFrom } from '../../core/format/day-change';
import { ServerClockService } from '../../core/http/server-clock';
import { msg, t } from '../../core/i18n/translate';
import {
  activeFormat,
  formatDate,
  formatLongDay,
  formatPercent,
  formatTime,
  formatWeekday,
  wordsLocale,
  isoDay,
} from '../../core/format/format';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { nextTradingRun } from '../../core/schedule/job-labels';
import { runWord } from '../../core/schedule/run-status';
import { TradingDayService } from '../../core/schedule/trading-day.service';
import { autoRefresh } from '../../shared/auto-refresh';
import { FirstView } from '../../shared/first-view';
import { liveReads } from '../../shared/live-reads';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { BrokerSyncNote } from '../../shared/ui/broker-sync-note';
import { HaltNote } from '../../shared/ui/halt-note';
import { PageHeader } from '../../shared/ui/page-header';
import { PartialNote } from '../../shared/ui/states';
import { WatchlistContextService } from '../../core/watchlists/watchlist-context.service';
import { WatchlistFilter } from '../../shared/ui/watchlist-filter';
import { BreadthCard } from './breadth-card';
import { ExchangesSection } from './exchanges-section';
import { FirstUse } from './first-use';
import { HeadlinesSection } from './headlines-section';
import { HoldingsSection } from './holdings-section';
import { HomeStore } from './home-store';
import { IndexCharts } from './index-charts';
import { LastRunNote, type LastRunProblem } from './last-run-note';
import { MovesSection } from './moves-section';
import { PortfolioCard } from './portfolio-card';
import { runProblem } from './run-problem';
import { SetupCard } from './setup-card';
import { SignalsCard } from './signals-card';
import { StrategiesCard } from './strategies-card';
import { TotalsCard } from './totals-card';
import { RetiredHoldingsCard } from './retired-holdings-card';
import { WaitingBlock } from './waiting-block';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/** The data a standfirst is built from. */
export interface StandfirstFacts {
  /** `paper`, `live` or null without a portfolio. */
  mode: 'paper' | 'live' | null;
  /** The last session's return as a fraction, or null when none yet. */
  dayReturn: number | null;
  /** The last session by day ("Friday 4 Dec"), or null when it was today. */
  sessionDay: string | null;
  /**
   * The last trading run: "Fri 22:15" and its status word, or null when none
   * yet or when it went wrong (then `<app-last-run-note>` says it).
   */
  lastRun: { at: string; word: string } | null;
  /** "22:45" or "Mon 22:45", or null when nothing is scheduled. */
  nextRun: string | null;
  /** A run is scheduled but no scheduler is alive, so none will start (F5). */
  stopped?: boolean;
  /** A trading run not finished 15 minutes after its due time, and why (REQ-PORT-TICK-19). */
  missed?: { at: string; reason: string } | null;
  /** How fresh the held tickers' prices are (REQ-UX-TODAY-8); null without priced holdings. */
  prices?: PricesFreshness | null;
}

/** The oldest price date behind the holdings, and how many are older than the last session. */
export interface PricesFreshness {
  oldest: string;
  stale: number;
}

/**
 * The freshness of the held tickers' prices (REQ-UX-TODAY-8): the oldest
 * price date, and how many holdings are priced before the last session
 * (the server's `stale_as_of` rule, `isStaleDay`).
 */
export function pricesFreshness(
  positions: readonly { price_date?: string | null }[],
  now = new Date(),
): PricesFreshness | null {
  const days = positions.map((p) => p.price_date ?? null).filter((d): d is string => !!d);
  const oldest = oldestDay(days);
  if (!oldest) return null;
  return { oldest, stale: days.filter((d) => isStaleDay(d, now)).length };
}

/** The freshness sentence: the price date, or a warning when some are old. */
function pricesSentence(p: PricesFreshness): string {
  const date = formatDate(p.oldest);
  if (p.stale === 0) return t('Prices of your holdings are from {date}.', { date });
  return p.stale === 1
    ? t('Warning: 1 holding has a price older than the last session, from {date}.', { date })
    : t('Warning: {n} holdings have prices older than the last session, the oldest from {date}.', {
        n: p.stale,
        date,
      });
}

/** Why a trading run is missed, as the end of a sentence. */
const MISSED_REASONS: Record<string, string> = {
  'did not run': msg('it did not start'),
  'still running': msg('it is still running'),
  failed: msg('it failed'),
};

/**
 * The sentences under the title, built from data (flow 1): how the
 * portfolio moved in its last session, named by day; the last trading
 * run's time and word; and the next trading run, or that it does not start
 * while the scheduler is stopped. Everyone reads the stopped scheduler
 * here: the rail's chip is for admins only.
 */
export function standfirst(f: StandfirstFacts): string {
  const parts: string[] = [];
  if (f.mode) {
    const live = f.mode === 'live';
    let moved: string;
    if (f.dayReturn == null) {
      moved = '';
    } else if (f.dayReturn === 0) {
      moved = t('was flat');
    } else {
      const pct = formatPercent(Math.abs(f.dayReturn), { digits: 2 });
      moved = f.dayReturn > 0 ? t('rose {pct}', { pct }) : t('fell {pct}', { pct });
    }
    if (!moved) {
      parts.push(
        live
          ? t('Your live portfolio has not moved yet.')
          : t('Your paper portfolio has not moved yet.'),
      );
    } else if (f.sessionDay) {
      const values = { day: f.sessionDay, moved };
      parts.push(
        live
          ? t('On {day} your live portfolio {moved}.', values)
          : t('On {day} your paper portfolio {moved}.', values),
      );
    } else {
      parts.push(
        live
          ? t('Your live portfolio {moved} today.', { moved })
          : t('Your paper portfolio {moved} today.', { moved }),
      );
    }
  } else {
    parts.push(t('What your strategies signalled, and what runs next.'));
  }
  if (f.prices) parts.push(pricesSentence(f.prices));
  if (f.missed) {
    const reason = t(MISSED_REASONS[f.missed.reason] ?? msg('it did not finish'));
    parts.push(
      t('The trading run due {at} has not finished: {reason}.', { at: f.missed.at, reason }),
    );
  }
  if (f.lastRun) {
    parts.push(t('Last trading run {at}: {word}.', { at: f.lastRun.at, word: t(f.lastRun.word) }));
  }
  if (f.stopped) {
    parts.push(
      f.nextRun
        ? t('Next trading run {at} does not start until an admin restarts the scheduler.', {
            at: f.nextRun,
          })
        : t('No trading run starts until an admin restarts the scheduler.'),
    );
  } else if (f.nextRun) {
    parts.push(t('Next trading run {at}.', { at: f.nextRun }));
  }
  return parts.join(' ');
}

/**
 * The last session by day, "Friday 4 Dec", or null when it is today in the
 * reader's zone. `day` is the P&L row's date (YYYY-MM-DD).
 */
export function sessionDayName(day: string | null | undefined, now = new Date()): string | null {
  if (!day) return null;
  const { timeZone } = activeFormat();
  if (day === new Intl.DateTimeFormat('en-CA', { timeZone }).format(now)) return null;
  const at = Date.parse(`${day}T00:00:00Z`);
  if (!Number.isFinite(at)) return null;
  return new Intl.DateTimeFormat(wordsLocale(), {
    weekday: 'long',
    day: 'numeric',
    month: 'short',
    timeZone: 'UTC',
  }).format(at);
}

/** The missed trading run as the standfirst names it, or null. */
function missedRun(
  missed: { due_at: string; reason: string } | null,
  now: number,
): { at: string; reason: string } | null {
  return missed ? { at: runTime(missed.due_at, now), reason: missed.reason } : null;
}

/** "22:15" today, else "Fri 22:15". */
function runTime(at: string, now: number): string {
  const time = formatTime(at);
  return isoDay(new Date(at)) === isoDay(new Date(now)) ? time : `${formatWeekday(at)} ${time}`;
}

/** Prices and headlines arrive with the data updates, so Today asks again now and then. */
const MARKETS_REFRESH_MS = 5 * 60_000;

/**
 * Today, the trader's home (docs/ui.md, "Today", F21; ux-ease flow 1):
 * "Today" with a data-built standfirst (last session, last and next trading
 * run), then Waiting for you first whenever orders wait, the setup band
 * while first-run steps are left (one line under the portfolio once there
 * is a portfolio and a follow), the overview (the value as the one big figure, its curve and the facts with
 * your paper days), Waiting for you while tickets wait (F1). Then what
 * moved in what you hold and watch, and the day as one clock-ordered tape:
 * price check, signals, runs, waiting tickets, fills, halts, Now and the
 * next run. Beside them stand the markets: the exchanges you use, a few
 * index charts, the headlines and the market's breadth. The holdings and
 * the strategies I follow come last. Someone with nothing yet sees their
 * next step instead of empty cards, then the markets. Admins get the totals
 * across traders under their own portfolio (M3). Phones read the same order
 * (F38). The markets parts load once the page is idle, from the answer the
 * first screen already brought.
 */
@Component({
  selector: 'app-home-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  providers: [HomeStore],
  imports: [
    FirstView,
    GuardedSection,
    TranslatePipe,
    RouterLink,
    PageHeader,
    HaltNote,
    PartialNote,
    LastRunNote,
    FirstUse,
    WaitingBlock,
    RetiredHoldingsCard,
    PortfolioCard,
    HoldingsSection,
    TotalsCard,
    SignalsCard,
    StrategiesCard,
    SetupCard,
    WatchlistFilter,
    BreadthCard,
    BrokerSyncNote,
    MovesSection,
    ExchangesSection,
    IndexCharts,
    HeadlinesSection,
  ],
  template: `
    <app-page-header
      [title]="'Today' | t"
      [description]="first.ready() ? dateLine() : today()"
      [phoneLines]="4"
    >
      <app-last-run-note [run]="lastRunProblem()" />
      @if (first.ready() && !store.firstUse()) {
        <app-watchlist-filter actions class="show" ariaLabel="Show fills and signals for" />
      }
    </app-page-header>

    <!-- What waits, the setup line and the portfolio come in one go, so nothing
         that is read already moves down (REQ-UX-PAGE-8). -->
    <app-first-view
      #first
      [label]="'Loading Today' | t"
      [reads]="opening"
      [pending]="!day.settled()"
    >
      <app-halt-note />

      <app-broker-sync-note [sync]="ctx.current()?.broker_sync" (synced)="syncedBroker()" />

      @if (session.canRead()) {
        <app-partial-note
          class="partial"
          [missing]="missing()"
          [total]="store.askedFor()"
          canRetry
          (retry)="store.retryMissing()"
        />
      }

      <app-waiting-block *appSection class="waiting" />

      <app-retired-holdings-card *appSection class="retired" />

      @if (!store.firstUse()) {
        <app-setup-card class="setup" />
      }

      @if (session.status() === 'open') {
        <p class="banner callout" data-tone="info">
          {{
            'You are not signed in. Reads work on this machine, but your portfolio and strategies need you to'
              | t
          }}
          <a routerLink="/login">{{ 'sign in' | t }}</a>.
        </p>
      }

      @if (store.firstUse()) {
        <app-first-use />
        @defer (on idle) {
          <div class="start" [class.with-moves]="followsNames()">
            <!-- No portfolio yet, but a watchlist: its moves are theirs already. -->
            @if (followsNames()) {
              <app-moves-section class="moves" *appSection />
            }
            <app-exchanges-section class="exchanges" *appSection />
            <app-index-charts class="indices" *appSection />
            <app-headlines-section class="news" lead *appSection />
          </div>
        } @placeholder {
          <div class="start-space" aria-hidden="true"></div>
        }
      } @else {
        <div class="today">
          <app-portfolio-card *appSection />
          <app-setup-card place="line" class="setup-line" />
          @if (session.isAdmin()) {
            <app-totals-card *appSection />
          }
          <div class="day">
            @defer (on idle) {
              <app-moves-section class="moves" *appSection />
            } @placeholder {
              <div class="moves moves-space" aria-hidden="true"></div>
            }
            <app-signals-card class="tape" *appSection />
            <!-- The markets around it. Nothing trades on it: late to load. -->
            <div class="section-stack side">
              @defer (on idle) {
                <app-exchanges-section *appSection />
                <app-index-charts *appSection />
                <app-headlines-section *appSection />
                <app-breadth-card *appSection />
              } @placeholder {
                <div class="side-space" aria-hidden="true"></div>
              }
            </div>
            <div class="section-stack own">
              <app-holdings-section *appSection />
              <app-strategies-card *appSection />
            </div>
          </div>
        </div>
      }
    </app-first-view>
  `,
  styles: `
    @use 'breakpoints' as bp;

    .today {
      display: grid;
      grid-template-columns: minmax(0, 1fr);
      gap: var(--space-6);
      min-width: 0;
    }
    /* The folded setup line sits close under the portfolio. */
    .today > .setup-line:empty {
      display: none;
    }
    .today > .setup-line {
      margin-top: calc(-1 * var(--space-4));
    }
    .day {
      margin-top: var(--space-4);
    }
    .start,
    .start-space {
      margin-top: var(--section-gap);
    }
    /* One column up to 1280 px, as the tape needs its width. From there what
       is yours stands on the left and the markets beside it. The last row
       takes up the difference, so no gap opens inside either column. */
    .day,
    .start {
      display: grid;
      grid-template-columns: minmax(0, 1fr);
      gap: var(--section-gap) var(--column-gap);
      align-items: start;
    }
    /* Between a phone and that width the markets stand two by two. */
    @include bp.from-tablet {
      @include bp.below-wide {
        .side {
          grid-template-columns: repeat(2, minmax(0, 1fr));
          gap: var(--section-gap) var(--space-7);
          align-items: start;
        }
      }
    }
    @include bp.from-wide {
      .day {
        grid-template: 'moves side' auto 'tape side' auto 'own side' 1fr / minmax(0, 1fr) 380px;
      }
      .moves {
        grid-area: moves;
      }
      .tape {
        grid-area: tape;
      }
      .side {
        grid-area: side;
      }
      .own {
        grid-area: own;
      }
    }
    @include bp.from-desktop {
      .start {
        grid-template: 'indices exchanges' auto 'news exchanges' 1fr / minmax(0, 1fr) 380px;
      }
      .start.with-moves {
        grid-template-areas:
          'moves exchanges'
          'indices exchanges'
          'news exchanges';
        grid-template-rows: auto auto 1fr;
      }
      .start > .moves {
        grid-area: moves;
      }
      .exchanges {
        grid-area: exchanges;
      }
      .indices {
        grid-area: indices;
      }
      .news {
        grid-area: news;
      }
    }
    /* Room for the late parts, so what is under them does not jump far. */
    .moves-space,
    .start-space {
      min-height: 26rem;
    }
    .side-space {
      min-height: 60rem;
    }
    .waiting:not(:empty),
    .retired:not(:empty),
    .setup:not(:empty),
    .partial:not(:empty),
    .banner {
      display: block;
      margin-bottom: var(--space-7);

      @include bp.phone {
        margin-bottom: var(--space-6);
      }
    }
    /* Phones: the Show picker sits under the standfirst at full width. */
    @include bp.phone {
      .show {
        display: block;
        width: 100%;
      }
    }
  `,
})
export class HomePage {
  protected readonly session = inject(SessionService);
  protected readonly store = inject(HomeStore);
  protected readonly ctx = inject(PortfolioContextService);
  protected readonly day = inject(TradingDayService);
  private readonly watchlists = inject(WatchlistContextService);
  /** Which run is next is read on the server's clock (REQ-UX-RESIL-10). */
  private readonly clock = inject(ServerClockService);

  constructor() {
    this.store.need('portfolio', 'follows', 'runs', 'waiting');
    // A follow changed elsewhere shows within seconds (REQ-QUAL-LIFT-5).
    liveReads('follows', () => [this.store.subs]);
    // Its sections load later, but the answer comes with the first screen.
    this.store.need('markets');
    // The filter in the header stands on them, and it comes with the first view.
    if (this.session.signedIn()) void this.watchlists.load();
  }

  /** What stands above the day, and what the standfirst says. */
  protected readonly opening = [
    { status: this.watchlists.state },
    this.store.portfolio,
    this.store.pnl,
    this.store.subs,
    this.store.runs,
    this.store.tickets,
    this.store.suggested,
    this.store.guide,
  ];

  /** The strategy switches stay fresh too (UX-12). */
  protected readonly strategiesAuto = autoRefresh(() => [this.store.subs], {
    triggers: [this.day.runsPassed],
  });

  /** Someone without a portfolio can still watch names. */
  protected readonly followsNames = computed(() => {
    const markets = this.store.markets;
    return markets.hasValue() && markets.value().held + markets.value().watched > 0;
  });

  /** New closes and headlines arrive with the data updates, and after a trading run. */
  protected readonly marketsAuto = autoRefresh(() => [this.store.markets], {
    everyMs: MARKETS_REFRESH_MS,
    triggers: [this.day.runsPassed],
  });

  protected syncedBroker(): void {
    void this.ctx.load(true);
  }

  private readonly lastRun = computed(() => {
    const runs = this.store.runs.hasValue() ? this.store.runs.value() : [];
    return runs.reduce<(typeof runs)[number] | null>(
      (a, r) => (!a || Date.parse(r.started_at) > Date.parse(a.started_at) ? r : a),
      null,
    );
  });
  /** The last run when it failed or was only partly done (REQ-UX-TODAY-11). */
  protected readonly lastRunProblem = computed<LastRunProblem | null>(() => {
    const run = this.lastRun();
    const reason = run && runProblem(run);
    if (!run || !reason) return null;
    return {
      id: run.id,
      at: runTime(run.started_at, this.clock.now()),
      word: runWord(run.status),
      reason,
    };
  });
  /** The parts of Today that did not load, in the reader's language. */
  protected readonly missing = computed(() => this.store.missing().map((name) => t(name)));

  protected readonly standfirst = computed(() => {
    const book = this.store.portfolio.hasValue() ? this.store.portfolio.value() : null;
    const series = this.store.pnl.hasValue() ? this.store.pnl.value() : null;
    const change = dayChangeFrom(series?.day_change, series?.rows.at(-1) ?? null);
    const now = this.clock.now();
    const job = nextTradingRun(this.day.jobs(), now);
    const last = this.lastRunProblem() ? null : this.lastRun();
    return standfirst({
      mode: book ? (this.ctx.current()?.trading ?? 'paper') : null,
      dayReturn: change?.pct ?? null,
      sessionDay: sessionDayName(change?.day, new Date(now)),
      lastRun: last ? { at: runTime(last.started_at, now), word: runWord(last.status) } : null,
      nextRun: job?.next_run_at ? runTime(job.next_run_at, now) : null,
      stopped: this.day.schedulerStopped(),
      missed: missedRun(this.day.missedRun(), now),
      prices: book ? pricesFreshness(book.positions, new Date(now)) : null,
    });
  });

  /** "Monday 12 October" in the trader's locale, then the standfirst (the H1 says Today, F110). */
  protected readonly dateLine = computed(() => `${this.today()} ${this.standfirst()}`);
  protected readonly today = computed(() => `${formatLongDay(new Date())}.`);
}
