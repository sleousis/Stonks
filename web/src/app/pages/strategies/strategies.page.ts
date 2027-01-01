import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';

import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import type {
  LeaderboardRow,
  ShadowPnlSummary,
  StrategyFigures,
  StrategyStatus,
  StrategySummary,
} from '../../api/models';
import { ShadowService } from '../../api/shadow.service';
import { StrategiesService } from '../../api/strategies.service';
import { SystemService } from '../../api/system.service';
import { ToastService } from '../../core/notify/toast.service';
import { SubscriptionsService, type SubscriptionView } from '../../api/subscriptions.service';
import { isoDay } from '../../core/format/format';
import { mapSettledLimit } from '../../core/http/map-limit';
import { SessionService } from '../../core/auth/session.service';
import { PortfolioContextService, liveIn } from '../../core/portfolio/portfolio-context.service';
import { UpdatedAgo, autoRefresh } from '../../shared/auto-refresh';
import { liveReads } from '../../shared/live-reads';
import { modeLabel, statusWord } from '../../shared/governance-labels';
import { Disclaimer } from '../../shared/ui/disclaimer';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { PageHeader } from '../../shared/ui/page-header';
import { ExportButton } from '../../shared/ui/export-button';
import { StatusPill } from '../../shared/ui/status-pill';
import { type PageTab, PageTabs } from '../../shared/ui/page-tabs';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { DaysRing } from '../../shared/ui/days-ring';
import { Sparkline } from '../../shared/chart/sparkline';
import { explainsNoReturn, quotable } from '../../shared/strategy-figures';
import { keepLoaded } from '../../shared/ui/data-table/keep-latest';
import { StrategyReturn } from '../../shared/ui/figures-note';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { DECISION_ORDER, type Decision, decisionOf } from './decision';
import { DecisionPill } from './decision-pill';
import {
  STATUS_FILTERS,
  asStatus,
  builtByAnotherMember,
  strategyDisplayName,
  strategyKindName,
} from './strategy-format';
import { LibraryView } from './views/library-view';
import { OnTrialView } from './views/on-trial-view';
import { RankedView } from './views/ranked-view';
import { ReviewView } from './views/review-view';
import { PermissionNote } from '../../shared/ui/permission-note';

/** Enough for any realistic registry; filters, search and paging then run in the browser. */
const FETCH_LIMIT = 500;
/** Trend lines drawn at most: one small read per strategy with a test book. */
export const SPARK_MAX = 40;
/** Days the trend line covers. */
export const SPARK_DAYS = 60;
/** Calendar days to ask for, enough for SPARK_DAYS trading days. */
const SPARK_SINCE_DAYS = 92;
/** History reads in flight at once. */
const SPARK_CONCURRENCY = 6;

/** How you follow a strategy, for the Following column. */
export interface Following {
  /** "Alerts only", "Paper", "Approve each trade", "Automatic" or "Paused". */
  words: string;
  /** null: no stamp (alerts only, paused); else whether real money moves. */
  live: boolean | null;
}

/** The change over a trend line, for sorting by it; null without two points. */
export function curveReturn(curve: readonly number[] | null | undefined): number | null {
  if (!curve || curve.length < 2 || !curve[0]) return null;
  return curve[curve.length - 1] / curve[0] - 1;
}

/** A registry row with its trial result, when it has a test book. */
export interface StrategyRow extends StrategySummary {
  /** The name to show (UX-27): a starter's title, else from the id. */
  name: string;
  /** A starter strategy's one-line summary. */
  summary: string | null;
  kind: string;
  /** Null while it is too early to quote or cannot be worked out. */
  paper_return: number | null;
  max_drawdown: number | null;
  /** Where its return was earned, its period, too early, stale, unavailable. */
  figures: StrategyFigures | null;
  paper_days: number | null;
  /** The last 60 days of its test book value, for the trend line. */
  curve: number[] | null;
  following: Following | null;
  /** The one decision pill (F14): Approved, Ready to approve, Needs more data... */
  decision: Decision;
}

