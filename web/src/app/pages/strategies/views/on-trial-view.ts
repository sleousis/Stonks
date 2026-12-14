import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  linkedSignal,
  output,
  resource,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import type { PnlRowView, ShadowDecisionView, ShadowPnlSummary } from '../../../api/models';
import { PortfolioService } from '../../../api/portfolio.service';
import { ShadowService } from '../../../api/shadow.service';
import { oldestDay } from '../../../core/format/data-day';
import { formatDate, formatNumber, formatPercent } from '../../../core/format/format';
import { CATEGORICAL_LINES, type ChartSeries } from '../../../shared/chart/chart-engine';
import { TimeSeriesChart } from '../../../shared/chart/time-series-chart';
import { UpdatedAgo, autoRefresh } from '../../../shared/auto-refresh';
import { DataTable, TableCell, type TableColumn } from '../../../shared/ui/data-table/data-table';
import { GuardedSection } from '../../../shared/ui/guarded-section';
import type { PillTone } from '../../../shared/ui/status-pill';
import { keepLatest } from '../../../shared/ui/data-table/keep-latest';
import { rowStrategyName, strategyDisplayName } from '../../../shared/strategy-names';
import { ModeStamp } from '../../../shared/ui/mode-stamp';
import { AsOf, EmptyState, ErrorState, LoadingState, PartialNote } from '../../../shared/ui/states';
import { StatusPill } from '../../../shared/ui/status-pill';
import { TickerInput } from '../../../shared/ui/ticker-input/ticker-input';
import { TrialMeter } from '../../../shared/ui/trial-meter';
import { type ShadowComparison, compareToReal, comparisonSeries } from './shadow-compare';
import { PortfolioContextService } from '../../../core/portfolio/portfolio-context.service';

const DECISIONS_PAGE = 50;
/**
 * The chart draws at most this many paper strategies, the ones with the best
 * return, each in its own categorical line style (brass stays your portfolio
 * when it trades real money). The table still lists every one.
 */
export const SHADOW_CHART_MAX = CATEGORICAL_LINES.length;
const ALL = '';

/** The strategies worth a line on the chart: best return first, missing returns last. */
export function chartedIds(items: readonly ShadowPnlSummary[], max = SHADOW_CHART_MAX): string[] {
  return [...items]
    .sort((a, b) => (b.cumulative_return ?? -Infinity) - (a.cumulative_return ?? -Infinity))
    .slice(0, max)
    .map((s) => s.strategy_id);
}

function sameIds(a: readonly string[] | undefined, b: readonly string[] | undefined): boolean {
  if (!a || !b) return a === b;
  return a.length === b.length && a.every((id, i) => id === b[i]);
}

/**
 * How far a test book is ahead of or behind your portfolio, in words that
 * never call a trailing strategy "leading" (m5).
 */
export function aheadOrBehind(excess: number | null): string | null {
  if (excess == null) return null;
  if (excess === 0) return t('Level with your portfolio');
  const gap = formatPercent(Math.abs(excess));
  return excess > 0
    ? t('{gap} ahead of your portfolio', { gap })
    : t('{gap} behind your portfolio', { gap });
}

/** A summary row joined with its comparison against your portfolio. */
export interface ShadowRow extends ShadowPnlSummary {
  /** The name to show (UX-27). */
  name: string;
  comparison: ShadowComparison | null;
}

/**
 * Strategies > On trial (F2, was Trial results at `/paper`): each strategy's
 * test book next to your portfolio. It puts each one against your portfolio
 * on one chart, lists how far ahead or behind it is, and links each to the
 * Review tab of its strategy page. Your portfolio is named "Your portfolio"
 * with its PAPER or LIVE stamp, never "Real portfolio" on paper money
 * (UX-26). With no test book yet it is one empty state (F56). It refreshes
 * itself every minute (F119).
 */
/** A test book order's state in the status words (vocabulary.md). */
const REAL_ERROR_TITLE = msg("Could not load your portfolio's P&L");

const DECISION_STATUS: Record<string, { word: string; tone: PillTone; status: string }> = {
  working: { word: msg('Waiting'), tone: 'progress', status: 'queued' },
  submitted: { word: msg('Waiting'), tone: 'progress', status: 'queued' },
  filled: { word: msg('Filled'), tone: 'positive', status: 'filled' },
  partially_filled: { word: msg('Partly filled'), tone: 'warn', status: 'partial' },
  cancelled: { word: msg('Cancelled'), tone: 'neutral', status: 'cancelled' },
  rejected: { word: msg('Rejected'), tone: 'negative', status: 'rejected' },
};

