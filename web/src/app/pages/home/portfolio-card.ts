import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import {
  formatDate,
  formatMoney,
  formatNumber,
  formatPercent,
  splitMoney,
  toneClass,
} from '../../core/format/format';
import {
  dayChangeFrom,
  dayChangeMoney,
  dayChangePercent,
  sessionPhrase,
} from '../../core/format/day-change';
import { SessionService } from '../../core/auth/session.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { firstRunText } from '../../core/schedule/first-run';
import { TradingDayService } from '../../core/schedule/trading-day.service';
import { baseCurrencyLine } from '../../shared/base-currency';
import { autoRefresh } from '../../shared/auto-refresh';
import { BrandMark } from '../../shared/ui/brand-mark';
import { STALE_RATE, StaleNote } from '../../shared/ui/figure-notes';
import { FlapFigure } from '../../shared/ui/flap-figure';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { NoBook } from '../../shared/ui/no-book';
import { isReadOnly } from '../../shared/ui/portfolio-picker';
import { type SegmentOption, Segmented } from '../../shared/ui/segmented';
import { AsOf, EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { type EquityPoint, EquityArea } from '../../shared/chart/equity-area';
import { HomeStore } from './home-store';
import { msg, t } from '../../core/i18n/translate';
import { returnFigure } from '../../shared/returns';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

const DAY_MS = 86_400_000;
/** The meter draws one tick per paper day up to this many. */
const METER_MAX_TICKS = 30;

export type Range = '1W' | '1M' | '3M' | '1Y' | 'All';
const RANGE_DAYS: Record<Range, number | null> = {
  '1W': 7,
  '1M': 30,
  '3M': 91,
  '1Y': 365,
  All: null,
};

/** Moved to core/format/day-change.ts so every page names the day alike (M2). */
export { sessionLabel } from '../../core/format/day-change';

/** How many days back the first screen's rows reach (`view=overview`). */
const OVERVIEW_DAYS = 93;

/** The rows within `range` of the last day. */
export function inRange<T extends { day: string }>(rows: readonly T[], range: Range): T[] {
  const days = RANGE_DAYS[range];
  if (days === null || rows.length === 0) return [...rows];
  const from = Date.parse(rows.at(-1)!.day) - days * DAY_MS;
  return rows.filter((r) => Date.parse(r.day) >= from);
}

export { splitMoney } from '../../core/format/format';

/**
 * My portfolio, the overview at the top of Today: the value as the one big
 * figure, the last session's change, the value curve with a range picker,
 * and beside it the facts (cash, invested, open orders, worst drop) and the
 * paper-days meter. Live portfolios draw the figure and curve in brass.
 */
@Component({
  selector: 'app-portfolio-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TranslatePipe,
    RouterLink,
    BrandMark,
    FlapFigure,
    ModeStamp,
    NoBook,
    EmptyState,
    LoadingState,
    ErrorState,
    Segmented,
    EquityArea,
    AsOf,
    StaleNote,
  ],
  template: `
    <section class="overview" aria-labelledby="home-portfolio">
      <div class="main">
        <header class="head">
          <h2 id="home-portfolio">{{ 'My portfolio' | t }}</h2>
          @if (mode(); as m) {
            <app-mode-stamp [live]="m === 'live'" [stage]="stage()" [readOnly]="readOnly()" />
          }
          @if (hasBook()) {
            <a routerLink="/insights" class="text-link details">{{ 'Details' | t }}</a>
          }
        </header>
        @if (store.portfolio.error(); as err) {
          <app-error-state
            [title]="'Could not load your portfolio' | t"
            [error]="err"
            (retry)="store.portfolio.reload()"
          />
        } @else if (!store.portfolio.hasValue()) {
          <app-loading-state [label]="'Loading your portfolio' | t" [rows]="4" />
        } @else if (store.portfolio.value() === null) {
          @if (viewer()) {
            <!-- Read only: viewers hold paper.manage (open sign-up), so this is
                 a credential without the paper scope. -->
            <app-empty-state
              [title]="'No portfolio' | t"
              [message]="
                'As a viewer you can read every page, but you do not hold a portfolio.' | t
              "
            />
          } @else {
            <app-no-book
              [message]="
                'You get signals from the strategies you follow. A paper portfolio lets them trade for you with pretend money.'
                  | t
              "
            />
          }
        } @else {
          <p class="headline-figure value" [class.brass]="live()">
            <app-flap-figure
              [value]="figure()[0]"
              [minor]="figure()[1]"
              [label]="'Value {value}' | t: { value: figure()[0] + figure()[1] }"
            />
          </p>
          @if (baseLine(); as line) {
            <p class="base">{{ line }}</p>
          }
          @if (store.portfolio.value()?.fx_stale_day; as old) {
            <app-stale-note [day]="old" [text]="staleRate | t" />
          }
          <p class="change">
            @if (dayChange(); as c) {
              <span class="pill num" [attr.data-tone]="dayTone()">{{ c }}</span>
              @if (dayReturn(); as r) {
                <span class="num" [class]="dayTone()">{{ r }}</span>
              }
              <span class="when">{{ dayPhrase() }}</span>
            } @else if (noPnl()) {
              <!-- REQ-PORT-PNL-17: nothing measured yet, so no zero figures. -->
              <span class="when no-pnl"
                ><strong>{{ 'No P&L yet' | t }}</strong
                >. {{ firstRun() }}</span
              >
            } @else {
              <span class="when">{{ 'No change yet' | t }}</span>
            }
          </p>
          <!-- REQ-UX-RESIL-6: the value reads the latest prices, the change the last
               saved day, so each states its own date when they differ. -->
          <app-as-of class="as-of" [day]="valueDay()" [stale]="valueStale()" />
          @if (changeDay(); as day) {
            <app-as-of class="as-of" [day]="day" [stale]="true" [why]="changeWhy()" />
          }
          @if (returnsLine(); as line) {
            <p class="returns">{{ line }}</p>
          }
          @if (longRange() || curve().length > 1) {
            <div class="curve">
              <app-segmented
                class="range"
                label="Range"
                emphasis="strong"
                [options]="ranges"
                [(value)]="range"
              />
              @if (!longRange() || store.pnlHistory.hasValue()) {
                <app-equity-area [points]="curve()" [live]="live()" [summary]="curveSummary()" />
              } @else {
                <div class="curve-wait">
                  @if (store.pnlHistory.error(); as err) {
                    <app-error-state
                      [title]="'Could not load the older days' | t"
                      [error]="err"
                      (retry)="store.pnlHistory.reload()"
                    />
                  } @else {
                    <app-loading-state [label]="'Loading the older days' | t" [rows]="3" />
                  }
                </div>
              }
            </div>
          } @else {
            <!-- Holds the curve's place so the page does not jump when the second day lands. -->
            <div class="curve-empty">
              <app-brand-mark mode="line" [size]="24" />
              <p class="hint">
                {{ 'The value curve starts once the portfolio has two days of history.' | t }}
              </p>
            </div>
          }
        }
      </div>

      @if (hasBook()) {
        <aside class="facts" [attr.aria-label]="'Portfolio facts' | t">
          <dl class="fact-list">
            <div>
              <dt>{{ 'Cash' | t }}</dt>
              <dd>{{ cash() }}</dd>
            </div>
            @if (!noPnl()) {
              <div>
                <dt>{{ 'Invested' | t }}</dt>
                <dd>{{ invested() }}</dd>
              </div>
            }
            @if (!noPnl() || store.openOrders()) {
              <div>
                <dt>{{ 'Open orders' | t }}</dt>
                <dd>{{ openOrders() }}</dd>
              </div>
            }
            @if (!noPnl()) {
              <div>
                <dt>{{ 'Worst drop' | t }}</dt>
                <dd [class.loss]="worstDropValue() < 0">{{ worstDrop() }}</dd>
              </div>
            }
          </dl>
          @if (meter(); as m) {
            <div class="meter">
              <!-- The one place Today says it (F41), in the vocabulary's words (F102). -->
              <p class="meter-head">
                <span>{{ 'Your paper days' | t }}</span>
                <span class="num-text">{{
                  '{count} of {total}' | t: { count: m.done, total: m.required }
                }}</span>
              </p>
              @if (m.ticks.length) {
                <ol class="ticks" aria-hidden="true">
                  @for (t of m.ticks; track $index) {
                    <li [class.on]="t"></li>
                  }
                </ol>
              }
              <p class="meter-text">
                {{ m.text }}
                <a class="text-link" routerLink="/going-live">{{ 'Going live' | t }}</a>
              </p>
            </div>
          }
        </aside>
      }
    </section>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
      min-width: 0;
    }
    /* The figure and curve, with a 320px facts column from desktop. */
    .overview {
      display: grid;
      gap: var(--space-6) var(--column-gap);
      grid-template-columns: minmax(0, 1fr);

      @include bp.from-desktop {
        grid-template-columns: minmax(0, 1fr) 320px;
      }
    }
    .main {
      min-width: 0;
    }
    .head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-3);
      min-height: var(--touch-min);
    }
    h2 {
      font-size: var(--text-lead);
      font-weight: var(--weight-semibold);
    }
    .details {
      margin-left: auto;
      font-size: var(--text-md);
    }
    .value {
      margin-top: var(--space-1);

      @include bp.phone {
        font-size: var(--text-figure-fluid);
      }
    }
    .base,
    .hint {
      margin-top: var(--space-1);
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .change {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-3);
      margin-top: var(--space-3);
      font-size: var(--text-md);
    }
    .pill {
      padding: 2px var(--space-2);
      border-radius: var(--r-pill);
      background: var(--sunk);
      font-weight: var(--weight-semibold);
    }
    .pill[data-tone='gain'] {
      background: var(--up-soft);
      color: var(--up);
    }
    .pill[data-tone='loss'] {
      background: var(--down-soft);
      color: var(--down);
    }
    .as-of {
      margin-top: var(--space-1);
    }
    .when,
    .returns {
      color: var(--ink-2);
    }
    .returns {
      margin-top: var(--space-1);
      font-size: var(--text-sm);
    }
    .curve {
      display: grid;
      margin-top: var(--space-4);
    }
    /* The curve's footprint as an empty plot: the chart's quarter rules, the mark and why. */
    .curve-empty {
      display: grid;
      place-content: center;
      justify-items: center;
      gap: var(--space-2);
      height: 236px;
      margin-top: var(--space-4);
      border-bottom: 1px solid var(--rule-control);
      background: repeating-linear-gradient(
        to top,
        transparent 0 calc(25% - 1px),
        var(--rule) calc(25% - 1px) 25%
      );
      color: var(--muted);
      text-align: center;

      @include bp.phone {
        height: 176px;
      }
    }
    .curve-empty > * {
      padding: 0 var(--space-2);
      background: var(--bg);
    }
    .curve-empty .hint {
      max-width: 36ch;
      margin: 0;
    }
    /* The chart's own height, so the facts stay put while older days load. */
    .curve-wait {
      min-height: 244px;

      @include bp.phone {
        min-height: 184px;
      }
    }
    .range {
      justify-self: end;
      margin-bottom: var(--space-3);

      @include bp.phone {
        justify-self: stretch;
      }
    }
    /* Facts: rows on hairlines, then the paper-days meter. */
    .facts {
      display: grid;
      align-content: start;
      gap: var(--space-5);
      min-width: 0;

      @include bp.from-desktop {
        padding-top: var(--touch-min);
      }
    }
    .meter {
      display: grid;
      gap: var(--space-2);
      padding-top: var(--space-4);
      border-top: 1px solid var(--rule);
    }
    .meter-head {
      display: flex;
      justify-content: space-between;
      font-weight: var(--weight-semibold);
    }
    .ticks {
      display: flex;
      gap: 3px;
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .ticks li {
      flex: 1 1 0;
      max-width: 10px;
      height: 14px;
      border-radius: 2px;
      background: var(--rule);
    }
    .ticks li.on {
      background: var(--accent);
    }
    .meter-text {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
  `,
})
export class PortfolioCard {
  protected readonly store = inject(HomeStore);
  /** Viewers see everything and change nothing: no portfolio to open (flow 1). */
  private readonly session = inject(SessionService);
  /** Read only: no portfolio to open (a viewer token without the paper scope). */
  protected readonly viewer = computed(
    () => this.session.role() !== null && !this.session.can('paper.manage'),
  );
  private readonly portfolioCtx = inject(PortfolioContextService);
  private readonly tradingDay = inject(TradingDayService);

