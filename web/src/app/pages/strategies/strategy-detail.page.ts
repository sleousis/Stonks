import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  resource,
  signal,
  viewChild,
} from '@angular/core';
import { Router, RouterLink } from '@angular/router';

import { msg, t } from '../../core/i18n/translate';
import { DataUpdates } from '../../shared/ui/data-updates';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import type {
  GoLiveReport,
  NotifiedView,
  OrderView,
  PnlRowView,
  QuitRuleView,
  ReturnLineView,
  ReviewOutcome,
  StrategyReviewView,
  ShadowDecisionView,
  StatusChangeView,
  StrategyDetail,
  StrategyMetadataView,
  SurvivalReportView,
} from '../../api/models';
import { OrdersService } from '../../api/orders.service';
import { PortfoliosService } from '../../api/portfolios.service';
import { StrategiesService } from '../../api/strategies.service';
import { StudioService } from '../../api/studio.service';
import { SubscriptionsService } from '../../api/subscriptions.service';
import { ModelVersionsService } from '../../api/model-versions.service';
import { SystemService } from '../../api/system.service';
import { SessionService } from '../../core/auth/session.service';
import { formatDate, formatDateTime, formatMoney, formatPercent } from '../../core/format/format';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { CompareWith, compareLines } from '../../shared/chart/compare-with';
import { TimeSeriesChart } from '../../shared/chart/time-series-chart';
import { type CheckRow, checkRow, traderChecks } from '../../shared/golive-checks';
import {
  demoteOptions,
  followerBooks,
  isRealMoneyBroker,
  promoteThroughGate,
  recordBooks,
  tradesRealMoney,
  tradesYourRealMoney,
} from '../../shared/governance';
import {
  LIFECYCLE,
  type LifecycleAction,
  STATUS_MEANING,
  strategyStatusWord,
} from '../../shared/governance-labels';
import { neededReports, testLabel } from '../../shared/lab-results/survival-tests';
import { formatMetric, metricLabel } from '../../shared/metrics';
import {
  type StrategyFigures,
  earlyWords,
  figuresLabel,
  periodWords,
  quotable,
} from '../../shared/strategy-figures';
import { Disclaimer } from '../../shared/ui/disclaimer';
import { type Verdict, strategyVerdict } from '../../shared/strategy-verdict';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { keepLoaded } from '../../shared/ui/data-table/keep-latest';
import { FiguresNote } from '../../shared/ui/figures-note';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { HelpTip } from '../../shared/ui/help-tip';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { MonthlyReturns } from '../../shared/ui/monthly-returns';
import { humanize } from '../../shared/ui/param-form/param-spec';
import { AskAssistant } from '../../shared/ui/ask-assistant';
import { PageHeader } from '../../shared/ui/page-header';
import { PermissionNote } from '../../shared/ui/permission-note';
import { type PageTab, PageTabs } from '../../shared/ui/page-tabs';
import { SideTag } from '../../shared/ui/side-tag';
import { StatTile } from '../../shared/ui/stat-tile';
import { bookState } from '../../shared/ui/no-book';
import { ErrorState, EmptyState, LoadingState } from '../../shared/ui/states';
import {
  StatusChangeDialog,
  type StatusChangeOptions,
  type TicketBook,
} from '../../shared/ui/status-change-dialog';
import { ExportButton } from '../../shared/ui/export-button';
import { StatusPill } from '../../shared/ui/status-pill';
import { WhyNotPanel } from '../../shared/ui/why-not-panel';
import { StrategyRules } from './strategy-rules';
import { StrategyVerdict } from '../../shared/ui/strategy-verdict';
import { assetClassWords } from '../lab/lab-requests';
import { OrderStatus } from '../orders/order-status';
import { LiveRecordCard } from '../going-live/live-record-card';
import { FollowPanel } from './follow-panel';
import { GoliveCheckList } from './golive-check-list';
import { MANAGERS_ONLY, ModelVersionsPanel } from './model-versions-panel';
import { StageBar } from './stage-bar';
import {
  ALPHA_FAMILY_LABELS,
  builtByAnotherMember,
  changeActor,
  formatParam,
  knownLimits,
  notifiedWords,
  strategyDisplayName,
  strategyKindName,
  testedOver,
  utcTime,
} from './strategy-format';
import { curveSeries, curveSummary, rerunSeries, resultTiles } from './tearsheet-data';
import { TrialRerun } from './trial-rerun';
import { TradingViewScriptPanel } from '../studio/tradingview-script';
import { openWord } from '../../core/http/open-enum';

/**
 * The strategy page's tabs (F27): one place to judge a strategy.
 * Overview (verdict, trial result, follow), Results (the tear sheet's
 * figures), Review (the approval check and status changes), Details (why it
 * should work, parameters, robustness tests, history) and Model versions.
 */
export type DetailTab = 'overview' | 'results' | 'rules' | 'review' | 'details' | 'versions';

const TABS: readonly DetailTab[] = [
  'overview',
  'results',
  'rules',
  'review',
  'details',
  'versions',
];

