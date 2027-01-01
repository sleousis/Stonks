import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
  viewChild,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { queryPage } from '../../core/router/url-state';
import { InsightsService } from '../../api/insights.service';
import { BrokerSyncNote } from '../../shared/ui/broker-sync-note';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { LookThroughPanel } from './look-through';
import type {
  AllocationSlice,
  HoldingAgreement,
  InsightsView,
  Opinion,
  PeriodPnl,
  PnlCorrectionView,
  SnapshotView,
} from '../../api/models';
import { PortfolioService } from '../../api/portfolio.service';
import { SessionService } from '../../core/auth/session.service';
import {
  formatDate,
  formatDateTime,
  formatMoney,
  formatNumber,
  formatPercent,
} from '../../core/format/format';
import { dayChangeFrom, dayChangeLine } from '../../core/format/day-change';
import { firstRunText } from '../../core/schedule/first-run';
import { TradingDayService } from '../../core/schedule/trading-day.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { UpdatedAgo, autoRefresh } from '../../shared/auto-refresh';
import { ratesLine, returnCovers } from '../../shared/returns';
import { strategyDisplayName } from '../../shared/strategy-names';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { keepLatest } from '../../shared/ui/data-table/keep-latest';
import { LeftOutNote, STALE_FIGURES, STALE_RATE, StaleNote } from '../../shared/ui/figure-notes';
import { HelpTip } from '../../shared/ui/help-tip';
import { MonthlyReturns } from '../../shared/ui/monthly-returns';
import { ExportButton } from '../../shared/ui/export-button';
import { AskAssistant } from '../../shared/ui/ask-assistant';
import { PageHeader } from '../../shared/ui/page-header';
import { Segmented, type SegmentOption } from '../../shared/ui/segmented';
import { UnconfirmedCash } from '../../shared/ui/unconfirmed-cash';
import { StatTile } from '../../shared/ui/stat-tile';
import { NoBook, bookState } from '../../shared/ui/no-book';
import { AsOf, EmptyState, ErrorState, LoadingState, PartialNote } from '../../shared/ui/states';
import { InsightsNav } from './insights-nav';
import { leftOutTexts, otherNotes } from './unpriced';
import { ValueChange } from './value-change';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { BookStamp } from '../../shared/ui/book-stamp';

const HISTORY_PAGE = 20;
/** A share this large reads as all of it. */
const ALL_OF_IT = 0.995;

/** Who changed a past day (REQ-PORT-PNL-19). */
/** A split or dividend that reached Stonks after its ex-date (REQ-PORT-PNL-19). */
const CORRECTION_CAUSES: Record<NonNullable<PnlCorrectionView['cause']>, string> = {
  split: msg('{day}: {before} became {after} (a split of {ticker} on {date} that arrived late).'),
  dividend: msg(
    '{day}: {before} became {after} (a dividend of {ticker} on {date} that arrived late).',
  ),
};

const CORRECTION_SOURCES: Record<string, string> = {
  tick: msg('a trading run'),
  sync: msg('a broker sync'),
  import: msg('a statement import'),
};

export type AllocationDimension = 'asset_class' | 'sector' | 'currency' | 'ticker';
export const DIMENSIONS: readonly SegmentOption<AllocationDimension>[] = [
  { value: 'asset_class', label: msg('Asset class') },
  { value: 'sector', label: msg('Sector') },
  { value: 'currency', label: msg('Currency') },
  { value: 'ticker', label: msg('Holding') },
];

export const PERIOD_LABELS: Record<PeriodPnl['period'], string> = {
  '1d': msg('Day'),
  '1w': msg('Week'),
  '1m': msg('Month'),
  '3m': msg('Three months'),
  ytd: msg('Year to date'),
  '1y': msg('Year'),
  inception: msg('Since the start'),
};