@Component({
  selector: 'app-on-trial-view',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    GuardedSection,
    TranslatePipe,
    RouterLink,
    StatusPill,
    ModeStamp,
    DataTable,
    TableCell,
    TimeSeriesChart,
    UpdatedAgo,
    TrialMeter,
    TickerInput,
    LoadingState,
    AsOf,
    PartialNote,
    EmptyState,
    ErrorState,
  ],
  templateUrl: './on-trial-view.html',
  styleUrl: './on-trial-view.scss',
})
export class OnTrialView {
  protected readonly realErrorTitle = REAL_ERROR_TITLE;
  /** `?strategy=<id>`: open on that strategy (chart and decisions). */
  readonly strategy = input<string | null>(null);
  /** The data-built standfirst for the page header. */
  readonly lead = output<string>();
  /** "See all strategies": the host switches to the All view. */
  readonly showAll = output<void>();

  private readonly shadowApi = inject(ShadowService);
  private readonly portfolioApi = inject(PortfolioService);

  // Data --------------------------------------------------------------------
  protected readonly summaries = resource({
    loader: () => this.shadowApi.pnlSummaries({ limit: 100 }),
  });
  private readonly portfolioCtx = inject(PortfolioContextService);
  /** Your portfolio trades real money: its line is brass and its stamp says LIVE. */
  protected readonly live = this.portfolioCtx.live;
  /** Titles the API sends as `strategy_name`, by strategy id. */
  private readonly titles = computed(
    () =>
      new Map(
        this.summaries.hasValue()
          ? this.summaries.value().items.map((s) => [s.strategy_id, s.strategy_name] as const)
          : [],
      ),
  );
  /** A strategy's display name, its title first (UX-27). */
  protected readonly name = (id: string) =>
    strategyDisplayName(id, { name: this.titles().get(id) });
  protected readonly date = formatDate;
  protected readonly real = resource({
    params: () => ({ portfolio: this.portfolioCtx.selectedId() }),
    loader: () => this.portfolioApi.pnl(),
  });

  /** The charted strategies (top by return). Equal lists keep the series from refetching. */
  protected readonly strategyIds = computed(
    () => (this.summaries.hasValue() ? chartedIds(this.summaries.value().items) : undefined),
    { equal: sameIds },
  );
  /**
   * The charted strategies' daily series; waits for the summaries. One
   * request per line, settled independently: a failing series is named in a
   * note and the others still draw.
   */
  protected readonly series = resource({
    params: () => (this.strategyIds() ? { ids: this.strategyIds()! } : undefined),
    loader: async ({ params }) => {
      const settled = await Promise.allSettled(params.ids.map((id) => this.shadowApi.pnl(id)));
      const loaded: { id: string; rows: PnlRowView[] }[] = [];
      const failed: string[] = [];
      settled.forEach((r, i) => {
        if (r.status === 'fulfilled') loaded.push({ id: params.ids[i], rows: r.value.rows });
        else failed.push(params.ids[i]);
      });
      if (!loaded.length && failed.length) throw (settled[0] as PromiseRejectedResult).reason;
      return { loaded, failed };
    },
  });
  /** The last loaded series stay on the chart while a refresh loads. */
  private readonly seriesShown = keepLatest(this.series);
  private readonly failedSeries = computed(() => this.seriesShown()?.failed ?? []);
  protected readonly failedNames = computed(() => this.failedSeries().map((id) => this.name(id)));
  /** The oldest last day among the test books shown (REQ-UX-RESIL-6). */
  protected readonly paperDay = computed(() =>
    this.summaries.hasValue()
      ? oldestDay(this.summaries.value().items.map((s) => s.latest_day))
      : null,
  );
  protected readonly hiddenCount = computed(() =>
    this.summaries.hasValue()
      ? Math.max(0, this.summaries.value().items.length - (this.strategyIds()?.length ?? 0))
      : 0,
  );

  private readonly realRows = computed(() => (this.real.hasValue() ? this.real.value().rows : []));
  private readonly shadowSeries = computed(() => this.seriesShown()?.loaded ?? []);
  protected readonly seriesReady = computed(() => this.seriesShown() !== undefined);

