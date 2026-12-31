import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  type ElementRef,
  Injector,
  afterNextRender,
  computed,
  effect,
  inject,
  input,
  untracked,
  linkedSignal,
  resource,
  signal,
  viewChild,
} from '@angular/core';

import { RouterLink } from '@angular/router';

import { JobsApiService } from '../../api/jobs-api.service';
import { LabService, type LabRunTrialsView } from '../../api/lab.service';
import { jobBroke } from '../../api/models';
import type {
  BacktestRequest,
  BacktestResult,
  Job,
  LabRunPartial,
  LabRunRequest,
  LabRunView,
  SignalIcView,
  SweepResultView,
} from '../../api/models';
import { SignalsService } from '../../api/signals.service';
import { StrategiesService } from '../../api/strategies.service';
import { SystemService } from '../../api/system.service';
import { UniversesService } from '../../api/universes.service';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { errorMessage } from '../../core/http/api-error';
import { type JobHandle, JobsService, isTerminal } from '../../core/jobs/jobs.service';
import { formatPercent } from '../../core/format/format';
import { ToastService } from '../../core/notify/toast.service';
import { autoRefresh } from '../../shared/auto-refresh';
import { keeping } from '../../shared/keep-resource';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { TrialsTable } from '../../shared/lab-results/trials-table';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PageHeader } from '../../shared/ui/page-header';
import { PermissionNote } from '../../shared/ui/permission-note';
import { ResearchOnly } from '../../shared/ui/research-only';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { BacktestFormView } from './backtest-form';
import { BacktestResultView } from '../../shared/lab-results/backtest-result';
import { LabRunFormView } from './lab-run-form';
import { SimpleTestFormView, timeEstimate } from './simple-test-form';
import { readAdvancedOpen, rememberLabInputs, writeAdvancedOpen } from './lab-memory';
import { LabLockboxState } from './lockbox-state.service';
import { LabRunResultView, heldUp, verdictSentence } from '../../shared/lab-results/lab-run-result';
import { robustnessWords } from '../../shared/lab-results/robustness';
import { SignalIcResult } from '../../shared/lab-results/signal-ic-result';
import { neededReports, testLabel } from '../../shared/lab-results/survival-tests';
import { type LabRunForm, SUITES, formFromRequest, strategyTitle } from './lab-requests';
import { strategyDisplayName } from '../../shared/strategy-names';
import { LabPartialResult, STOPPED_TITLE } from '../../shared/lab-results/lab-partial-result';
import { SweepResult } from '../../shared/lab-results/sweep-result';
import { ColumnsPicker, visibleColumns } from '../../shared/ui/columns-picker';
import { LabNav } from './lab-nav';
import { type PreflightFix, preflightFix } from './preflight-fix';
import { StarterRun } from './starter-run';
import { type StrategyPreset, presetFromStrategy, presetTickers } from './strategy-preset';
import { WatchlistsService } from '../../api/watchlists.service';
import { jobErrorText } from '../../shared/lab-results/job-error';
import { LiveProgress } from '../../shared/ui/live-progress';
import { PROGRESS_WORDS, cancelLabel } from '../../shared/progress-words';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { holdUnsavedWork } from '../../core/pwa/unsaved-work.service';

/** The run types the forms on this screen start. */
export type FormKind = 'backtest' | 'lab_run';
/** Every job kind the history lists and the result panel can show. */
export type LabKind = FormKind | 'lab_sweep' | 'signal_ic';
const LAB_KINDS: readonly LabKind[] = ['backtest', 'lab_run', 'lab_sweep', 'signal_ic'];
const HISTORY_SIZE = 20;

/** The job the result panel follows: one just started, or one opened from history. */
interface Followed {
  jobId: string;
  kind: LabKind;
  label: string;
  handle: JobHandle;
  /** The request the job ran (a job's stored `params`), for a prefilled re-run. */
  params: Readonly<Record<string, unknown>> | null;
}

/** What to do after a finished lab run (UX-22). */
export type NextStep =
  | { kind: 'paper'; strategyId: string }
  | { kind: 'register' }
  | { kind: 'passed' }
  | { kind: 'failed'; failed: string[]; total: number };

export function nextStep(result: LabRunView): NextStep {
  if (result.registered_strategy_id) {
    return { kind: 'paper', strategyId: result.registered_strategy_id };
  }
  // A run that kept its strategy goes on trial as it is; one with no reason
  // written before it (P1) has to run again.
  if (heldUp(result)) return { kind: result.fitted_sha256 ? 'register' : 'passed' };
  return {
    kind: 'failed',
    failed: neededReports(result.survival_reports)
      .filter((r) => !r.passed)
      .map((r) => testLabel(r.test_id)),
    total: neededReports(result.survival_reports).length,
  };
}

const SUITE_PARAMS = new Set(['quick', 'standard', 'promotion']);

