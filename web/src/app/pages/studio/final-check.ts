import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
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

import { JobsApiService } from '../../api/jobs-api.service';
import type { Job, LockboxCheckView, LockboxStretch } from '../../api/models';
import { StudioService } from '../../api/studio.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { type JobHandle, JobsService } from '../../core/jobs/jobs.service';
import { pctOrNa } from '../../shared/lab-results/result-figures';
import { BusyButton } from '../../shared/ui/busy-button';
import { keepLatest } from '../../shared/ui/data-table/keep-latest';
import { JobProgress } from '../../shared/ui/job-progress';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { say } from './flow/flow-model';

/** What it can wait for that the page itself can bring a person to. */
export type FinalCheckStep = 'unfinished' | 'hypothesis' | 'lab_run';
const STEPS: readonly string[] = ['unfinished', 'hypothesis', 'lab_run'];
/** The shortest reason the server takes. */
const MIN_REASON = 3;

/**
 * The final check (REQ-FLOW-HONEST-8, -9): the strategy's history as one
 * tape, the practice years open and the last months sealed. Opening the
 * seal happens once. The answer comes first in words, and the figures stand
 * under the stretch of tape they come from.
 */
@Component({
  selector: 'app-final-check',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, ErrorState, JobProgress, LoadingState, TranslatePipe],
  templateUrl: './final-check.html',
  styleUrl: './final-check.scss',
})
export class FinalCheck {
  private readonly studio = inject(StudioService);
  private readonly jobs = inject(JobsService);
  private readonly jobsApi = inject(JobsApiService);
  private readonly confirm = inject(ConfirmService);
  private readonly destroyRef = inject(DestroyRef);

  readonly draftId = input.required<string>();
  /** Changes when the answer may be another one: a saved edit, a finished run. */
  readonly stamp = input<unknown>(null);
  readonly ensureSaved = input<() => Promise<boolean>>(() => Promise.resolve(true));
  /** Something it waits for that is done elsewhere on the page. */
  readonly goTo = output<FinalCheckStep>();
  /** The check ended, so counts and marks elsewhere are read again. */
  readonly answered = output<void>();

  private readonly read = resource({
    params: () => ({ id: this.draftId(), stamp: this.stamp() }),
    loader: ({ params }) => this.studio.lockbox(params.id),
  });
  private readonly latest = keepLatest(this.read, this.draftId);
  protected readonly view = linkedSignal<LockboxCheckView | null>(() => this.latest() ?? null);
  protected readonly error = this.read.error;

  protected readonly say = say;
  protected readonly reason = linkedSignal({ source: this.draftId, computation: () => '' });
  protected readonly asked = signal(false);
  protected readonly busy = signal(false);
  protected readonly handle = signal<JobHandle | null>(null);
  /** The seal broke while this page was open: only then does it move. */
  protected readonly justOpened = signal(false);

  /** A server that keeps nothing back has no final check to show. */
  protected readonly off = computed(() => !!this.view()?.waits_for.some((w) => w.code === 'off'));
  protected readonly result = computed(() => this.view()?.opened?.result ?? null);
  protected readonly running = computed(() => this.view()?.opened?.status === 'open');
  /** What is missing, without "it is running" and "it is done", which show on their own. */
  protected readonly missing = computed(() =>
    (this.view()?.waits_for ?? []).filter((w) => !['running', 'done'].includes(w.code)),
  );
  /** Opened before by a copy or an older version that keeps no answer here. */
  protected readonly gone = computed(() => {
    const done = this.view()?.waits_for.find((w) => w.code === 'done');
    return done && !this.result() ? done.text : null;
  });
  protected readonly shortReason = computed(() => this.reason().trim().length < MIN_REASON);
  /** Versions saved after the one that was checked. */
  protected readonly newer = computed(() => {
    const v = this.view();
    const checked = v?.opened;
    return checked?.status === 'answered' && (v?.revision ?? 0) > checked.revision
      ? checked.revision
      : null;
  });

  constructor() {
    // A check started on another page or before a reload is followed here too.
    effect(() => {
      const opened = this.view()?.opened;
      const id = opened?.status === 'open' ? opened.job_id : null;
      if (id && untracked(this.handle)?.jobId !== id) untracked(() => void this.follow(id));
    });
    effect(() => {
      this.draftId();
      untracked(() => {
        this.handle()?.stop();
        this.handle.set(null);
        this.justOpened.set(false);
        this.asked.set(false);
      });
    });
  }

  protected leads(code: string): code is FinalCheckStep {
    return STEPS.includes(code);
  }

  protected lead(code: string): string {
    switch (code) {
      case 'unfinished':
        return t('Finish the steps');
      case 'hypothesis':
        return t('Write it down');
      default:
        return t('Set up the lab run');
    }
  }

  protected figures(s: LockboxStretch): { label: string; value: string }[] {
    return [
      { label: t('Made'), value: pctOrNa(s.made, true) },
      { label: t('Worst drop'), value: pctOrNa(s.worst_drop, true) },
      { label: t('Trades'), value: String(s.n_trades) },
    ];
  }

  protected retry(): void {
    this.read.reload();
  }

  protected async open(): Promise<void> {
    this.asked.set(true);
    if (this.busy() || this.shortReason()) return;
    this.busy.set(true);
    try {
      if (!(await this.ensureSaved()())) return;
      const now = await this.studio.lockbox(this.draftId());
      this.view.set(now);
      if (!now.can_open || now.revision === null) return;
      const ok = await this.confirm.confirm({
        title: t('Open the months kept back?'),
        message: t(
          'This runs version {n} once over the practice years and the months from {from} to {to}. There is no second time, also not for a copy or a changed version.',
          { n: now.revision, from: now.window_start ?? '', to: now.window_end ?? '' },
        ),
        points: [say(now.times_text), ...now.unclean.map(say)],
        confirmLabel: t('Open them once'),
      });
      if (!ok) return;
      const job: Job = await this.studio.openLockbox(this.draftId(), {
        revision: now.revision,
        reason: this.reason().trim(),
      });
      await this.follow(job.id);
    } catch {
      // Toasted by the interceptor with the server's words.
      this.read.reload();
    } finally {
      this.busy.set(false);
    }
  }

  protected async cancel(): Promise<void> {
    const h = this.handle();
    if (!h) return;
    await this.jobsApi.cancel(h.jobId).catch(() => undefined);
  }

  private async follow(jobId: string): Promise<void> {
    this.handle()?.stop();
    const handle = this.jobs.track(jobId, this.destroyRef);
    this.handle.set(handle);
    const last = await handle.finished;
    if (this.handle() !== handle) return;
    if (last?.status === 'succeeded') {
      this.justOpened.set(true);
      this.handle.set(null);
    }
    this.read.reload();
    this.answered.emit();
  }
}