export function asTab(value: string | null | undefined): DetailTab {
  return TABS.includes(value as DetailTab) ? (value as DetailTab) : 'overview';
}

/** A status action: the lifecycle steps, plus the override (UX-23). */
export type DetailAction = LifecycleAction | 'override' | 'review';

export interface ActionButton {
  key: DetailAction;
  label: string;
  primary: boolean;
}

function button(key: DetailAction, label: string, primary = false): ActionButton {
  return { key, label, primary };
}

/**
 * The header's one forward step (UX-23, M9):
 * - retired: Put on trial;
 * - approved: nothing (stepping back lives on the Review tab);
 * - on trial: Approve (primary) once the approval check passed, otherwise an
 *   "Override..." for those who may approve.
 * Retire is never here: it is a quiet button on the Review tab, far from the
 * kill switch at the top of every page.
 */
export function detailActions(
  status: StrategyDetail['status'],
  golivePassed: boolean | null,
  canPromote: boolean,
): ActionButton[] {
  if (status === 'retired') return [button('paper', t(LIFECYCLE.paper.label), true)];
  if (status === 'active') return [];
  if (golivePassed === true) return [button('live', t(LIFECYCLE.live.label), true)];
  return canPromote ? [button('override', t('Override…'))] : [];
}

/** The quiet steps back, on the Review tab: Back on trial and Retire. Never red. */
export function statusActions(status: StrategyDetail['status']): ActionButton[] {
  if (status === 'active') {
    return [button('pause', t(LIFECYCLE.pause.label)), button('stop', t(LIFECYCLE.stop.label))];
  }
  if (status === 'shadow') return [button('stop', t(LIFECYCLE.stop.label))];
  return [];
}

/** Recent orders shown on the page; the Orders page has the rest. */
export const RECENT_ORDERS = 10;

/** A trial (test book) result from its daily value series. */
export interface PaperPerformance {
  totalReturn: number | null;
  maxDrawdown: number | null;
  days: number;
  firstValue: number;
  lastValue: number;
  firstDay: string;
  lastDay: string;
}

export function paperPerformance(rows: readonly PnlRowView[]): PaperPerformance | null {
  if (!rows.length) return null;
  const first = rows[0];
  const last = rows[rows.length - 1];
  return {
    totalReturn: last.cumulative_return ?? null,
    maxDrawdown: rows.reduce((worst, r) => Math.min(worst, r.drawdown), 0),
    // One row per day on trial. The last row's `days_elapsed` counts
    // something else and disagreed with the verdict and chart (NB-13).
    days: rows.length,
    firstValue: first.total_value,
    lastValue: last.total_value,
    firstDay: first.day,
    lastDay: last.day,
  };
}

/** Research-card labels for the metadata enums. */
const PREMISE_LABELS: Record<StrategyMetadataView['premise'], string> = {
  trend: msg('Trends persist'),
  mean_reversion: msg('Prices return to a mean'),
  none: msg('None stated'),
};

export interface HistoryEntry {
  /** `move`: from one status to another, `added`: the first status, `note`: a reason only. */
  shape: 'move' | 'added' | 'note';
  id: number;
  when: string;
  from: string | null;
  to: string | null;
  kind: string;
  actor: string;
  reason: string;
  override: boolean;
  /** Stonks did it on its own, nobody asked for it. */
  automatic: boolean;
  golive: boolean | null;
}

/** Newest first, for the timeline. */
export function historyEntries(
  items: readonly StatusChangeView[],
  meId: string | null = null,
): HistoryEntry[] {
  return [...items]
    .sort((a, b) => b.created_at.localeCompare(a.created_at) || b.id - a.id)
    .map((h) => ({
      shape: h.to_status ? (h.from_status ? 'move' : 'added') : 'note',
      id: h.id,
      when: h.created_at,
      from: h.from_status,
      to: h.to_status,
      kind: h.kind,
      actor: meId !== null && h.actor === `user:${meId}` ? t('You') : changeActor(h),
      reason: h.reason,
      override: h.override,
      automatic: !!h.automatic,
      golive: h.golive_passed,
    }));
}

function metricList(report: SurvivalReportView): { key: string; label: string; value: string }[] {
  return Object.entries(report.metrics).map(([key, value]) => ({
    key,
    label: metricLabel(key),
    value: formatMetric(key, value),
  }));
}

/** Checks the trader does not need to read in the verdict (kept in the approval check). */
const QUIET_CHECKS = new Set(['status', 'hypothesis_recorded']);

/** The verdict's check rows: each approval check with its value and a pass or fail glyph. */
export function verdictCheckRows(report: GoLiveReport | null, strategyId: string): CheckRow[] {
  if (!report) return [];
  return report.checks
    .filter((c) => !QUIET_CHECKS.has(c.name))
    .map((c) => checkRow(c, strategyId, report.source));
}

/**
 * The standfirst under the name, from its trial: "Momentum strategy. Paper,
 * Aug 1, 2026 to Sep 25, 2026: +8.00%, worst drop -5.00%." While it is too
 * early it says "Day 12 of at least 63 on trial." instead, and without a
 * trial record what the status means.
 */
