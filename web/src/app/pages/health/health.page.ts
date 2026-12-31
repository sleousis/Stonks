import { DOCUMENT } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  inject,
  linkedSignal,
  resource,
  signal,
  viewChild,
} from '@angular/core';

import { RouterLink } from '@angular/router';

import { HealthService } from '../../api/health.service';
import { IngestService } from '../../api/ingest.service';
import type { HealthReportView, IngestRunView } from '../../api/models';
import { ScheduleService } from '../../api/schedule.service';
import { StrategiesService } from '../../api/strategies.service';
import { TicksService } from '../../api/ticks.service';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import {
  formatAgo,
  formatDate,
  formatDateTime,
  formatTime,
  formatWeekday,
} from '../../core/format/format';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { FirstView } from '../../shared/first-view';
import { autoRefresh } from '../../shared/auto-refresh';
import { BusyButton } from '../../shared/ui/busy-button';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { toTraderWords } from '../../shared/governance-labels';
import { AlertsPanel } from '../../shared/ui/alerts-panel';
import { FlapFigure } from '../../shared/ui/flap-figure';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PageHeader } from '../../shared/ui/page-header';
import { PermissionNote } from '../../shared/ui/permission-note';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { type CheckFailure, CheckList, type CheckListItem } from '../../shared/ui/check-list';
import { allGood, checkSentence, tallyChecks } from '../../shared/check-status';
import { kindLabel } from '../data/data-labels';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import { GatewayPanel } from './gateway-panel';
import { HealthTabs } from './health-tabs';
import {
  CHECK_ACTIONS,
  type FreshnessRow,
  type HealthLevel,
  LEVEL_LABEL,
  LEVEL_TONE,
  SCHEDULER_CHECK,
  checkLevel,
  checkMeaning,
  checkPill,
  checkState,
  checkThreshold,
  checkTitle,
  degradedLink,
  degradedTitle,
  plainDetail,
  reportAge,
  splitChecks,
  checkGroups,
  checkGroupsText,
  lastRunAge,
  schedulerCheck,
  worstLevel,
} from './health-state';
import { PriceCheckPanel } from './price-check-panel';
import { ReconcilePanel } from './reconcile-panel';
import { DeploysService } from '../../api/deploys.service';
import { versionText } from '../../shared/version-text';

const RECENT_FAILURES = 10;

/**
 * System > Overview: is the system well. One verdict band, the checks (the
 * scheduler first: no "All good" while no run will fire, F6), strategies and
 * runs at a glance (from the old Dashboard, F22), the panels, then data
 * freshness. Failures open inline where they are counted, never as sections
 * of their own (F82): a failed check's data updates in its row, the latest
 * failed trading runs under their count, each linked to its page. Reloads
 * every minute.
 */
