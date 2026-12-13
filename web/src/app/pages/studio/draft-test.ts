import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  inject,
  input,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';

import { JobsApiService } from '../../api/jobs-api.service';
import { LabService } from '../../api/lab.service';
import type {
  BacktestResult,
  Draft,
  DraftBacktestRequest,
  DraftLabRunRequest,
  LabRunView,
} from '../../api/models';
import { StudioService } from '../../api/studio.service';
import { SessionService } from '../../core/auth/session.service';
import { formatPercent } from '../../core/format/format';
import { errorMessage } from '../../core/http/api-error';
import { type JobHandle, JobsService } from '../../core/jobs/jobs.service';
import { ToastService } from '../../core/notify/toast.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { BacktestResultView } from '../../shared/lab-results/backtest-result';
import { LabRunResultView } from '../../shared/lab-results/lab-run-result';
import { HelpTip } from '../../shared/ui/help-tip';
import { JobFailure } from '../../shared/ui/job-failure';
import { PermissionNote } from '../../shared/ui/permission-note';
import { StatusPill } from '../../shared/ui/status-pill';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import { CostField } from '../lab/cost-field';
import { labWindow } from '../lab/lockbox';
import { LockboxNote } from '../lab/lockbox-note';
import { LabLockboxState } from '../lab/lockbox-state.service';
import {
  type CostForm,
  PICKABLE_TESTS,
  SUITES,
  SURVIVAL_TESTS,
  type SuiteChoice,
  type SurvivalTestName,
  costErrors,
  costFields,
  defaultWindow,
  parseTickers,
  suiteTests,
  withUnresolved,
  suitesFromPresets,
} from '../lab/lab-requests';
import { DraftCompare } from './draft-compare';
import { INTERVALS, intervalWord } from './rule-spec';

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

/**
 * Test a draft: a backtest (equity, drawdown, metrics) and a lab run
 * (survival verdicts), each a background job followed live. Unsaved builder
 * changes are saved first through `ensureSaved`.
 */