export function detailStandfirst(
  kind: string | null,
  status: StrategyDetail['status'],
  perf: PaperPerformance | null,
  figures: StrategyFigures | null = null,
): string {
  const head = kind ? `${kind}.` : '';
  if (!perf || figures?.unavailable) return `${head} ${openWord(STATUS_MEANING, status)}`.trim();
  const early = earlyWords(figures);
  if (early) return `${head} ${t('{day} on trial.', { day: early })}`.trim();
  const label =
    figuresLabel(figures) ?? `${t('Paper')}, ${periodWords(perf.firstDay, perf.lastDay)}`;
  return `${head} ${t('{label}: {pct}, worst drop {dd}.', {
    label,
    pct: formatPercent(perf.totalReturn, { signed: true }),
    dd: formatPercent(perf.maxDrawdown),
  })}`.trim();
}

/** The stop point in words: "A drawdown past 7.5% (1.5x its backtest)" (REQ-STRAT-MON-7). */
export function quitLimitWords(q: QuitRuleView | null | undefined): string {
  if (!q || q.limit == null) return t('None yet: no backtest drawdown on record');
  const source =
    q.limit_source === 'mc_trades.p95_max_dd'
      ? t('the Monte Carlo worst case')
      : t('{n}x its backtest', { n: q.quit_multiple });
  return t('A drawdown past {limit} ({source})', { limit: formatPercent(q.limit), source });
}

/** What a breach does today, next to the stop point (REQ-STRAT-MON-7). */
export function autoDemoteWords(q: QuitRuleView | null | undefined): string {
  if (!q) return '';
  if (q.auto_demote_setting === 'always') return t('On: a breach moves it back to On trial');
  if (q.auto_demote_setting === 'never') return t('Off: a breach only alerts the admins');
  return q.auto_demote
    ? t(
        'On: someone follows it automatically with real money, so a breach moves it back to On trial',
      )
    : t('Off while no one follows it automatically with real money: a breach alerts the admins');
}

/** How much hangs on it and how often it is reviewed (REQ-STRAT-INV-7). */
export function tierWords(r: StrategyReviewView | null | undefined): string {
  if (!r?.every_days) return '';
  const n = r.every_days;
  if (r.tier === 'real_money')
    return t('Real money. Reviewed every {n} days once approved.', { n });
  if (r.tier === 'paper') {
    return t('Paper or alerts only. Reviewed every {n} days once approved.', { n });
  }
  return t('Research only, nobody follows it. Reviewed every {n} days once approved.', { n });
}

@Component({
  selector: 'app-strategy-detail-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TradingViewScriptPanel,
    AskAssistant,
    GuardedSection,
    DataUpdates,
    TranslatePipe,
    HelpTip,
    ModeStamp,
    RouterLink,
    PageHeader,
    StatusPill,
    ExportButton,
    StatusChangeDialog,
    StageBar,
    StrategyVerdict,
    FollowPanel,
    GoliveCheckList,
    ModelVersionsPanel,
    WhyNotPanel,
    StrategyRules,
    MonthlyReturns,
    PermissionNote,
    PageTabs,
    StatTile,
    FiguresNote,
    RefreshNote,
    TimeSeriesChart,
    CompareWith,
    TrialRerun,
    LiveRecordCard,
    DataTable,
    TableCell,
    SideTag,
    OrderStatus,
    LoadingState,
    EmptyState,
    ErrorState,
    Disclaimer,
  ],
  templateUrl: './strategy-detail.page.html',
  styleUrl: './strategy-detail.page.scss',
})
export class StrategyDetailPage {
  private readonly strategiesApi = inject(StrategiesService);
  private readonly studioApi = inject(StudioService);
  private readonly versionsApi = inject(ModelVersionsService);
  private readonly ordersApi = inject(OrdersService);
  private readonly systemApi = inject(SystemService);
  private readonly subscriptionsApi = inject(SubscriptionsService);
  private readonly portfoliosApi = inject(PortfoliosService);
  private readonly portfolioCtx = inject(PortfolioContextService);
  private readonly toasts = inject(ToastService);
  protected readonly session = inject(SessionService);
  private readonly dialog = viewChild.required(StatusChangeDialog);

  private readonly router = inject(Router);

  /** Route param `:id`. */
  readonly id = input.required<string>();
  /** Query param `?tab=results|review|details|versions` opens that tab. */
  readonly tab = input<string | undefined>(undefined);

