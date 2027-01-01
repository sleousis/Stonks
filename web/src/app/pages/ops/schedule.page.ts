import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  linkedSignal,
  resource,
  signal,
  untracked,
} from '@angular/core';

import { DOCUMENT } from '@angular/common';
import { RouterLink } from '@angular/router';

import type {
  BackupView,
  RestoreResultView,
  ScheduledJobView,
  ScheduledRunView,
  VerifyView,
} from '../../api/models';
import { OperationsService, restoreConfirmation } from '../../api/operations.service';
import { ScheduleService } from '../../api/schedule.service';
import { SystemService } from '../../api/system.service';
import { SessionService } from '../../core/auth/session.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ServerClockService } from '../../core/http/server-clock';
import { type ConfirmOptions, ConfirmService } from '../../core/confirm/confirm.service';
import {
  activeFormat,
  formatDate,
  formatDateTime,
  formatNumber,
  formatTime,
  parseInstant,
} from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { type JobHandle, JobsService } from '../../core/jobs/jobs.service';
import { ToastService } from '../../core/notify/toast.service';
import { TRADING_RUN_ACTION, jobLabel } from '../../core/schedule/job-labels';

import { runWord } from '../../core/schedule/run-status';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { DeputyPracticeCard } from './deputy-practice-card';
import { KeyLocationsCard } from './key-locations-card';
import { shortWhen } from './schedule-when';
import { UpdatedAgo, autoRefresh } from '../../shared/auto-refresh';
import { keeping } from '../../shared/keep-resource';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { JobProgress, JobResult } from '../../shared/ui/job-progress';
import { PageHeader } from '../../shared/ui/page-header';
import { PermissionNote } from '../../shared/ui/permission-note';
import { countdown } from '../../shared/ui/session-strip';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatTile } from '../../shared/ui/stat-tile';
import { StatusPill } from '../../shared/ui/status-pill';
import { CopyButton } from '../../shared/ui/copy-button';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { tradesRealMoney } from '../../shared/governance';
import { tickTicket } from '../orders/tick-confirm';

/** What an admin types to run a job that sends real-money orders now (OPS8). */
export const RUN_LIVE_PHRASE = 'RUN LIVE JOB';

const RECENT_RUNS = 30;
/** How many runs one job's history shows. */
export const JOB_HISTORY_RUNS = 30;
/** How an admin starts the scheduler (docs/operations.md, Scheduler). */
export const SCHEDULER_START = 'uv run stonks schedule run';
export const SCHEDULER_DOCS =
  'https://github.com/sleousis/Stonks/blob/main/docs/operations.md#scheduler';
/** How long after a job's next run the page reloads, so the scheduler has fired it. */
export const DUE_GRACE_MS = 2_000;

/** A scheduled job with the status of its latest run. */
export interface JobRow extends ScheduledJobView {
  last_status: string | null;
  last_run_at: string | null;
}

/** A size in bytes as B, KB, MB or GB (1024 steps). */
export function formatSize(bytes: number | null | undefined): string {
  if (bytes == null || !Number.isFinite(bytes)) return '–';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit++;
  }
  return `${formatNumber(value, { digits: unit === 0 ? 0 : 1 })} ${units[unit]}`;
}

/** Why a job has nothing to do on this install, in words. */
export const OFF_REASONS: Readonly<Record<string, string>> = {
  engine_off: msg('Intraday trading is off.'),
  live_prices_off: msg('Real-time prices are off.'),
  no_intraday_portfolio: msg('No portfolio trades during the day.'),
  checked_in_app: msg('Stonks checks these itself as prices come in.'),
  options_off: msg('Live options are off.'),
  no_gateway: msg('No Interactive Brokers gateway is set up.'),
  no_live_portfolio: msg('No portfolio trades at a broker.'),
  no_connections: msg('No broker is connected.'),
  no_learning_strategies: msg('No strategy learns from data.'),
  no_option_strategies: msg('No options strategy runs.'),
  offsite_off: msg('Backup off the machine is not set up.'),
};

const DAILY_AT = /\bat (\d{2}):(\d{2}) (\S+)$/;

/**
 * When a job runs, with a daily time in the viewer's zone and the server's
 * zone in brackets ("Every day at 06:00 (05:00 UTC)"), so it matches Next
 * run. Other triggers keep their words.
 */
