import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  inject,
  input,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { Widget } from '../../../../api/assistant-events';
import { JobsApiService } from '../../../../api/jobs-api.service';
import { formatNumber } from '../../../../core/format/format';
import { JobsService, type LiveJobHandle } from '../../../../core/jobs/jobs.service';
import { elapsed } from '../status-line';
import { asRunCard, type RunCardData } from './widget-data';
import { WIDGET_STYLES } from './widget-styles';

const VERDICT: Record<string, string> = {
  passed: 'Survival tests passed',
  failed: 'Survival tests failed',
  not_run: 'Survival tests not run',
};

/** The words for a finished run (CHAT-GENUI-13): verdict, deflated Sharpe or PBO, trial count. */
export function finishedLines(d: RunCardData): string[] {
  const lines = [VERDICT[d.verdict ?? 'not_run'] ?? VERDICT['not_run']];
  if (d.deflatedSharpe !== null && d.deflatedSharpe !== undefined)
    lines.push(`Deflated Sharpe ${formatNumber(d.deflatedSharpe)}`);
  if (d.pbo !== null && d.pbo !== undefined) lines.push(`PBO ${formatNumber(d.pbo)}`);
  const trials = d.trials ?? d.trialsDone;
  if (trials !== null && trials !== undefined)
    lines.push(`${formatNumber(trials)} ${trials === 1 ? 'trial' : 'trials'}`);
  return lines;
}

/** "12 of 50 trials" while it runs (CHAT-GENUI-12). */
export function progressLine(
  done: number | null | undefined,
  budget: number | null | undefined,
): string {
  if (done === null || done === undefined) return 'Starting';
  return budget
    ? `${formatNumber(done)} of ${formatNumber(budget)} trials`
    : `${formatNumber(done)} trials`;
}

/**
 * A lab run started from chat (CHAT-GENUI-12, CHAT-GENUI-13, CHAT-TOOL-20):
 * live progress from the jobs stream, Cancel through the job's own route, and
 * a finished card that always shows the verdict with deflated Sharpe or PBO.
 */
@Component({
  selector: 'app-run-card-widget',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink],
  template: `
    @if (data(); as d) {
      <section class="run" [attr.aria-label]="'Lab run, ' + d.strategy">
        <header class="head">
          <span class="name">{{ d.strategy }}</span>
          <span class="state">{{ stateWord() }}</span>
        </header>
        @if (running()) {
          <div
            class="bar"
            role="progressbar"
            aria-valuemin="0"
            aria-valuemax="100"
            [attr.aria-valuenow]="pct()"
            [attr.aria-label]="progress()"
          >
            <span [style.width.%]="pct()"></span>
          </div>
          <p class="line num">{{ progress() }}</p>
          @if (best()) {
            <p class="line num">{{ best() }}</p>
          }
          @if (timing()) {
            <p class="line num muted">{{ timing() }}</p>
          }
          @if (jobId()) {
            <button type="button" class="ghost" [disabled]="cancelling()" (click)="cancel()">
              {{ cancelling() ? 'Cancelling' : 'Cancel' }}
            </button>
          }
          @if (cancelError()) {
            <p class="line err">Cannot cancel right now. Try again.</p>
          }
        } @else {
          <ul class="facts">
            @for (l of finished(); track l) {
              <li class="num">{{ l }}</li>
            }
          </ul>
        }
        @if (d.runId) {
          <a class="ghost" [routerLink]="['/lab/ledger', d.runId]">Open in Lab</a>
        }
      </section>
    }
  `,
  styles: [
    WIDGET_STYLES,
    `
      .run {
        padding: var(--space-3) var(--space-4);
        border: 1px solid var(--rule);
        border-radius: var(--r-sheet);
        background: var(--raise);
      }
      .head {
        display: flex;
        flex-wrap: wrap;
        justify-content: space-between;
        gap: var(--space-2);
        margin-bottom: var(--space-2);
      }
      .name {
        font-weight: var(--weight-title);
        overflow-wrap: anywhere;
      }
      .state {
        color: var(--ink-2);
        font-size: var(--text-xs);
      }
      .bar {
        height: 4px;
        border-radius: 2px;
        background: var(--sunk);
        overflow: hidden;
      }
      .bar span {
        display: block;
        height: 100%;
        background: var(--accent);
        transition: width var(--dur-fast, 150ms) linear;
      }
      .line {
        margin: var(--space-1) 0 0;
        font-size: var(--text-sm);
      }
      .muted {
        color: var(--muted);
      }
      .err {
        color: var(--down);
      }
      .facts {
        margin: 0;
        padding: 0;
        list-style: none;
        font-size: var(--text-sm);
      }
      .facts li + li {
        margin-top: var(--space-1);
      }
      a.ghost {
        display: inline-flex;
        align-items: center;
        text-decoration: none;
      }
    `,
  ],
})
export class RunCardWidget {
  readonly widget = input.required<Widget>();
  private readonly jobs = inject(JobsService, { optional: true });
  private readonly jobsApi = inject(JobsApiService, { optional: true });
  private readonly destroyRef = inject(DestroyRef);
  private handle: LiveJobHandle | null = null;
  private readonly live = signal<LiveJobHandle | null>(null);

