import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  type ElementRef,
  computed,
  effect,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { Job } from '../api/models';
import { type ProgressStep, progressFields } from '../core/jobs/progress';
import { RunningJobsService } from '../core/jobs/running-jobs.service';
import {
  jobKindLabel,
  overallEtaText,
  percentText,
  queuedText,
  stepLine,
} from '../shared/job-words';
import { t } from '../core/i18n/translate';
import { TranslatePipe } from '../core/i18n/translate.pipe';

/** Job kinds with a page that follows them and shows the result. */
const OWN_PAGES: Readonly<Record<string, string>> = {
  lab_run: '/lab',
  backtest: '/lab',
  lab_sweep: '/lab',
  signal_ic: '/lab',
  factor_bench: '/lab/factors/bench',
};
/** Rows the list shows; the Jobs page has the rest. */
const SHOWN = 5;
/** Hover intent: a pointer passing over does not open the list. */
const HOVER_OPEN_MS = 120;
const HOVER_CLOSE_MS = 260;

/** Where a job opens: its own page when it has one, else the Jobs page. */
export function jobLink(job: Pick<Job, 'id' | 'kind'>): {
  path: string;
  query: { job: string };
} {
  return { path: OWN_PAGES[job.kind] ?? '/ops/jobs', query: { job: job.id } };
}

/** One row of the list: what runs, what it does now, how far and how long. */
export interface RunningRow {
  id: string;
  label: string;
  line: string | null;
  /** "42%", or null while it waits. */
  percent: string | null;
  fraction: number | null;
  eta: string | null;
  link: ReturnType<typeof jobLink>;
}

export function runningRow(job: Job): RunningRow {
  const f = progressFields(job);
  const queued = job.status === 'queued';
  const steps: ProgressStep[] = f.steps ?? f.progress_tree?.active_path ?? [];
  let line: string | null;
  if (queued) line = queuedText(f.lane);
  else if (steps.length) line = stepLine(steps[steps.length - 1], steps[steps.length - 2]);
  else line = job.message ?? null;
  const fraction = queued ? null : Math.min(1, Math.max(0, job.progress || 0));
  const etaSeconds = f.eta_seconds ?? f.progress_tree?.eta_seconds ?? null;
  return {
    id: job.id,
    label: jobKindLabel(job.kind),
    line,
    percent: fraction === null ? null : percentText(fraction),
    fraction,
    eta: !queued && etaSeconds != null ? overallEtaText(etaSeconds) : null,
    link: jobLink(job),
  };
}

/**
 * The running-jobs indicator in the top bar (docs/design/live-progress.md):
 * hidden while nothing runs; otherwise a small button with the count that
 * opens, on hover or on a click or tap, a short list of the running jobs.
 * Each row links to the job's page. One quiet poll (RunningJobsService)
 * feeds it; the API decides which jobs a person may see.
 */