  /**
   * Model versions are a builder's tool: shown to those who may run the Lab
   * (F29), and only for a strategy that learns from data (NB-16).
   */
  protected readonly canSeeVersions = computed(
    () => !!this.detail()?.retrainable && this.session.can('lab.run'),
  );
  /** Its model versions, for the header badge (REQ-STRAT-STATE-10). */
  protected readonly versions = resource({
    params: () => {
      const s = this.detail();
      return s && s.status !== 'retired' && this.canSeeVersions() ? { id: s.id } : undefined;
    },
    loader: ({ params }) => this.versionsApi.list(params.id),
  });
  /** The fit still under test. A newer one replaces it, so there is at most one. */
  protected readonly candidate = computed(() =>
    this.versions.hasValue()
      ? (this.versions.value().find((v) => v.status === 'candidate') ?? null)
      : null,
  );
  /** The page's sections, in the console's one tab style (`<app-page-tabs>`, M4). */
  protected readonly tabs = computed<PageTab[]>(() => [
    { id: 'overview', label: msg('Overview') },
    { id: 'results', label: msg('Results') },
    ...(this.isRules() ? [{ id: 'rules', label: msg('Rules') }] : []),
    { id: 'review', label: msg('Review') },
    { id: 'details', label: msg('Details') },
    ...(this.canSeeVersions() ? [{ id: 'versions', label: msg('Model versions') }] : []),
  ]);
  protected readonly shownTab = linkedSignal<DetailTab>(() => asTab(this.tab()));

  /** Switch tabs and keep the choice in the address, so a link opens it. */
  protected setTab(value: string): void {
    const tab = asTab(value);
    this.shownTab.set(tab);
    void this.router.navigate([], {
      queryParams: { tab: tab === 'overview' ? null : tab },
      queryParamsHandling: 'merge',
      replaceUrl: true,
    });
  }

  protected readonly strategy = resource({
    params: () => ({ id: this.id() }),
    loader: ({ params }) => this.strategiesApi.get(params.id),
  });

  /** Audited status changes: its own panel, so a failure never blanks the page. */
  protected readonly history = resource({
    params: () => ({ id: this.id() }),
    loader: ({ params }) => this.strategiesApi.history(params.id),
  });
  /** The last answer stays when a refresh fails (REQ-STRAT-STATE-6). */
  protected readonly historyShown = keepLoaded(this.history, this.id);
  protected readonly timeline = computed(() =>
    historyEntries(this.historyShown() ?? [], this.session.me()?.user_id ?? null),
  );

  /**
   * Its trial record, whatever its status (F28): the test book's figures,
   * value curve, monthly returns, recent trades and the approval check. An
   * approved strategy keeps showing the record it earned on trial.
   */
  protected readonly sheet = resource({
    params: () => ({ id: this.id() }),
    loader: ({ params }) => this.strategiesApi.tearSheet(params.id),
  });
  /** The last answer stays when a refresh fails (REQ-STRAT-STATE-6). */
  protected readonly sheetShown = keepLoaded(this.sheet, this.id);
  private readonly sheetValue = computed(() => this.sheetShown() ?? null);
  /** How to read its figures: source, period, too early, stale, unavailable. */
  protected readonly figures = computed(() => this.sheetValue()?.figures ?? null);
  protected readonly early = computed(() => earlyWords(this.figures()));
  protected readonly unavailable = computed(() => !!this.figures()?.unavailable);

  protected readonly busy = signal<DetailAction | null>(null);

  private readonly strategyShown = keepLoaded(this.strategy, this.id);
  protected readonly detail = computed(() => this.strategyShown() ?? null);
  private readonly status = computed(() => this.detail()?.status ?? null);
  /** A name to read, not the registry id (UX-27). The id sits under Technical details. */
  protected readonly displayName = computed(() =>
    strategyDisplayName(this.detail()?.id ?? this.id(), {
      starter: this.detail()?.starter,
      name: this.detail()?.name,
    }),
  );
  protected readonly historyAction = msg('Full history as a file');
  protected readonly testAction = msg('Test and approve');
  /** Testing again needs `lab.run`: a viewer gets no link to it (REQ-STRAT-UI-8). */
  protected readonly canLab = computed(() => this.session.can('lab.run'));
  /** One verb (F53): back to the draft it came from, else into the lab. */
  protected readonly testAgainLabel = computed(() =>
    this.detail()?.draft_id ? t('Test the draft') : t('Test in the lab'),
  );
  /** Rules built in the Studio can start a new draft of yours (REQ-STRAT-STUDIO-19). */
  protected readonly isRules = computed(
    () => this.detail()?.class_path === 'stonks.strategies.rule_based:RuleStrategy',
  );
  protected readonly copying = signal(false);

  /** A new draft from this strategy's rules, named "Copy of ...", opened. */
  async startDraft(): Promise<void> {
    if (!this.canLab() || this.copying()) return;
    this.copying.set(true);
    try {
      const draft = await this.studioApi.fromStrategy(this.id());
      this.toasts.success(t('Made {name}.', { name: draft.name }));
      await this.router.navigate(['/studio', draft.id]);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.copying.set(false);
    }
  }

  /** "Test again": the Studio draft it came from, else the Lab (NB-09). */
  protected readonly testAgain = computed(() => {
    const draft = this.detail()?.draft_id;
    return draft
      ? { commands: ['/studio', draft], query: { tab: 'test' } }
      : { commands: ['/lab'], query: { strategy: this.id() } };
  });

