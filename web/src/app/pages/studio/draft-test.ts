import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  computed,
  effect,
  inject,
  input,
  linkedSignal,
  output,
  resource,
  signal,
  untracked,
} from '@angular/core';

import { NgTemplateOutlet } from '@angular/common';
import { Router } from '@angular/router';

import { JobsApiService } from '../../api/jobs-api.service';
import { FlowWhy } from './flow/flow-why';
import { TriesNote } from './flow/tries-note';
import { LabService } from '../../api/lab.service';
import type {
  BacktestResult,
  Draft,
  DraftBacktestRequest,
  DraftLabRunRequest,
  FlowChecksView,
  FlowNext,
  FlowTrade,
  Job,
  LabRunView,
  QuickTest,
  QuickTestRequest,
} from '../../api/models';
import { StudioService } from '../../api/studio.service';
import { SessionService } from '../../core/auth/session.service';
import { FormFocusService } from '../../core/forms/form-focus.service';
import { type JobHandle, JobsService, isTerminal } from '../../core/jobs/jobs.service';
import { ToastService } from '../../core/notify/toast.service';
import { formatDate } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { BacktestResultView } from '../../shared/lab-results/backtest-result';
import { TestCheckNote } from '../../shared/lab-results/test-check-note';
import { LabRunResultView } from '../../shared/lab-results/lab-run-result';
import { AgoPipe } from '../../shared/format.pipes';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { HelpTip } from '../../shared/ui/help-tip';
import { keepLatest } from '../../shared/ui/data-table/keep-latest';
import { JobProgress, JobResult } from '../../shared/ui/job-progress';
import { PermissionNote } from '../../shared/ui/permission-note';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import { AccountCurrencyField } from '../lab/account-currency-field';
import { CostField } from '../lab/cost-field';
import { dayAfter, labWindow } from '../lab/lockbox';
import { LockboxNote } from '../lab/lockbox-note';
import { SharedHistoryNote } from '../lab/shared-history-note';
import { LabLockboxState } from '../lab/lockbox-state.service';
import {
  type CostForm,
  MIN_HYPOTHESIS_CHARS,
  PICKABLE_TESTS,
  SUITES,
  SURVIVAL_TESTS,
  type SuiteChoice,
  type SurvivalTestName,
  costErrors,
  costFields,
  defaultWindow,
  labCostFields,
  parseTickers,
  suiteTests,
  withUnresolved,
  suitesFromPresets,
} from '../lab/lab-requests';
import { DraftCompare } from './draft-compare';
import { FinalCheck, type FinalCheckStep } from './final-check';
import { PracticeNote } from './practice-note';
import { type ShortHistory, ShortHistoryNote, shortHistoryOf } from './short-history-note';
import { INTERVALS, type RuleSpecDoc, intervalWord } from './rule-spec';

/**
 * A small set of liquid funds to test on when the draft names no tickers
 * (the starter universe, `stonks.starter.STARTER_UNIVERSE`), so the Test
 * tab never starts empty (NB-07).
 */
export const STARTER_TICKERS: readonly string[] = [
  'SPY.US',
  'QQQ.US',
  'IWM.US',
  'EFA.US',
  'EEM.US',
  'TLT.US',
  'IEF.US',
  'GLD.US',
  'VNQ.US',
  'XLE.US',
];

/** A backtest that never traded (the buy rule was never true). */
export function noTrades(r: BacktestResult): boolean {
  return r.trade_count === 0 || (r.trade_count == null && r.trades?.length === 0);
}

/** Average days in a month, as the server counts the months of its verdict. */
const MONTH_DAYS = 30.44;

/**
 * What a quick test really covered: its stocks, days and months (U-17). It
 * asks for five years, and a stored history can be shorter. Then it says so,
 * and the months match the ones in the verdict below it.
 */