@Component({
  selector: 'app-health-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    FirstView,
    GuardedSection,
    RouterLink,
    PageHeader,
    StatusPill,
    DataTable,
    TableCell,
    LoadingState,
    EmptyState,
    ErrorState,
    AlertsPanel,
    GatewayPanel,
    ReconcilePanel,
    PriceCheckPanel,
    PermissionNote,
    TickerInput,
    CheckList,
    FlapFigure,
    HealthTabs,
    TranslatePipe,
  ],
  templateUrl: './health.page.html',
  styleUrl: './health.page.scss',
})
export class HealthPage {
  private readonly healthApi = inject(HealthService);
  private readonly deploysApi = inject(DeploysService);
  private readonly ingestApi = inject(IngestService);
  private readonly ticksApi = inject(TicksService);
  private readonly scheduleApi = inject(ScheduleService);
  private readonly strategiesApi = inject(StrategiesService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly halts = inject(HaltStateService);
  protected readonly session = inject(SessionService);

  /** Running the checks can open or clear the operational halt: admins only. */
  protected readonly canRunChecks = computed(() => this.session.can('operations.run'));
  protected readonly runningChecks = signal(false);

  /** Tickers for the freshness checks; empty means the production universe. */
  protected readonly tickers = signal<string[]>([]);
  /** The ticker field's value; Check makes it the report's tickers. */
  protected readonly tickerDraft = signal<string[]>([]);
  protected readonly tickerHint = computed(() => {
    const limit = this.threshold('freshness');
    const blank = t('Leave blank to check the tickers we trade.');
    return limit ? `${blank} ${t('{limit} is fresh.', { limit })}` : blank;
  });

  protected readonly report = resource({
    params: () => ({ tickers: this.tickers() }),
    loader: ({ params }) =>
      this.healthApi.report(params.tickers.length ? { tickers: params.tickers } : undefined),
  });
  /** The version and commit this server runs (REQ-OPS-CD-26); a refresh after an update shows the new one. */
  protected readonly version = resource({ loader: () => this.deploysApi.version() });
  protected readonly failedIngest = resource({
    loader: () => this.ingestApi.runs({ status: 'error', limit: RECENT_FAILURES }),
  });
  protected readonly failedTicks = resource({
    loader: () => this.ticksApi.list({ status: 'error', limit: RECENT_FAILURES }),
  });
  /** Is a scheduler alive (F6). Quiet: a failed read shows as "Not checked". */
  protected readonly schedule = resource({
    loader: () => this.scheduleApi.overview({ limit: 1 }, true),
  });
  /** Approved and on trial (F22, from the old Dashboard). */
  protected readonly strategyCounts = resource({ loader: () => this.strategiesApi.summary() });
  /** The newest trading run, for its age (F39). */
  protected readonly lastRun = resource({ loader: () => this.ticksApi.list({ limit: 1 }) });

  /** The last report that loaded, kept while a later read fails (REQ-OPS-HLT-18). */
  private readonly lastReport = linkedSignal<
    { value: HealthReportView | null },
    HealthReportView | null
  >({
    source: () => ({ value: this.report.hasValue() ? this.report.value() : null }),
    computation: (src, prev) => src.value ?? prev?.value ?? null,
  });
  /** The clock the stale mark reads. It ticks every 30 s. */
  private readonly now = signal(Date.now());
  /** Is the report on screen out of date: over 10 minutes old, or the server did not answer. */
  protected readonly staleness = computed(() =>
    reportAge(this.lastReport()?.checked_at ?? null, this.now(), !!this.report.error()),
  );
  /** The stale mark's sentence, or null while the report is current. */
  protected readonly staleNote = computed(() => {
    const age = this.staleness();
    const last = this.lastReport();
    if (!age.stale || !last) return null;
    const when = formatDateTime(last.checked_at);
    return age.reason === 'unreachable'
      ? t('Could not reach Stonks. This is the last report, from {when}. Refresh to try again.', {
          when,
        })
      : t('This report is from {when}, more than 10 minutes ago. It may be out of date.', {
          when,
        });
  });

  private readonly alertsPanel = viewChild(AlertsPanel);
  private readonly gatewayPanel = viewChild(GatewayPanel);
  private readonly reconcilePanel = viewChild(ReconcilePanel);
  private readonly priceCheckPanel = viewChild(PriceCheckPanel);
  protected readonly auto = autoRefresh(() => [
    this.report,
    this.version,
    this.failedIngest,
    this.failedTicks,
    this.schedule,
    this.strategyCounts,
    this.lastRun,
  ]);

  protected readonly refreshing = computed(
    () => this.report.isLoading() || this.failedIngest.isLoading() || this.failedTicks.isLoading(),
  );

  protected readonly levelTone = LEVEL_TONE;
  protected readonly levelLabel = LEVEL_LABEL;
  protected readonly checkTitle = checkTitle;
  protected readonly checkMeaning = checkMeaning;
  protected readonly checkPill = checkPill;
  protected readonly plainDetail = plainDetail;
  protected readonly noChecksMessage = msg(
    "The server sent no checks besides data freshness. Run the checks again, or look at the server's log.",
  );
  protected checkAction(name: string) {
    return CHECK_ACTIONS[name] ?? null;
  }

  private readonly split = computed(() =>
    this.report.hasValue() ? splitChecks(this.report.value().checks) : { freshness: [], other: [] },
  );
  protected readonly freshness = computed(() => this.split().freshness);
  protected readonly runChecks = computed(() => this.split().other);
  /** Only tickers that need a look: the rest are counted, not listed. */
  protected readonly staleRows = computed(() => this.freshness().filter((r) => r.level !== 'good'));

  /**
   * Blocks that still serve, slower or with older values (P49): listed under
   * the verdict, never counted as failed checks.
   */
  protected readonly degraded = computed(() =>
    (this.report.hasValue() ? (this.report.value().degraded_blocks ?? []) : []).map((b) => ({
      key: `${b.block}:${b.subject ?? ''}`,
      title: degradedTitle(b.block),
      message: b.message,
      link: degradedLink(b.block),
    })),
  );

  /** The scheduler as a check, once the schedule read settled. */
  protected readonly scheduler = computed(() =>
    this.schedule.isLoading() && !this.schedule.hasValue()
      ? null
      : schedulerCheck(this.schedule.hasValue() ? this.schedule.value() : null, runTime),
  );

  protected readonly level = computed<HealthLevel>(() =>
    worstLevel([
      ...(this.report.hasValue() ? this.report.value().checks.map(checkLevel) : []),
      this.scheduler()?.level ?? 'good',
    ]),
  );

  /** Where the headline's checks sit on the page, so the counts add up. */
  protected readonly groupsNote = computed(() =>
    this.report.hasValue() ? checkGroupsText(checkGroups(this.report.value().checks)) : null,
  );

  /** Every check on the one status model: passed, failed or not run (F4), the scheduler too. */
  private readonly tally = computed(() =>
    tallyChecks([
      ...(this.report.hasValue() ? this.report.value().checks.map(checkState) : []),
      ...(this.scheduler() ? [this.scheduler()!.state] : []),
    ]),
  );
  /** The counts, in muted meta under the verdict (F96). */
  protected readonly counts = computed(() => checkSentence(this.tally()));
  /** The same counts as the headline's board figures (the sentence is what is read out). */
  protected readonly board = computed(() => {
    const tally = this.tally();
    return [
      { label: msg('Passed'), value: String(tally.passed), tone: '' },
      { label: msg('Failed'), value: String(tally.failed), tone: tally.failed ? 'loss' : '' },
      { label: msg('Not run'), value: String(tally.notRun), tone: '' },
    ];
  });
  /**
   * The verdict sentence leads (F96). A stopped scheduler outranks every
   * other check: no run fires, whatever else passed (F6). "All good" only
   * when every check ran and passed (F4).
   */
  protected readonly verdict = computed(() => {
    const scheduler = this.scheduler();
    if (scheduler?.headline) return scheduler.headline;
    switch (this.level()) {
      case 'critical':
        return t('Act now: something is broken');
      case 'warning':
        return t('Something needs a look soon');
      default:
        if (this.degraded().length) return t('Working, but some parts are slow or offline');
        return allGood(this.tally()) ? t('All good') : t('Nothing failed, but not every check ran');
    }
  });
  /** Schedule is the way out of a stopped scheduler, for those who may open it. */
  protected readonly schedulerAction = computed(
    () => !!this.scheduler()?.headline && this.session.isAdmin(),
  );

  /** The system checks for the shared check list: title first, pill inline (F97). */
  protected readonly checkItems = computed<CheckListItem[]>(() => [
    ...this.schedulerItem(),
    ...this.runChecks().map((c) => {
      const pill = checkPill(c);
      return {
        key: c.name,
        title: checkTitle(c.name),
        state: checkState(c),
        label: pill.label,
        tone: pill.tone,
        meaning: checkMeaning(c.name),
        detail: plainDetail(c),
        adminDetail: c.error_detail,
        limit: this.threshold(c.name),
        action: this.canRunChecks() ? this.checkAction(c.name) : null,
        ...(c.name === 'ingest_failures' && !c.ok ? this.ingestFailures(c.detail) : {}),
      };
    }),
  ]);

  /** The data updates a failed `ingest_failures` check names, from the latest failed ones. */
  private ingestFailures(detail: string): Pick<CheckListItem, 'failures' | 'failuresLabel'> {
    if (!this.failedIngest.hasValue()) return {};
    const runs = this.failedIngest.value().items;
    const named = new Set([...detail.matchAll(/#(\d+)/g)].map((m) => Number(m[1])));
    const shown = named.size ? runs.filter((r) => named.has(r.id)) : runs;
    const failures = (shown.length ? shown : runs).map(ingestFailure);
    return {
      failures,
      failuresLabel:
        failures.length === 1
          ? t('Show the failed update')
          : t('Show the {n} failed updates', { n: failures.length }),
    };
  }

  /** The latest failed trading runs, folded under their count (F82). */
  protected readonly tickFailures = computed<CheckFailure[]>(() =>
    this.failedTicks.hasValue()
      ? this.failedTicks.value().items.map((t) => ({
          key: t.id,
          when: formatDateTime(t.started_at),
          text: toTraderWords(t.summary?.error || t.summary?.reason || msg('No reason recorded.')),
          link: `/orders/ticks/${encodeURIComponent(t.id)}`,
        }))
      : [],
  );
  protected readonly tickFailuresLabel = computed(() => {
    const shown = this.tickFailures().length;
    const total = this.failedTickCount() ?? shown;
    if (shown === 1) {
      return total > 1 ? t('Show the latest failed run') : t('Show the failed run');
    }
    return total > shown
      ? t('Show the latest {n} failed runs', { n: shown })
      : t('Show the {n} failed runs', { n: shown });
  });

  private readonly schedulerItem = computed<CheckListItem[]>(() => {
    const s = this.scheduler();
    if (!s) return [];
    return [
      {
        key: 'scheduler',
        title: SCHEDULER_CHECK.title,
        state: s.state,
        label: s.label,
        tone: s.state === 'failed' ? LEVEL_TONE[s.level] : null,
        meaning: SCHEDULER_CHECK.meaning,
        detail: s.detail,
        // The verdict band carries Open schedule while this check drives it.
        action: null,
      },
    ];
  });

  protected readonly advice = computed(() => {
    if (this.scheduler()?.headline) {
      return t(
        'Start the scheduler on the server, or start each run by hand from Schedule. Details below.',
      );
    }
    switch (this.level()) {
      case 'good':
        return t('Data is fresh and no trading runs or data updates are stuck or failing.');
      case 'warning':
        return t(
          'Something needs a look soon: stale data or a recent data update failure. Details below.',
        );
      default:
        return t(
          'Act now: data is missing or far out of date, a run is stuck, or a check could not run.',
        );
    }
  });

  async runChecksNow(): Promise<void> {
    if (this.runningChecks() || !this.canRunChecks()) return;
    const ok = await this.confirm.confirm({
      title: t('Run the health checks now?'),
      message: t(
        'Runs every check now, like the scheduled health job. Stale data or a stuck run stops trading for everyone until the checks pass again, and passing checks lift that stop.',
      ),
      confirmLabel: t('Run checks now'),
      tone: 'danger',
    });
    if (!ok) return;
    this.runningChecks.set(true);
    try {
      const result = await this.healthApi.runChecks(this.tickers());
      this.toasts.success(
        result.healthy
          ? t('Ran the health checks: all pass.')
          : t('Ran the health checks: some fail.'),
      );
      this.report.reload();
      void this.halts.refresh();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.runningChecks.set(false);
    }
  }

  protected readonly checkedAt = computed(() => {
    if (!this.report.hasValue())
      return t('The scheduler, data freshness, stuck runs and recent failures.');
    const at = this.report.value().checked_at;
    return t('Checked {when} ({ago}).', { when: formatDateTime(at), ago: formatAgo(at) });
  });

  // At a glance (F22, F39) ----------------------------------------------------
  /** "3 approved, 2 on trial". */
  protected readonly strategiesLine = computed(() => {
    if (!this.strategyCounts.hasValue()) return null;
    const { active, shadow } = this.strategyCounts.value();
    return t('{active} approved, {onTrial} on trial', { active, onTrial: shadow });
  });
  /** "9 Nov, 26 days ago", late when more than a trading day went by. */
  protected readonly lastRunLine = computed(() =>
    this.lastRun.hasValue() ? lastRunAge(this.lastRun.value().items[0] ?? null, formatDate) : null,
  );
  protected readonly failedIngestCount = computed(() =>
    this.failedIngest.hasValue() ? this.failedIngest.value().total : null,
  );
  protected readonly failedTickCount = computed(() =>
    this.failedTicks.hasValue() ? this.failedTicks.value().total : null,
  );
  protected readonly server = computed(() =>
    this.version.hasValue() ? versionText(this.version.value()).replace(/^Stonks /, '') : null,
  );
  /** Where the market data lives on the server. The API sends it to admins only (REQ-OPS-DEP-19). */
  protected readonly dataFolder = computed(() =>
    this.version.hasValue() ? (this.version.value().data_folder ?? null) : null,
  );

  /** A fresh install: every ticker waits for the first data update (REQ-OPS-HLT-17). */
  protected readonly noDataYet = computed(
    () => this.freshness().length > 0 && this.freshness().every((r) => r.noData),
  );

  /** What a screen reader hears when the verdict changes (REQ-OPS-XC-12). */
  protected readonly liveStatus = computed(() =>
    this.report.hasValue() ? `${this.verdict()}. ${this.counts()}.` : '',
  );

  /** The limit a check compares against, from the report's thresholds. */
  protected threshold(name: string): string | null {
    return checkThreshold(name, this.report.hasValue() ? this.report.value().thresholds : null);
  }

  protected readonly freshnessColumns: TableColumn<FreshnessRow>[] = [
    { key: 'ticker', label: msg('Ticker'), mobile: 'title' },
    {
      key: 'level',
      label: msg('State'),
      value: (r) => ({ good: 0, warning: 1, critical: 2 })[r.level],
      mobile: 'inline',
    },
    { key: 'detail', label: msg('Latest price'), sortable: false },
  ];
  protected readonly freshnessKey = (r: FreshnessRow) => r.ticker;

  protected applyTickers(): void {
    this.tickers.set([...this.tickerDraft()]);
  }

  protected resetTickers(): void {
    this.tickerDraft.set([]);
    this.tickers.set([]);
  }

  constructor() {
    const view = inject(DOCUMENT).defaultView;
    const timer = view?.setInterval(() => this.now.set(Date.now()), 30_000);
    inject(DestroyRef).onDestroy(() => {
      if (timer !== undefined) view?.clearInterval(timer);
    });
  }

  /** Every panel, the system alerts included. */
  protected refresh(): void {
    this.auto.refresh();
    this.alertsPanel()?.reload();
    this.gatewayPanel()?.reload();
    this.reconcilePanel()?.reload();
    this.priceCheckPanel()?.reload();
  }
}

/** One failed data update as a fold line: when, then what and why. */
function ingestFailure(r: IngestRunView): CheckFailure {
  const why = r.error ? toTraderWords(r.error) : t('No message recorded.');
  return {
    key: String(r.id),
    when: formatDateTime(r.started_at),
    text: `${kindLabel(r.kind)}: ${why}`,
  };
}

/** "Mon 22:45": a run's time in the viewer's zone. */
function runTime(iso: string): string {
  return `${formatWeekday(iso)} ${formatTime(iso)}`;
}