  protected readonly rows = computed<ShadowRow[]>(() => {
    if (!this.summaries.hasValue()) return [];
    const byId = new Map(this.shadowSeries().map((s) => [s.id, s.rows]));
    const real = this.realRows();
    return this.summaries.value().items.map((s) => {
      const rows = byId.get(s.strategy_id);
      return {
        ...s,
        name: this.name(s.strategy_id),
        comparison: rows?.length ? compareToReal(s.strategy_id, rows, real) : null,
      };
    });
  });

  // Tiles -------------------------------------------------------------------
  protected readonly leader = computed<ShadowRow | null>(() => {
    const ranked = this.rows()
      .filter((r) => r.comparison?.excess != null)
      .sort((a, b) => b.comparison!.excess! - a.comparison!.excess!);
    return ranked[0] ?? null;
  });
  /** The standfirst, from the data: "3 strategies on trial. Momentum is 2.10% ahead of your portfolio." */
  protected readonly standfirst = computed(() => {
    if (!this.summaries.hasValue()) {
      return t(
        'Each strategy on its own paper test book, next to your portfolio over the same days.',
      );
    }
    const n = this.summaries.value().total;
    if (!n)
      return t('Each strategy on trial against your portfolio, once its test book has a day.');
    const head = n === 1 ? t('1 strategy on trial.') : t('{n} strategies on trial.', { n });
    const lead = this.leader();
    const excess = lead?.comparison?.excess ?? null;
    if (!lead || excess == null) return head;
    const gap = formatPercent(Math.abs(excess));
    const tail =
      excess === 0
        ? t('{name} is level with your portfolio.', { name: lead.name })
        : excess > 0
          ? t('{name} is {gap} ahead of your portfolio.', { name: lead.name, gap })
          : t('{name} is {gap} behind your portfolio.', { name: lead.name, gap });
    return `${head} ${tail}`;
  });

  // Chart -------------------------------------------------------------------
  /** '' shows every test book; an id shows one, with its drawdown below. */
  protected readonly focus = linkedSignal<string[] | undefined, string>({
    source: () => this.strategyIds(),
    computation: (ids, prev) => {
      if (prev && ids?.includes(prev.value)) return prev.value;
      const asked = this.strategy();
      return asked && ids?.includes(asked) ? asked : ALL;
    },
  });

  private readonly chartInput = computed(() => {
    const focus = this.focus();
    const shadows = this.shadowSeries().filter((s) => focus === ALL || s.id === focus);
    return comparisonSeries(this.realRows(), shadows);
  });

  protected readonly chartSeries = computed<ChartSeries[]>(() => {
    const input = this.chartInput();
    if (!input.baseDay) return [];
    const ids = this.strategyIds() ?? [];
    const style = (id: string) =>
      CATEGORICAL_LINES[Math.max(0, ids.indexOf(id)) % CATEGORICAL_LINES.length];
    const series: ChartSeries[] = [
      {
        id: 'real',
        label: t('Your portfolio'),
        kind: 'line',
        color: this.portfolioCtx.live() ? 'brass' : 'muted',
        format: 'number',
        points: input.real,
      },
      ...input.shadows.map<ChartSeries>((s) => ({
        id: `shadow:${s.id}`,
        label: this.name(s.id),
        kind: 'line',
        color: style(s.id).color,
        dashed: style(s.id).dashed,
        format: 'number',
        points: s.points,
      })),
    ];
    const focus = this.focus();
    if (focus !== ALL) {
      const rows = this.shadowSeries().find((s) => s.id === focus)?.rows ?? [];
      series.push({
        id: 'drawdown',
        label: t('{name} drawdown', { name: this.name(focus) }),
        kind: 'area',
        color: 'loss',
        pane: 1,
        format: 'percent',
        points: rows.map((r) => ({ time: r.day, value: r.drawdown })),
      });
    }
    return series;
  });

  protected readonly chartSummary = computed(() => {
    const input = this.chartInput();
    if (!input.baseDay) return null;
    const end = (points: { value: number }[]) =>
      formatNumber(points.at(-1)?.value ?? null, { digits: 1 });
    const parts = input.shadows.map((s) => `${this.name(s.id)} ${end(s.points)}`);
    return t(
      'Your portfolio starts at 100 on {day} and ends at {end}. Each strategy starts on its own first day: {list}.',
      { day: formatDate(input.baseDay), end: end(input.real), list: parts.join(', ') },
    );
  });

  protected readonly baseDay = computed(() => this.chartInput().baseDay);
  protected readonly baseDayText = computed(() => {
    const day = this.baseDay();
    return day ? formatDate(day) : null;
  });

