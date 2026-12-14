import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
  untracked,
} from '@angular/core';

import { ModelVersionsService, type RetrainResultView } from '../../api/model-versions.service';
import { JobsApiService } from '../../api/jobs-api.service';
import type { Job } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { type JobHandle, JobsService, isTerminal } from '../../core/jobs/jobs.service';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { trainWindow } from '../model-versions';
import { strategyDisplayName } from '../strategy-names';
import { JobProgress, JobResult } from './job-progress';
import { PermissionNote } from './permission-note';
import { StatusPill } from './status-pill';

let nextId = 0;

/** "2 new candidates, 1 skipped." */
export function retrainSummary(r: RetrainResultView): string {
  const parts: string[] = [];
  if (r.candidates) {
    parts.push(
      r.candidates === 1 ? t('1 new candidate') : t('{n} new candidates', { n: r.candidates }),
    );
  }
  if (r.failed) parts.push(t('{n} failed', { n: r.failed }));
  if (r.skipped) parts.push(t('{n} skipped', { n: r.skipped }));
  return parts.length ? `${parts.join(', ')}.` : t('No strategy needed a new fit.');
}

/**
 * Start a retrain and follow it (roadmap 22.6). Each new fit becomes a
 * candidate that runs as a model book; nothing trades until a swap. With
 * `strategyId` it refits that strategy only, otherwise every strategy that
 * learns from data. `finished` fires once the job has ended.
 *
 *   <app-retrain-job [strategyId]="id" (finished)="versions.reload()" />
 */
@Component({
  selector: 'app-retrain-job',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [JobProgress, PermissionNote, StatusPill, TranslatePipe],
  template: `
    <form class="retrain" (submit)="$event.preventDefault(); start()">
      <button
        type="submit"
        class="btn"
        [disabled]="!canRun() || running()"
        [attr.aria-busy]="running()"
      >
        {{ running() ? ('Retraining…' | t) : (label() | t) }}
      </button>
      <!-- The one option folds away beside the button (F139). -->
      <details class="options" [open]="force()">
        <summary class="text-link">
          <span class="disclosure-chev" aria-hidden="true"></span>{{ 'Options' | t }}
        </summary>
        <div class="check-line">
          <input
            type="checkbox"
            [id]="id + '-force'"
            [checked]="force()"
            (change)="force.set($any($event.target).checked)"
          />
          <label [for]="id + '-force'">{{
            'Refit even when fitted in the last few days' | t
          }}</label>
        </div>
      </details>
    </form>
    @if (!canRun()) {
      <app-permission-note permission="lab.run" />
    }
    @if (run(); as h) {
      <app-job-progress [label]="'Retrain' | t" [handle]="h" [result]="result">
        <button jobActions type="button" class="btn btn-tertiary" (click)="cancel(h)">
          {{ 'Cancel' | t }}
        </button>
        @if (canRetry()) {
          <button type="button" class="btn" (click)="start()">{{ 'Try again' | t }}</button>
        }
      </app-job-progress>
    }
    @if (result.value(); as r) {
      <div class="outcome" role="status">
        <p>{{ summary(r) }}</p>
        @if (r.outcomes.length) {
          <ul class="outcomes" [attr.aria-label]="'What each strategy got' | t">
            @for (o of r.outcomes; track o.strategy_id) {
              <li>
                <span class="who">{{ name(o.strategy_id) }}</span>
                <app-status-pill
                  [status]="o.status"
                  [label]="outcomeLabel(o.status, o.version)"
                  [tone]="o.status === 'candidate' ? 'info' : null"
                  [form]="o.status === 'candidate' ? 'receipt' : null"
                />
                @if (o.status === 'candidate') {
                  <span class="muted">{{ 'Trained on {window}' | t: { window: window(o) } }}</span>
                } @else if (o.detail) {
                  <span class="muted">{{ o.detail | t }}</span>
                }
              </li>
            }
          </ul>
        }
      </div>
    }
  `,
  styles: `
    :host {
      display: grid;
      gap: var(--space-3);
      min-width: 0;
    }
    .retrain {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-4);
    }
    .options summary {
      display: inline-flex;
      align-items: center;
      gap: var(--space-1);
      min-height: var(--touch-min);
      cursor: pointer;
    }
    .check-line {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      min-height: var(--touch-min);
    }
    .check-line input {
      width: 1.25rem;
      height: 1.25rem;
      flex: none;
    }
    .retrain .btn {
      min-height: var(--touch-min);
    }
    .outcomes {
      display: grid;
      gap: var(--space-2);
      margin: var(--space-2) 0 0;
      padding: 0;
      list-style: none;
    }
    .outcomes li {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-1) var(--space-3);
      overflow-wrap: anywhere;
    }
    .who {
      font-weight: var(--weight-medium);
    }
    .muted {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
  `,
})
export class RetrainJob {
  private readonly api = inject(ModelVersionsService);
  private readonly jobs = inject(JobsService);
  private readonly jobsApi = inject(JobsApiService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);
  private readonly destroyRef = inject(DestroyRef);

