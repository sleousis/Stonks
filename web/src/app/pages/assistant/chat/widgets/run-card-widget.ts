import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  input,
  signal,
  untracked,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { BusyButton } from '../../../../shared/ui/busy-button';
import type { Widget } from '../../../../api/assistant-events';
import { JobsApiService } from '../../../../api/jobs-api.service';
import { LabService } from '../../../../api/lab.service';
import { formatNumber } from '../../../../core/format/format';
import { JobsService, type LiveJobHandle } from '../../../../core/jobs/jobs.service';
import { elapsed } from '../status-line';
import { asRunCard, labFacts, type RunCardData } from './widget-data';
import { WIDGET_STYLES } from './widget-styles';
import { TranslatePipe } from '../../../../core/i18n/translate.pipe';
import { msg, t } from '../../../../core/i18n/translate';

const VERDICT: Record<string, string> = {
  passed: msg('Survival tests passed'),
  failed: msg('Survival tests failed'),
  not_run: msg('Survival tests not run'),
};

/**
 * Kinds whose verdict this card does not know until its result is read. A
 * bare "Survival tests not run" would be wrong: a sweep and a Studio lab run
 * do run them. The line under the last answer says the verdict (CHAT-FAIL-37).
 */
const JUDGED_ELSEWHERE = new Set(['lab_run', 'studio_lab_run', 'lab_sweep', 'lab_verify']);

/** The words for a finished run (CHAT-GENUI-13): verdict, deflated Sharpe or PBO, trial count. */
export function finishedLines(d: RunCardData): string[] {
  const unknown = !d.verdict && JUDGED_ELSEWHERE.has(d.kind ?? '');
  const lines = unknown ? [] : [t(VERDICT[d.verdict ?? 'not_run'] ?? VERDICT['not_run'])];
  if (d.deflatedSharpe !== null && d.deflatedSharpe !== undefined)
    lines.push(t('Deflated Sharpe {value}', { value: formatNumber(d.deflatedSharpe) }));
  if (d.pbo !== null && d.pbo !== undefined) lines.push(`PBO ${formatNumber(d.pbo)}`);
  const trials = d.trials ?? d.trialsDone;
  if (trials !== null && trials !== undefined)
    lines.push(t(trials === 1 ? msg('{n} trial') : msg('{n} trials'), { n: formatNumber(trials) }));
  return lines;
}

/** "12 of 50 trials" while it runs (CHAT-GENUI-12). */
export function progressLine(
  done: number | null | undefined,
  budget: number | null | undefined,
): string {
  if (done === null || done === undefined) return t('Starting');
  return budget
    ? t('{done} of {budget} trials', { done: formatNumber(done), budget: formatNumber(budget) })
    : t('{n} trials', { n: formatNumber(done) });
}

/**
 * A lab run started from chat (CHAT-GENUI-12, CHAT-GENUI-13, CHAT-TOOL-20):
 * live progress from the jobs stream, Cancel through the job's own route, and
 * a finished card that always shows the verdict with deflated Sharpe or PBO.
 */
@Component({
  selector: 'app-run-card-widget',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, TranslatePipe, RouterLink],
  template: `
    @if (data(); as d) {
      <section class="run" [attr.aria-label]="'Lab run, {name}' | t: { name: d.strategy }">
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
            <button type="button" class="ghost" [appBusy]="cancelling()" (click)="cancel()">
              {{ cancelling() ? ('Cancelling' | t) : ('Cancel' | t) }}
            </button>
          }
          @if (cancelError()) {
            <p class="line err">{{ 'Cannot cancel right now. Try again.' | t }}</p>
          }
        } @else {
          <ul class="facts">
            @for (l of finished(); track l) {
              <li class="num">{{ l }}</li>
            }
          </ul>
        }
        @if (d.runId) {
          <a class="ghost" [routerLink]="['/lab/ledger', d.runId]">{{ 'Open in Lab' | t }}</a>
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
  private readonly lab = inject(LabService, { optional: true });
  /** The verdict facts loaded once a lab run finished after the card was made. */
  private readonly loaded = signal<Partial<RunCardData> | null>(null);
  private asked = false;
  private readonly destroyRef = inject(DestroyRef);
  private handle: LiveJobHandle | null = null;
  private readonly live = signal<LiveJobHandle | null>(null);

  protected readonly cancelling = signal(false);
  protected readonly cancelError = signal(false);
  protected readonly data = computed(() => {
    const d = asRunCard(this.widget().data);
    const more = this.loaded();
    return d && more ? { ...d, ...more } : d;
  });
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
      ? t('Finished')
      : s === 'failed'
        ? t('Failed')
        : s === 'cancelled'
          ? t('Cancelled')
          : s === 'interrupted'
            ? t('Interrupted')
            : s === 'queued'
              ? t('Queued')
              : t('Running');
  });
  protected readonly pct = computed(() => {
    const d = this.data();
    const liveProgress = this.live()?.progress();
    if (liveProgress !== undefined && liveProgress > 0) return Math.round(liveProgress * 100);
    return d?.trialsBudget && d.trialsDone ? Math.round((d.trialsDone / d.trialsBudget) * 100) : 0;
  });
  protected readonly progress = computed(() => {
    const note = this.live()?.message();
    if (note) return note;
    const d = this.data();
    return progressLine(d?.trialsDone, d?.trialsBudget);
  });
  protected readonly best = computed(() => {
    const d = this.data();
    return d?.bestObjective !== null && d?.bestObjective !== undefined
      ? t('Best {name} {value}', {
          name: d.objectiveName ?? t('score'),
          value: formatNumber(d.bestObjective),
        })
      : '';
  });
  protected readonly timing = computed(() => {
    const d = this.data();
    const parts: string[] = [];
    if (d?.elapsedS) parts.push(t('{time} elapsed', { time: elapsed(d.elapsedS * 1000) }));
    const eta = this.live()?.eta() ?? d?.etaS;
    if (eta) parts.push(t('about {time} left', { time: elapsed(eta * 1000) }));
    return parts.join(', ');
  });
  protected readonly finished = computed(() => {
    const d = this.data();
    // A run that failed or was cancelled has no verdict to give.
    return d && this.status() === 'succeeded' ? finishedLines(d) : [];
  });

  constructor() {
    queueMicrotask(() => this.follow());
    // A lab run that finished after the card was made (or while the person
    // was away): load its verdict, so the card never ends on a bare
    // "Finished" (CHAT-GENUI-13).
    effect(() => {
      const d = this.data();
      if (this.status() !== 'succeeded' || !d?.jobId || d.verdict) return;
      if (d.kind !== 'lab_run') return;
      untracked(() => void this.loadVerdict(d.jobId as string));
    });
  }

  private async loadVerdict(jobId: string): Promise<void> {
    if (this.asked || !this.lab) return;
    this.asked = true;
    try {
      this.loaded.set(labFacts(await this.lab.labRunResult(jobId)));
    } catch {
      // The card keeps "Survival tests not run" style facts it has; Open in Lab still works.
    }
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
