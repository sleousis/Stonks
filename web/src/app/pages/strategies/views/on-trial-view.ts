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
import { keepLoaded } from '../../../shared/ui/data-table/keep-latest';
import { rowStrategyName, strategyDisplayName } from '../../../shared/strategy-names';
import { explainsNoReturn, quotable } from '../../../shared/strategy-figures';
import { StrategyReturn } from '../../../shared/ui/figures-note';
import { RefreshNote } from '../../../shared/ui/refresh-note';
import { ModeStamp } from '../../../shared/ui/mode-stamp';
import { EmptyState, ErrorState, LoadingState, PartialNote } from '../../../shared/ui/states';
import { StatusPill } from '../../../shared/ui/status-pill';
import { TickerInput } from '../../../shared/ui/ticker-input/ticker-input';
import { TrialMeter } from '../../../shared/ui/trial-meter';
import { type ShadowComparison, compareToReal, comparisonSeries } from './shadow-compare';
import { PortfolioContextService } from '../../../core/portfolio/portfolio-context.service';

const DECISIONS_PAGE = 50;
/**
 * The chart draws at most this many paper strategies, the ones longest on
 * trial, each in its own categorical line style (brass stays your portfolio
 * when it trades real money). The table still lists every one.
 */
export const SHADOW_CHART_MAX = CATEGORICAL_LINES.length;
const ALL = '';

/**
 * The strategies worth a line on the chart: the longest record first. Never
 * picked by return, which would show only the lucky ones (REQ-STRAT-INV-8).
 */
export function chartedIds(items: readonly ShadowPnlSummary[], max = SHADOW_CHART_MAX): string[] {
  return [...items]
    .filter((s) => !s.figures?.unavailable)
    .sort((a, b) => b.days - a.days || a.strategy_id.localeCompare(b.strategy_id))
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

/** Its return over the days it shares with your portfolio; null while it is too early. */
function trialReturn(r: ShadowRow): number | null {
  if (!quotable(r.figures)) return null;
  return r.comparison?.shadowReturn ?? r.cumulative_return;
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
    StrategyReturn,
    RefreshNote,
    TickerInput,
    LoadingState,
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
  /** The last answer stays when a refresh fails (REQ-STRAT-STATE-6). */
  protected readonly shown = keepLoaded(this.summaries);
  private readonly portfolioCtx = inject(PortfolioContextService);
  /** Your portfolio trades real money: its line is brass and its stamp says LIVE. */
  protected readonly live = this.portfolioCtx.live;
  /** Titles the API sends as `strategy_name`, by strategy id. */
  private readonly titles = computed(
    () =>
      new Map((this.shown()?.items ?? []).map((s) => [s.strategy_id, s.strategy_name] as const)),
  );
  /** A strategy's display name, its title first (UX-27). */
  protected readonly name = (id: string) =>
    strategyDisplayName(id, { name: this.titles().get(id) });
  protected readonly date = formatDate;
  protected readonly real = resource({
    params: () => ({ portfolio: this.portfolioCtx.selectedId() }),
    loader: () => this.portfolioApi.pnl(),
  });

  /** The charted strategies (longest on trial). Equal lists keep the series from refetching. */
  protected readonly strategyIds = computed(
    () => {
      const shown = this.shown();
      return shown ? chartedIds(shown.items) : undefined;
    },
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
  protected readonly seriesShown = keepLoaded(this.series);
  private readonly failedSeries = computed(() => this.seriesShown()?.failed ?? []);
  protected readonly failedNames = computed(() => this.failedSeries().map((id) => this.name(id)));
  protected readonly hiddenCount = computed(() =>
    Math.max(0, (this.shown()?.items.length ?? 0) - (this.strategyIds()?.length ?? 0)),
  );

  /** Never another portfolio's line: it goes as soon as a different one is picked. */
  protected readonly realShown = keepLoaded(this.real, this.portfolioCtx.selectedId);
  private readonly realRows = computed(() => this.realShown()?.rows ?? []);
  private readonly shadowSeries = computed(() => this.seriesShown()?.loaded ?? []);
  protected readonly seriesReady = computed(() => this.seriesShown() !== undefined);

  protected readonly rows = computed<ShadowRow[]>(() => {
    const byId = new Map(this.shadowSeries().map((s) => [s.id, s.rows]));
    const real = this.realRows();
    return (this.shown()?.items ?? []).map((s) => {
      const rows = byId.get(s.strategy_id);
      return {
        ...s,
        name: this.name(s.strategy_id),
        comparison: rows?.length ? compareToReal(s.strategy_id, rows, real) : null,
      };
    });
  });

  // Standfirst --------------------------------------------------------------
  /** The standfirst, from the data: "3 strategies on trial." It names no leader (REQ-STRAT-INV-8). */
  protected readonly standfirst = computed(() => {
    const shown = this.shown();
    if (!shown) {
      return t(
        'Each strategy on its own paper test book, next to your portfolio over the same days.',
      );
    }
    const n = shown.total;
    if (!n)
      return t('Each strategy on trial against your portfolio, once its test book has a day.');
    return n === 1 ? t('1 strategy on trial.') : t('{n} strategies on trial.', { n });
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
      hoist: 'never',
      mobile: 'figure',
      keepEmpty: (r) => explainsNoReturn(r.figures),
      value: (r) => trialReturn(r),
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
      value: (r) => (quotable(r.figures) ? (r.comparison?.excess ?? null) : null),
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
    {
      key: 'total_value',
      label: msg('Value'),
      format: 'money',
      currency: (r) => r.currency,
      mobile: 'hide',
    },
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
  protected readonly trialReturn = trialReturn;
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
  protected readonly decisionsPageShown = keepLoaded(this.decisions, this.decisionKey);
  protected readonly decisionsPage = DECISIONS_PAGE;

  protected readonly decisionColumns: TableColumn<ShadowDecisionView>[] = [
    { key: 'ticker', label: msg('Ticker'), mobile: 'title' },
    { key: 'strategy_id', label: msg('Strategy'), value: (d) => rowStrategyName(d) },
    { key: 'side', label: msg('Side'), format: 'side', mobile: 'inline' },
    { key: 'quantity', label: msg('Qty'), format: 'quantity' },
    {
      key: 'price',
      label: msg('Price'),
      format: 'price',
      currency: (d) => d.currency,
      mobile: 'figure',
    },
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
  protected readonly empty = computed(() => this.shown()?.total === 0);

  constructor() {
    effect(() => this.lead.emit(this.standfirst()));
  }
}