/** A strategy's stance on a holding, as words and a shape (never colour alone). */
export const STANCE: Record<Opinion['stance'], { text: string; mark: string }> = {
  agree: { text: msg('agrees'), mark: '✓' },
  disagree: { text: msg('disagrees'), mark: '✗' },
  no_view: { text: msg('has no view'), mark: '–' },
  not_applicable: { text: msg('does not trade this'), mark: '–' },
  error: { text: msg('could not score it'), mark: '!' },
};

/** Asset classes as words people read ("Equity", not "equity"). */
export const ASSET_CLASS_LABELS: Record<string, string> = {
  cash: msg('Cash'),
  equity: msg('Equity'),
  crypto: msg('Crypto'),
  commodity: msg('Commodity'),
  bond: msg('Bond'),
};

/** "1 agrees, 2 disagree". */
export function agreementLine(h: HoldingAgreement): string {
  const agree = h.agree === 1 ? t('{n} agrees', { n: h.agree }) : t('{n} agree', { n: h.agree });
  const disagree =
    h.disagree === 1 ? t('{n} disagrees', { n: h.disagree }) : t('{n} disagree', { n: h.disagree });
  return `${agree}, ${disagree}`;
}

/**
 * Portfolio > Overview of the picked portfolio (a synced broker account
 * too): its value, where the money sits, returns over periods, monthly
 * returns, which active strategies agree with each holding, and the
 * snapshot history. Risk has its own tab (F20). Admins also get totals
 * across every book, never holdings, once there are sums to show.
 */
/** The split bar's colours by rank. */
const SHADES = [
  'var(--accent)',
  'color-mix(in srgb, var(--accent) 55%, var(--bg))',
  'color-mix(in srgb, var(--accent) 30%, var(--bg))',
];

@Component({
  selector: 'app-insights-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    AskAssistant,
    GuardedSection,
    BrokerSyncNote,
    BookStamp,
    TranslatePipe,
    RouterLink,
    PageHeader,
    ExportButton,
    InsightsNav,
    Segmented,
    StatTile,
    DataTable,
    TableCell,
    HelpTip,
    MonthlyReturns,
    UnconfirmedCash,
    UpdatedAgo,
    LoadingState,
    AsOf,
    LeftOutNote,
    EmptyState,
    ErrorState,
    NoBook,
    LookThroughPanel,
    PartialNote,
    StaleNote,
    ValueChange,
  ],
  templateUrl: './insights.page.html',
  styleUrl: './insights.page.scss',
})
export class InsightsPage {
  private readonly insightsApi = inject(InsightsService);
  private readonly portfolioApi = inject(PortfolioService);
  private readonly portfolioCtx = inject(PortfolioContextService);
  protected readonly session = inject(SessionService);

  /** Real money: the headline figure turns brass. */
  protected readonly live = this.portfolioCtx.live;
  protected readonly askedBook = this.portfolioCtx.current;
  protected readonly canSeeTotals = computed(() => this.session.can('portfolio.totals'));

  /** With no portfolio at all (UX-13) nothing asks for one. */
  protected readonly book = computed(() => bookState(this.portfolioCtx));
  private readonly bookParams = computed(() =>
    this.book() === 'ready' ? { portfolio: this.portfolioCtx.selectedId() } : undefined,
  );
  /** The portfolio the panels with their own data read, once a book is ready. */
  protected readonly shownBook = computed(() =>
    this.book() === 'ready' ? (this.portfolioCtx.selectedId() ?? 'default') : null,
  );
  /** How fresh the broker figures of the shown portfolio are (REQ-EXEC-CONN-12). */
  protected readonly brokerSync = computed(() => this.portfolioCtx.current()?.broker_sync);

  protected syncedBroker(): void {
    void this.portfolioCtx.load(true);
    this.auto.refresh();
  }