  // Summary table -----------------------------------------------------------
  protected readonly summaryColumns: TableColumn<ShadowRow>[] = [
    { key: 'strategy_id', label: msg('Strategy'), mobile: 'title', value: (r) => r.name },
    {
      key: 'days',
      label: msg('Trial days'),
      format: 'integer',
      // The count of days on its test book, the same days the chart draws (m5).
      value: (r) => r.days,
    },
    {
      key: 'return',
      label: msg('Return'),
      format: 'signedPercent',
      tone: true,
      value: (r) => r.comparison?.shadowReturn ?? r.cumulative_return,
    },
    {
      key: 'real',
      label: msg('Yours, same days'),
      format: 'signedPercent',
      tone: true,
      mobile: 'hide',
      value: (r) => r.comparison?.realReturn ?? null,
    },
    {
      key: 'excess',
      label: msg('Vs yours'),
      format: 'signedPercent',
      tone: true,
      value: (r) => r.comparison?.excess ?? null,
    },
    {
      key: 'drawdown',
      label: msg('Drawdown'),
      format: 'percent',
      mobile: 'hide',
      value: (r) => r.comparison?.drawdown ?? null,
    },
    {
      key: 'max_drawdown',
      label: msg('Max drawdown'),
      format: 'percent',
      value: (r) => r.comparison?.maxDrawdown ?? r.max_drawdown,
    },
    { key: 'total_value', label: msg('Value'), format: 'money', mobile: 'hide' },
    {
      key: 'status',
      label: msg('Status'),
      value: (r) => r.status ?? 'shadow',
      mobile: 'hide',
      facet: true,
    },
    {
      key: 'go_live',
      label: msg('Review'),
      value: () => null,
      sortable: false,
      hoist: 'never',
      align: 'end',
      help: false,
    },
  ];
  protected readonly summaryKey = (r: ShadowRow) => r.strategy_id;

  // Decisions ---------------------------------------------------------------
  protected readonly decisionStrategy = linkedSignal(() => this.strategy() ?? '');
  protected readonly decisionTicker = signal('');
  private readonly decisionFilters = computed(() => ({
    strategy_id: this.decisionStrategy() || null,
    ticker: this.decisionTicker() || null,
  }));
  protected readonly decisionKey = computed(() => JSON.stringify(this.decisionFilters()));
  protected readonly decisionOffset = linkedSignal({
    source: this.decisionKey,
    computation: () => 0,
  });
  protected readonly decisions = resource({
    params: () => ({
      ...this.decisionFilters(),
      limit: DECISIONS_PAGE,
      offset: this.decisionOffset(),
    }),
    loader: ({ params }) => this.shadowApi.decisions(params),
  });
  /** The last loaded page stays on screen while the next one loads. */
  protected readonly decisionsPageShown = keepLatest(this.decisions);
  protected readonly decisionsPage = DECISIONS_PAGE;

  protected readonly decisionColumns: TableColumn<ShadowDecisionView>[] = [
    { key: 'ticker', label: msg('Ticker'), mobile: 'title' },
    { key: 'strategy_id', label: msg('Strategy'), value: (d) => rowStrategyName(d) },
    { key: 'side', label: msg('Side'), format: 'side', mobile: 'inline' },
    { key: 'quantity', label: msg('Qty'), format: 'number' },
    { key: 'price', label: msg('Price'), format: 'money', mobile: 'figure' },
    {
      key: 'status',
      label: msg('Status'),
      format: 'status',
      status: (d) => {
        const look = DECISION_STATUS[d.status];
        return look ? { ...look, word: t(look.word) } : null;
      },
    },
    { key: 'as_of', label: msg('As of'), format: 'date' },
    {
      key: 'tick_id',
      label: msg('Run'),
      value: () => null,
      sortable: false,
      mobile: 'hide',
      align: 'end',
      help: false,
    },
  ];
  protected readonly decisionRowKey = (d: ShadowDecisionView) => String(d.id);

  protected readonly auto = autoRefresh(() => [
    this.summaries,
    this.real,
    this.series,
    this.decisions,
  ]);

  /** No test book has a result yet: the whole view is one empty state (F56). */
  protected readonly empty = computed(
    () => this.summaries.hasValue() && this.summaries.value().total === 0,
  );

  constructor() {
    effect(() => this.lead.emit(this.standfirst()));
  }
}