type Shown =
  | { kind: 'backtest'; jobId: string; result: BacktestResult }
  | { kind: 'lab_run'; jobId: string; result: LabRunView }
  | { kind: 'lab_sweep'; jobId: string; result: SweepResultView }
  | { kind: 'signal_ic'; jobId: string; result: SignalIcView };

const KIND_LABELS: Record<string, string> = {
  backtest: msg('Backtest'),
  lab_run: msg('Lab run'),
  lab_sweep: msg('Sweep'),
  signal_ic: msg('Signal check'),
};

export function kindLabel(kind: string): string {
  const label = KIND_LABELS[kind];
  return label ? t(label) : kind;
}

/**
 * Strategy a lab job ran, from its stored request: the catalog's plain name
 * for its class (when `titles` knows it), else the class name, or a saved
 * strategy's display name (its plain title when `names` knows it).
 */
export function jobStrategy(
  job: Pick<Job, 'params'>,
  titles: ReadonlyMap<string, string> = new Map(),
  names: ReadonlyMap<string, string> = new Map(),
): string {
  const name = (classPath: string) =>
    titles.get(classPath) ?? classPath.split(':').at(-1) ?? classPath;
  if (!('strategy' in job.params) && 'start' in job.params) {
    // A sweep: its strategy list, or every strategy.
    const list = job.params['strategies'] as string[] | null | undefined;
    if (!list?.length) return t('All strategies');
    return list.length === 1 ? name(list[0]) : t('{n} strategies', { n: list.length });
  }
  const ref = job.params['strategy'] as
    { class_path?: string | null; strategy_id?: string | null } | undefined;
  if (ref?.strategy_id)
    return strategyDisplayName(ref.strategy_id, { name: names.get(ref.strategy_id) });
  if (ref?.class_path) return name(ref.class_path);
  return '–';
}

/** Queued jobs can always be cancelled; running ones for lab runs and sweeps (cooperative). */
export function canCancel(kind: string, status: string | null | undefined): boolean {
  return (
    status === 'queued' || (status === 'running' && (kind === 'lab_run' || kind === 'lab_sweep'))
  );
}

