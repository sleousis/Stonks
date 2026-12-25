import { DestroyRef, Injectable, computed, inject, signal } from '@angular/core';

import type { MarketSessionsView, MissedRunView, ScheduledJobView } from '../../api/models';
import { ScheduleService } from '../../api/schedule.service';
import { ServerClockService } from '../http/server-clock';
import { nextTradingRun } from './job-labels';

/** How long after a trading run's start `runsPassed` ticks (the run needs a moment). */
export const RUN_PASSED_GRACE_MS = 5_000;
/** setTimeout's ceiling; a run further out is armed again on a later read. */
const MAX_TIMER_MS = 2 ** 31 - 1;

/**
 * The trading day as the app last read it from `GET /api/schedule`: the
 * scheduled jobs (with their next run) and the market sessions. The
 * session strip loads and polls it; Today reads the next run from here, so
 * the schedule is asked for once.
 *
 * `runsPassed` counts the trading runs whose start time went by while the
 * app was open. A page puts it in its resource params (or `autoRefresh`
 * triggers) to reload once a run has happened:
 *
 *   autoRefresh(() => [this.ticks], { triggers: [inject(TradingDayService).runsPassed] });
 */
@Injectable({ providedIn: 'root' })
export class TradingDayService {
  private readonly schedule = inject(ScheduleService);
  /** The run's time is the server's: wake on its clock (REQ-UX-RESIL-10). */
  private readonly clock = inject(ServerClockService);

  private readonly jobsSignal = signal<readonly ScheduledJobView[]>([]);
  private readonly marketSignal = signal<MarketSessionsView | null>(null);
  /** `running` from the last read; null until read or when the server leaves it out. */
  private readonly runningSignal = signal<boolean | null>(null);
  private readonly missedSignal = signal<MissedRunView | null>(null);
  private readonly loadedSignal = signal(false);
  private readonly settledSignal = signal(false);
  private readonly passed = signal(0);
  private timer: ReturnType<typeof setTimeout> | null = null;

  readonly jobs = this.jobsSignal.asReadonly();
  readonly market = this.marketSignal.asReadonly();
  /** The newest trading run not finished 15 minutes after it was due (REQ-PORT-TICK-19). */
  readonly missedRun = this.missedSignal.asReadonly();
  /** True once a read succeeded: an empty `jobs` then means nothing is scheduled. */
  readonly loaded = this.loadedSignal.asReadonly();
  /** True once the first read finished, well or not: a page stops waiting for it. */
  readonly settled = this.settledSignal.asReadonly();
  /** Goes up by one each time a scheduled trading run's start time passes. */
  readonly runsPassed = this.passed.asReadonly();
  /** A trading run is scheduled at all (any time ahead). */
  readonly hasTradingRun = computed(() => this.jobsSignal().some((j) => j.action === 'tick'));
  /**
   * A trading run is scheduled but no scheduler is alive (no fresh heartbeat
   * and no scheduled run under way), so no run will fire (F5). The rail
   * shows this instead of a countdown it cannot keep.
   */
  readonly schedulerStopped = computed(
    () => this.loadedSignal() && this.runningSignal() === false && this.hasTradingRun(),
  );

  constructor() {
    inject(DestroyRef).onDestroy(() => this.disarm());
  }

  /** Read quietly (no error toast). Keeps the last read when it fails. */
  async load(): Promise<void> {
    try {
      const view = await this.schedule.overview({ limit: 1 }, true);
      this.jobsSignal.set(view.jobs);
      this.marketSignal.set(view.market ?? null);
      this.runningSignal.set(typeof view.running === 'boolean' ? view.running : null);
      this.missedSignal.set(view.missed_trading_run ?? null);
      this.loadedSignal.set(true);
      this.arm();
    } catch {
      // No scheduler or signed out: nothing to show.
    } finally {
      this.settledSignal.set(true);
    }
  }

  /** Wake up just after the next trading run starts, count it and read again. */
  private arm(): void {
    this.disarm();
    const now = this.clock.now();
    const run = nextTradingRun(this.jobsSignal(), now);
    const at = run?.next_run_at ? Date.parse(run.next_run_at) : NaN;
    // A run already under way was counted when its time came (or the app opened after it).
    if (!Number.isFinite(at) || at <= now) return;
    const delay = at - now + RUN_PASSED_GRACE_MS;
    if (delay > MAX_TIMER_MS) return;
    this.timer = setTimeout(() => {
      this.timer = null;
      this.passed.update((n) => n + 1);
      void this.load();
    }, delay);
  }

  private disarm(): void {
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
  }
}