  /** The broker, read for an approved strategy: the default portfolio may trade real money. */
  protected readonly broker = resource({
    params: () => (this.status() === 'active' ? { live: true } : undefined),
    loader: () => this.systemApi.broker(),
  });
  /**
   * Whether somebody uses it with real money: a follower portfolio at a
   * real-money stage (the approval check counts them), or a real-money system
   * broker. `null` when that could not be read and some portfolio may trade
   * real money. It is said in words. The stamp is about the reader (U-03).
   */
  protected readonly followersRealMoney = computed<boolean | null>(() => {
    const report = this.goliveReport();
    if ((report?.real_money_books ?? 0) > 0) return true;
    if (!this.broker.hasValue()) return report || !this.broker.error() ? false : null;
    const broker = this.broker.value();
    if (isRealMoneyBroker(broker)) return true;
    return report || this.sheet.isLoading() || !tradesRealMoney(broker) ? false : null;
  });
  /** Real money may move with it: the reader's own portfolios are worth reading. */
  private readonly realMoneyAround = computed(() => this.followersRealMoney() !== false);
  /**
   * Your own follows and portfolios, read while somebody trades it with real
   * money, and for the Results tab, which draws each of your results next to
   * its test, on paper too (REQ-LEAD-GAP-2). A failed read shows no stamp and
   * no record, never an error: the strategy's own results stay on the page.
   */
  private readonly ownWanted = computed(
    () => this.realMoneyAround() || this.shownTab() === 'results',
  );
  private readonly own = resource({
    params: () => (this.ownWanted() ? { id: this.id() } : undefined),
    loader: async () => {
      const [follows, books] = await Promise.all([
        this.subscriptionsApi.list(),
        this.portfoliosApi.list(),
      ]);
      return { follows, books };
    },
  });
  /**
   * What the title's stamp says (STRAT-UI-4, U-03): LIVE only when one of
   * the reader's own portfolios trades the strategy with real money, PAPER
   * otherwise, and nothing while that is not known.
   */
  protected readonly stamp = computed<'live' | 'paper' | null>(() => {
    if (this.status() !== 'active' || !this.realMoneyAround()) return 'paper';
    if (!this.own.hasValue()) return null;
    const { follows, books } = this.own.value();
    return tradesYourRealMoney(this.id(), follows, books) ? 'live' : 'paper';
  });
  /** One sentence next to the stamp: whose money, if any, moves with it. */
  protected readonly moneyLine = computed(() => {
    if (this.stamp() === 'live') return t('You follow it with real money.');
    const around = this.status() === 'active' ? this.followersRealMoney() : false;
    if (around === null) {
      return t(
        'Could not read whether its followers trade real money. Reload the page to check again.',
      );
    }
    const own = t('Tested on its own paper book.');
    return around ? `${own} ${t('Some members use it with real money.')}` : own;
  });

  /** You followed it, or changed how: the stamp and the records read again. */
  protected followsChanged(): void {
    if (this.ownWanted()) this.own.reload();
  }

  /** Your portfolios that trade it, real money first, each with its record (REQ-LEAD-GAP-2). */
  protected readonly records = computed(() => {
    if (!this.own.hasValue()) return [];
    const { follows, books } = this.own.value();
    return recordBooks(this.id(), follows, books);
  });

  /** The approval check, from the same read as the trial record. */
  protected readonly goliveReport = computed(() => this.sheetValue()?.golive ?? null);
  protected readonly golivePassed = computed(() => this.goliveReport()?.passed ?? null);
  /**
   * Days on trial: the days of its test book, the one count every page and
   * the verdict use (F11, U-06). What an approved strategy traded since its
   * approval is another count, with its own name in the approval check.
   */
  protected readonly trialDays = computed(
    () => this.figures()?.days ?? this.sheetValue()?.paper.days ?? 0,
  );
  /** Approved without a passing check: the server says so (F10, U-14). */
  protected readonly approvedByOverride = computed(() => !!this.detail()?.approved_by_override);
  /** Trial days the approval check needs, for the follow panel's one line on day counts. */
  protected readonly trialDaysNeeded = computed(
    () => this.goliveReport()?.checks.find((c) => c.name === 'min_days')?.limit ?? null,
  );

  /** One plain verdict (F33): worth following, promising, or not good enough yet. */
  protected readonly verdict = computed<Verdict | null>(() => {
    const s = this.detail();
    const sheet = this.sheetValue();
    if (!s || !sheet) return null;
    const reports = neededReports(s.survival_reports);
    return strategyVerdict({
      status: s.status,
      golive: sheet.golive,
      trial: {
        total_return: sheet.paper.total_return ?? null,
        max_drawdown: sheet.paper.max_drawdown ?? null,
        days: sheet.paper.days,
        too_early: sheet.figures.too_early,
      },
      tests: reports.length
        ? { passed: reports.filter((r) => r.passed).length, total: reports.length }
        : null,
    });
  });
  /** The verdict's Details fold: how many approval checks pass (R13). */
  protected readonly verdictChecks = computed(() => {
    const g = this.goliveReport();
    return g ? traderChecks(g) : null;
  });