export function quickTestWords(q: QuickTest, r: BacktestResult): string {
  const [first, last] = [r.equity[0]?.timestamp, r.equity.at(-1)?.timestamp];
  if (!first || !last)
    return q.names === 1
      ? t('Quick test of 1 stock.')
      : t('Quick test of {n} stocks.', { n: q.names });
  const days = Math.round((Date.parse(last.slice(0, 10)) - Date.parse(first.slice(0, 10))) / 864e5);
  const months = Math.max(1, Math.round(days / MONTH_DAYS));
  const says = { n: q.names, start: formatDate(first), end: formatDate(last), months };
  const covered =
    q.names === 1
      ? t('Quick test of 1 stock from {start} to {end}. Months tested: {months}.', says)
      : t('Quick test of {n} stocks from {start} to {end}. Months tested: {months}.', says);
  return months < q.years * 12 - 1
    ? `${covered} ${t('It asks for {years} years, but the stored prices cover less.', { years: q.years })}`
    : covered;
}

/** What decides how rules trade, to tell one version from the next. */
export function rulesKey(spec: RuleSpecDoc | null): string | null {
  return spec && JSON.stringify({ ...spec, name: '', hypothesis: '' });
}

/** The next steps of a result this page has a button for. */
const ACTIONS: readonly FlowNext['code'][] = [
  'loosen',
  'longer',
  'costs_on',
  'prices',
  'change_one',
  'write_why',
  'new_idea',
  'lab',
  'trial',
  'follow',
];

/** One of the draft's runs: its job, its result and the request to send again. */
class DraftRun<T, B> {
  readonly handle = signal<JobHandle | null>(null);
  readonly result = new JobResult<T | null>();
  readonly startedAt = signal<string | null>(null);
  /** Names with too little history for the rules, known before it runs. */
  readonly shortHistory = signal<ShortHistory | null>(null);
  /** From the click until the job ended. */
  readonly busy = signal(false);
  request: B | null = null;
  /** The rules it ran on (`rulesKey`). Null when not known. */
  readonly rules = signal<string | null>(null);
  /** It ended without a result: failed, cancelled, or lost by the server. */
  readonly canRetry = computed(() => {
    const h = this.handle();
    return !!h && !this.busy() && h.done() && h.status() !== 'succeeded';
  });

  /** Forget the run (another draft opened). */
  clear(): void {
    this.handle()?.stop();
    this.handle.set(null);
    this.result.reset();
    this.startedAt.set(null);
    this.shortHistory.set(null);
    this.rules.set(null);
    this.request = null;
  }
}

/**
 * Test a draft: a backtest (equity, drawdown, metrics) and a lab run
 * (survival verdicts), each a background job followed live. Unsaved builder
 * changes are saved first through `ensureSaved`.
 */