export function localWhen(
  job: Pick<ScheduledJobView, 'trigger_text' | 'trigger' | 'next_run_at'>,
): string {
  const text = job.trigger_text || job.trigger;
  const match = DAILY_AT.exec(text);
  if (!match || !job.next_run_at) return text;
  if (!parseInstant(job.next_run_at)) return text;
  const local = formatTime(job.next_run_at);
  const server = `${match[1]}:${match[2]}`;
  if (local === server || match[3] === activeFormat().timeZone) return text;
  return t('{when} at {time} ({server} {zone})', {
    when: t(text.slice(0, match.index).trim()),
    time: local,
    server,
    zone: match[3],
  });
}

/** Who started a run. */
export const RUN_ORIGINS: Readonly<Record<string, string>> = {
  schedule: msg('Schedule'),
  run_now: msg('Run now'),
  outside: msg('By hand'),
};

/**
 * Who started a run, in words: the schedule (or its catch-up), an admin's
 * Run now with their name when the reader is an admin, or someone outside
 * the scheduler.
 */
export function startedBy(
  r: Pick<ScheduledRunView, 'origin' | 'catch_up' | 'actor' | 'actor_name'>,
): string {
  if (r.catch_up) return t('Schedule, caught up');
  if (r.actor === 'admin' || r.origin === 'run_now') {
    return r.actor_name ? t('Run now by {name}', { name: r.actor_name }) : t('Run now');
  }
  return t(RUN_ORIGINS[r.origin ?? 'schedule']);
}

/** The scheduler's state in one line, and what an admin can do about it. */
export function schedulerState(view: { hosted: boolean; running?: boolean | null }): {
  /** null: the server could not read the scheduler's heartbeat just now. */
  running: boolean | null;
  text: string;
} {
  if (view.hosted) return { running: true, text: t('The scheduler runs inside the server.') };
  if (view.running) return { running: true, text: t('The scheduler runs as its own service.') };
  if (view.running === null) {
    return {
      running: null,
      text: t(
        'Could not check whether a scheduler runs: the server was too slow to answer. Try again in a minute.',
      ),
    };
  }
  return {
    running: false,
    text: t(
      'No scheduler is running, so jobs do not fire on their own. Trading runs and other jobs only start with Run now or from their pages.',
    ),
  };
}

export function jobRows(jobs: readonly ScheduledJobView[], recent: readonly ScheduledRunView[]) {
  return jobs.map<JobRow>((j) => {
    // `recent` comes newest first.
    const last = recent.find((r) => r.job_name === j.name);
    return { ...j, last_status: last?.status ?? null, last_run_at: last?.started_at ?? null };
  });
}

/** How long a finished run took, in milliseconds; null while it runs. */
export function runLengthMs(
  r: Pick<ScheduledRunView, 'started_at' | 'finished_at'>,
): number | null {
  const start = parseInstant(r.started_at);
  const end = parseInstant(r.finished_at);
  return start && end ? Math.max(0, end.getTime() - start.getTime()) : null;
}

const SECOND_MS = 1_000;
const MINUTE_MS = 60_000;
const HOUR_MS = 3_600_000;
const DAY_MS = 86_400_000;
/** The slowest the countdowns tick, even with nothing coming up. */
export const MAX_TICK_MS = MINUTE_MS;

/**
 * How long until any "Next run" countdown changes its text, so the page
 * ticks at the countdown's own resolution: seconds in the last hour,
 * minutes in the last day, hours beyond, and the reload grace once a run
 * is due. Never more than a minute, never under a quarter second.
 */
export function nextTickDelay(jobs: readonly ScheduledJobView[], now: number): number {
  let delay = MAX_TICK_MS;
  for (const j of jobs) {
    const at = j.next_run_at ? Date.parse(j.next_run_at) : NaN;
    if (!Number.isFinite(at)) continue;
    const left = at - now;
    let wait: number;
    if (left <= 0) {
      // "due now": wake once the grace passes, so the list reloads.
      const reloadIn = at + DUE_GRACE_MS - now;
      if (reloadIn <= 0) continue;
      wait = reloadIn;
    } else if (left < HOUR_MS) wait = ((left - 1) % SECOND_MS) + 1;
    else if (left < DAY_MS) wait = ((left - 1) % MINUTE_MS) + 1;
    else wait = ((left - 1) % HOUR_MS) + 1;
    delay = Math.min(delay, wait);
  }
  return Math.max(250, delay);
}