  constructor() {
    this.store.need('portfolio', 'orders', 'follows');
  }

  /** The value moves during the session: every minute, and when a trading run starts (UX-12). */
  protected readonly auto = autoRefresh(
    () => [
      this.store.portfolio,
      this.store.pnl,
      this.store.orders,
      ...(this.longRange() ? [this.store.pnlHistory] : []),
    ],
    { triggers: [this.tradingDay.runsPassed] },
  );

  protected readonly staleRate = STALE_RATE;
  protected readonly ranges: readonly SegmentOption<Range>[] = (
    ['1W', '1M', '3M', '1Y', 'All'] as const
  ).map((r) => ({ value: r, label: r === 'All' ? msg('All') : r }));
  protected readonly range = signal<Range>('1M');

  private readonly book = computed(() =>
    this.store.portfolio.hasValue() ? this.store.portfolio.value() : null,
  );
  protected readonly series = computed(() =>
    this.store.pnl.hasValue() ? this.store.pnl.value() : null,
  );

  /** "Details" and the facts only when there is a portfolio to show. */
  protected readonly hasBook = computed(() => this.book() !== null);

  /** The portfolio's own currency, so the value reads the same here, on Dashboard and on Insights. */
  private readonly currency = computed(() => this.book()?.currency ?? undefined);
  /**
   * The headline figure. A book that reports in its base currency shows the
   * base total: holdings in other currencies are converted into it.
   */
  protected readonly total = computed(() => {
    const book = this.book();
    if (!book) return null;
    const base = book.base_currency ?? this.portfolioCtx.current()?.base_currency;
    return base && book.currency === base && book.total_value_base != null
      ? book.total_value_base
      : book.total_value;
  });
  /** On board cells: the characters that change flip (no count-up). */
  protected readonly figure = computed(() => {
    const v = this.total();
    return splitMoney(v == null ? '' : formatMoney(v, { currency: this.currency() }));
  });
  /** The value in the base currency when it differs, or why it is missing. */
  protected readonly baseLine = computed(() => {
    const book = this.book();
    if (!book) return null;
    return baseCurrencyLine(
      { ...book, currency: book.currency ?? 'USD' },
      book.base_currency ?? this.portfolioCtx.current()?.base_currency,
    );
  });
  /**
   * Since the start, with deposits and withdrawals taken out: each return
   * with its method and its days. The API makes a figure per year only over
   * a year or more, so ten days of +1.6% never read as +48.5% a year (NB-14).
   */
  protected readonly returnsLine = computed(() => {
    const figures = this.series()?.returns ?? [];
    if (!figures.length) return null;
    return t('{start} to {end}: {parts}. Deposits and withdrawals left out.', {
      start: formatDate(figures[0].start_day),
      end: formatDate(figures[0].end_day),
      parts: figures.map(returnFigure).join(', '),
    });
  });
  /** Paper or live, when the portfolio list is known. Brass means live. */
  protected readonly mode = computed(() => this.portfolioCtx.current()?.trading ?? null);
  protected readonly live = computed(() => this.mode() === 'live');
  protected readonly stage = computed(() => this.portfolioCtx.current()?.live_stage ?? null);
  /** A broker account Stonks only reads (a read-only connection or CSV imports): never paper. */
  protected readonly readOnly = computed(() => {
    const p = this.portfolioCtx.current();
    return !!p && isReadOnly(p);
  });
  /** The API's one headline change (`day_change`), the same as Dashboard and Insights (M2). */
  private readonly day = computed(() =>
    dayChangeFrom(this.series()?.day_change, this.series()?.rows.at(-1) ?? null),
  );
  protected readonly dayChange = computed(() => {
    const d = this.day();
    return d?.change == null ? null : dayChangeMoney(d.change, this.currency());
  });
  protected readonly dayReturn = computed(() => {
    const d = this.day();
    return d?.pct == null ? null : dayChangePercent(d.pct);
  });
  protected readonly dayTone = computed(() => toneClass(this.day()?.change));
  protected readonly dayPhrase = computed(() => sessionPhrase(this.day()?.day));
  /** A position's last known price day, while it has no newer one (REQ-DATA-LOSS-4). */
  private readonly oldPriceDay = computed(() => {
    const d = this.series()?.day_change;
    return d?.stale && d.prices_from && d.prices_from < d.day ? d.prices_from : null;
  });
  /** The newest price behind the value, else the last saved day (a book of cash). */
  protected readonly valueDay = computed(
    () => this.oldPriceDay() ?? this.book()?.data_as_of ?? this.series()?.as_of ?? null,
  );
  protected readonly valueStale = computed(() =>
    this.valueDay() === this.series()?.as_of ? this.series()?.stale : undefined,
  );
  /** The change's own day, only when it is old and the value is newer (REQ-PORT-PNL-13). */
  protected readonly changeDay = computed(() => {
    const s = this.series();
    return s?.stale && s.as_of && s.as_of !== this.valueDay() ? s.as_of : null;
  });
  protected readonly changeWhy = computed(() =>
    t('The change and the returns wait for the next trading run.'),
  );