  protected readonly curve = computed(() => this.sheetValue()?.curve ?? []);
  protected readonly performance = computed(() =>
    this.unavailable() ? null : paperPerformance(this.curve()),
  );
  protected readonly chartSeries = computed(() =>
    curveSeries(this.curve(), this.sheetValue()?.currency),
  );
  /** The lines the person added to the Results chart (REQ-LEAD-GAP-8). */
  protected readonly compared = signal<readonly ReturnLineView[]>([]);
  protected readonly curveRange = computed(() => {
    const curve = this.curve();
    const start = curve[0]?.day;
    const end = curve.at(-1)?.day;
    return start && end && start < end ? { start, end } : null;
  });
  /** The Results chart: the test book, its weekly rerun and the added lines,
   *  each from the test book's first value. */
  protected readonly resultsSeries = computed(() => {
    const curve = this.curve();
    const currency = this.sheetValue()?.currency;
    const start = curve[0]?.total_value;
    if (start === undefined) return this.chartSeries();
    const [value, ...below] = this.chartSeries();
    return [
      value,
      ...rerunSeries(this.sheetValue()?.rerun, curve, currency),
      ...compareLines(this.compared(), { start, currency }),
      ...below,
    ];
  });
  protected readonly chartSummary = computed(() => {
    const p = this.performance();
    if (!p) return null;
    const currency = this.sheetValue()?.currency;
    const ends = {
      from: formatMoney(p.firstValue, { currency }),
      fromDay: formatDate(p.firstDay),
      to: formatMoney(p.lastValue, { currency }),
      toDay: formatDate(p.lastDay),
    };
    return (
      (quotable(this.figures())
        ? t('Its test book went from {from} on {fromDay} to {to} on {toDay}, a return of {ret}.', {
            ...ends,
            ret: formatPercent(p.totalReturn, { signed: true }),
          })
        : t('Its test book went from {from} on {fromDay} to {to} on {toDay}.', ends)) +
      ' ' +
      t('The worst drop was {dd}.', { dd: formatPercent(p.maxDrawdown) })
    );
  });
  protected readonly resultsSummary = computed(() =>
    curveSummary(this.curve(), !quotable(this.figures())),
  );

  /** The Results tab's figures (the tear sheet's tiles). */
  protected readonly tiles = computed(() => {
    const sheet = this.sheetValue();
    return sheet ? resultTiles(sheet) : [];
  });
  protected readonly tradeColumns: TableColumn<ShadowDecisionView>[] = [
    { key: 'as_of', label: msg('Date'), format: 'date', mobile: 'title' },
    { key: 'side', label: msg('Side'), sortable: false },
    { key: 'ticker', label: msg('Ticker') },
    { key: 'quantity', label: msg('Qty'), format: 'quantity' },
    { key: 'price', label: msg('Price'), format: 'price', currency: (d) => d.currency },
    { key: 'status', label: msg('Status'), mobile: 'hide' },
  ];
  protected readonly tradeKey = (d: ShadowDecisionView) => String(d.id);

  /** Orders it placed in the picked portfolio, newest first. */
  protected readonly orders = resource({
    params: () => {
      const book = bookState(this.portfolioCtx);
      return book === 'pending'
        ? undefined
        : { id: this.id(), portfolio: this.portfolioCtx.selectedId(), book };
    },
    // Someone with no portfolio has no orders to read (the server would answer 404).
    loader: async ({ params }) =>
      params.book === 'none'
        ? { items: [] }
        : this.ordersApi.list({ strategy_id: params.id, limit: RECENT_ORDERS }),
  });
  /** Orders of this strategy in the picked portfolio only: never another one's. */
  protected readonly ordersShown = keepLoaded(
    this.orders,
    () => `${this.id()} ${this.portfolioCtx.selectedId()}`,
  );
  protected readonly orderColumns: TableColumn<OrderView>[] = [
    { key: 'ticker', label: msg('Ticker'), mobile: 'title' },
    { key: 'side', label: msg('Side') },
    { key: 'quantity', label: msg('Qty'), format: 'quantity' },
    { key: 'status', label: msg('Status') },
    { key: 'created_at', label: msg('Placed'), format: 'datetime' },
  ];
  protected readonly orderKey = (o: OrderView) => o.client_id;

  /** What kind of strategy it is, in the Lab's words (NB-16). */
  protected readonly kindName = computed(() => {
    const s = this.detail();
    return s ? s.kind || strategyKindName(s.class_path) : null;
  });
  protected readonly assetWords = computed(() =>
    assetClassWords(this.detail()?.applicable_asset_classes ?? []),
  );

  protected readonly description = computed(() => {
    const s = this.detail();
    if (!s) return t('Verdict, trial results and how to follow it.');
    if (!this.sheetValue()) return `${this.kindName()}. ${strategyStatusWord(s)}.`;
    return detailStandfirst(this.kindName(), s.status, this.performance(), this.figures());
  });
  protected readonly quitWords = computed(() => quitLimitWords(this.detail()?.quit_rule));
  protected readonly demoteWords = computed(() => autoDemoteWords(this.detail()?.quit_rule));
  protected readonly tierWords = computed(() => tierWords(this.detail()?.review));
  protected readonly statusWord = computed(() => {
    const s = this.detail();
    return s ? strategyStatusWord(s) : '';
  });
  protected readonly meaning = computed(() => {
    const s = this.detail();
    return s ? openWord(STATUS_MEANING, s.status) : '';
  });