  protected readonly insights = resource({
    params: () => this.bookParams(),
    loader: () => this.insightsApi.get(),
  });
  protected readonly agreement = resource({
    params: () => this.bookParams(),
    loader: () => this.insightsApi.agreement(),
  });
  /** The P&L series: its stale marker and corrected days (REQ-PORT-PNL-13, 19). */
  protected readonly pnl = resource({
    params: () => this.bookParams(),
    loader: () => this.portfolioApi.pnl(),
  });
  protected readonly totals = resource({
    params: () => (this.canSeeTotals() ? {} : undefined),
    loader: () => this.insightsApi.totals(),
  });

  protected readonly historyOffset = queryPage(
    'history-page',
    HISTORY_PAGE,
    this.portfolioCtx.selectedId,
    () => this.portfolioCtx.settled(),
  );
  protected readonly history = resource({
    params: () =>
      this.book() === 'ready'
        ? {
            portfolio: this.portfolioCtx.selectedId(),
            limit: HISTORY_PAGE,
            offset: this.historyOffset(),
          }
        : undefined,
    loader: ({ params }) =>
      this.portfolioApi.snapshots({ limit: params.limit, offset: params.offset }),
  });
  protected readonly historyPage = keepLatest(this.history, this.portfolioCtx.selectedId);
  protected readonly historyPageSize = HISTORY_PAGE;

  private readonly valueChange = viewChild(ValueChange);
  protected readonly auto = autoRefresh(() => {
    const why = this.valueChange();
    return [this.insights, this.agreement, this.history, this.pnl, ...(why ? [why.change] : [])];
  });

  protected readonly dimensions = DIMENSIONS;
  protected readonly dimension = signal<AllocationDimension>('asset_class');
  protected readonly slices = computed<AllocationSlice[]>(() =>
    this.insights.hasValue() ? this.insights.value().allocation[this.dimension()] : [],
  );

  protected readonly currency = computed(() =>
    this.insights.hasValue() ? this.insights.value().currency : null,
  );
  protected money(value: number | null | undefined): string {
    return formatMoney(value, { currency: this.currency() });
  }
  protected readonly moneyFormat = (value: number) => this.money(value);
  protected readonly rates = ratesLine;
  /** Admin totals carry their own currency (EUR), never the book's. */
  protected totalsMoney(value: number | null | undefined, currency?: string | null): string {
    return formatMoney(value ?? 0, { currency: currency ?? null });
  }
  protected day(value: string | null | undefined): string {
    return value ? formatDate(value) : '';
  }
  /** A change in money always carries its sign: "+$120.00" (UX-58). */
  protected signedMoney(value: number | null | undefined): string {
    return formatMoney(value, { signed: true, currency: this.currency() });
  }
  protected readonly pct = (value: number | null | undefined, signed = false) =>
    formatPercent(value, { digits: 1, signed });
  protected readonly num = (value: number | null | undefined) => formatNumber(value, { digits: 2 });

  /**
   * One sentence from the data: "Most of it sits in equity, at 62.40%. AAPL.US
   * is 26.10% of your holdings." The default stays while the page loads.
   */
  protected readonly description = computed(() => {
    const fallback = t('Where your money sits, how it did and which strategies agree.');
    if (!this.insights.hasValue()) return fallback;
    const i = this.insights.value();
    const top = [...i.allocation.asset_class].sort((a, b) => (b.weight ?? 0) - (a.weight ?? 0))[0];
    if (!top || !top.weight) return fallback;
    const label = t(ASSET_CLASS_LABELS[top.key] ?? top.key).toLowerCase();
    // At 99.5% or more it is all of it (F126).
    const lead =
      top.weight >= ALL_OF_IT
        ? t('All of it sits in {label}.', { label })
        : t('Most of it sits in {label}, at {weight}.', { label, weight: this.pct(top.weight) });
    const c = i.risk.concentration;
    // The largest holding's weight is a share of the holdings, cash left out.
    return c.largest && c.top_weight
      ? `${lead} ${t('{ticker} is {weight} of your holdings.', { ticker: c.largest, weight: this.pct(c.top_weight) })}`
      : lead;
  });

