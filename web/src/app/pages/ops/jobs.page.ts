import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  input,
  resource,
  signal,
  untracked,
} from '@angular/core';

import { JobsApiService } from '../../api/jobs-api.service';
import { type Job, jobBroke } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatAgo } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { type JobHandle, JobsService, isTerminal } from '../../core/jobs/jobs.service';
import {
  type ProgressFields,
  type ProgressStep,
  ms,
  progressFields,
} from '../../core/jobs/progress';
import { ToastService } from '../../core/notify/toast.service';
import { UpdatedAgo, autoRefresh } from '../../shared/auto-refresh';
import { keeping } from '../../shared/keep-resource';
import { RefreshNote } from '../../shared/ui/refresh-note';
import {
  cancelLabel,
  jobKindLabel,
  overallEtaText,
  percentText,
  queuedText,
  serverStalledText,
  stepLine,
} from '../../shared/progress-words';
import { LiveProgress } from '../../shared/ui/live-progress';
import { AssistantOrigin, assistantOrigins } from '../../shared/ui/assistant-origin';
import { PageHeader } from '../../shared/ui/page-header';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { PermissionNote } from '../../shared/ui/permission-note';

/** Finished jobs shown under the running ones. */
const RECENT = 20;
/** While anything runs, read the list this often. */
const LIVE_MS = 2000;

/** One compact row: what the list says about a job. */
interface Row {
  job: Job;
  label: string;
  active: boolean;
  fraction: number;
  line: string | null;
  eta: string | null;
  when: string;
  /** The server marks the job stalled (P49). */
  stalled: boolean;
}

/**
 * System > Jobs: every background job, running ones first, then the last
 * ones that finished. Each row is compact (status, a thin bar, percent,
 * what it is doing now, time left) and opens in place to the full live
 * progress. Admins see everyone's jobs; others see their own (the API
 * decides).
 */