  /** Refit only this strategy; every retrainable strategy when unset. */
  readonly strategyId = input<string | null>(null);
  readonly label = input(msg('Retrain now'));
  readonly finished = output<RetrainResultView | null>();

  protected readonly id = `retrain-${nextId++}`;
  protected readonly force = signal(false);
  protected readonly run = signal<JobHandle | null>(null);
  protected readonly running = signal(false);
  protected readonly result = new JobResult<RetrainResultView>();
  protected readonly canRun = computed(() => this.session.can('lab.run'));

  /** It failed, was cancelled or got lost: offer to start it again. */
  protected readonly canRetry = computed(() => {
    const h = this.run();
    return !!h && this.canRun() && !this.running() && h.done() && h.status() !== 'succeeded';
  });

  constructor() {
    // The last retrain shows again after a reload or on another device
    // (REQ-STRAT-STATE-8).
    effect(() => {
      const id = this.strategyId();
      if (this.canRun()) untracked(() => void this.restore(id));
    });
  }

  protected readonly summary = retrainSummary;
  protected readonly name = (id: string) => strategyDisplayName(id);
  protected readonly window = trainWindow;

  protected outcomeLabel(status: string, version: number | null): string {
    if (status === 'candidate') {
      return version ? t('Candidate v{version}', { version }) : t('Candidate');
    }
    if (status === 'skipped') return t('Skipped');
    if (status === 'failed') return t('Fit failed');
    return status;
  }

  async start(): Promise<void> {
    if (this.running() || !this.canRun()) return;
    this.running.set(true);
    this.result.reset();
    const id = this.strategyId();
    try {
      const job = await this.api.retrain({
        strategy_ids: id ? [id] : null,
        force: this.force(),
      });
      await this.follow(job, true);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.running.set(false);
    }
  }

  /** Follow the job to its end. `live`: it ran on this page, so say how it ended. */
  private async follow(job: Job, live: boolean): Promise<void> {
    this.run()?.stop();
    const handle = this.jobs.track(job.id, this.destroyRef);
    this.run.set(handle);
    const last = await handle.finished;
    if (this.run() !== handle) return;
    let view: RetrainResultView | null = null;
    if (last?.status === 'succeeded') {
      view = await this.result.load(() => this.api.retrainResult(job.id));
      if (view && live) this.toasts.success(`${t('Retrain finished.')} ${retrainSummary(view)}`);
    }
    if (live) this.finished.emit(view);
  }

  private async restore(strategyId: string | null): Promise<void> {
    const page = await this.jobsApi
      .list({ kind: 'model_retrain', limit: 50 }, true)
      .catch(() => null);
    if (!page || this.running() || this.run() || this.strategyId() !== strategyId) return;
    const job = page.items.find((j) => {
      const ids = (j.params['strategy_ids'] as string[] | null | undefined) ?? null;
      return strategyId ? !!ids?.includes(strategyId) : !ids;
    });
    if (!job) return;
    const active = !isTerminal(job.status);
    this.running.set(active);
    try {
      await this.follow(job, active);
    } finally {
      if (active) this.running.set(false);
    }
  }

  protected async cancel(handle: JobHandle): Promise<void> {
    try {
      await this.jobsApi.cancel(handle.jobId);
      this.toasts.info(t('Cancel requested.'));
    } catch {
      // The error interceptor already showed the API's message.
    }
  }
}