  /** Where the figures come from, under the tiles once they load. */
  protected readonly asOf = computed(() => {
    if (!this.insights.hasValue()) return '';
    const i = this.insights.value();
    if (!i.taken_at) return '';
    const when = formatDateTime(i.taken_at);
    const from =
      i.source === 'sync'
        ? t('From the last broker sync on {when}, valued at the latest prices.', { when })
        : t('From the last trading run on {when}, valued at the latest prices.', { when });
    // Each input's own day (REQ-BOOKS-X-12).
    const prices = i.risk.returns_as_of
      ? t('Prices up to {day}.', { day: formatDate(i.risk.returns_as_of) })
      : null;
    return [from, prices, ratesLine(i.fx_as_of)].filter(Boolean).join(' ');
  });

  /** No snapshot yet: nothing to measure, so no figures at all (REQ-PORT-PNL-17). */
  protected readonly noPnl = computed(
    () => this.insights.hasValue() && !this.insights.value().taken_at,
  );
  private readonly tradingDay = inject(TradingDayService);
  protected readonly firstRun = computed(() =>
    firstRunText(this.tradingDay.jobs(), this.tradingDay.schedulerStopped()),
  );

  /**
   * The day the figures are as of, and why they are old (REQ-PORT-PNL-13,
   * REQ-UX-RESIL-6, REQ-BOOKS-ST-3). When the last saved day is old but the
   * prices are newer, the change and the returns are what lag, and the
   * sentence says so.
   */
  protected readonly prices = computed<{ day: string | null; stale?: boolean; why?: string }>(
    () => {
      const i = this.insights.hasValue() ? this.insights.value() : null;
      const series = this.pnl.hasValue() ? this.pnl.value() : null;
      const newest = i?.data_as_of ?? null;
      const saved = i?.day_change?.day ?? series?.as_of ?? null;
      const old = i?.stale_day ?? null;
      const stale = !!(old || i?.day_change?.stale || series?.stale);
      if (!stale) return { day: newest ?? saved };
      if (newest && saved && newest > saved && (!old || old === saved)) {
        return {
          day: saved,
          stale,
          why: t('The change and the returns wait for the next trading run.'),
        };
      }
      return old ? { day: old, stale, why: t(STALE_FIGURES) } : { day: saved, stale };
    },
  );
  protected readonly skippedStrategies = computed(() =>
    this.agreement.hasValue()
      ? this.agreement.value().skipped.map((id) => this.strategyName(id))
      : [],
  );
  protected readonly staleRate = STALE_RATE;
  /** Holdings left out for want of a price or an exchange rate: how many, and which. */
  protected readonly partial = computed(() =>
    this.insights.hasValue() ? leftOutTexts(this.insights.value()) : [],
  );
  protected readonly totalsPartial = (missing: readonly string[]) =>
    t('Holdings in {currencies} are left out: no exchange rate converts them.', {
      currencies: missing.join(', '),
    });
  protected readonly corrections = computed(() =>
    this.pnl.hasValue() ? (this.pnl.value().corrections ?? []) : [],
  );
  /** "4 Dec: 10,110.00 became 10,105.00 (a trading run)." */
  protected correctionLine(fix: PnlCorrectionView): string {
    if (fix.cause && fix.ticker && fix.event_date) {
      return t(CORRECTION_CAUSES[fix.cause], {
        day: formatDate(fix.day),
        before: this.money(fix.previous_value),
        after: this.money(fix.new_value),
        ticker: fix.ticker,
        date: formatDate(fix.event_date),
      });
    }
    const values = {
      day: formatDate(fix.day),
      before: this.money(fix.previous_value),
      after: this.money(fix.new_value),
      source: t(CORRECTION_SOURCES[fix.source] ?? fix.source),
    };
    return t('{day}: {before} became {after} ({source}).', values);
  }