@Component({
  selector: 'app-jobs-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    RefreshNote,
    AssistantOrigin,
    PermissionNote,
    PageHeader,
    UpdatedAgo,
    LiveProgress,
    StatusPill,
    EmptyState,
    ErrorState,
    LoadingState,
    TranslatePipe,
  ],
  template: `
    <app-page-header [title]="'Jobs' | t" [description]="standfirst()">
      <app-updated-ago [at]="auto.updatedAt()" />
    </app-page-header>
    @if (auto.stale()) {
      <app-refresh-note [at]="auto.updatedAt()" (retry)="auto.refresh()" />
    }

    @if (jobs.error() && !jobs.hasValue()) {
      <app-error-state
        [title]="'Could not load the jobs' | t"
        [error]="jobs.error()"
        (retry)="reload()"
      />
    } @else if (!jobs.hasValue()) {
      <app-loading-state [label]="'Loading the jobs' | t" [rows]="4" />
    } @else if (!rows().length) {
      <app-empty-state
        [title]="'No jobs yet' | t"
        [message]="
          'Lab runs, data updates, backups and trading runs show here while they run, and for a while after.'
            | t
        "
      />
    } @else {
      @for (group of groups(); track group.key) {
        @if (group.rows.length) {
          <section class="page-section" [attr.aria-labelledby]="'jobs-' + group.key">
            <div class="section-head">
              <h2 [id]="'jobs-' + group.key">{{ group.title | t }}</h2>
              <span class="count num">{{ group.rows.length }}</span>
            </div>
            <ul class="rows" [attr.data-group]="group.key">
              @for (row of group.rows; track row.job.id) {
                @let open = openId() === row.job.id;
                <li class="job-row" [class.is-open]="open">
                  <button
                    type="button"
                    class="row-toggle"
                    [attr.aria-expanded]="open"
                    [attr.aria-controls]="'job-detail-' + row.job.id"
                    (click)="toggle(row.job)"
                  >
                    <span class="row-head">
                      <app-status-pill [status]="row.job.status" />
                      <span class="row-label">{{ row.label }}</span>
                      <span class="row-when muted num-text">{{ row.when }}</span>
                      @if (row.active && row.job.status === 'running') {
                        <span class="row-pct num">{{
                          '{pct} overall' | t: { pct: pct(row.fraction) }
                        }}</span>
                      }
                      @if (row.stalled) {
                        <span class="row-stalled" data-tag="stalled">{{ 'Stalled' | t }}</span>
                      }
                    </span>
                    @if (row.active && row.job.status === 'running') {
                      <span class="row-track" aria-hidden="true">
                        <span
                          class="row-fill"
                          [style.transform]="'scaleX(' + row.fraction + ')'"
                        ></span>
                      </span>
                    }
                    @if (row.line || row.eta) {
                      <span class="row-line">
                        @if (row.line) {
                          <span class="row-step">{{ row.line | t }}</span>
                        }
                        @if (row.eta) {
                          <span class="row-eta num-text">{{ row.eta }}</span>
                        }
                      </span>
                    }
                  </button>
                  @if (open) {
                    <div class="row-detail" [id]="'job-detail-' + row.job.id">
                      <app-assistant-origin [origin]="origins().get(row.job.id)" />
                      @if (handle(); as h) {
                        <app-live-progress [handle]="h" [label]="row.label">
                          @if (canCancel()) {
                            <button
                              jobActions
                              type="button"
                              class="btn btn-danger btn-compact"
                              [disabled]="cancelling() === row.job.id"
                              [attr.aria-busy]="cancelling() === row.job.id"
                              (click)="cancel(row.job)"
                            >
                              {{
                                cancelling() === row.job.id
                                  ? ('Cancelling…' | t)
                                  : cancelText(row.job)
                              }}
                            </button>
                          } @else {
                            <app-permission-note
                              jobActions
                              permission="lab.run"
                              [action]="cancelAction"
                            />
                          }
                        </app-live-progress>
                      }
                    </div>
                  }
                </li>
              }
            </ul>
          </section>
        }
      }
    }
  `,
  styles: `
    :host {
      display: block;
    }
    .count {
      color: var(--muted);
    }
    .rows {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .job-row + .job-row {
      border-top: 1px solid var(--rule);
    }
    .row-toggle {
      display: grid;
      gap: var(--space-1);
      width: 100%;
      min-height: 52px;
      padding: var(--space-3) 0;
      border: 0;
      background: none;
      color: inherit;
      font: inherit;
      text-align: left;
      cursor: pointer;
    }
    .row-toggle:hover .row-label {
      color: var(--accent);
    }
    .row-head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-1) var(--space-3);
    }
    .row-label {
      font-size: var(--text-md);
      font-weight: var(--weight-semibold);
      color: var(--ink);
      transition: color var(--dur-fast) var(--ease-out);
    }
    .row-when {
      font-size: var(--text-xs);
    }
    .row-pct {
      margin-left: auto;
      font-size: var(--text-md);
      color: var(--ink);
    }
    .row-stalled {
      padding: 0 var(--space-2);
      border: 1px solid color-mix(in srgb, var(--warn) 45%, transparent);
      border-radius: var(--r-sheet);
      background: var(--warn-soft);
      color: var(--ink);
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
    }
    .row-track {
      position: relative;
      display: block;
      height: 3px;
      overflow: hidden;
      border-radius: var(--radius-pill);
      background: var(--rule);
    }
    .row-fill {
      position: absolute;
      inset: 0;
      background: var(--accent);
      transform-origin: left center;
      transition: transform var(--dur-page) var(--ease-out);
    }
    .row-line {
      display: flex;
      flex-wrap: wrap;
      gap: 0 var(--space-3);
      font-size: var(--text-sm);
      color: var(--ink-2);
    }
    .row-step {
      min-width: 0;
      overflow-wrap: anywhere;
    }
    .row-eta {
      margin-left: auto;
      color: var(--muted);
      white-space: nowrap;
    }
    .row-detail {
      padding: 0 0 var(--space-3) var(--space-4);
    }
    @media (pointer: coarse) {
      .row-toggle {
        min-height: var(--touch-min);
      }
    }
    @media (prefers-reduced-motion: reduce) {
      .row-fill,
      .row-label {
        transition: none;
      }
    }
  `,
})
export class JobsPage {
  private readonly api = inject(JobsApiService);
  private readonly jobsService = inject(JobsService);
  private readonly session = inject(SessionService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly destroyRef = inject(DestroyRef);

  /** Running and queued jobs, then the latest jobs (finished ones are picked from them). */
  protected readonly jobs = keeping(
    resource({
      loader: async () => {
        const [running, queued, recent] = await Promise.all([
          this.api.list({ status: 'running', limit: 100 }),
          this.api.list({ status: 'queued', limit: 100 }),
          this.api.list({ limit: RECENT + 20 }),
        ]);
        return { active: [...running.items, ...queued.items], recent: recent.items };
      },
    }),
  );
  /** Jobs a chat started, for their Created by assistant line (CHAT-TOOL-10). */
  protected readonly origins = assistantOrigins('job', () =>
    this.jobs.hasValue() ? this.jobs.value() : null,
  );

  private readonly anyActive = computed(
    () => this.jobs.hasValue() && this.jobs.value().active.length > 0,
  );

  /** The usual minute refresh, for the "Updated" line and finished jobs. */
  protected readonly auto = autoRefresh(() => [this.jobs]);
  /** Every 2 s while anything runs or waits; nothing at all when nothing does. */
  protected readonly live = autoRefresh(() => (this.anyActive() ? [this.jobs] : []), {
    everyMs: LIVE_MS,
  });

  protected readonly rows = computed<Row[]>(() => {
    if (!this.jobs.hasValue()) return [];
    const { active, recent } = this.jobs.value();
    const seen = new Set(active.map((j) => j.id));
    const finished = recent.filter((j) => !seen.has(j.id) && isTerminal(j.status)).slice(0, RECENT);
    const running = [...active].sort((a, b) =>
      a.status === b.status
        ? b.created_at.localeCompare(a.created_at)
        : a.status === 'running'
          ? -1
          : 1,
    );
    return [...running.map((j) => toRow(j, true)), ...finished.map((j) => toRow(j, false))];
  });

  protected readonly groups = computed(() => [
    { key: 'active', title: msg('Running'), rows: this.rows().filter((r) => r.active) },
    {
      key: 'finished',
      title: msg('Finished lately'),
      rows: this.rows().filter((r) => !r.active),
    },
  ]);

  protected readonly standfirst = computed(() => {
    const admin = this.session.isAdmin();
    if (!this.jobs.hasValue()) {
      return admin
        ? t('Every background job: what runs now and what finished lately.')
        : t('Your background jobs: what runs now and what finished lately.');
    }
    const n = this.groups()[0].rows.length;
    const lead =
      n === 0
        ? t('Nothing runs now.')
        : n === 1
          ? t('1 job runs or waits.')
          : t('{n} jobs run or wait.', { n });
    const rest = admin
      ? t('Every background job, running ones first. Open one to see every step.')
      : t('Your background jobs, running ones first. Open one to see every step.');
    return `${lead} ${rest}`;
  });

  // The open row ------------------------------------------------------------
  protected readonly openId = signal<string | null>(null);
  protected readonly handle = signal<JobHandle | null>(null);
  protected readonly cancelling = signal<string | null>(null);
  protected readonly cancelAction = msg('Cancel job');
  /** Viewers read progress; traders and admins may cancel (the API checks each kind). */
  protected readonly canCancel = computed(
    () => this.session.isAdmin() || this.session.can('lab.run'),
  );

  /** `?job=<id>`: open that row once it is listed, as the top bar's running jobs link it. */
  readonly job = input<string | undefined>();
  private linkedOpened: string | null = null;
  private readonly openLinked = effect(() => {
    const id = this.job();
    const row = id ? this.rows().find((r) => r.job.id === id) : undefined;
    if (!id || !row || this.linkedOpened === id) return;
    this.linkedOpened = id;
    untracked(() => {
      if (this.openId() !== id) this.toggle(row.job);
    });
  });

  protected toggle(job: Job): void {
    this.handle()?.stop();
    if (this.openId() === job.id) {
      this.openId.set(null);
      this.handle.set(null);
      return;
    }
    this.openId.set(job.id);
    this.handle.set(this.jobsService.track(job.id, this.destroyRef));
  }

  protected cancelText(job: Job): string {
    return cancelLabel(job.kind);
  }

  protected async cancel(job: Job): Promise<void> {
    const label = jobKindLabel(job.kind);
    const ok = await this.confirm.confirm({
      title: `${cancelLabel(job.kind)}?`,
      message:
        job.status === 'queued'
          ? t('{job} has not started yet and will not run.', { job: label })
          : t('{job} stops after its current step. What it finished so far is kept.', {
              job: label,
            }),
      confirmLabel: cancelLabel(job.kind),
      cancelLabel: t('Keep running'),
      tone: 'danger',
    });
    if (!ok) return;
    this.cancelling.set(job.id);
    try {
      await this.api.cancel(job.id);
      this.toasts.success(t('Asked {job} to stop.', { job: label.toLowerCase() }));
      this.jobs.reload();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.cancelling.set(null);
    }
  }

  protected reload(): void {
    this.jobs.reload();
  }

  protected pct(f: number): string {
    return percentText(f);
  }
}

function toRow(job: Job, active: boolean): Row {
  const f = progressFields(job);
  const steps: ProgressStep[] = f.steps ?? [];
  let line: string | null = null;
  const stalled = active && job.status === 'running' && !!f.stalled_since;
  if (job.status === 'queued') line = queuedText(f.lane, job.queue_position, job.wait_reason);
  else if (stalled) line = serverStalledText(stalledSeconds(job, f), f.stalled_step ?? null);
  else if (steps.length) line = pathLine(steps);
  else if (active) line = job.message ?? null;
  else if (jobBroke(job.status)) line = job.error ?? null;
  const eta = active && !stalled && f.eta_seconds != null ? overallEtaText(f.eta_seconds) : null;
  const started = job.started_at ?? job.created_at;
  const when = active
    ? t('Started {ago}', { ago: formatAgo(started) })
    : t('Ended {ago}', { ago: formatAgo(job.finished_at ?? started) });
  return {
    job,
    label: jobKindLabel(job.kind),
    active,
    fraction: Math.min(1, Math.max(0, job.progress || 0)),
    line,
    eta,
    when,
    stalled,
  };
}

/**
 * The deepest step with the step it belongs to, so a step's own count is
 * never read as the overall percent: "Out-of-sample test, Simulating: 0 of 14 days".
 */
function pathLine(steps: readonly ProgressStep[]): string {
  const leaf = stepLine(steps[steps.length - 1], steps[steps.length - 2]);
  const owner = steps.length > 1 ? steps[steps.length - 2] : null;
  return owner && owner.total == null ? `${owner.label}, ${leaf}` : leaf;
}

function stalledSeconds(job: Job, f: ProgressFields): number {
  const since = ms(f.stalled_since);
  const now = ms(f.server_time) ?? Date.now();
  return since === null ? 0 : Math.max(0, (now - since) / 1000);
}