@Component({
  selector: 'app-lab-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    RefreshNote,
    GuardedSection,
    TranslatePipe,
    ColumnsPicker,
    PageHeader,
    PermissionNote,
    StatusPill,
    DataTable,
    TableCell,
    TrialsTable,
    LoadingState,
    EmptyState,
    ErrorState,
    LiveProgress,
    BacktestFormView,
    LabRunFormView,
    SimpleTestFormView,
    BacktestResultView,
    LabRunResultView,
    LabPartialResult,
    SweepResult,
    SignalIcResult,
    LabNav,
    RouterLink,
    ResearchOnly,
    StarterRun,
  ],
  templateUrl: './lab.page.html',
  styleUrl: './lab.page.scss',
})
export class LabPage {
  private readonly lab = inject(LabService);
  private readonly signals = inject(SignalsService);
  private readonly session = inject(SessionService);
  /** Starting and cancelling lab jobs needs `lab.run`. */
  protected readonly canRun = computed(() => this.session.can('lab.run'));
  protected readonly isAdmin = computed(() => this.session.isAdmin());
  /**
   * A halt stops trading, never research (REQ-LAB-XAREA-6): while one is
   * on, the page says lab tests still run, so the shell's red rail is not
   * read as stopping them.
   */
  private readonly haltState = inject(HaltStateService);
  protected readonly tradingHalted = computed(() => this.haltState.active().some((h) => h.active));
  private readonly system = inject(SystemService);
  private readonly universesApi = inject(UniversesService);
  private readonly strategiesApi = inject(StrategiesService);
  private readonly watchlistsApi = inject(WatchlistsService);
  private readonly jobsApi = inject(JobsApiService);
  private readonly jobs = inject(JobsService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly lockbox = inject(LabLockboxState);

  /** Query param `?strategy=<id>`: start both forms from a saved strategy. */
  readonly strategy = input<string | undefined>();
  /**
   * `?preset=promotion` (or quick, standard): open the lab-run form on that
   * suite, e.g. from a approval check's fix link.
   */
  readonly preset = input<string | undefined>();
  private readonly suiteParam = computed(() => {
    const p = this.preset();
    return p && SUITE_PARAMS.has(p) ? (p as LabRunForm['suite']) : null;
  });
  /**
   * `?universe=<id>`: open the lab-run form with that stored universe picked,
   * e.g. from a universe's page or a screen saved as a universe.
   */
  readonly universe = input<string | undefined>();
  protected readonly mode = linkedSignal<FormKind>(() =>
    this.suiteParam() || this.universe() ? 'lab_run' : 'backtest',
  );
  /**
   * The Advanced disclosure under Test it (every other setting, ux-ease
   * flow 4): open for a suite from a link, else as the person left it in
   * this browser, closed at first.
   */
  protected readonly advancedOpen = linkedSignal<boolean>(
    () => !!this.suiteParam() || readAdvancedOpen(),
  );
  /** Fields the lab-run form starts from: the query's suite and universe, or a re-run. */
  protected readonly prefill = linkedSignal<Partial<LabRunForm> | null>(() => {
    const suite = this.suiteParam();
    const universeId = this.universe();
    if (!suite && !universeId) return null;
    return { ...(suite ? { suite } : {}), ...(universeId ? { universeId } : {}) };
  });
  /**
   * `?job=<id>`: follow that lab job, as the top bar's running jobs open it.
   * A job this page cannot show, or one that is gone, leaves the page as it is.
   */
  readonly job = input<string | undefined>();
  private readonly followLinked = effect(() => {
    const id = this.job();
    if (id) untracked(() => void this.openLinked(id));
  });
  /** `?tickers=AAPL.US,MSFT.US`: a watchlist opened in the lab. */
  readonly tickers = input<string | undefined>();
  protected readonly tickerList = computed(() => {
    const raw = this.tickers();
    return raw
      ? raw
          .split(',')
          .map((t) => t.trim())
          .filter(Boolean)
          .join(', ')
      : null;
  });
  protected readonly sourceStrategy = resource({
    params: () => {
      const id = this.strategy();
      return id ? { id } : undefined;
    },
    loader: ({ params }) => this.strategiesApi.get(params.id),
  });
  protected readonly strategyPreset = computed<StrategyPreset | null>(() =>
    this.sourceStrategy.hasValue() ? presetFromStrategy(this.sourceStrategy.value()) : null,
  );
  /** The simple form's tickers: a watchlist's from the link, else the saved strategy's own. */
  protected readonly simpleTickers = computed(() => {
    const listed = this.tickerList();
    if (listed) return listed;
    const p = this.strategyPreset();
    return p ? presetTickers(p.params) || null : null;
  });
  /** The preset's class is not in the catalog (e.g. a code strategy that is off). */
  protected readonly presetUncatalogued = computed(() => {
    const p = this.strategyPreset();
    if (!p || !this.classes.hasValue()) return false;
    return !this.classes.value().some((c) => c.class_path === p.classPath);
  });
  private readonly resultPanel = viewChild<ElementRef<HTMLElement>>('resultPanel');
  private readonly formPanel = viewChild<ElementRef<HTMLElement>>('formPanel');

  // Reference data --------------------------------------------------------
  protected readonly classes = resource({ loader: () => this.system.strategyClasses() });
  protected readonly intervals = resource({ loader: () => this.system.intervals() });
  protected readonly costModels = resource({ loader: () => this.lab.costModels() });
  /** Stored universes the lab run can use instead of typed tickers. */
  private readonly universes = resource({ loader: () => this.universesApi.list() });
  protected readonly universeList = computed(() =>
    this.universes.hasValue() ? this.universes.value() : [],
  );
  /** The viewer's watchlists, offered on the simple form. */
  private readonly watchlists = resource({ loader: () => this.watchlistsApi.list(true) });
  protected readonly watchlistList = computed(() =>
    this.watchlists.hasValue() ? this.watchlists.value() : [],
  );
  /** Registered strategies, for the plain names in the history. */
  private readonly registered = resource({
    loader: () => this.strategiesApi.list({ limit: 200 }),
  });
  private readonly strategyNames = computed(
    () =>
      new Map(
        (this.registered.hasValue() ? this.registered.value().items : []).map((s) => [
          s.id,
          strategyDisplayName(s.id, { starter: s.starter }),
        ]),
      ),
  );
  protected readonly intervalList = computed(() =>
    this.intervals.hasValue() ? this.intervals.value() : [],
  );
  protected readonly costModelList = computed(() =>
    this.costModels.hasValue() ? this.costModels.value() : [],
  );
  /** Class path to the catalog's plain name, for toasts and the history. */
  private readonly titles = computed(
    () =>
      new Map(
        (this.classes.hasValue() ? this.classes.value() : []).map((c) => [
          c.class_path,
          strategyTitle(c),
        ]),
      ),
  );
  /** Strategy id (`momentum`) to its plain name, for sweep rows. */
  protected readonly titlesById = computed(
    () =>
      new Map(
        (this.classes.hasValue() ? this.classes.value() : []).map((c) => [
          c.name,
          strategyTitle(c),
        ]),
      ),
  );
  /** The saved strategy being tested again, by name. */
  protected readonly presetName = computed(() => {
    const p = this.strategyPreset();
    return p ? strategyDisplayName(p.strategyId) : '';
  });

  // History ---------------------------------------------------------------
  protected readonly history = keeping(
    resource({
      loader: async () => {
        const pages = await Promise.all(
          LAB_KINDS.map((kind) => this.jobsApi.list({ kind, limit: HISTORY_SIZE })),
        );
        return pages
          .flatMap((p) => p.items)
          .sort((a, b) => b.created_at.localeCompare(a.created_at))
          .slice(0, HISTORY_SIZE);
      },
    }),
  );
  /** Recent runs refresh themselves each minute while the tab is visible (F119). */
  protected readonly historyRefresh = autoRefresh(() => [this.history]);

  /** Job columns the viewer hid with the Columns menu. */
  protected readonly hiddenColumns = signal<string[]>([]);
  protected readonly shownHistoryColumns = computed(() =>
    visibleColumns(this.historyColumns, this.hiddenColumns()),
  );

  protected readonly historyColumns: (TableColumn<Job> & { fixed?: boolean })[] = [
    { key: 'created_at', label: msg('Started'), format: 'datetime', mobile: 'title', fixed: true },
    { key: 'kind', label: msg('Kind'), value: (j) => kindLabel(j.kind) },
    {
      key: 'strategy',
      label: msg('Strategy'),
      value: (j) => jobStrategy(j, this.titles(), this.strategyNames()),
    },
    { key: 'status', label: msg('Status') },
    {
      key: 'progress',
      label: msg('Progress'),
      value: (j) => formatPercent(j.progress, { digits: 0 }),
      align: 'end',
      sortable: false,
      mobile: 'hide',
    },
    { key: 'actions', label: msg('Actions'), sortable: false, align: 'end', fixed: true },
  ];
  protected readonly jobKey = (j: Job) => j.id;

  // Current job and result -------------------------------------------------
  protected readonly starting = signal(false);
  /** Something was typed or picked in a form since the last run it started. */
  protected readonly formTyped = signal(false);
  protected readonly followed = signal<Followed | null>(null);
  protected readonly shown = signal<Shown | null>(null);
  /** What a stopped lab run left behind; null for any other job. */
  protected readonly partial = signal<LabRunPartial | null>(null);
  /** The finished run is being put on trial. */
  protected readonly registering = signal(false);
  protected readonly resultLoading = signal(false);
  protected readonly resultError = signal<unknown>(null);
  protected readonly cancelling = signal<string | null>(null);
  /**
   * Whether the run's data job wrote prices (null while unknown or when it
   * had none): "Missing prices were fetched first" only when it did.
   */
  protected readonly fetched = signal<boolean | null>(null);
  /** What the one live region of the result panel says: the start, then the verdict. */
  protected readonly announcement = signal('');
  /** "usually under a minute" while a Quick run (or a Full one) is going. */
  protected readonly followedEstimate = computed(() => {
    const f = this.followed();
    if (f?.kind !== 'lab_run') return null;
    const e = timeEstimate(f.params?.['preset'] as string | undefined);
    return e
      ? t('{suite} tests: {estimate}', { suite: suiteName(f.params?.['preset']), estimate: e })
      : null;
  });
  private readonly injector = inject(Injector);

  /** The server says when a job can be cancelled; older servers fall back to the kind. */
  protected readonly followedCancellable = computed(() => {
    const f = this.followed();
    if (!this.canRun() || !f || f.handle.done()) return false;
    return f.handle.cancellable?.() ?? canCancel(f.kind, f.handle.status() ?? 'queued');
  });

  // Trials so far ------------------------------------------------------------
  /**
   * The followed lab run's tuning count, once tuning started. The trials
   * table reloads when it moves, never on a timer of its own.
   */
  private readonly tuningCount = computed<{ jobId: string; done: number } | null>(
    () => {
      const f = this.followed();
      if (!f || f.kind !== 'lab_run' || f.handle.done()) return null;
      const tuning = f.handle.tree?.()?.root.children?.find((c) => c.key === 'tuning');
      if (!tuning || tuning.status === 'pending') return null;
      return { jobId: f.jobId, done: tuning.done };
    },
    { equal: (a, b) => a?.jobId === b?.jobId && a?.done === b?.done },
  );
  protected readonly showTrials = computed(() => this.tuningCount() !== null);
  protected readonly trials = resource({
    params: () => this.tuningCount() ?? undefined,
    loader: ({ params }) => this.lab.labRunTrials(params.jobId),
  });
  /** The last trials read for this job, kept on screen while the next one loads. */
  protected readonly trialsShown = linkedSignal<
    { jobId: string | null; value: LabRunTrialsView | null },
    LabRunTrialsView | null
  >({
    source: () => ({
      jobId: this.tuningCount()?.jobId ?? null,
      value: this.trials.hasValue() ? (this.trials.value() ?? null) : null,
    }),
    computation: (src, prev) =>
      src.value ?? (prev && prev.source.jobId === src.jobId ? prev.value : null),
  });
  protected trialsCount(view: LabRunTrialsView): string {
    const n = view.trials.length;
    return view.total_planned ? t('{n} of {total}', { n, total: view.total_planned }) : `${n}`;
  }
  protected readonly words = PROGRESS_WORDS;
  protected readonly cancelLabel = cancelLabel;

  /** The next step under a finished lab run's result. */
  protected readonly next = computed<NextStep | null>(() => {
    const s = this.shown();
    return s?.kind === 'lab_run' ? nextStep(s.result) : null;
  });
  /** A lab run the server refused before it started, with the fix its words name. */
  private readonly refused = signal<{ fix: PreflightFix; request: LabRunRequest } | null>(null);
  /**
   * The fix a refused or failed lab run's data check names (REQ-LAB-UI-10):
   * fetch the missing prices first, or pick a universe again.
   */
  protected readonly fix = computed<{ fix: PreflightFix; request: LabRunRequest } | null>(() => {
    const refused = this.refused();
    if (refused) return refused;
    const f = this.followed();
    if (f?.kind !== 'lab_run' || !f.params || f.handle.status() !== 'failed') return null;
    const request = f.params as unknown as LabRunRequest;
    const fix = preflightFix(f.handle.error());
    // A run that already fetched first cannot be fixed by fetching again.
    if (!fix || (fix === 'fetch' && request.ensure_data)) return null;
    return { fix, request };
  });

  /**
   * A rule strategy's result names its one next step itself. The page's own
   * stands in only where it has the button for that step (REQ-FLOW-TEST-9).
   */
  protected readonly ownNext = computed(() => {
    const s = this.shown();
    const step = s?.kind === 'lab_run' ? s.result.summary?.next.code : undefined;
    const own = this.next()?.kind;
    return step === 'follow' ? own === 'paper' : step === 'trial' && own !== 'paper';
  });
  /** A re-run can be prefilled only when the job's request is known. */
  protected readonly canRerun = computed(() => !!this.followed()?.params);

  protected readonly kindLabel = kindLabel;
  protected readonly jobStrategy = (job: Pick<Job, 'params'>) =>
    jobStrategy(job, this.titles(), this.strategyNames());
  protected readonly jobError = jobErrorText;
  protected readonly displayName = strategyDisplayName;
  protected readonly canCancel = canCancel;
  protected readonly isTerminal = isTerminal;

  protected onAdvancedToggle(open: boolean): void {
    if (open === this.advancedOpen()) return;
    this.advancedOpen.set(open);
    writeAdvancedOpen(open);
  }

  /** The simple form's run: a lab run on the person's suite, never on trial. */
  async startSimpleTest(request: LabRunRequest): Promise<void> {
    await this.start(
      'lab_run',
      this.nameOf(request.strategy.class_path),
      () => this.sendLabRun(request),
      msg('Started a test of {label}.'),
      request,
    );
  }

  /** "Fetch data first": the same lab run, fetching the prices it lacks before it starts. */
  protected async fetchFirst(): Promise<void> {
    const x = this.fix();
    if (x?.fix !== 'fetch') return;
    const request: LabRunRequest = { ...x.request, ensure_data: true };
    await this.start(
      'lab_run',
      this.nameOf(request.strategy.class_path),
      () => this.sendLabRun(request),
      msg('Fetching the missing prices, then testing {label}.'),
      request,
    );
  }

  constructor() {
    holdUnsavedWork(() => this.formTyped());
  }

  protected selectMode(mode: FormKind, focus = false): void {
    this.mode.set(mode);
    if (focus) document.getElementById(`lab-tab-${mode}`)?.focus();
  }

  protected onTabKey(event: KeyboardEvent): void {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
    event.preventDefault();
    this.selectMode(this.mode() === 'backtest' ? 'lab_run' : 'backtest', true);
  }

  /** A backtest is research: it starts at once, no confirmation (UX-29). */
  async startBacktest(request: BacktestRequest): Promise<void> {
    const name = this.nameOf(request.strategy.class_path);
    await this.start(
      'backtest',
      name,
      () => this.lab.startBacktest(request),
      msg('Started a backtest of {label}.'),
      request,
    );
  }

  /**
   * A lab run starts at once. When it may start paper trading, a plain
   * confirmation says so first: paper trading places no real orders, so no
   * typed words (those are for overrides and real money).
   */
  async startLabRun(request: LabRunRequest): Promise<void> {
    const name = this.nameOf(request.strategy.class_path);
    const always = !!request.register_strategy;
    if (always || request.register_if_passes) {
      const suiteLabel = SUITES.find((s) => s.id === request.preset)?.label;
      const suite = suiteLabel
        ? t('the {suite} suite', { suite: t(suiteLabel) })
        : t('{n} robustness tests', { n: request.survival_tests?.length ?? 0 });
      const runs = request.ensure_data
        ? t('Fetches missing data first, then runs {suite} on {basket}.', {
            suite,
            basket: basket(request),
          })
        : t('Runs {suite} on {basket}.', { suite, basket: basket(request) });
      const ok = await this.confirm.confirm({
        title: always
          ? t('Put {name} on trial whatever the verdict?', { name })
          : t('Put {name} on trial if it passes?', { name }),
        message:
          `${runs} ` +
          (always
            ? t('When the run finishes, the fitted strategy goes on trial even if a test failed.')
            : t('If every test passes, the fitted strategy goes on trial.')) +
          ' ' +
          t('On trial, Stonks tests it on paper at every trading run. It places no real orders.'),
        confirmLabel: t('Start the run'),
      });
      if (!ok) return;
    }
    await this.start(
      'lab_run',
      name,
      () => this.sendLabRun(request),
      msg('Started a lab run of {label}.'),
      request,
    );
  }

  /**
   * Fill the lab-run form from the followed run's request and bring it into
   * view. `startPaper` ticks "Put it on trial if it passes" (on the full
   * suite when the run used the quick one).
   */
  protected rerun(startPaper: boolean): void {
    const params = this.followed()?.params;
    if (!params) return;
    const form = formFromRequest(params);
    if (startPaper) {
      form.register = true;
      form.registerIfPasses = true;
      if (!form.suite || form.suite === 'quick') form.suite = 'promotion';
    }
    this.prefill.set(form);
    this.advancedOpen.set(true);
    this.mode.set('lab_run');
    const el = this.formPanel()?.nativeElement;
    el?.scrollIntoView?.({ block: 'start' });
    el?.querySelector<HTMLElement>('#lab-tab-lab_run')?.focus();
    this.toasts.info(t('The lab run form is filled in. Check it, then start the run.'));
  }

  /**
   * A stalled lab run (the server marks it, P49): cancel it and start the
   * same request again, after one confirmation.
   */
  protected async restartStalled(): Promise<void> {
    const f = this.followed();
    if (!f || f.kind !== 'lab_run' || !f.params) return;
    const ok = await this.confirm.confirm({
      title: t('Cancel this lab run and run it again?'),
      message:
        t('{label} has stopped moving. Stonks cancels it and starts the same run again.', {
          label: f.label,
        }) +
        ' ' +
        t('Trials it already ran stay counted.'),
      confirmLabel: t('Cancel and run again'),
      cancelLabel: t('Keep waiting'),
      tone: 'danger',
    });
    if (!ok) return;
    this.cancelling.set(f.jobId);
    try {
      await this.jobsApi.cancel(f.jobId);
    } catch {
      return; // the error interceptor already showed the API's message
    } finally {
      this.cancelling.set(null);
    }
    const request = f.params as unknown as LabRunRequest;
    // A window the lockbox has reached since (REQ-LAB-DATA-12): fill the form, where it says so.
    const held = () => !request.open_lockbox_reason && this.lockbox.reaches(request.end);
    if (!held()) {
      await this.start(
        'lab_run',
        f.label,
        () => this.sendLabRun(request),
        msg('Started the lab run again of {label}.'),
        request,
      );
    }
    if (held()) this.rerun(false);
  }

  /** A lockbox refusal is shown by the form's window; anything else is toasted. */
  private sendLabRun(request: LabRunRequest): Promise<Job> {
    return this.lockbox.send(request.end, () => this.lab.startLabRun(request, true));
  }

  /** Follow a job from the history table (running or finished). */
  protected open(job: Job): void {
    void this.follow(job.id, job.kind as LabKind, this.jobStrategy(job), job.params);
    this.revealResult();
  }

  private async openLinked(jobId: string): Promise<void> {
    if (this.followed()?.jobId === jobId) return;
    let job: Job;
    try {
      job = await this.jobsApi.get(jobId, true);
    } catch {
      return;
    }
    if (this.job() !== jobId || !LAB_KINDS.includes(job.kind as LabKind)) return;
    this.open(job);
  }

  protected async cancel(jobId: string, kind: string, label: string): Promise<void> {
    const f = this.followed();
    const going =
      (f?.jobId === jobId && f.handle.status() === 'running') ||
      (this.history.hasValue() &&
        this.history.value().some((j) => j.id === jobId && j.status === 'running'));
    const ok = await this.confirm.confirm({
      title: t(CANCEL_TITLES[kind] ?? 'Cancel this job?'),
      message:
        kind === 'lab_run'
          ? t('{label} stops after the current trial or robustness test. Nothing goes on trial.', {
              label,
            })
          : kind === 'lab_sweep' && going
            ? t('Runs that finished keep their results. The rest are marked as cancelled.')
            : t('{label} has not started yet and will not run.', { label }),
      confirmLabel: t('Cancel job'),
      cancelLabel: t('Keep running'),
      tone: 'danger',
    });
    if (!ok) return;
    this.cancelling.set(jobId);
    try {
      await this.jobsApi.cancel(jobId);
      this.toasts.success(t(CANCELLED_TOASTS[kind] ?? 'Cancelled the job of {label}.', { label }));
      this.history.reload();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.cancelling.set(null);
    }
  }

  protected reloadResult(): void {
    const f = this.followed();
    if (f) void this.loadResult(f.jobId, f.kind);
  }

  /** The catalog's plain name for a class, else its class name. */
  private nameOf(classPath: string | null | undefined): string {
    if (!classPath) return t('the strategy');
    return this.titles().get(classPath) ?? classPath.split(':').at(-1) ?? classPath;
  }

  private async start(
    kind: LabKind,
    label: string,
    call: () => Promise<Job>,
    verb: string,
    request: BacktestRequest | LabRunRequest,
  ): Promise<void> {
    this.starting.set(true);
    let job: Job;
    try {
      job = await call();
    } catch (err) {
      // Toasted by the error interceptor. A refusal the data check can fix says how.
      const run = request as LabRunRequest;
      const fix = kind === 'lab_run' ? preflightFix(errorMessage(err)) : null;
      const helps = fix && !(fix === 'fetch' && run.ensure_data);
      this.refused.set(helps ? { fix, request: run } : null);
      return;
    } finally {
      this.starting.set(false);
    }
    this.refused.set(null);
    this.formTyped.set(false);
    this.toasts.success(t(verb, { label }));
    if (kind === 'lab_run') rememberRun(request as LabRunRequest);
    this.history.reload();
    const following = this.follow(
      job.id,
      kind,
      label,
      request as unknown as Readonly<Record<string, unknown>>,
    );
    this.revealResult();
    await following;
  }

  /** On one-column layouts the result sits below the form: bring it into view. */
  private revealResult(): void {
    const el = this.resultPanel()?.nativeElement;
    if (!el?.scrollIntoView) return;
    const top = el.getBoundingClientRect().top;
    if (top >= 0 && top < window.innerHeight * 0.6) return;
    const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    el.scrollIntoView({ block: 'start', behavior: reduce ? 'auto' : 'smooth' });
  }

  private async follow(
    jobId: string,
    kind: LabKind,
    label: string,
    params: Readonly<Record<string, unknown>> | null,
  ): Promise<void> {
    this.followed()?.handle.stop();
    const handle = this.jobs.track(jobId, this.destroyRef);
    this.followed.set({ jobId, kind, label, handle, params });
    this.refused.set(null);
    this.shown.set(null);
    this.partial.set(null);
    this.fetched.set(null);
    this.resultError.set(null);
    this.announcement.set(handle.done() ? '' : t(KIND_WORDS[kind].started));
    // A result still loading for the previous job is not this one's.
    this.resultLoading.set(false);
    const last = await handle.finished;
    if (this.followed()?.jobId !== jobId) return;
    this.history.reload();
    if (last?.status === 'succeeded') await this.loadResult(jobId, kind);
    else if (jobBroke(last?.status)) this.announcement.set(t(KIND_WORDS[kind].stopped));
    else if (last?.status === 'cancelled') this.announcement.set(t(KIND_WORDS[kind].cancelled));
    if (last && last.status !== 'succeeded') await this.loadStopped(jobId, kind);
  }

  /**
   * What a job that ended early had finished: a lab run's stages and trials,
   * a sweep's rows. The live region says it; focus stays where it is.
   */
  private async loadStopped(jobId: string, kind: LabKind): Promise<void> {
    try {
      if (kind === 'lab_run') {
        const partial = await this.lab.labRunPartial(jobId);
        if (this.followed()?.jobId !== jobId || partial.has_verdict) return;
        this.partial.set(partial);
        this.announcement.update((said) => `${said} ${t(STOPPED_TITLE)}.`);
      } else if (kind === 'lab_sweep') {
        const result = await this.lab.sweepResult(jobId);
        if (this.followed()?.jobId === jobId) this.shown.set({ kind, jobId, result });
      }
    } catch {
      // It ended before anything finished: the job's own line says why.
    }
  }

  /** Put the finished run's strategy on trial as it is (REQ-LAB-XAREA-7). */
  protected async register(): Promise<void> {
    const s = this.shown();
    if (s?.kind !== 'lab_run' || this.registering()) return;
    this.registering.set(true);
    try {
      const result = await this.lab.registerLabRun(s.jobId);
      if (this.shown()?.jobId !== s.jobId) return;
      this.shown.set({ ...s, result });
      this.announcement.set(t('It passed and is on trial'));
      // The button is gone: keep the keyboard at the result.
      afterNextRender(() => document.getElementById('lab-verdict')?.focus(), {
        injector: this.injector,
      });
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.registering.set(false);
    }
  }

  /** Say the verdict once in the live region and move focus to its heading. */
  private announce(shown: Shown): void {
    if (shown.kind !== 'lab_run') {
      this.announcement.set(t(KIND_WORDS[shown.kind].done));
      return;
    }
    const held = heldUp(shown.result);
    const words = robustnessWords(held ? 'survived' : 'did_not_survive').label;
    this.announcement.set(`${words}. ${verdictSentence(shown.result)}`);
    afterNextRender(() => document.getElementById('lab-verdict')?.focus(), {
      injector: this.injector,
    });
  }

  /** Whether the run's data job wrote any prices; unknown stays silent. */
  private async loadFetched(jobId: string, ensureJobId: string): Promise<void> {
    try {
      const report = await this.lab.ensureResult(ensureJobId);
      if (this.followed()?.jobId === jobId) this.fetched.set((report.tickers_fetched ?? 0) > 0);
    } catch {
      // No report: the line stays hidden rather than guessing.
    }
  }

  private async loadResult(jobId: string, kind: LabKind): Promise<void> {
    this.resultLoading.set(true);
    this.resultError.set(null);
    try {
      let shown: Shown;
      switch (kind) {
        case 'backtest':
          shown = { kind, jobId, result: await this.lab.backtestResult(jobId) };
          break;
        case 'lab_run':
          shown = { kind, jobId, result: await this.lab.labRunResult(jobId) };
          break;
        case 'lab_sweep':
          shown = { kind, jobId, result: await this.lab.sweepResult(jobId) };
          break;
        case 'signal_ic':
          shown = { kind, jobId, result: await this.signals.signalIcResult(jobId) };
          break;
      }
      if (this.followed()?.jobId === jobId) {
        this.shown.set(shown);
        this.announce(shown);
        if (shown.kind === 'lab_run' && shown.result.ensure_job_id) {
          void this.loadFetched(jobId, shown.result.ensure_job_id);
        }
      }
    } catch (err) {
      if (this.followed()?.jobId === jobId) this.resultError.set(err);
    } finally {
      // A stale load never clears the spinner of the job opened since (UX-62).
      if (this.followed()?.jobId === jobId) this.resultLoading.set(false);
    }
  }
}

/** What the live region says as a job starts and ends: "Test" for a lab run, else the job's own word. */
const KIND_WORDS: Record<
  LabKind,
  { started: string; stopped: string; cancelled: string; done: string }
> = {
  lab_run: {
    started: msg('Test started'),
    stopped: msg('The test stopped.'),
    cancelled: msg('The test was cancelled.'),
    done: msg('The test is done.'),
  },
  backtest: {
    started: msg('Backtest started'),
    stopped: msg('The backtest stopped.'),
    cancelled: msg('The backtest was cancelled.'),
    done: msg('The backtest is done.'),
  },
  lab_sweep: {
    started: msg('Sweep started'),
    stopped: msg('The sweep stopped.'),
    cancelled: msg('The sweep was cancelled.'),
    done: msg('The sweep is done.'),
  },
  signal_ic: {
    started: msg('Signal check started'),
    stopped: msg('The signal check stopped.'),
    cancelled: msg('The signal check was cancelled.'),
    done: msg('The signal check is done.'),
  },
};

const CANCEL_TITLES: Record<string, string> = {
  backtest: msg('Cancel this backtest?'),
  lab_run: msg('Cancel this lab run?'),
  lab_sweep: msg('Cancel this sweep?'),
  signal_ic: msg('Cancel this signal check?'),
};

const CANCELLED_TOASTS: Record<string, string> = {
  backtest: msg('Cancelled the backtest of {label}.'),
  lab_run: msg('Cancelled the lab run of {label}.'),
  lab_sweep: msg('Cancelled the sweep of {label}.'),
  signal_ic: msg('Cancelled the signal check of {label}.'),
};

function suiteName(preset: unknown): string {
  const label = SUITES.find((s) => s.id === preset)?.label;
  return label ? t(label) : t('These');
}

/** Keep a started lab run's strategy, basket, suite and window for the next visit. */
function rememberRun(request: LabRunRequest): void {
  rememberLabInputs({
    classPath: request.strategy.class_path ?? undefined,
    tickers: request.universe_id ? undefined : (request.universe ?? []).join(', '),
    universeId: request.universe_id ?? '',
    suite: request.preset ?? (request.survival_tests ? 'custom' : undefined),
    start: request.start ?? undefined,
    end: request.end ?? undefined,
  });
}

/** "3 tickers" or "the sp500 universe", for confirmations. */
export function basket(request: { universe?: string[]; universe_id?: string | null }): string {
  if (request.universe_id) return t('the {id} universe', { id: request.universe_id });
  const n = request.universe?.length ?? 0;
  return n === 1 ? t('1 ticker') : t('{n} tickers', { n });
}