@Component({
  selector: 'app-draft-test',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    NgTemplateOutlet,
    GuardedSection,
    BacktestResultView,
    LabRunResultView,
    PermissionNote,
    AccountCurrencyField,
    CostField,
    HelpTip,
    JobProgress,
    AgoPipe,
    TickerInput,
    LockboxNote,
    SharedHistoryNote,
    DraftCompare,
    FinalCheck,
    PracticeNote,
    ShortHistoryNote,
    TestCheckNote,
    TranslatePipe,
    TriesNote,
  ],
  templateUrl: './draft-test.html',
  styleUrl: './draft-test.scss',
})
export class DraftTest {
  private readonly studio = inject(StudioService);
  private readonly lab = inject(LabService);
  private readonly jobs = inject(JobsService);
  private readonly jobsApi = inject(JobsApiService);
  private readonly toasts = inject(ToastService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly session = inject(SessionService);
  private readonly router = inject(Router);
  private readonly formFocus = inject(FormFocusService);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  protected readonly lockbox = inject(LabLockboxState);
  /** "Why did it buy this?" goes to the Build tab through it. */
  private readonly flowWhy = inject(FlowWhy, { optional: true });

  /** Backtests and lab runs need `lab.run`. */
  protected readonly canLab = computed(() => this.session.can('lab.run'));

  readonly draft = input.required<Draft>();
  /** Interval and allow-list of the spec being edited (defaults for the form). */
  readonly spec = input<RuleSpecDoc | null>(null);
  readonly specInterval = input('1d');
  readonly specTickers = input<readonly string[] | null>(null);
  /** The stored list the strategy chooses from: its tests read that one. */
  readonly ownList = input<string | null>(null);
  readonly assetClass = input('equity');
  /** Why a rule draft should work: it belongs to the spec, so the page keeps it. */
  readonly hypothesis = input('');
  readonly hypothesisChange = output<string>();
  /** A result's next step that lives on another tab. */
  readonly goTo = output<'build' | 'ship'>();
  /** Saves pending edits; resolves false when the draft could not be saved. */
  readonly ensureSaved = input<() => Promise<boolean>>(() => Promise.resolve(true));

  private readonly draftId = computed(() => this.draft().id);
  private readonly rulesNow = computed(() => rulesKey(this.spec()));
  /** The shown result is about rules that trade differently now (REQ-FLOW-HONEST-1). */
  protected readonly backtestOld = computed(() => this.isOld(this.backtest));
  protected readonly labRunOld = computed(() => this.isOld(this.labRun));
  protected readonly actions = ACTIONS;

  constructor() {
    effect(() => {
      const id = this.draftId();
      const canLab = this.canLab();
      untracked(() => {
        this.quick.clear();
        this.quickInfo.set(null);
        this.backtest.clear();
        this.labRun.clear();
        if (canLab) void this.restore(id);
      });
    });
  }

  protected readonly intervals = INTERVALS;
  protected readonly intervalWord = intervalWord;
  protected readonly noTrades = noTrades;
  protected readonly pickable = PICKABLE_TESTS;

  // ---- setup form ------------------------------------------------------------
  /** The draft's own tickers, else the starter set (NB-07). */
  protected readonly tickersText = linkedSignal(() => {
    const own = this.specTickers() ?? [];
    return (own.length ? own : STARTER_TICKERS).join(', ');
  });
  protected readonly usesStarterTickers = computed(
    () => !(this.specTickers() ?? []).length && this.tickersText() === STARTER_TICKERS.join(', '),
  );
  /**
   * One window for both. Tests of a rule draft end at its practice end
   * (REQ-FLOW-HONEST-7). A code draft's backtest reads up to today. A lab
   * run never reads the lockbox (REQ-LAB-DATA-12), so it ends the day before
   * it (`labEnd`) unless an admin opens it with a reason. The window starts two
   * years before the lockbox, so the lab run has those two years to tune on
   * (with the lockbox off, a year before today).
   */
  protected readonly start = linkedSignal(() => {
    const lockbox = this.lockbox.defaultStart();
    return lockbox ? labWindow(lockbox).start : defaultWindow().start;
  });
  protected readonly end = signal(defaultWindow().end);
  /** An admin's reason to open the lockbox for the lab run. */
  protected readonly lockboxReason = signal('');
  protected readonly interval = linkedSignal(() => this.specInterval());
  protected readonly initialCash = signal(10_000);
  /** '' = the server picks the one most of the tickers trade in. */
  protected readonly accountCurrency = signal('');
  protected readonly rebalanceEvery = signal(1);
  /** Realistic by default: the costs the admin configured (P18), as in the Lab. */
  protected readonly costForm = signal<CostForm>({
    cost: 'configured',
    slippageBps: 5,
    feePerTrade: 0,
  });
  protected readonly suite = signal<SuiteChoice>('quick');
  /** The tests ticked for a custom suite. */
  protected readonly tests = signal<SurvivalTestName[]>(['oos', 'lookahead', 'period_stability']);
  protected readonly objective = signal<'sharpe' | 'cagr' | 'final_return'>('sharpe');
  protected readonly submitted = signal(false);
  /** A lab run was asked for: from then on a missing hypothesis shows as an error. */
  protected readonly labTried = signal(false);
  /** P1: say why it should work before the first lab run (a code draft says it in its class). */
  protected readonly hypothesisError = computed(() =>
    this.draft().kind === 'rule' && this.hypothesis().trim().length < MIN_HYPOTHESIS_CHARS
      ? t('Write at least {count} characters: what advantage it uses and who pays.', {
          count: MIN_HYPOTHESIS_CHARS,
        })
      : null,
  );

  protected readonly costModels = resource({ loader: () => this.lab.costModels() });
  protected readonly presets = computed(() =>
    this.costModels.hasValue() ? this.costModels.value() : [],
  );
  /** The server's named suites; the console's own lists stand in while they load. */
  private readonly suitePresets = resource({ loader: () => this.lab.survivalPresets() });
  protected readonly suites = computed(() =>
    this.suitePresets.hasValue() ? suitesFromPresets(this.suitePresets.value()) : SUITES,
  );
  /** The tests the lab run will do, with their labels. */
  protected readonly runTests = computed(() =>
    suiteTests({ suite: this.suite(), tests: this.tests() }, this.suites()).map((id) =>
      SURVIVAL_TESTS.find((t) => t.id === id)!,
    ),
  );
  protected readonly tickers = computed(() => parseTickers(this.tickersText()));
  /** Typed codes the ticker field could not match; they hold the submit. */
  protected readonly unresolved = signal<string[]>([]);
  protected readonly tickersError = computed(() =>
    this.ownList()
      ? null
      : (withUnresolved(
          this.tickers().length ? {} : { tickers: t('Enter at least one ticker.') },
          this.unresolved(),
        )['tickers'] ?? null),
  );
  protected readonly tickersHint = computed(() =>
    this.usesStarterTickers()
      ? t('A small starter set of funds to begin with. Change them as you like.')
      : t('Each needs price history for the dates below.'),
  );
  protected readonly windowError = computed(() =>
    this.start() && this.end() && this.start() < this.end()
      ? null
      : t('The start date must be before the end date.'),
  );
  /** Counts the runs that ended, so the checks are read again. */
  protected readonly ended = signal(0);
  protected readonly plusOne = (n: number): number => n + 1;
  /** Changes when the final check may answer something else. */
  protected readonly finalStamp = computed(() =>
    JSON.stringify([this.ended(), this.spec(), this.practiceEnd()]),
  );
  /** The checks of a rule draft: their count and its practice end. */
  private readonly checksRead = resource({
    params: () =>
      this.draft().kind === 'rule' && this.canLab()
        ? { id: this.draftId(), ended: this.ended() }
        : undefined,
    loader: ({ params }) => this.studio.checks(params.id),
  });
  private readonly checksNow = keepLatest(this.checksRead, this.draftId);
  protected readonly checks = linkedSignal<FlowChecksView | null>(() => this.checksNow() ?? null);
  protected readonly practiceEnd = computed(() => this.checks()?.practice_end ?? null);
  /** The last day tests read: the practice end, else the day before the lockbox. */
  private readonly lastDay = computed(() => this.practiceEnd() ?? this.lockbox.safeEnd());

  /** The lab run's last day: the window's end, cut at `lastDay`. */
  protected readonly labEnd = computed(() => {
    const end = this.end();
    const last = this.lastDay();
    const opened = !!this.lockbox.reason(end, this.lockboxReason());
    return !opened && last && end > last ? last : end;
  });
  /** The lab run ends before the window starts: the whole window sits in the lockbox. */
  protected readonly labWindowError = computed(() =>
    !this.windowError() && this.start() >= this.labEnd()
      ? this.practiceEnd()
        ? t('Tests of this strategy end on {date}. Start the window before it.', {
            date: this.labEnd(),
          })
        : t('Lab runs end on {date}, the day before the lockbox. Start the window before it.', {
            date: this.labEnd(),
          })
      : null,
  );
  /** Said in the setup when the lab run does not read the window as typed. */
  protected readonly lockboxShown = computed(
    () =>
      this.lockbox.reaches(this.end()) ||
      this.lockbox.reaches(this.labEnd()) ||
      this.end() > this.labEnd(),
  );
  /** A refused or opened lab end is said as such; otherwise the note says the run is cut short. */
  protected readonly lockboxCapped = computed(() => !this.lockbox.reaches(this.labEnd()));
  protected readonly costErrors = computed(() =>
    this.submitted() ? costErrors(this.costForm()) : {},
  );
  protected readonly formValid = computed(
    () =>
      !this.tickersError() &&
      !this.windowError() &&
      !Object.keys(costErrors(this.costForm())).length,
  );
  protected readonly costNote = computed(() =>
    this.costForm().cost === 'flat' ? t('Lab runs use the default costs.') : '',
  );

  /** Two years that end on the last day tests read, for a window that starts after it. */
  protected useLabWindow(): void {
    const last = this.lastDay();
    const w = labWindow(last ? dayAfter(last) : null);
    this.start.set(w.start);
    this.end.set(w.end);
  }

  protected patchCost(p: Partial<CostForm>): void {
    this.costForm.update((f) => ({ ...f, ...p }));
  }

  protected setSuite(suite: SuiteChoice): void {
    // Starting a custom suite from the suite in view saves re-ticking its tests.
    if (suite === 'custom' && this.suite() !== 'custom') {
      this.tests.set(this.runTests().map((t) => t.id));
    }
    this.suite.set(suite);
  }

  // ---- runs ------------------------------------------------------------------
  protected readonly backtest = new DraftRun<BacktestResult, DraftBacktestRequest>();
  protected readonly labRun = new DraftRun<LabRunView, DraftLabRunRequest>();
  /** The quick test (REQ-FLOW-TEST-1) and what made it one. */
  protected readonly quick = new DraftRun<BacktestResult, QuickTestRequest>();
  protected readonly quickInfo = signal<QuickTest | null>(null);
  protected readonly quickSays = quickTestWords;
  /** A rule draft has a quick test and "Why did it buy this?". */
  protected readonly isRule = computed(() => this.draft().kind === 'rule');
  /**
   * The quick test is the main one for rules. The rest folds under it and
   * opens by itself once one of them ran, or when a next step leads there.
   */
  protected readonly moreOpen = linkedSignal<boolean, boolean>({
    source: () => !!this.backtest.handle() || !!this.labRun.handle(),
    computation: (ran, previous) => ran || (previous?.value ?? false),
  });
  /** Counts finished backtests, so the compare section loads the new one. */
  protected readonly btDone = signal(0);

  protected toggleTest(id: SurvivalTestName, on: boolean): void {
    this.tests.update((t) => (on ? [...t.filter((x) => x !== id), id] : t.filter((x) => x !== id)));
  }

  protected numberValue(raw: string, fallback: number): number {
    const n = Number(raw);
    return raw.trim() !== '' && Number.isFinite(n) ? n : fallback;
  }

  private window() {
    const currency = this.accountCurrency();
    return {
      ...(currency ? { account_currency: currency } : {}),
      ...(this.ownList()
        ? { universe: [], universe_id: this.ownList() }
        : { universe: this.tickers() }),
      start: this.start(),
      end: this.end(),
      interval: this.interval(),
    };
  }

  async runBacktest(): Promise<void> {
    this.submitted.set(true);
    if (!this.formValid()) {
      this.formFocus.follow(this.host.nativeElement);
      return;
    }
    // The server refuses a window with no practice day in it.
    if (this.practiceEnd() && this.labWindowError()) {
      document.getElementById('t-lockbox-fix')?.focus();
      return;
    }
    await this.sendBacktest({
      ...this.window(),
      initial_cash: this.initialCash(),
      rebalance_every_bars: this.rebalanceEvery(),
      ...costFields(this.costForm()),
    });
  }

  /**
   * A quick test: the real backtest over up to 20 names Stonks picks from
   * the strategy's lineage and 5 years up to the practice end. Progress
   * shows at once, and it counts as one check (REQ-FLOW-TEST-1).
   */
  async runQuick(): Promise<void> {
    const run = this.quick;
    if (run.busy() || !this.canLab()) return;
    run.busy.set(true);
    try {
      if (!(await this.ensureSaved()())) return;
      run.request = {};
      run.rules.set(this.rulesNow());
      const job = await this.studio.quickTest(this.draft().id, {});
      this.quickInfo.set((job.params?.['quick'] as QuickTest | undefined) ?? null);
      if (!(await this.follow(run, job))) return;
      this.toasts.success(t('Quick test finished.'));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      run.busy.set(false);
    }
  }

  /**
   * "Why did it buy this?" on a trade of a test: the Build tab lights the
   * path. Also on a result from before the last change, because the reason
   * comes from the rules that test ran (REQ-FLOW-TRACE-2).
   */
  protected explain(trade: FlowTrade, run: DraftRun<unknown, unknown>): void {
    const test = run.handle()?.jobId;
    if (!test || !this.flowWhy) return;
    this.flowWhy.ask({ test, ticker: trade.ticker, bought: trade.bought });
    this.goTo.emit('build');
  }

  /**
   * A test with no trades: the Build tab marks the block that stopped every
   * stock, among the test's own names (REQ-FLOW-TRACE-3).
   */
  protected findStopper(run: DraftRun<unknown, unknown>): void {
    const test = run.handle()?.jobId;
    if (!test || !this.flowWhy) return;
    this.flowWhy.ask({ test, ticker: null, bought: null });
    this.goTo.emit('build');
  }

  protected noTradesIn(result: BacktestResult): boolean {
    return (result.trade_count ?? 0) === 0;
  }

  /** Queue a backtest with this request (the form's, or a failed run's again). */
  private async sendBacktest(body: DraftBacktestRequest): Promise<void> {
    const run = this.backtest;
    if (run.busy() || !this.canLab()) return;
    run.busy.set(true);
    try {
      if (!(await this.ensureSaved()())) return;
      run.request = body;
      run.rules.set(this.rulesNow());
      const job = await this.studio.startBacktest(this.draft().id, body);
      if (!(await this.follow(run, job))) return;
      this.btDone.update((n) => n + 1);
      this.toasts.success(t('Backtest finished.'));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      run.busy.set(false);
    }
  }

  async runLab(): Promise<void> {
    this.submitted.set(true);
    this.labTried.set(true);
    if (!this.formValid()) this.formFocus.follow(this.host.nativeElement);
    if (!this.formValid() || !this.runTests().length || !this.canLab()) return;
    if (this.hypothesisError()) {
      document.getElementById('t-hypothesis')?.focus();
      return;
    }
    const end = this.labEnd();
    if (this.labWindowError() || this.lockbox.blocks(end, this.lockboxReason())) {
      document.getElementById('t-lockbox-fix')?.focus();
      return;
    }
    const suite = this.suite();
    const reason = this.lockbox.reason(end, this.lockboxReason());
    await this.sendLab({
      ...this.window(),
      end,
      ...(reason ? { open_lockbox_reason: reason } : {}),
      objective: this.objective(),
      ...(suite === 'custom'
        ? { survival_tests: this.runTests().map((t) => t.id) }
        : { preset: suite }),
      ...labCostFields(this.costForm()),
    });
  }

  /** Queue a lab run. The server reads the hypothesis from the saved draft. */
  private async sendLab(body: DraftLabRunRequest): Promise<void> {
    const run = this.labRun;
    if (run.busy() || !this.canLab()) return;
    run.busy.set(true);
    try {
      if (!(await this.ensureSaved()())) return;
      run.request = body;
      run.rules.set(this.rulesNow());
      const id = this.draft().id;
      const job = await this.lockbox.send(body.end, () => this.studio.startLabRun(id, body, true));
      if (await this.follow(run, job)) this.toasts.success(t('Lab run finished.'));
    } catch {
      // Shown already: a lockbox refusal by the window, anything else as a toast.
    } finally {
      run.busy.set(false);
    }
  }

  /** Follow the job to its end; true when it finished and its result is shown. */
  private async follow<T>(run: DraftRun<T, unknown>, job: Job): Promise<boolean> {
    run.handle()?.stop();
    run.result.reset();
    const handle = this.jobs.track(job.id, this.destroyRef);
    run.startedAt.set(job.created_at);
    run.shortHistory.set(shortHistoryOf(job));
    run.handle.set(handle);
    const last = await handle.finished;
    this.ended.update((n) => n + 1);
    if (run.handle() !== handle || last?.status !== 'succeeded') return false;
    const result = await run.result.load(async () => {
      const done = await this.jobsApi.get(job.id);
      return (done.result as T | null) ?? null;
    });
    return result !== null;
  }

  /** Send the request of a failed or cancelled run again, on the rules as they are now. */
  protected retryBacktest(): void {
    if (this.backtest.request) void this.sendBacktest(this.backtest.request);
  }

  protected retryLab(): void {
    const body = this.labRun.request;
    if (body) void this.sendLab({ ...body, hypothesis: undefined });
  }

  /**
   * Show the draft's last runs as the server has them, so a reload or another
   * device reads the same state (REQ-STRAT-STATE-8). A run started here
   * meanwhile wins.
   */
  private async restore(draftId: string): Promise<void> {
    const found = await this.studio.jobs(draftId).catch(() => null);
    if (!found || this.draftId() !== draftId) return;
    if (found.backtest?.quick) {
      this.quickInfo.set(found.backtest.quick);
      void this.resume(this.quick, found.backtest);
    } else {
      void this.resume(this.backtest, found.backtest);
    }
    void this.resume(this.labRun, found.lab_run);
  }

  private async resume<T, B>(
    run: DraftRun<T, B>,
    found:
      { job: Job; request: Record<string, unknown>; rules_changed?: boolean } | null | undefined,
  ): Promise<void> {
    if (!found || run.busy() || run.handle()) return;
    run.request = found.request as B;
    // Never equal to the rules on the page: it ran on older ones.
    run.rules.set(found.rules_changed ? '' : this.rulesNow());
    run.busy.set(!isTerminal(found.job.status));
    try {
      await this.follow(run, found.job);
    } finally {
      run.busy.set(false);
    }
  }

  protected isOld(run: DraftRun<unknown, unknown>): boolean {
    const ran = run.rules();
    return ran !== null && ran !== this.rulesNow();
  }

  /** Do the next step a result asks for, or bring the trader to where it is done. */
  protected act(code: FlowNext['code']): void {
    switch (code) {
      case 'loosen':
      case 'change_one':
        return this.goTo.emit('build');
      case 'trial':
        return this.goTo.emit('ship');
      case 'longer':
        return this.focus('t-start');
      case 'prices':
        return this.focus('t-tickers');
      case 'costs_on':
        this.patchCost({ cost: 'configured' });
        return this.focus('t-run-backtest');
      case 'write_why':
        return this.focus('t-hypothesis');
      case 'lab':
        return this.focus('t-run-lab');
      case 'new_idea':
        void this.router.navigate(['/studio']);
        return;
      case 'follow': {
        const id = this.draft().registered_strategy_id;
        if (id) void this.router.navigate(['/strategies', id], { fragment: 'follow-title' });
      }
    }
  }

  /** What the final check still waits for, one tap away. */
  protected towards(step: FinalCheckStep): void {
    switch (step) {
      case 'unfinished':
        return this.goTo.emit('build');
      case 'hypothesis':
        return this.focus('t-hypothesis');
      case 'lab_run':
        this.setSuite('standard');
        return this.focus('t-run-lab');
    }
  }

  private focus(id: string): void {
    const el = this.host.nativeElement.querySelector<HTMLElement>(`#${id}, #${id}-input`);
    // A closed fold cannot take the focus: open it in the page first.
    const fold = el?.closest('details.others');
    if (fold instanceof HTMLDetailsElement) fold.open = true;
    this.moreOpen.update((open) => open || !!fold);
    el?.scrollIntoView?.({ block: 'center' });
    el?.focus({ preventScroll: true });
  }

  async cancel(handle: JobHandle | null): Promise<void> {
    if (!handle) return;
    try {
      await this.jobsApi.cancel(handle.jobId);
      this.toasts.info(t('Cancel requested.'));
    } catch {
      // Toasted by the interceptor (e.g. a running backtest cannot be cancelled).
    }
  }
}