@Component({
  selector: 'app-running-jobs',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, RouterLink],
  host: {
    '(document:click)': 'onDocumentClick($event)',
    '(keydown.escape)': 'close(true)',
    '(focusout)': 'onFocusOut($event)',
    '(pointerenter)': 'hoverIn($event)',
    '(pointerleave)': 'hoverOut($event)',
  },
  template: `
    @if (rows().length) {
      <button
        #button
        type="button"
        class="chrome-icon jobs-button"
        aria-haspopup="dialog"
        aria-controls="running-jobs"
        [attr.aria-expanded]="open()"
        (click)="toggle()"
      >
        <svg viewBox="0 0 16 16" fill="none" stroke-width="2" aria-hidden="true">
          <path class="glyph-track" d="M2 5h12M2 11h12" stroke-linecap="round" />
          <path class="glyph-fill" d="M2 5h7.5M2 11h3.5" stroke-linecap="round" />
        </svg>
        <span class="count num" aria-hidden="true">{{ rows().length }}</span>
        <span class="visually-hidden">{{ label() }}</span>
      </button>
      @if (open()) {
        <div
          id="running-jobs"
          class="chrome-sheet jobs-sheet"
          role="dialog"
          aria-labelledby="running-jobs-title"
        >
          <h2 id="running-jobs-title" class="sheet-title">{{ 'Running jobs' | t }}</h2>
          <ul>
            @for (row of shown(); track row.id) {
              <li>
                <a
                  class="job"
                  [routerLink]="row.link.path"
                  [queryParams]="row.link.query"
                  (click)="close()"
                >
                  <span class="job-head">
                    <span class="job-label">{{ row.label }}</span>
                    @if (row.percent) {
                      <span class="job-pct num">{{ row.percent }}</span>
                    }
                  </span>
                  @if (row.fraction !== null) {
                    <span class="track" aria-hidden="true">
                      <span class="fill" [style.transform]="'scaleX(' + row.fraction + ')'"></span>
                    </span>
                  }
                  @if (row.line || row.eta) {
                    <span class="job-line">
                      @if (row.line) {
                        <span class="job-step">{{ row.line }}</span>
                      }
                      @if (row.eta) {
                        <span class="job-eta num-text">{{ row.eta }}</span>
                      }
                    </span>
                  }
                </a>
              </li>
            }
          </ul>
          <a class="all" routerLink="/ops/jobs" (click)="close()">
            {{ 'All jobs' | t }}
            @if (more()) {
              <span class="more num-text">{{ '{n} more' | t: { n: more() } }}</span>
            }
          </a>
        </div>
      }
    }
    <!-- Starts and ends only, never the percent. -->
    <p class="visually-hidden" aria-live="polite">{{ running.announcement() }}</p>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      position: relative;
      display: inline-flex;
      align-items: center;
    }
    .jobs-button.chrome-icon {
      display: inline-flex;
      gap: 6px;
      width: auto;
      min-width: 40px;
      padding: 0 10px 0 9px;
      animation: jobs-in var(--dur-menu) var(--ease-out);
    }
    .jobs-button svg {
      width: 16px;
      height: 16px;
    }
    .glyph-track {
      stroke: var(--chrome-muted);
      stroke-opacity: 0.4;
    }
    .glyph-fill {
      stroke: var(--chrome-accent);
    }
    .count {
      color: var(--chrome-ink);
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
    }
    .jobs-sheet {
      top: calc(100% + 6px);
      right: 0;
      width: 320px;
      max-width: calc(100vw - 16px);
      transform-origin: top right;
    }
    .sheet-title {
      margin: 0;
      padding: var(--space-1) var(--space-2) var(--space-2);
      border-bottom: 1px solid var(--rule);
      color: var(--ink);
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
    }
    ul {
      display: grid;
      margin: 0;
      padding: var(--space-1) 0;
      list-style: none;
    }
    .job {
      display: grid;
      gap: 6px;
      min-height: var(--touch-min);
      padding: var(--space-2);
      border-radius: var(--r-ctl);
      color: var(--ink-2);
      text-decoration: none;
    }
    .job:hover {
      background: var(--sunk);
    }
    .job:hover .job-label {
      color: var(--accent);
    }
    .job-head {
      display: flex;
      align-items: baseline;
      gap: var(--space-2);
    }
    .job-label {
      min-width: 0;
      color: var(--ink);
      font-size: var(--text-md);
      font-weight: var(--weight-semibold);
      transition: color var(--dur-fast) var(--ease-out);
    }
    .job-pct {
      margin-left: auto;
      color: var(--ink);
      font-size: var(--text-sm);
    }
    .track {
      position: relative;
      display: block;
      height: 3px;
      overflow: hidden;
      border-radius: var(--radius-pill);
      background: var(--rule);
    }
    .fill {
      position: absolute;
      inset: 0;
      background: var(--accent);
      transform-origin: left center;
      transition: transform var(--dur-page) var(--ease-out);
    }
    .job-line {
      display: flex;
      flex-wrap: wrap;
      gap: 0 var(--space-3);
      font-size: var(--text-sm);
      line-height: var(--leading-tight);
    }
    .job-step {
      min-width: 0;
      overflow-wrap: anywhere;
    }
    .job-eta {
      margin-left: auto;
      color: var(--muted);
      white-space: nowrap;
    }
    .all {
      display: flex;
      align-items: center;
      justify-content: space-between;
      min-height: 36px;
      padding: 0 var(--space-2);
      border-top: 1px solid var(--rule);
      border-radius: 0 0 var(--r-ctl) var(--r-ctl);
      color: var(--accent);
      font-size: var(--text-md);
      font-weight: var(--weight-medium);
      text-decoration: none;
    }
    .all:hover {
      background: var(--sunk);
    }
    .more {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    @include bp.phone {
      .jobs-sheet {
        position: fixed;
        top: calc(var(--chrome-phone-h) + env(safe-area-inset-top));
        right: 8px;
        left: 8px;
        width: auto;
        max-width: none;
      }
      .all {
        min-height: var(--touch-min);
      }
    }
    @include bp.coarse {
      .jobs-button.chrome-icon {
        min-width: var(--touch-min);
      }
      .all {
        min-height: var(--touch-min);
      }
    }
    @keyframes jobs-in {
      from {
        opacity: 0;
        transform: scale(0.92);
      }
    }
    @media (prefers-reduced-motion: reduce) {
      .jobs-button.chrome-icon,
      .jobs-sheet {
        animation: none;
      }
      .fill,
      .job-label {
        transition: none;
      }
    }
  `,
})
export class RunningJobs {
  protected readonly running = inject(RunningJobsService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly button = viewChild<ElementRef<HTMLButtonElement>>('button');

  protected readonly rows = computed(() => this.running.jobs().map(runningRow));
  protected readonly shown = computed(() => this.rows().slice(0, SHOWN));
  protected readonly more = computed(() => Math.max(0, this.rows().length - SHOWN));
  protected readonly label = computed(() => {
    const jobs = this.running.jobs();
    const waiting = jobs.filter((j) => j.status === 'queued').length;
    const runningNow = jobs.length - waiting;
    return waiting
      ? t('Jobs: {running} running, {waiting} waiting', { running: runningNow, waiting })
      : t('Jobs: {running} running', { running: runningNow });
  });

  protected readonly open = signal(false);
  /** Opened by a click or tap: stays open when the pointer leaves. */
  private pinned = false;
  private hoverTimer: ReturnType<typeof setTimeout> | undefined;

  constructor() {
    this.running.watch(this.destroyRef);
    this.destroyRef.onDestroy(() => clearTimeout(this.hoverTimer));
    // Nothing left to list: close, so it does not pop open with the next job.
    effect(() => {
      if (!this.rows().length) {
        this.open.set(false);
        this.pinned = false;
      }
    });
  }

  protected toggle(): void {
    clearTimeout(this.hoverTimer);
    if (this.open() && this.pinned) {
      this.close();
      return;
    }
    this.pinned = true;
    this.open.set(true);
  }

  close(focusButton = false): void {
    clearTimeout(this.hoverTimer);
    const wasOpen = this.open();
    this.open.set(false);
    this.pinned = false;
    if (focusButton && wasOpen) this.button()?.nativeElement.focus();
  }

  protected hoverIn(event: PointerEvent): void {
    if (event.pointerType !== 'mouse' || !this.rows().length) return;
    clearTimeout(this.hoverTimer);
    if (this.open()) return;
    this.hoverTimer = setTimeout(() => this.open.set(true), HOVER_OPEN_MS);
  }

  protected hoverOut(event: PointerEvent): void {
    if (event.pointerType !== 'mouse') return;
    clearTimeout(this.hoverTimer);
    if (this.pinned) return;
    this.hoverTimer = setTimeout(() => this.open.set(false), HOVER_CLOSE_MS);
  }

  /** Tab past the last item: an open sheet would cover what has the focus now. */
  protected onFocusOut(event: FocusEvent): void {
    const to = event.relatedTarget as Node | null;
    if (to && !(event.currentTarget as Node).contains(to)) this.close();
  }

  protected onDocumentClick(event: MouseEvent): void {
    if (!this.open()) return;
    const host = this.button()?.nativeElement.parentElement;
    if (host && event.target instanceof Node && host.contains(event.target)) return;
    this.close();
  }
}