  /** Any trader may approve: it starts nobody else's trading (S10). */
  protected readonly canPromote = computed(() => this.session.can('strategy.go_live'));
  /** The history files are an admin's (REQ-STRAT-AUD-5). */
  protected readonly canExport = computed(() => this.session.can('audit.read'));
  /** Stepping back, reviewing and swapping stay with its author and admins. */
  protected readonly canManage = computed(
    () => this.session.can('strategy.promote') && !!this.detail()?.can_manage,
  );
  protected readonly managersOnly = MANAGERS_ONLY;
  /**
   * Another member made it: its name and notes are their words, so the page
   * says so and anyone may report it to the admins (REQ-STRAT-SEC-10).
   */
  protected readonly byOther = computed(() =>
    builtByAnotherMember(this.detail()?.created_by, this.session.me()?.user_id),
  );
  protected readonly reporting = signal(false);

  /** Report the strategy to the admins, with a reason (REQ-STRAT-SEC-10). */
  protected async report(): Promise<void> {
    const s = this.detail();
    if (!s || this.reporting()) return;
    const name = this.displayName();
    const body = await this.dialog().open({
      title: t('Report {name} to the admins?', { name }),
      message: t(
        'Say what is wrong with it, for example a misleading name or notes. The admins read it. Nothing about the strategy changes.',
      ),
      confirmLabel: t('Send report'),
      minReason: 1,
      reasonHint: t('What is wrong with it'),
    });
    if (!body) return;
    this.reporting.set(true);
    try {
      await this.strategiesApi.report(s.id, body.reason);
      this.toasts.success(t('Thanks. The admins have your report on {name}.', { name }));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.reporting.set(false);
    }
  }

  protected may(action: DetailAction): boolean {
    return action === 'live' || action === 'override' ? this.canPromote() : this.canManage();
  }

  /** The periodic review in one line (REQ-STRAT-MON-4); empty unless approved. */
  protected readonly reviewLine = computed(() => {
    const s = this.detail();
    if (!s || s.status !== 'active') return '';
    const r = s.review;
    const last = r?.last_reviewed_at
      ? t('Last reviewed on {date}.', { date: r.last_reviewed_at })
      : r?.approved_at
        ? t('Approved on {date}, not reviewed since.', { date: r.approved_at })
        : t('Not reviewed yet.');
    const watched = r?.last_outcome === 'watch' ? ` ${t('It is being watched closely.')}` : '';
    if (!r?.next_review_on)
      return `${last}${watched} ${t('Mark it reviewed to set the next date.')}`;
    return r.due
      ? `${last}${watched} ${t('The review was due on {date}. Trading goes on while it waits.', { date: r.next_review_on })}`
      : `${last}${watched} ${t('Next review by {date}.', { date: r.next_review_on })}`;
  });

  /**
   * Record what the periodic review found (REQ-STRAT-MON-5): the next one
   * counts from today. Watching and retiring ask for a reason first.
   */
  protected async review(outcome: ReviewOutcome): Promise<void> {
    const s = this.detail();
    if (!s || this.busy() !== null) return;
    const name = this.displayName();
    let reason = '';
    if (outcome !== 'passed') {
      const body = await this.dialog().open(reviewOptions(outcome, name));
      if (!body) return;
      reason = body.reason;
    }
    this.busy.set('review');
    try {
      await this.strategiesApi.markReviewed(s.id, outcome, reason);
      this.toasts.success(reviewDone(outcome, name));
      this.strategy.reload();
      if (outcome === 'retire') {
        this.history.reload();
        this.sheet.reload();
      }
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(null);
    }
  }

  /** The header's forward step, in the order offered. */
  protected readonly actions = computed<ActionButton[]>(() => {
    const s = this.detail();
    return s ? detailActions(s.status, this.golivePassed(), this.canPromote()) : [];
  });
  /** The quiet steps back on the Review tab. */
  protected readonly backActions = computed<ActionButton[]>(() => {
    const s = this.detail();
    return s ? statusActions(s.status) : [];
  });

  protected readonly research = computed(() => {
    const m = this.detail()?.metadata;
    if (!m) return null;
    return {
      // What was written before the lab run, else what the kind itself says.
      hypothesis: (this.provenance()?.hypothesis ?? m.hypothesis).trim(),
      family: ALPHA_FAMILY_LABELS[m.alpha_family]
        ? t(ALPHA_FAMILY_LABELS[m.alpha_family])
        : m.alpha_family,
      premise: PREMISE_LABELS[m.premise] ? t(PREMISE_LABELS[m.premise]) : m.premise,
      horizon: m.label_horizon_bars,
      history: m.required_history_bars,
    };
  });