  protected readonly dayChange = computed(() => {
    if (!this.insights.hasValue()) return null;
    const view = this.insights.value();
    const period = view.pnl.find((p) => p.period === '1d');
    // The API's one headline change (`day_change`), the same as Today and Dashboard (M2).
    const day =
      dayChangeFrom(view.day_change) ??
      (period
        ? { change: period.gain ?? null, pct: period.twr ?? null, day: period.end_day }
        : null);
    if (!day || day.change == null) return null;
    return dayChangeLine(day.change, day.pct, day.day, this.currency());
  });

  /** Typical detail lines: the tiles keep their room while they load. */
  protected readonly betaSample = t('Against {benchmark}, {share} of holdings covered', {
    benchmark: 'SPY.US',
    share: this.pct(1),
  });
  protected readonly netSample = t('Net {share}, long minus short', { share: this.pct(1) });

  protected readonly betaDetail = computed(() => {
    if (!this.insights.hasValue()) return null;
    const e = this.insights.value().exposure;
    if (e.beta == null) return t('No beta for these holdings yet');
    return t('Against {benchmark}, {share} of holdings covered', {
      benchmark: e.benchmark ?? t('the benchmark'),
      share: this.pct(e.beta_coverage, false),
    });
  });

  /** Net exposure under the gross figure, said in words. */
  protected readonly netDetail = computed(() => {
    if (!this.insights.hasValue()) return null;
    return t('Net {share}, long minus short', {
      share: this.pct(this.insights.value().exposure.net),
    });
  });

  /** At least one month with a measured return for the heatmap. */
  protected readonly hasMonths = computed(
    () =>
      this.insights.hasValue() &&
      (this.insights.value().monthly_returns ?? []).some((m) => m.value !== null),
  );

  protected readonly periodLabel = (p: PeriodPnl) => t(PERIOD_LABELS[p.period]);
  /** Why a period has no amount: no saved value near its first day, or no exchange rate. */
  protected readonly noGain = (p: PeriodPnl) =>
    p.start_day ? t('Not available') : t('No saved value to start from');
  /** The time-weighted return of a period: deposits and withdrawals left out. */
  protected readonly twrText = (p: PeriodPnl) => (p.twr == null ? '–' : this.pct(p.twr, true));
  /** "TWR, 24 Sep to 25 Sep 2026": the method and days of the percent beside it. */
  protected readonly periodCovers = (p: PeriodPnl) =>
    p.twr == null || !p.start_day
      ? null
      : returnCovers({ method: 'TWR', start_day: p.start_day, end_day: p.end_day });
  /** "SPY.US +0.8%": the benchmark over the same dates (REQ-BOOKS-PNL-11). */
  protected readonly benchmarkText = (iv: InsightsView, p: PeriodPnl) =>
    p.benchmark_return == null || p.twr == null || !iv.benchmark
      ? null
      : `${iv.benchmark} ${this.pct(p.benchmark_return, true)}`;
  protected readonly benchmarkNote = (iv: InsightsView) =>
    iv.benchmark_currency && iv.benchmark_currency !== iv.currency
      ? t(
          '{benchmark} is the benchmark over the same dates, dividends in, measured in {currency}.',
          {
            benchmark: iv.benchmark ?? '',
            currency: iv.benchmark_currency,
          },
        )
      : t('{benchmark} is the benchmark over the same dates, dividends in.', {
          benchmark: iv.benchmark ?? '',
        });
  protected readonly mwrCovers = computed(() => {
    if (!this.insights.hasValue()) return null;
    const figure = (this.insights.value().returns ?? []).find((f) => f.method === 'MWR');
    return figure ? returnCovers(figure) : null;
  });
  /** The method and days behind the monthly returns. */
  protected readonly monthsCover = computed(() => {
    if (!this.insights.hasValue()) return null;
    const months = (this.insights.value().monthly_returns ?? []).filter((m) => m.value !== null);
    const start = months[0]?.start_day;
    const end = months.at(-1)?.end_day;
    return start && end ? returnCovers({ method: 'TWR', start_day: start, end_day: end }) : null;
  });
  /** The money-weighted return since the start: per year over a year or
   * more, the plain rate over a shorter range (REQ-BOOKS-PNL-8). */
  protected readonly mwrText = (mwr: number | null | undefined) =>
    mwr == null ? '–' : this.pct(mwr, true);
  /** Names whether the money-weighted figure is per year or since the start. */
  protected readonly mwrLabel = (iv: InsightsView) =>
    iv.mwr_annualized === false
      ? msg('Money-weighted, since the start')
      : msg('Money-weighted, per year');