/**
 * Join the registry with the paper P&L summaries and the ranking's check
 * results by strategy id. Without a ranking row the decision comes from the
 * status and trial result alone.
 */
export function withPerformance(
  items: readonly StrategySummary[],
  paper: readonly ShadowPnlSummary[],
  board: readonly LeaderboardRow[] = [],
): StrategyRow[] {
  const byId = new Map(paper.map((p) => [p.strategy_id, p]));
  const checks = new Map(board.map((r) => [r.strategy_id, r]));
  return items.map((s) => {
    const p = byId.get(s.id);
    const c = checks.get(s.id);
    // The ranking covers every strategy and tells admins why one has no
    // figures; the test book's own summary is there when the ranking is not.
    const figures = c?.figures ?? p?.figures ?? null;
    const quote = quotable(figures);
    return {
      ...s,
      name: strategyDisplayName(s.id, { starter: s.starter, name: s.name }),
      summary: s.starter?.summary ?? null,
      kind: s.kind || strategyKindName(s.class_path),
      paper_return: quote ? (p?.cumulative_return ?? null) : null,
      max_drawdown: quote ? (p?.max_drawdown ?? null) : null,
      figures,
      paper_days: p ? p.days : null,
      curve: null,
      following: null,
      decision: decisionOf({
        status: s.status,
        approved_by_override: s.approved_by_override,
        golive_passed: c?.golive_passed ?? null,
        survival_passed: c?.survival_passed ?? null,
        survival_total: c?.survival_total ?? null,
        days: p?.days ?? null,
      }),
    };
  });
}

/**
 * How you follow each strategy: the subscription in the picked portfolio
 * first, else any. Automatic and Approve each trade carry the LIVE stamp
 * only when that portfolio trades real money.
 */
export function followingByStrategy(
  subs: readonly SubscriptionView[],
  pickedId: string | null,
  isLive: (portfolioId: string | null) => boolean,
): Map<string, Following> {
  const best = new Map<string, SubscriptionView>();
  for (const s of subs) {
    const prev = best.get(s.strategy_id);
    const picked = (x: SubscriptionView) => x.portfolio_id === pickedId;
    if (!prev || (!picked(prev) && picked(s)) || (!prev.enabled && s.enabled)) {
      best.set(s.strategy_id, s);
    }
  }
  const out = new Map<string, Following>();
  for (const [id, s] of best) {
    if (!s.enabled) out.set(id, { words: t('Paused'), live: null });
    else if (s.mode === 'notify') out.set(id, { words: modeLabel('notify'), live: null });
    else if (s.mode === 'paper') out.set(id, { words: modeLabel('paper'), live: false });
    else out.set(id, { words: modeLabel(s.mode), live: isLive(s.portfolio_id) });
  }
  return out;
}

/**
 * The standfirst, from the data: "3 approved, 2 on trial." It names no
 * leader: a return alone never ranks strategies (REQ-STRAT-INV-8). Retired
 * strategies are counted only when nothing else is.
 */
export function strategiesStandfirst(rows: readonly StrategyRow[]): string {
  if (!rows.length) return t('No strategies yet. Build one, or test one in the lab.');
  const count = (s: StrategyStatus) => rows.filter((r) => r.status === s).length;
  const parts = [
    count('active') ? t('{n} approved', { n: count('active') }) : null,
    count('shadow') ? t('{n} on trial', { n: count('shadow') }) : null,
  ].filter((p): p is string => p !== null);
  const head = parts.length ? parts.join(', ') : t('{n} retired', { n: count('retired') });
  return `${capitalise(head)}.`;
}