  /** No snapshot yet: nothing traded, synced or measured (REQ-PORT-PNL-17). */
  protected readonly noPnl = computed(
    () => this.series()?.rows.length === 0 && !this.book()?.taken_at,
  );
  protected readonly firstRun = computed(() =>
    firstRunText(this.tradingDay.jobs(), this.tradingDay.schedulerStopped()),
  );

  /** The picked range reaches further back than the days the first screen brings. */
  protected readonly longRange = computed(() => {
    const s = this.series();
    const days = RANGE_DAYS[this.range()];
    const inHand = s?.rows[0]?.day;
    if (!s?.first_day || !inHand || s.first_day >= inHand) return false;
    return days === null || days > OVERVIEW_DAYS;
  });
  private readonly askHistory = effect(() => {
    if (this.longRange()) this.store.need('history');
  });
  protected readonly curve = computed<EquityPoint[]>(() => {
    const all = this.store.pnlHistory;
    const rows = (this.longRange() && all.hasValue() ? all.value() : this.series())?.rows ?? [];
    return inRange(rows, this.range()).map((r) => ({ day: r.day, value: r.total_value }));
  });
  protected readonly curveSummary = computed(() => {
    const c = this.curve();
    if (c.length < 2) return '';
    const from = formatMoney(c[0].value, { currency: this.currency() });
    const to = formatMoney(c.at(-1)!.value, { currency: this.currency() });
    return t('Portfolio value over {range}: from {from} to {to}.', {
      range: this.range() === 'All' ? t('all time') : this.range(),
      from,
      to,
    });
  });