  protected readonly notes = computed(() =>
    this.insights.hasValue() ? otherNotes(this.insights.value()) : [],
  );
  /** A loss as a positive share with one decimal, the same on the Risk page. */
  protected readonly loss = (value: number | null | undefined) =>
    formatPercent(value == null ? value : Math.abs(value), { digits: 1 });
  protected readonly stance = STANCE;
  protected readonly agreementLine = agreementLine;

  protected readonly strategyName = (id: string) => strategyDisplayName(id);
  /** The trading day a snapshot is for; older rows fall back to when it was taken. */
  protected readonly snapshotDay = (s: SnapshotView) => formatDate(s.as_of ?? s.taken_at);

  protected readonly historyColumns: TableColumn<SnapshotView>[] = [
    {
      key: 'as_of',
      label: msg('Trading day'),
      mobile: 'title',
      priority: 1,
      hoist: 'never',
      value: (s) => s.as_of ?? s.taken_at,
    },
    {
      key: 'total_value',
      label: msg('Value'),
      format: 'money',
      mobile: 'figure',
      priority: 1,
      currency: () => this.currency(),
    },
    { key: 'cash', label: msg('Cash'), format: 'money', currency: () => this.currency() },
    {
      key: 'positions',
      label: msg('Positions'),
      format: 'integer',
      value: (s) => Object.keys(s.positions).length,
    },
    // When the snapshot was written: an audit time, in the row detail.
    {
      key: 'taken_at',
      label: msg('Saved at'),
      format: 'datetime',
      priority: 3,
      group: msg('Audit'),
    },
  ];
  /** What the allocation rows are, for screen readers. */
  protected readonly allocationCaption = computed(() =>
    this.dimension() === 'ticker'
      ? t('Allocation by holding: value and weight')
      : t('Allocation by group: value and weight'),
  );
  protected readonly snapshotKey = (s: SnapshotView) => String(s.id);
  protected readonly sliceKey = (s: AllocationSlice) => s.key;
  protected readonly sliceLabel = (s: AllocationSlice) =>
    this.dimension() === 'asset_class' || s.key === 'cash'
      ? t(ASSET_CLASS_LABELS[s.key] ?? s.key)
      : s.key;
  /** The slices with a share of the split bar, largest first. */
  protected readonly splitSlices = computed(() =>
    this.slices()
      .filter((s) => Math.abs(s.weight ?? 0) > 0)
      .sort((a, b) => Math.abs(b.weight ?? 0) - Math.abs(a.weight ?? 0)),
  );
  /** A slice's share of the split bar (shorts count by size). */
  protected readonly share = (s: AllocationSlice) => Math.abs(s.weight ?? 0);
  /**
   * Each slice's colour by its rank, in fixed steps so two slices never look
   * alike: the accent, the accent at 55% and 30%, then muted for the rest.
   */
  protected readonly shade = (s: AllocationSlice) => {
    const rank = this.splitSlices().findIndex((x) => x.key === s.key);
    return SHADES[rank] ?? 'var(--muted)';
  };
  protected readonly barWidth = (s: AllocationSlice) =>
    `${Math.max(0, Math.min(1, Math.abs(s.weight ?? 0))) * 100}%`;
}