function capitalise(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** The page's views (F2): `?view=` picks one, All when absent. */
export type StrategiesView = 'all' | 'library' | 'ranked' | 'on-trial' | 'review';

const VIEWS: readonly { id: StrategiesView; label: string; approver?: boolean }[] = [
  { id: 'all', label: msg('All') },
  { id: 'library', label: msg('Library') },
  { id: 'ranked', label: msg('Ranked') },
  { id: 'on-trial', label: msg('On trial') },
  { id: 'review', label: msg('To review'), approver: true },
];

/** A `?view=` value as a view this person may see; anything else is All. */
export function asView(value: string | null | undefined, approver: boolean): StrategiesView {
  const view = VIEWS.find((v) => v.id === value);
  return view && (!view.approver || approver) ? view.id : 'all';
}

/** The header's standfirst before a view has loaded its data. */
const VIEW_LEADS: Readonly<Record<StrategiesView, string>> = {
  all: msg('Every strategy, its status and how it does on trial.'),
  library: msg('Every strategy and built-in idea, by how far each was checked.'),
  ranked: msg('Every strategy side by side, ranked by its verdict.'),
  'on-trial': msg('Each strategy on its own paper test book, next to your portfolio.'),
  review: msg('Strategies on trial and whether each is ready to approve.'),
};

/**
 * Strategies (`/strategies`, F2): one page with five views.
 *
 * - All: the reference table. Filter pills with counts, a search, and one
 *   row per strategy with its one decision pill, trial return, a 60-day trend
 *   line, worst drop, days on trial and how you follow it. On phones each
 *   row is a card.
 * - Library: every strategy and built-in idea by evidence level.
 * - Ranked (was Leaderboard): side by side, ranked by verdict.
 * - On trial (was Trial results): each test book against your portfolio.
 * - To review (was Strategy review, traders and admins): the approval queue.
 *
 * `?view=` keeps the view in the address, so old links redirect here.
 * Every view refreshes itself (F119).
 */
@Component({
  selector: 'app-strategies-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    PermissionNote,
    TranslatePipe,
    RouterLink,
    PageHeader,
    PageTabs,
    DataTable,
    TableCell,
    DecisionPill,
    StatusPill,
    ModeStamp,
    Sparkline,
    StrategyReturn,
    RefreshNote,
    DaysRing,
    UpdatedAgo,
    ExportButton,
    LibraryView,
    RankedView,
    OnTrialView,
    ReviewView,
    LoadingState,
    EmptyState,
    ErrorState,
    Disclaimer,
  ],
  templateUrl: './strategies.page.html',
  styleUrl: './strategies.page.scss',
})
export class StrategiesPage {
  private readonly strategiesApi = inject(StrategiesService);
  private readonly shadowApi = inject(ShadowService);
  private readonly subscriptionsApi = inject(SubscriptionsService);
  private readonly portfolioCtx = inject(PortfolioContextService);
  private readonly session = inject(SessionService);
  protected readonly buildAction = msg('Build and test');
  protected readonly exportAction = msg('The strategy list as a file');
  private readonly systemApi = inject(SystemService);
  private readonly toasts = inject(ToastService);
  /** Building and testing strategies need `lab.run` (REQ-STRAT-UI-8). */
  protected readonly canLab = computed(() => this.session.can('lab.run'));
  /** An empty registry offers the starter set to admins only (REQ-STRAT-STATE-2). */
  protected readonly canInstallStarters = computed(() => this.session.isAdmin());
  protected readonly installing = signal(false);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);

  /** Query params (`?view=ranked`, `?status=shadow&q=mom`), so views and filters survive links and back. */
  readonly view = input<string | undefined>();
  readonly status = input<string | undefined>();
  readonly q = input<string | undefined>();
  /** `?strategy=<id>` opens On trial on that strategy (old /paper and /shadow links). */
  readonly strategy = input<string | undefined>();

  /** Any trader may approve, so any trader sees the queue (S10). */
  protected readonly canApprove = computed(() => this.session.can('strategy.go_live'));
  /** The inventory file is an admin's (REQ-STRAT-INV-6). */
  protected readonly canExport = computed(() => this.session.can('audit.read'));
  protected readonly exportLabel = msg('Download the list');

  // Views ----------------------------------------------------------------------
  protected readonly tabs = computed<PageTab[]>(() =>
    VIEWS.filter((v) => !v.approver || this.canApprove()).map((v) => ({
      id: v.id,
      label: v.label,
    })),
  );
  protected readonly shownView = linkedSignal<StrategiesView>(() =>
    asView(this.view(), this.canApprove()),
  );
  /** The standfirst a view built from its data, set through its `lead` output. */
  protected readonly viewLead = signal<{ view: StrategiesView; text: string } | null>(null);
  protected readonly description = computed(() => {
    const view = this.shownView();
    if (view === 'all') return this.standfirst();
    const lead = this.viewLead();
    return lead?.view === view ? lead.text : t(VIEW_LEADS[view]);
  });

  protected setView(value: string | null): void {
    const view = asView(value, this.canApprove());
    this.shownView.set(view);
    this.router
      .navigate([], {
        relativeTo: this.route,
        queryParams: {
          view: view === 'all' ? null : view,
          status: view === 'all' ? (this.statusFilter() ?? null) : null,
          q: view === 'all' ? this.search().trim() || null : null,
          strategy: view === 'on-trial' ? (this.strategy() ?? null) : null,
        },
        replaceUrl: true,
      })
      .catch(() => undefined);
  }

  protected setLead(view: StrategiesView, text: string): void {
    this.viewLead.set({ view, text });
  }

  /** Another member made it: the row says so (REQ-STRAT-SEC-10). */
  protected builtByOther(s: Pick<StrategySummary, 'created_by'>): boolean {
    return builtByAnotherMember(s.created_by, this.session.me()?.user_id);
  }

  /** Put the three starter strategies on trial, then read the list again. */
  protected async installStarters(): Promise<void> {
    if (this.installing() || !this.canInstallStarters()) return;
    this.installing.set(true);
    try {
      const done = await this.systemApi.installStarterSet();
      this.toasts.success(
        done.registered.length
          ? t('{n} starter strategies are on trial.', { n: done.registered.length })
          : t('The starter strategies are already in the list.'),
      );
      this.strategies.reload();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.installing.set(false);
    }
  }

  // All view ---------------------------------------------------------------------
  private readonly isAll = computed(() => this.shownView() === 'all');

  protected readonly statusFilter = linkedSignal<StrategyStatus | null>(() =>
    asStatus(this.status()),
  );
  protected readonly search = linkedSignal(() => this.q() ?? '');
  protected readonly filters = STATUS_FILTERS;

  /** Every strategy in one read: the pills count them and filter in the browser. */
  protected readonly strategies = resource({
    params: () => (this.isAll() ? {} : undefined),
    loader: () => this.strategiesApi.list({ limit: FETCH_LIMIT }),
  });

  /**
   * When the one read was cut off at FETCH_LIMIT, a picked status is read
   * on its own, as before the redesign, so the cap counts per status and
   * no strategy of that status goes missing.
   */
  protected readonly byStatus = resource({
    params: () => {
      const status = this.statusFilter();
      if (!status || !this.strategies.hasValue()) return undefined;
      const all = this.strategies.value();
      return all.total > all.items.length ? { status } : undefined;
    },
    loader: ({ params }) => this.strategiesApi.list({ status: params.status, limit: FETCH_LIMIT }),
  });

  /**
   * Paper return, drawdown and days of every paper book. Its own read, so
   * the list still shows when it fails (the columns stay empty).
   */
  protected readonly paper = resource({
    params: () => (this.isAll() ? {} : undefined),
    loader: () => this.shadowApi.pnlSummaries({ limit: FETCH_LIMIT }),
  });

  /**
   * The ranking's check results (approval check, robustness tests), for the
   * one decision pill. A failure leaves the pill on the status alone.
   */
  protected readonly checks = resource({
    params: () => (this.isAll() ? {} : undefined),
    loader: () => this.strategiesApi.leaderboard({ sort: 'verdict', include_retired: true }),
  });

  /** Your subscriptions, for the Following column. A failure leaves it empty. */
  protected readonly subscriptions = resource({
    params: () => (this.isAll() ? {} : undefined),
    loader: () => this.subscriptionsApi.list(),
  });

  /** The strategies worth a trend line: those with a test book, most days first. */
  private readonly sparkIds = computed(
    () =>
      this.paper.hasValue()
        ? [...this.paper.value().items]
            .filter((p) => p.days > 1)
            .sort((a, b) => b.days - a.days)
            .slice(0, SPARK_MAX)
            .map((p) => p.strategy_id)
        : undefined,
    { equal: (a, b) => a?.join() === b?.join() },
  );

  /** Each test book's last 60 values, settled one by one: a failed read draws no line. */
  protected readonly curves = resource({
    params: () => (this.sparkIds()?.length ? { ids: this.sparkIds()! } : undefined),
    loader: async ({ params }) => {
      // About 60 trading days back, six reads at a time.
      const since = isoDay(new Date(Date.now() - SPARK_SINCE_DAYS * 86_400_000));
      const settled = await mapSettledLimit(params.ids, SPARK_CONCURRENCY, (id) =>
        this.shadowApi.pnl(id, { since }),
      );
      const out = new Map<string, number[]>();
      settled.forEach((r, i) => {
        if (r.status === 'fulfilled') {
          out.set(
            params.ids[i],
            r.value.rows.slice(-SPARK_DAYS).map((row) => row.total_value),
          );
        }
      });
      return out;
    },
  });

  // What each read answered last: a failed refresh never takes rows or
  // figures off the screen (REQ-STRAT-STATE-6).
  protected readonly listShown = keepLoaded(this.strategies);
  private readonly paperShown = keepLoaded(this.paper);
  private readonly checksShown = keepLoaded(this.checks);
  private readonly subscriptionsShown = keepLoaded(this.subscriptions);
  private readonly curvesShown = keepLoaded(this.curves);
  /** Something on the list could not be read again: what shows is older. */
  protected readonly refreshFailed = computed(
    () =>
      (!!this.strategies.error() && !!this.listShown()) ||
      (!!this.paper.error() && !!this.paperShown()) ||
      (!!this.checks.error() && !!this.checksShown()) ||
      (!!this.subscriptions.error() && !!this.subscriptionsShown()),
  );
  /** The trial results never loaded: those columns are empty. */
  protected readonly noResults = computed(() => !!this.paper.error() && !this.paperShown());

  protected retryAll(): void {
    for (const r of [this.strategies, this.paper, this.checks, this.subscriptions]) {
      if (r.error()) r.reload();
    }
  }

  private readonly following = computed(() => {
    const subs = this.subscriptionsShown();
    if (!subs) return new Map<string, Following>();
    const portfolios = this.portfolioCtx.options();
    return followingByStrategy(
      subs,
      this.portfolioCtx.selectedId(),
      // A portfolio the list cannot speak for never reads as paper.
      (id) => liveIn(portfolios, id) ?? true,
    );
  });

  private readonly rows = computed<StrategyRow[]>(() => {
    const list = this.listShown();
    if (!list) return [];
    const paper = this.paperShown()?.items ?? [];
    const curves = this.curvesShown() ?? null;
    const following = this.following();
    const status = this.statusFilter();
    const own = this.byStatus.hasValue() ? this.byStatus.value() : null;
    // The status read, while it answers for the picked status, adds the
    // rows the cut-off read left out.
    const items = list.items;
    const merged =
      own && status && own.items.every((s) => s.status === status)
        ? [...items.filter((s) => s.status !== status), ...own.items]
        : items;
    const board = this.checksShown()?.rows ?? [];
    return withPerformance(merged, paper, board).map((r) => ({
      ...r,
      curve: curves?.get(r.id) ?? null,
      following: following.get(r.id) ?? null,
    }));
  });

  /** How many strategies each pill holds. */
  protected readonly counts = computed(() => {
    const rows = this.rows();
    const n = (s: StrategyStatus) => rows.filter((r) => r.status === s).length;
    return { all: rows.length, active: n('active'), shadow: n('shadow'), retired: n('retired') };
  });
  protected countOf(value: StrategyStatus | null): number {
    const c = this.counts();
    return value ? c[value] : c.all;
  }

  protected readonly visible = computed<StrategyRow[]>(() => {
    const status = this.statusFilter();
    const items = status ? this.rows().filter((r) => r.status === status) : this.rows();
    const q = this.search().trim().toLowerCase();
    if (!q) return items;
    return items.filter(
      (s) =>
        s.id.toLowerCase().includes(q) ||
        s.name.toLowerCase().includes(q) ||
        (s.summary ?? '').toLowerCase().includes(q) ||
        s.kind.toLowerCase().includes(q) ||
        s.class_path.toLowerCase().includes(q) ||
        s.applicable_asset_classes.some((a) => a.toLowerCase().includes(q)),
    );
  });

  protected readonly countLabel = computed(() => {
    if (!this.listShown()) return null;
    const total = this.rows().length;
    const shown = this.visible().length;
    if (shown === total) {
      return total === 1 ? t('1 strategy') : t('{n} strategies', { n: total });
    }
    return total === 1
      ? t('{shown} of 1 strategy', { shown })
      : t('{shown} of {total} strategies', { shown, total });
  });

  protected readonly standfirst = computed(() =>
    this.listShown()
      ? strategiesStandfirst(this.rows())
      : t('Every strategy, its status and how it does on trial.'),
  );

  protected readonly columns: TableColumn<StrategyRow>[] = [
    { key: 'id', label: msg('Strategy'), mobile: 'title', value: (s) => s.name, help: false },
    {
      key: 'status',
      label: msg('Status'),
      mobile: 'inline',
      help: false,
      hoist: 'never',
      value: (s) => DECISION_ORDER[s.decision.id],
    },
    {
      key: 'paper_return',
      label: msg('Trial return'),
      format: 'signedPercent',
      digits: 2,
      hoist: 'never',
      keepEmpty: (s) => explainsNoReturn(s.figures),
      // Phones: the return and its trend line on the right (REQ-STRAT-UI-6).
      mobile: 'figure',
    },
    {
      key: 'curve',
      label: msg('Last 60 days'),
      mobile: 'figure',
      help: false,
      hoist: 'never',
      // Sorts by the change over the line it draws.
      value: (s) => curveReturn(s.curve),
    },
    {
      key: 'max_drawdown',
      label: msg('Worst drop'),
      format: 'percent',
      digits: 2,
      tone: true,
      mobile: 'hide',
    },
    { key: 'paper_days', label: msg('Days on trial'), format: 'integer', mobile: 'hide' },
    {
      key: 'following',
      label: msg('Following'),
      mobile: 'inline',
      help: false,
      value: (s) => s.following?.words ?? null,
    },
    // Shown under the name already: here only so the filter finds it.
    {
      key: 'kind',
      label: msg('Kind'),
      priority: 3,
      group: msg('About'),
      help: false,
      searchable: true,
    },
    { key: 'created_at', label: msg('Added'), format: 'date', mobile: 'hide' },
    {
      key: 'summary',
      label: msg('About'),
      priority: 3,
      group: msg('About'),
      help: false,
      value: (s) => s.summary,
    },
  ];
  protected readonly strategyKey = (s: StrategyRow) => s.id;

  /** "approved", "on trial" or "retired", for the empty filter message. */
  protected readonly filterWord = computed(() => {
    const status = this.statusFilter();
    return statusWord(status).toLowerCase();
  });

  /** Every All-view read refreshes each minute while the tab is visible (F119). */
  protected readonly auto = autoRefresh(() =>
    this.isAll() ? [this.strategies, this.paper, this.checks, this.subscriptions] : [],
  );

  constructor() {
    // The Following column keeps up with a follow changed elsewhere (REQ-QUAL-LIFT-5).
    liveReads('follows', () => (this.isAll() ? [this.subscriptions] : []));
  }

  protected setStatus(value: StrategyStatus | null): void {
    this.statusFilter.set(value);
    this.syncUrl();
  }

  protected setSearch(value: string): void {
    this.search.set(value);
    this.syncUrl();
  }

  protected onSearchInput(event: Event): void {
    this.setSearch((event.target as HTMLInputElement).value);
  }

  private syncUrl(): void {
    this.router
      .navigate([], {
        relativeTo: this.route,
        queryParams: { status: this.statusFilter() ?? null, q: this.search().trim() || null },
        queryParamsHandling: 'merge',
        replaceUrl: true,
      })
      .catch(() => undefined);
  }
}