@Component({
  selector: 'app-draft-test',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BacktestResultView,
    LabRunResultView,
    StatusPill,
    PermissionNote,
    CostField,
    HelpTip,
    JobFailure,
    TickerInput,
    LockboxNote,
    DraftCompare,
    TranslatePipe,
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
  protected readonly lockbox = inject(LabLockboxState);

  /** Backtests and lab runs need `lab.run`. */
  protected readonly canLab = computed(() => this.session.can('lab.run'));

  readonly draft = input.required<Draft>();
  /** Interval and allow-list of the spec being edited (defaults for the form). */
  readonly specInterval = input('1d');
  readonly specTickers = input<readonly string[] | null>(null);
  readonly assetClass = input('equity');
  /** Saves pending edits; resolves false when the draft could not be saved. */
  readonly ensureSaved = input<() => Promise<boolean>>(() => Promise.resolve(true));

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
   * One window for both. A backtest reads up to today. A lab run never
   * reads the lockbox (REQ-LAB-DATA-12), so it ends the day before it
   * (`labEnd`) unless an admin opens it with a reason. The window starts two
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
  protected readonly rebalanceEvery = signal(1);
  /** Realistic by default: the costs the admin configured (P18), as in the Lab. */
  protected readonly costForm = signal<CostForm>({
    cost: 'configured',
    slippageBps: 5,
    feePerTrade: 0,
  });
  protected readonly suite = signal<SuiteChoice>('quick');
  /** The tests ticked for a custom suite. */
  protected readonly tests = signal<SurvivalTestName[]>(['oos', 'period_stability']);
  protected readonly objective = signal<'sharpe' | 'cagr' | 'final_return'>('sharpe');
  protected readonly submitted = signal(false);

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
  protected readonly tickersError = computed(
    () =>
      withUnresolved(
        this.tickers().length ? {} : { tickers: t('Enter at least one ticker.') },
        this.unresolved(),
      )['tickers'] ?? null,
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
  /** The lab run's last day: the window's end, else the day before the lockbox. */
  protected readonly labEnd = computed(() => {
    const end = this.end();
    const safe = this.lockbox.safeEnd();
    const opened = this.lockbox.isAdmin() && !!this.lockboxReason().trim();
    return !opened && safe && end > safe ? safe : end;
  });
  /** The lab run ends before the window starts: the whole window sits in the lockbox. */
  protected readonly labWindowError = computed(() =>
    !this.windowError() && this.start() >= this.labEnd()
      ? t('Lab runs end on {date}, the day before the lockbox. Start the window before it.', {
          date: this.labEnd(),
        })
      : null,
  );
  /** Said in the setup when the lab run does not read the window as typed. */
  protected readonly lockboxShown = computed(
    () => this.lockbox.reaches(this.end()) || this.lockbox.reaches(this.labEnd()),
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

  /** Two years that end the day before the lockbox, for a window that sits inside it. */
  protected useLabWindow(): void {
    const w = labWindow(this.lockbox.start());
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

  protected jobText(h: JobHandle): string {
    const msg = h.message();
    switch (h.status()) {
      case 'running':
        return msg || t('Running…');
      case 'succeeded':
        return t('Finished.');
      case 'failed':
        return h.error() ? t('Failed.') : msg || t('Failed.');
      case 'cancelled':
        return t('Cancelled.');
      default:
        return t('Waiting for a worker…');
    }
  }

  // ---- backtest --------------------------------------------------------------
  protected readonly btRun = signal<JobHandle | null>(null);
  protected readonly btResult = signal<BacktestResult | null>(null);
  protected readonly btBusy = signal(false);
  /** Counts finished backtests, so the compare section loads the new one. */
  protected readonly btDone = signal(0);

  // ---- lab run ---------------------------------------------------------------
  protected readonly labRun = signal<JobHandle | null>(null);
  protected readonly labResult = signal<LabRunView | null>(null);
  protected readonly labBusy = signal(false);

  protected readonly percent = formatPercent;

  protected isRunning(h: JobHandle | null): boolean {
    return !!h && !h.done();
  }

  protected toggleTest(id: SurvivalTestName, on: boolean): void {
    this.tests.update((t) => (on ? [...t.filter((x) => x !== id), id] : t.filter((x) => x !== id)));
  }

  protected numberValue(raw: string, fallback: number): number {
    const n = Number(raw);
    return raw.trim() !== '' && Number.isFinite(n) ? n : fallback;
  }

  private window() {
    return {
      universe: this.tickers(),
      start: this.start(),
      end: this.end(),
      interval: this.interval(),
    };
  }

  async runBacktest(): Promise<void> {
    this.submitted.set(true);
    if (!this.formValid() || this.btBusy() || !this.canLab()) return;
    this.btBusy.set(true);
    try {
      if (!(await this.ensureSaved()())) return;
      const body: DraftBacktestRequest = {
        ...this.window(),
        initial_cash: this.initialCash(),
        rebalance_every_bars: this.rebalanceEvery(),
        ...costFields(this.costForm()),
      };
      this.btResult.set(null);
      this.btRun()?.stop();
      const job = await this.studio.startBacktest(this.draft().id, body);
      const handle = this.jobs.track(job.id, this.destroyRef);
      this.btRun.set(handle);
      const last = await handle.finished;
      if (last?.status === 'succeeded') {
        // A failed read is not toasted by the interceptor (it is a GET): say so here.
        const done = await this.jobsApi.get(job.id).catch((err: unknown) => {
          this.toasts.error(errorMessage(err), t('Could not load the result'));
          return null;
        });
        if (!done) return;
        this.btResult.set((done.result as BacktestResult | null) ?? null);
        this.btDone.update((n) => n + 1);
        this.toasts.success(t('Backtest finished.'));
      }
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.btBusy.set(false);
    }
  }

  async runLab(): Promise<void> {
    this.submitted.set(true);
    if (!this.formValid() || this.labBusy() || !this.runTests().length || !this.canLab()) return;
    const end = this.labEnd();
    if (this.labWindowError() || this.lockbox.blocks(end, this.lockboxReason())) {
      document.getElementById('t-lockbox-fix')?.focus();
      return;
    }
    this.labBusy.set(true);
    try {
      if (!(await this.ensureSaved()())) return;
      const suite = this.suite();
      const cost = this.costForm().cost;
      const reason = this.lockbox.reason(end, this.lockboxReason());
      const body: DraftLabRunRequest = {
        ...this.window(),
        end,
        ...(reason ? { open_lockbox_reason: reason } : {}),
        objective: this.objective(),
        ...(suite === 'custom'
          ? { survival_tests: this.runTests().map((t) => t.id) }
          : { preset: suite }),
        ...(cost === 'zero' || cost === 'realistic' ? { cost_model: cost } : {}),
      };
      this.labResult.set(null);
      this.labRun()?.stop();
      const id = this.draft().id;
      const job = await this.lockbox.send(end, () => this.studio.startLabRun(id, body, true));
      const handle = this.jobs.track(job.id, this.destroyRef);
      this.labRun.set(handle);
      const last = await handle.finished;
      if (last?.status === 'succeeded') {
        // A failed read is not toasted by the interceptor (it is a GET): say so here.
        const done = await this.jobsApi.get(job.id).catch((err: unknown) => {
          this.toasts.error(errorMessage(err), t('Could not load the result'));
          return null;
        });
        if (!done) return;
        this.labResult.set((done.result as LabRunView | null) ?? null);
        this.toasts.success(t('Lab run finished.'));
      }
    } catch {
      // Shown already: a lockbox refusal by the window, anything else as a toast.
    } finally {
      this.labBusy.set(false);
    }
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