  /** What it is not built for, from its card, premortem and approval check (REQ-STRAT-INV-5). */
  protected readonly limits = computed(() =>
    knownLimits(this.detail(), this.goliveReport()?.checklist),
  );

  /** The lab run that put it here (REQ-STRAT-INV-4). */
  protected readonly provenance = computed(() => this.detail()?.provenance ?? null);
  protected readonly testedOver = computed(() => testedOver(this.provenance()));
  protected readonly provenancePeriod = computed(() =>
    periodWords(this.provenance()?.tested_from, this.provenance()?.tested_to),
  );

  protected readonly params = computed(() => {
    const s = this.detail();
    if (!s) return [];
    return Object.entries(s.params).map(([key, value]) => ({
      key,
      label: humanize(key),
      value: formatParam(value),
    }));
  });

  protected readonly reports = computed(() =>
    (this.detail()?.survival_reports ?? []).map((r) => ({
      ...r,
      label: testLabel(r.test_id),
      metricList: metricList(r),
    })),
  );

  protected readonly reportSummary = computed(() => {
    const reports = neededReports(this.detail()?.survival_reports ?? []);
    if (!reports.length) return null;
    const passed = reports.filter((r) => r.passed).length;
    return {
      passed,
      total: reports.length,
      allPassed: passed === reports.length,
      label: t('{passed} of {total} passed', { passed, total: reports.length }),
    };
  });

  protected readonly date = formatDate;
  protected readonly dateTime = formatDateTime;
  protected readonly utc = utcTime;
  protected pct(value: number | null, signed = false): string {
    return formatPercent(value, { signed });
  }

  protected async run(action: DetailAction): Promise<void> {
    const s = this.detail();
    if (!s || this.busy() || !this.may(action) || action === 'review') return;
    const done =
      action === 'live' || action === 'override'
        ? await this.promote(s.id, action === 'override')
        : await this.demote(action, s);
    if (!done) return;
    this.strategy.reload();
    this.history.reload();
    this.sheet.reload();
  }

  /** Your portfolios that trade it (not alerts only), each stamped, for the ticket. */
  private async followers(id: string): Promise<TicketBook[]> {
    return followerBooks(id, await this.subscriptionsApi.list(), this.portfolioCtx.options());
  }

  private async promote(id: string, overrideFirst: boolean): Promise<boolean> {
    const name = this.displayName();
    const result = await promoteThroughGate({
      id,
      name,
      dialog: this.dialog(),
      toasts: this.toasts,
      golive: () => this.strategiesApi.golive(id),
      promote: (body) => this.strategiesApi.promote(id, body, true),
      broker: () => this.systemApi.broker(),
      followers: () => this.followers(id),
      overrideFirst,
      title: t('Approve {name}?', { name }),
      message: t('It trades for its followers from the next trading run.'),
      confirmLabel: t(LIFECYCLE.live.label),
      busy: (on) => this.busy.set(on ? (overrideFirst ? 'override' : 'live') : null),
    });
    if (!result) return false;
    this.toasts.success(withNotified(LIFECYCLE.live.done(name), result.notified));
    return true;
  }

  private async demote(action: LifecycleAction, s: { id: string }) {
    const name = this.displayName();
    const words = LIFECYCLE[action];
    const body = await this.dialog().open(
      action === 'pause' || action === 'stop'
        ? demoteOptions(action, name)
        : {
            title: t('Put {name} on trial?', { name }),
            message: t(
              'The system paper-tests it on its own test book from the next trading run. No portfolio trades it until someone approves it.',
            ),
            confirmLabel: t(words.label),
            minReason: 1,
          },
    );
    if (!body) return false;
    this.busy.set(action);
    try {
      const changed = await (action === 'stop'
        ? this.strategiesApi.retire(s.id, body)
        : this.strategiesApi.shadow(s.id, body));
      this.toasts.success(withNotified(words.done(name), changed.notified));
      return true;
    } catch {
      return false; // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(null);
    }
  }
}

/** The sheet that asks why a review ends in watching or retiring (REQ-STRAT-MON-5). */
function reviewOptions(outcome: 'watch' | 'retire', name: string): StatusChangeOptions {
  if (outcome === 'watch')
    return {
      title: t('Keep watching {name}?', { name }),
      message: t(
        'It keeps trading. The review is recorded with your reason, and the page says it is being watched.',
      ),
      confirmLabel: t('Keep watching'),
      minReason: 1,
      reasonHint: t('What should the next reviewer look at?'),
    };
  return { ...demoteOptions('stop', name), confirmLabel: t('Retire after review') };
}

function reviewDone(outcome: ReviewOutcome, name: string): string {
  if (outcome === 'watch') return t('Review recorded. {name} is being watched.', { name });
  if (outcome === 'retire') return t('Review recorded. {name} is retired.', { name });
  return t('Marked reviewed.');
}

/** The success toast and who the change told (REQ-STRAT-STATE-9). */
export function withNotified(done: string, notified: NotifiedView | null | undefined): string {
  const told = notifiedWords(notified);
  return told ? `${done} ${told}` : done;
}