/** The earliest next run that has passed (with the grace), or null. */
export function passedRun(jobs: readonly ScheduledJobView[], now: number): string | null {
  let best: string | null = null;
  for (const j of jobs) {
    const at = j.next_run_at ? Date.parse(j.next_run_at) : NaN;
    if (Number.isFinite(at) && at + DUE_GRACE_MS <= now && (!best || j.next_run_at! < best)) {
      best = j.next_run_at!;
    }
  }
  return best;
}

/**
 * The built-in scheduler (jobs, next fire, recent runs, run now) and
 * server-side backups: every backup on disk, Back up now, Verify and a
 * staged Restore (a new folder, the live data is never touched). Run now on
 * the trading run is an order ticket with the broker's PAPER or LIVE stamp.
 * The page reloads every minute and just after a job's next run passes.
 */
@Component({
  selector: 'app-schedule-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    RefreshNote,
    GuardedSection,
    RouterLink,
    PageHeader,
    DataTable,
    TableCell,
    StatusPill,
    JobProgress,
    LoadingState,
    EmptyState,
    ErrorState,
    PermissionNote,
    UpdatedAgo,
    StatTile,
    CopyButton,
    DeputyPracticeCard,
    KeyLocationsCard,
    ModeStamp,
    TranslatePipe,
  ],
  templateUrl: './schedule.page.html',
  styleUrl: './schedule.page.scss',
})
export class SchedulePage {
  private readonly scheduleApi = inject(ScheduleService);
  private readonly ops = inject(OperationsService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly jobs = inject(JobsService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly document = inject(DOCUMENT);
  private readonly stepUp = inject(StepUpService);
  private readonly system = inject(SystemService);
  protected readonly session = inject(SessionService);

  /** Running jobs by hand is the admins'. */
  protected readonly canRun = computed(() => this.session.can('operations.run'));
  /** Backups cover every portfolio: admins only. */
  protected readonly canBackUp = computed(() => this.session.can('operations.run'));
  /** A restore also needs a fresh second factor, asked for when it starts. */
  protected readonly canRestore = computed(() => this.session.can('backups.restore'));

  /** Countdowns count on the server's clock (REQ-UX-RESIL-10). */
  private readonly clock = inject(ServerClockService);
  /** Moves only when a "Next run" countdown changes its text (see nextTickDelay). */
  protected readonly now = signal(this.clock.now());

  protected readonly schedule = keeping(
    resource({
      loader: () => this.scheduleApi.overview({ limit: RECENT_RUNS }),
    }),
  );
  /** Only admins may list backups, so nobody else asks. */
  protected readonly backups = keeping(
    resource({
      params: () => (this.canBackUp() ? {} : undefined),
      loader: () => this.ops.backups(),
    }),
  );
  /** The broker a trading run sends to: the Run now ticket names it and stamps it. */
  protected readonly broker = resource({
    params: () => (this.canRun() ? {} : undefined),
    loader: () => this.system.broker(),
  });
  protected readonly auto = autoRefresh(() => [this.schedule, this.backups]);
  /** The passed next run the page already reloaded for. */
  private reloadedFor: string | null = null;

  protected readonly allJobRows = computed(() =>
    this.schedule.hasValue()
      ? jobRows(this.schedule.value().jobs, this.schedule.value().recent)
      : [],
  );
  /** Jobs with work to do on this install. */
  protected readonly jobRows = computed(() => this.allJobRows().filter((j) => !j.off_reason));
  /** Jobs for features that are off: listed apart, with no Run now (M16). */
  protected readonly offJobs = computed(() => this.allJobRows().filter((j) => !!j.off_reason));
  protected readonly scheduler = computed(() =>
    this.schedule.hasValue() ? schedulerState(this.schedule.value()) : null,
  );
  /** The trading run, run by hand through its own ticket (F94). */
  protected readonly tradingJob = computed(
    () => this.jobRows().find((j) => j.action === TRADING_RUN_ACTION) ?? null,
  );
  /** Every other job, picked by name for one Run now. */
  protected readonly otherJobs = computed(() =>
    this.jobRows().filter((j) => j.action !== TRADING_RUN_ACTION),
  );
  protected readonly pickedJob = linkedSignal(() => this.otherJobs()[0]?.name ?? '');
  /** The job whose last runs the history shows (REQ-OPS-SCHED-23). */
  protected readonly historyJob = linkedSignal<JobRow[], string>({
    source: () => this.allJobRows(),
    // A reload keeps the picked job while it is still scheduled.
    computation: (rows, previous) =>
      previous && rows.some((j) => j.name === previous.value)
        ? previous.value
        : (rows[0]?.name ?? ''),
  });
  protected readonly history = resource({
    params: () => (this.historyJob() ? { job: this.historyJob() } : undefined),
    loader: ({ params }) => this.scheduleApi.jobRuns(params.job, JOB_HISTORY_RUNS),
  });
  /** The picked job's name in words, for the history's caption. */
  protected readonly historyName = computed(() => {
    const job = this.allJobRows().find((j) => j.name === this.historyJob());
    return job ? jobLabel(job).toLowerCase() : '';
  });
  /** Where a trading run sends: PAPER or LIVE beside it, once the broker is read. */
  protected readonly brokerLive = computed(() =>
    this.broker.hasValue() ? { live: tradesRealMoney(this.broker.value()) } : null,
  );
  protected readonly tradingAction = TRADING_RUN_ACTION;
  protected readonly startCommand = SCHEDULER_START;
  protected readonly noJobsAdmin = msg(
    "The server's schedule lists no jobs, so nothing runs on a timetable. Add the daily jobs (data update, trading run, report, health check) to the scheduler settings on the server and restart it. The Operations guide in the docs lists them.",
  );
  protected readonly backupsAdminOnly = msg(
    "An admin can list, check and restore the server's backups here.",
  );
  protected readonly schedulerDocs = SCHEDULER_DOCS;
  protected readonly offReason = (j: JobRow) =>
    t(OFF_REASONS[j.off_reason ?? ''] ?? msg('Turned off.'));
  protected readonly origin = (r: ScheduledRunView) => t(RUN_ORIGINS[r.origin ?? 'schedule']);
  protected readonly runWord = runWord;
  /** The trading run page a run from the Orders page or the schedule links to. */
  protected tickLink(r: ScheduledRunView): string[] | null {
    const id = r.detail?.['tick_id'];
    return r.action === TRADING_RUN_ACTION && typeof id === 'string' ? ['/orders/ticks', id] : null;
  }
  /** The job that runs next. */
  protected readonly nextJob = computed(
    () =>
      [...this.jobRows()]
        .filter((j) => !!j.next_run_at)
        .sort((a, b) => Date.parse(a.next_run_at!) - Date.parse(b.next_run_at!))
        .at(0) ?? null,
  );
  /** Recent runs that did not end well. */
  protected readonly failedRecent = computed(() =>
    this.schedule.hasValue()
      ? this.schedule.value().recent.filter((r) => /fail|error/i.test(r.status ?? '')).length
      : 0,
  );
  /**
   * What a screen reader hears when the schedule's state changes: is the
   * scheduler running, and how many recent runs failed (REQ-OPS-XC-12).
   */
  protected readonly liveStatus = computed(() => {
    const state = this.scheduler();
    if (!state || state.running === null) return '';
    const head = state.running ? t('The scheduler is running.') : t('No scheduler is running.');
    const failed = this.failedRecent();
    const tail =
      failed === 0
        ? t('No recent run failed.')
        : failed === 1
          ? t('1 recent run failed.')
          : t('{n} recent runs failed.', { n: failed });
    return `${head} ${tail}`;
  });
  /** One sentence from the schedule: is it running, and what runs next. */
  protected readonly standfirst = computed(() => {
    const state = this.scheduler();
    if (!state) return t('When each job runs, how recent runs ended, and backups of the data.');
    const n = this.jobRows().length;
    const jobs = n === 1 ? t('1 job') : t('{n} jobs', { n });
    const next = this.nextJob();
    const head =
      state.running === null
        ? t('Could not check the scheduler. {jobs} are set up. Reload the page to try again.', {
            jobs,
          })
        : state.running
          ? t('The scheduler is running {jobs}.', { jobs })
          : t('No scheduler is running. {jobs} wait.', { jobs });
    return next?.next_run_at
      ? `${head} ${t('Next is {job} at {time}.', { job: this.jobName(next), time: formatTime(next.next_run_at) })}`
      : head;
  });
  protected readonly backupRows = computed<BackupView[]>(() =>
    this.backups.hasValue() ? this.backups.value().items : [],
  );

  protected readonly running = signal<string | null>(null);
  protected readonly backupRun = signal<JobHandle | null>(null);
  protected readonly backingUp = signal(false);
  /** The backup being checked or restored (its buttons wait). */
  protected readonly busyBackup = signal<string | null>(null);
  protected readonly verified = signal<VerifyView | null>(null);
  /** The checked backup named by when it was made, never by its id. */
  protected readonly verifiedWhen = computed(() => this.backupWhen(this.verified()?.backup_id));
  protected readonly restoreRun = signal<JobHandle | null>(null);
  /** Where the restore went; a failed read offers Try again. */
  protected readonly restored = new JobResult<RestoreResultView>();
  protected readonly backedUp = new JobResult<unknown>();

  protected readonly jobKey = (j: JobRow) => j.name;
  protected readonly runKey = (r: ScheduledRunView) => r.id;
  protected readonly backupKey = (b: BackupView) => b.id;

  private readonly baseJobColumns: TableColumn<JobRow>[] = [
    { key: 'name', label: msg('Job'), value: (j) => jobLabel(j), mobile: 'title' },
    {
      // A few words in the table; the full sentence is in the row's detail.
      key: 'trigger',
      label: msg('When'),
      sortable: false,
      value: (j) => shortWhen(localWhen(j)),
      priority: 1,
      hoist: 'never',
    },
    { key: 'next_run_at', label: msg('Next run'), mobile: 'inline' },
    {
      key: 'last_status',
      label: msg('Last run'),
      value: (j) => (j.last_status ? runWord(j.last_status) : t('Never')),
    },
    {
      key: 'when_full',
      label: msg('Runs'),
      value: (j) => t(localWhen(j)),
      priority: 3,
      group: msg('When'),
    },
    {
      key: 'last_run_at',
      label: msg('Last started'),
      format: 'datetime',
      priority: 3,
      group: msg('When'),
    },
  ];
  /** Run now sits above the table, grouped (F94), never in every row. */
  protected readonly jobColumns = computed<TableColumn<JobRow>[]>(() => this.baseJobColumns);

  protected readonly jobName = (j: Pick<JobRow, 'action' | 'name'>) => jobLabel(j);
  protected readonly when = (iso: string | null | undefined) => formatDateTime(iso);
  /** "2026-09-28 02:00" for a backup id in the list; the id only when it is not listed. */
  protected backupWhen(id: string | null | undefined): string {
    const backup = this.backupRows().find((b) => b.id === id);
    return backup ? this.when(backup.created_at) : (id ?? '');
  }
  /** A restore's warning that the two stores were copied far apart (REQ-OPS-BAK-24). */
  protected copyGap(minutes: number): string {
    const gap = minutes === 1 ? t('1 minute') : t('{n} minutes', { n: minutes });
    return t(
      'The trading records and the price data in this backup were copied {gap} apart. After you switch, check that the latest orders have their prices.',
      { gap },
    );
  }

  protected untilNext(iso: string | null | undefined): string | null {
    if (!iso) return null;
    const left = countdown(Date.parse(iso) - this.now());
    return left === 'now' ? t('due now') : t('in {time}', { time: left });
  }

  constructor() {
    // One timer, set to the next moment a countdown's text changes, and
    // stopped while the tab is hidden. New jobs from a reload re-arm it.
    let timer: ReturnType<typeof setTimeout> | undefined;
    const stop = () => {
      clearTimeout(timer);
      timer = undefined;
    };
    const tick = () => {
      stop();
      // One clock read for both: with two, the grace could run out between
      // them, and the page would sleep a minute instead of reloading.
      const now = this.clock.now();
      this.now.set(now);
      this.reloadIfDue(now);
      if (this.document.hidden) return;
      const jobs = this.schedule.hasValue() ? this.schedule.value().jobs : [];
      timer = setTimeout(tick, nextTickDelay(jobs, now));
    };
    const onVisibility = () => (this.document.hidden ? stop() : tick());
    this.document.addEventListener('visibilitychange', onVisibility);
    effect(() => {
      if (this.schedule.hasValue()) this.schedule.value();
      untracked(tick);
    });
    this.destroyRef.onDestroy(() => {
      stop();
      this.document.removeEventListener('visibilitychange', onVisibility);
    });
  }

  /**
   * A run log, newest first. Started leads and opens the trading run; the
   * job, status and who started it show once above the table when every
   * run shares them, and the error text sits in the row's detail.
   */
  protected readonly runColumns: TableColumn<ScheduledRunView>[] = [
    { key: 'started_at', label: msg('Started'), format: 'datetime', mobile: 'title' },
    {
      key: 'job_name',
      label: msg('Job'),
      value: (r) => jobLabel({ action: r.action, name: r.job_name }),
      priority: 2,
    },
    {
      key: 'status',
      label: msg('Status'),
      format: 'status',
      value: (r) => runWord(r.status),
      status: (r) => ({ word: runWord(r.status), status: r.status }),
      mobile: 'inline',
    },
    { key: 'as_of', label: msg('For'), format: 'date' },
    {
      key: 'took',
      label: msg('Took'),
      format: 'duration',
      value: (r) => runLengthMs(r),
      duration: (r) => runLengthMs(r),
    },
    {
      key: 'origin',
      label: msg('Started by'),
      value: (r) => startedBy(r),
    },
    {
      key: 'error',
      label: msg('Error'),
      value: (r) => (r.error ? t(r.error) : ''),
      priority: 3,
      group: msg('What went wrong'),
    },
    {
      // Admins only: the API leaves it out for everyone else.
      key: 'error_detail',
      label: msg('Details for admins'),
      value: (r) => r.error_detail ?? '',
      priority: 3,
      group: msg('What went wrong'),
    },
  ];

  protected readonly backupColumns: TableColumn<BackupView>[] = [
    { key: 'created_at', label: msg('Backup'), format: 'datetime', mobile: 'title' },
    {
      key: 'size_bytes',
      label: msg('Size'),
      format: 'number',
      display: (b) => formatSize(b.size_bytes),
      mobile: 'figure',
    },
    {
      key: 'actions',
      label: msg('Actions'),
      sortable: false,
      value: () => '',
      mobile: 'inline',
      hoist: 'never',
    },
    { key: 'id', label: msg('File name'), priority: 3, group: msg('Backup') },
  ];

  /** A job's next run passed: reload once so the list moves on from "due now". */
  private reloadIfDue(now: number): void {
    if (!this.schedule.hasValue() || this.schedule.isLoading()) return;
    const passed = passedRun(this.schedule.value().jobs, now);
    if (passed && passed !== this.reloadedFor) {
      this.reloadedFor = passed;
      this.schedule.reload();
    }
  }

  /**
   * What Run now asks: an order ticket for the trading run, a plain confirm
   * otherwise. A job that sends real-money orders (`live_portfolios`) also
   * asks for a reason and the typed words RUN LIVE JOB, and names the
   * portfolios (OPS8).
   */
  private runNowOptions(job: JobRow): ConfirmOptions | null {
    const options = this.baseRunNowOptions(job);
    const live = job.live_portfolios ?? [];
    if (!options || !live.length) return options;
    const names = live.map((p) => p.name).join(', ');
    return {
      ...options,
      message: `${options.message} ${t('It sends real-money orders for {names}.', { names })}`,
      tone: 'danger',
      typedConfirmation: RUN_LIVE_PHRASE,
    };
  }

  private baseRunNowOptions(job: JobRow): ConfirmOptions | null {
    const label = jobLabel(job);
    if (job.action !== TRADING_RUN_ACTION) {
      return {
        title: t('Run the {job} now?', { job: label.toLowerCase() }),
        message: t('Starts the {job} in the background, outside the schedule.', {
          job: label.toLowerCase(),
        }),
        confirmLabel: t('Run now'),
      };
    }
    if (!this.broker.hasValue()) return null;
    const ticket = tickTicket(
      this.broker.value(),
      { asOf: '', tickers: '' },
      t('Run the trading run now?'),
    );
    return {
      ...ticket,
      message: `${t('Runs now, outside the schedule.')} ${ticket.message}`,
      cancelLabel: t('Cancel'),
    };
  }

  /** Run the job picked in "Run another job now". */
  async runPicked(): Promise<void> {
    const job = this.otherJobs().find((j) => j.name === this.pickedJob());
    if (job) await this.runNow(job);
  }

  async runNow(job: JobRow): Promise<void> {
    if (!this.canRun()) return;
    const label = jobLabel(job);
    const options = this.runNowOptions(job);
    if (!options) {
      this.toasts.error(
        t(
          'Could not read the broker, so the trading run cannot be confirmed. Refresh and try again.',
        ),
      );
      return;
    }
    const live = !!job.live_portfolios?.length;
    const reason = await this.confirm.confirmWithReason({
      ...options,
      reason: { hint: t('Why it runs outside the schedule. Kept in the audit log.') },
    });
    if (reason === null) return;
    this.running.set(job.name);
    try {
      const started = await this.scheduleApi.runNow(
        job.name,
        live ? { reason, confirmation: RUN_LIVE_PHRASE } : { reason },
      );
      this.toasts.success(
        t('Started the {job} for {date}.', {
          job: label.toLowerCase(),
          date: formatDate(started.as_of),
        }),
      );
      this.schedule.reload();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.running.set(null);
    }
  }

  async verify(backup: BackupView): Promise<void> {
    if (this.busyBackup() || !this.canBackUp()) return;
    this.busyBackup.set(backup.id);
    this.verified.set(null);
    try {
      const result = await this.ops.verifyBackup(backup.id);
      this.verified.set(result);
      if (result.ok)
        this.toasts.success(
          t('Verified the backup from {when}.', { when: this.when(backup.created_at) }),
        );
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busyBackup.set(null);
    }
  }

  async restore(backup: BackupView): Promise<void> {
    if (this.busyBackup() || !this.canRestore()) return;
    const reason = await this.confirm.confirmWithReason({
      title: t('Restore the backup from {when}?', { when: this.when(backup.created_at) }),
      message: t(
        'Copies this backup into a new folder on the server and checks it. The data in use is never touched. Switching to the restored copy is a separate step, explained when it finishes.',
      ),
      confirmLabel: t('Restore'),
      tone: 'danger',
      typedConfirmation: restoreConfirmation(backup.id),
      reason: { hint: t('Kept in the audit log.') },
    });
    if (reason === null) return;
    if (!(await this.stepUp.ensure(t('Restore a backup')))) return;
    this.busyBackup.set(backup.id);
    this.restored.reset();
    try {
      // A stale second factor comes back as 403 step_up_required: the session
      // interceptor prompts for a code and retries once.
      const job = await this.ops.restoreBackup(backup.id, reason);
      this.restoreRun()?.stop();
      const handle = this.jobs.track(job.id, this.destroyRef);
      this.restoreRun.set(handle);
      const last = await handle.finished;
      if (last?.status === 'succeeded') {
        const view = await this.restored.load(() => this.ops.restoreResult(job.id));
        if (view) this.toasts.success(t('Restored the backup into a new folder.'));
      }
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busyBackup.set(null);
    }
  }

  async backUpNow(): Promise<void> {
    if (this.backingUp() || !this.canBackUp()) return;
    const reason = await this.confirm.confirmWithReason({
      title: t('Back up now?'),
      message: t(
        'Copies the trading records, our price data and saved strategies to the backup folder, then checks the copy and removes old backups. Data updates wait while it runs.',
      ),
      confirmLabel: t('Back up now'),
      reason: { hint: t('Kept in the audit log.') },
    });
    if (reason === null) return;
    this.backingUp.set(true);
    this.backedUp.reset();
    try {
      const job = await this.ops.startBackup(reason);
      this.backupRun()?.stop();
      const handle = this.jobs.track(job.id, this.destroyRef);
      this.backupRun.set(handle);
      this.backups.reload();
      const last = await handle.finished;
      if (last?.status === 'succeeded') {
        const view = await this.backedUp.load(() => this.ops.backupResult(job.id));
        if (view) this.toasts.success(t('Backed up the system.'));
      }
      this.backups.reload();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.backingUp.set(false);
    }
  }
}