  protected readonly cancelling = signal(false);
  protected readonly cancelError = signal(false);
  protected readonly data = computed(() => asRunCard(this.widget().data));
  protected readonly jobId = computed(() => this.data()?.jobId ?? null);
  protected readonly status = computed(
    () => this.live()?.status() ?? this.data()?.status ?? 'queued',
  );
  protected readonly running = computed(
    () => this.status() === 'queued' || this.status() === 'running',
  );
  protected readonly stateWord = computed(() => {
    const s = this.status();
    return s === 'succeeded'
      ? 'Finished'
      : s === 'failed'
        ? 'Failed'
        : s === 'cancelled'
          ? 'Cancelled'
          : s === 'queued'
            ? 'Queued'
            : 'Running';
  });
  protected readonly pct = computed(() => {
    const d = this.data();
    const liveProgress = this.live()?.progress();
    if (liveProgress !== undefined && liveProgress > 0) return Math.round(liveProgress * 100);
    return d?.trialsBudget && d.trialsDone ? Math.round((d.trialsDone / d.trialsBudget) * 100) : 0;
  });
  protected readonly progress = computed(() => {
    const msg = this.live()?.message();
    if (msg) return msg;
    const d = this.data();
    return progressLine(d?.trialsDone, d?.trialsBudget);
  });
  protected readonly best = computed(() => {
    const d = this.data();
    return d?.bestObjective !== null && d?.bestObjective !== undefined
      ? `Best ${d.objectiveName ?? 'score'} ${formatNumber(d.bestObjective)}`
      : '';
  });
  protected readonly timing = computed(() => {
    const d = this.data();
    const parts: string[] = [];
    if (d?.elapsedS) parts.push(`${elapsed(d.elapsedS * 1000)} elapsed`);
    const eta = this.live()?.eta() ?? d?.etaS;
    if (eta) parts.push(`about ${elapsed(eta * 1000)} left`);
    return parts.join(', ');
  });
  protected readonly finished = computed(() => {
    const d = this.data();
    return d ? finishedLines(d) : [];
  });

  constructor() {
    queueMicrotask(() => this.follow());
  }

  private follow(): void {
    const id = this.jobId();
    if (!id || !this.jobs || !this.running()) return;
    try {
      this.handle = this.jobs.track(id, this.destroyRef);
      this.live.set(this.handle);
    } catch {
      // The jobs stream is optional: the card keeps the shaped snapshot.
    }
  }

  async cancel(): Promise<void> {
    const id = this.jobId();
    if (!id || !this.jobsApi) return;
    this.cancelling.set(true);
    this.cancelError.set(false);
    try {
      await this.jobsApi.cancel(id);
    } catch {
      this.cancelError.set(true);
    } finally {
      this.cancelling.set(false);
    }
  }
}

export function acceptsRunCard(w: Widget): boolean {
  return asRunCard(w.data) !== null;
}