  protected readonly cash = computed(() =>
    formatMoney(this.book()?.cash, { currency: this.currency() }),
  );
  protected readonly invested = computed(() =>
    formatMoney(this.book()?.positions_value, { currency: this.currency() }),
  );
  protected readonly openOrders = computed(() => {
    const n = this.store.openOrders();
    return n == null ? '' : formatNumber(n);
  });
  protected readonly worstDropValue = computed(() => Math.min(0, this.series()?.max_drawdown ?? 0));
  protected readonly worstDrop = computed(() =>
    formatPercent(this.worstDropValue(), { signed: this.worstDropValue() < 0, digits: 2 }),
  );

  /**
   * Paper days toward a broker account: the furthest follow in this
   * portfolio. None for a live portfolio, which is past that point.
   */
  protected readonly meter = computed(() => {
    if (this.live()) return null;
    const id = this.portfolioCtx.selectedId();
    const subs = this.store
      .follows()
      .filter(
        (s) => s.paper_days_required > 0 && (!id || !s.portfolio_id || s.portfolio_id === id),
      );
    if (!subs.length) return null;
    const best = subs.reduce((a, b) =>
      b.paper_days_completed / b.paper_days_required >
      a.paper_days_completed / a.paper_days_required
        ? b
        : a,
    );
    const required = best.paper_days_required;
    const done = Math.min(best.paper_days_completed, required);
    const ticks =
      required <= METER_MAX_TICKS ? Array.from({ length: required }, (_, i) => i < done) : [];
    const text =
      done >= required
        ? t('A strategy has its {n} paper days. It can trade a broker account now.', {
            n: required,
          })
        : t('After {n} paper days you can let a strategy trade a broker account.', {
            n: required,
          });
    return { done, required, ticks, text };
  });
}
