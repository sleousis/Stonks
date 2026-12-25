import { DOCUMENT, NgTemplateOutlet } from '@angular/common';
import {
  ChangeDetectionStrategy,
  booleanAttribute,
  Component,
  output,
  DestroyRef,
  computed,
  effect,
  inject,
  input,
  linkedSignal,
  signal,
  untracked,
} from '@angular/core';

import { type JobStatus, TERMINAL_JOB_STATUSES } from '../../api/models';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import type { JobHandle } from '../../core/jobs/jobs.service';
import {
  type JobProgressDoc,
  type ProgressNode,
  type ProgressStep,
  activePath,
  failedNode,
  indeterminateSegment,
  ms,
  nodeSeconds,
  pathNodes,
  silentFor,
  stalledFor,
} from '../../core/jobs/progress';
import {
  PROGRESS_WORDS,
  announcement,
  countText,
  durationText,
  goneText,
  overallEtaText,
  percentText,
  plural,
  prunedText,
  queuedText,
  serverStalledText,
  stalledText,
  stepEtaText,
  stepLine,
  updatedText,
} from '../progress-words';
import { JobFailure } from './job-failure';
import type { JobResult } from './job-progress';
import { ErrorState } from './states';
import { StatusPill } from './status-pill';

/** How a job's head line reads in each state. */
export function jobText(
  h: { status: () => JobStatus | null; message: () => string | null },
  lane?: string | null,
  place?: { position: number | null; reason: string | null } | null,
): string {
  switch (h.status()) {
    case 'running':
      return h.message() || t('Running');
    case 'succeeded':
      return t('Finished.');
    case 'failed':
      return t('Failed.');
    case 'cancelled':
      return t('Cancelled.');
    case 'interrupted':
      return t('Interrupted when Stonks restarted.');
    default:
      return queuedText(lane, place?.position, place?.reason);
  }
}

/** A queued job's place in line and why it waits, from its last event (REQ-LAB-PAR-7). */
function queuePlace(event: unknown): { position: number | null; reason: string | null } | null {
  const e = event as { queue_position?: number | null; wait_reason?: string | null } | null;
  if (!e || (e.queue_position == null && !e.wait_reason)) return null;
  return { position: e.queue_position ?? null, reason: e.wait_reason ?? null };
}

/** One line of the active path on screen. */
interface PathLine {
  key: string;
  text: string;
  detail: string | null;
  eta: string | null;
  level: number;
}

/** A failure in plain words, with the raw detail for admins. */
export type PlainError = (
  error: string,
  detail: string | null,
) => { text: string; details: string | null };

const plainAsIs: PlainError = (text, details) => ({ text, details });

/**
 * A step that only counts its numbered tasks: labelled with the plural of
 * its unit ("Folds", unit "fold") and followed by one of them ("Fold 1").
 */
function isTaskList(step: ProgressStep, next: ProgressStep | undefined): boolean {
  return (
    next != null &&
    step.total != null &&
    !!step.unit &&
    step.label.toLowerCase() === plural(step.unit) &&
    /\d$/.test(next.label)
  );
}

/** At most this many lines; deeper levels fold into the last one. */
const MAX_LINES = 3;
const ANNOUNCE_GAP_MS = 10_000;

let nextId = 0;

/**
 * The live progress of a background job: status, an overall bar with the
 * percent and time left, one line per level of what it is doing now, when
 * it last moved, and every step on request (docs/design/live-progress.md).
 *
 *   <app-live-progress label="Lab run" [handle]="run">
 *     <button jobActions class="btn btn-danger">Stop this run</button>
 *   </app-live-progress>
 *
 * Takes a `JobHandle`, or a bare progress document with a status (the
 * backfill). The Cancel slot shows only while the job can be cancelled.
 */
@Component({
  selector: 'app-live-progress',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [StatusPill, ErrorState, JobFailure, NgTemplateOutlet, TranslatePipe],
  template: `
    @let v = view();
    <div class="live job" [class.is-ended]="v.ended">
      @if (!headless()) {
        <div class="job-line">
          <app-status-pill [status]="v.status ?? 'queued'" />
          <span class="job-message">{{ headText() }}</span>
          @if (showActions()) {
            <span class="job-actions"><ng-content select="[jobActions]" /></span>
          }
        </div>
      }

      @if (v.running) {
        <div class="overall">
          <div class="figures">
            <span class="num pct">{{ percent() }}</span>
            <span class="pct-of muted">{{ words.overall | t }}</span>
            @if (serverStalled()) {
              <span class="stall-tag" data-tag="stalled">{{ words.stalled | t }}</span>
            }
            @if (etaLine(); as eta) {
              <span class="eta num-text">{{ eta }}</span>
            }
          </div>
          <div class="track" aria-hidden="true">
            <div class="fill" [style.transform]="'scaleX(' + shown() + ')'"></div>
            @if (segment(); as seg) {
              <div
                class="hatch"
                [style.left.%]="seg.start * 100"
                [style.width.%]="seg.width * 100"
              ></div>
            }
          </div>
          <label class="visually-hidden" [for]="barId">{{
            '{name} progress' | t: { name: label() | t }
          }}</label>
          <progress
            class="visually-hidden"
            [id]="barId"
            max="1"
            [value]="shown()"
            [attr.aria-valuetext]="valueText()"
          >
            {{ percent() }}
          </progress>
        </div>

        @if (lines().length) {
          <ol class="path">
            @for (line of lines(); track line.key) {
              <li class="line" [attr.data-level]="line.level">
                <span class="line-text">{{ line.text }}</span>
                @if (line.detail) {
                  <span class="line-detail">{{ line.detail }}</span>
                }
                @if (line.eta) {
                  <span class="line-eta num-text">{{ line.eta }}</span>
                }
              </li>
            }
          </ol>
        } @else if (v.message) {
          <p class="line legacy">{{ v.message }}</p>
        }

        @if (updated(); as u) {
          <p class="updated num-text">{{ u }}</p>
        }

        @if (v.contactLost) {
          <div class="note" data-note="lost" role="status">
            <span>{{ words.lost | t }}</span>
            <button type="button" class="btn btn-compact" (click)="retry()">
              {{ words.tryAgain | t }}
            </button>
          </div>
        } @else if (gone(); as g) {
          <p class="note" data-note="gone" role="status">{{ g }}</p>
        } @else if (serverStalled(); as s) {
          <div class="note" data-note="server-stalled" role="status">
            <span>{{ s }}</span>
            @if (canRerun() && !v.cancelRequested) {
              <button type="button" class="btn btn-compact" (click)="rerun.emit()">
                {{ words.runAgain | t }}
              </button>
            }
          </div>
        } @else if (stalled(); as s) {
          <p class="note" data-note="stalled" role="status">{{ s }}</p>
        }
        @if (v.cancelRequested) {
          <p class="stopping" data-note="stopping">{{ words.stopping | t }}</p>
        }
      }

      @if (v.error && !failedInTree()) {
        @let f = plain()(v.error, v.errorDetail);
        <app-job-failure [text]="f.text" [detail]="f.details" />
      }
      @if (result()?.error(); as err) {
        <app-error-state
          [title]="'{name} finished, but its result could not load' | t: { name: label() | t }"
          [error]="err"
          (retry)="result()?.retry()"
        />
      }

      @if (v.tree?.root?.children?.length) {
        <div class="steps">
          <button
            type="button"
            class="disclose"
            [attr.aria-expanded]="treeOpen()"
            [attr.aria-controls]="treeId"
            (click)="treeOpen.set(!treeOpen())"
          >
            <svg class="chev" viewBox="0 0 12 12" aria-hidden="true">
              <path d="M4 2.5 7.5 6 4 9.5" />
            </svg>
            {{ (v.ended ? words.timeWent : treeOpen() ? words.hide : words.show) | t }}
          </button>
          @if (treeOpen()) {
            <ul class="tree" [id]="treeId">
              @for (child of v.tree!.root.children; track child.key) {
                <ng-container
                  *ngTemplateOutlet="nodeTpl; context: { $implicit: child, depth: 0 }"
                />
              }
            </ul>
            @if (v.running && v.cancellable === false) {
              <p class="muted fixed-note">{{ words.notCancellable | t }}</p>
            }
          }
        </div>
      }

      <div class="visually-hidden" aria-live="polite">{{ said() }}</div>
      <ng-content />
    </div>

    <ng-template #nodeTpl let-n let-depth="depth">
      <li class="node" [attr.data-status]="n.status">
        <div class="node-row">
          <svg class="glyph" viewBox="0 0 12 12" aria-hidden="true" [attr.data-glyph]="n.status">
            @switch (n.status) {
              @case ('done') {
                <path d="M2.5 6.2 5 8.5l4.5-5" />
              }
              @case ('running') {
                <circle cx="6" cy="6" r="4.5" class="ring" />
                <circle cx="6" cy="6" r="2" class="dot" />
              }
              @case ('failed') {
                <path d="M3 3l6 6M9 3 3 9" />
              }
              @case ('cancelled') {
                <rect x="3" y="3" width="6" height="6" rx="1" />
              }
              @case ('skipped') {
                <path d="M3 6h6" />
              }
              @default {
                <circle cx="6" cy="6" r="4" />
              }
            }
          </svg>
          <span class="node-label">
            {{ n.label | t }}<span class="visually-hidden">, {{ statusWord(n) | t }}</span>
          </span>
          @if (nodeMeta(n); as meta) {
            <span class="node-meta num-text">{{ meta }}</span>
          }
        </div>
        @if (n.detail) {
          <p class="node-detail">{{ n.detail }}</p>
        }
        @if (n === failedInTree() && view().error; as e) {
          @let f = plain()(e, view().errorDetail);
          <app-job-failure [text]="f.text" [detail]="f.details" />
        }
        @if (n.children?.length || n.hidden_done) {
          <ul>
            @if (n.hidden_done) {
              <li class="node pruned">{{ pruned(n) }}</li>
            }
            @for (child of n.children; track child.key) {
              <ng-container
                *ngTemplateOutlet="nodeTpl; context: { $implicit: child, depth: depth + 1 }"
              />
            }
          </ul>
        }
      </li>
    </ng-template>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .live {
      display: grid;
      gap: var(--space-2);
      padding: var(--space-3) 0;
      border-bottom: 1px solid var(--rule);
    }
    .job-line {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
      min-height: 32px;
    }
    .job-message {
      min-width: 0;
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
      color: var(--ink);
      overflow-wrap: anywhere;
    }
    .job-actions {
      margin-left: auto;
    }
    .job-actions:empty {
      display: none;
    }

    .overall {
      display: grid;
      gap: var(--space-1);
    }
    .figures {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: var(--space-1) var(--space-3);
    }
    .pct {
      font-size: var(--text-section);
      font-weight: var(--weight-semibold);
      color: var(--ink);
    }
    .eta {
      font-size: var(--text-sm);
      color: var(--ink-2);
    }
    .pct-of {
      margin-left: calc(-1 * var(--space-2));
      font-size: var(--text-sm);
    }
    .stall-tag {
      padding: 0 var(--space-2);
      border: 1px solid color-mix(in srgb, var(--warn) 45%, transparent);
      border-radius: var(--r-sheet);
      background: var(--warn-soft);
      color: var(--ink);
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
    }
    .track {
      position: relative;
      height: 6px;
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
      will-change: transform;
    }
    .hatch {
      position: absolute;
      top: 0;
      bottom: 0;
      background: repeating-linear-gradient(
        -45deg,
        color-mix(in srgb, var(--accent) 38%, transparent) 0 3px,
        transparent 3px 6px
      );
    }

    .path {
      display: grid;
      gap: var(--space-1);
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .line {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: 0 var(--space-2);
      margin: 0;
      font-size: var(--text-md);
      color: var(--ink);
      overflow-wrap: anywhere;
      animation: line-in var(--dur-fast) var(--ease-out);
    }
    .line[data-level='1'] {
      padding-left: var(--space-4);
      font-size: var(--text-sm);
      color: var(--ink-2);
    }
    .line[data-level='2'] {
      padding-left: var(--space-7);
      font-size: var(--text-sm);
      color: var(--ink-2);
    }
    .line-text {
      min-width: 0;
    }
    .line-detail {
      min-width: 0;
      color: var(--muted);
    }
    .line-eta {
      margin-left: auto;
      font-size: var(--text-xs);
      color: var(--muted);
      white-space: nowrap;
    }
    .legacy {
      color: var(--ink-2);
    }
    @keyframes line-in {
      from {
        opacity: 0;
      }
    }

    .updated {
      margin: 0;
      font-size: var(--text-xs);
      color: var(--muted);
    }
    .note {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-3);
      margin: 0;
      padding: var(--space-2) var(--space-3);
      border: 1px solid color-mix(in srgb, var(--warn) 45%, transparent);
      border-radius: var(--r-sheet);
      background: var(--warn-soft);
      color: var(--ink);
      font-size: var(--text-sm);
    }
    .stopping {
      margin: 0;
      font-size: var(--text-sm);
      color: var(--ink-2);
    }

    .steps {
      display: grid;
      gap: var(--space-1);
    }
    .disclose {
      display: inline-flex;
      align-items: center;
      gap: var(--space-1);
      justify-self: start;
      min-height: 36px;
      padding: 0 var(--space-2) 0 0;
      border: 0;
      background: none;
      color: var(--accent);
      font: inherit;
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
      cursor: pointer;
    }
    .chev {
      width: 12px;
      height: 12px;
      fill: none;
      stroke: currentColor;
      stroke-width: 1.6;
      stroke-linecap: round;
      stroke-linejoin: round;
      transition: transform var(--dur-fast) var(--ease-out);
    }
    .disclose[aria-expanded='true'] .chev {
      transform: rotate(90deg);
    }

    .tree,
    .tree ul {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .tree ul {
      padding-left: var(--space-4);
    }
    .node-row {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0 var(--space-2);
      min-height: 36px;
      border-top: 1px solid var(--rule);
      font-size: var(--text-sm);
    }
    .tree > .node:first-child > .node-row {
      border-top: 0;
    }
    .node-label {
      flex: 1 1 12rem;
      min-width: 0;
      color: var(--ink);
      overflow-wrap: anywhere;
    }
    .node-meta {
      font-size: var(--text-xs);
      color: var(--muted);
      white-space: nowrap;
    }
    .node-detail {
      margin: 0 0 var(--space-1) calc(12px + var(--space-2));
      font-size: var(--text-xs);
      color: var(--muted);
      overflow-wrap: anywhere;
    }
    .node[data-status='pending'] > .node-row .node-label,
    .node[data-status='skipped'] > .node-row .node-label,
    .node[data-status='cancelled'] > .node-row .node-label {
      color: var(--muted);
    }
    .node[data-status='failed'] > .node-row .node-label {
      color: var(--down);
      font-weight: var(--weight-semibold);
    }
    .node[data-status='failed'] > app-job-failure {
      margin: 0 0 var(--space-2) calc(12px + var(--space-2));
    }
    .pruned {
      display: flex;
      align-items: center;
      min-height: 36px;
      padding-left: calc(12px + var(--space-2));
      border-top: 1px solid var(--rule);
      font-size: var(--text-xs);
      color: var(--muted);
    }
    .glyph {
      flex: none;
      width: 12px;
      height: 12px;
      fill: none;
      stroke: var(--muted);
      stroke-width: 1.5;
      stroke-linecap: round;
      stroke-linejoin: round;
    }
    .glyph[data-glyph='done'] {
      stroke: var(--up);
      stroke-width: 1.8;
    }
    .glyph[data-glyph='running'] .ring {
      stroke: var(--accent-line);
    }
    .glyph[data-glyph='running'] .dot {
      fill: var(--accent);
      stroke: none;
    }
    .glyph[data-glyph='failed'] {
      stroke: var(--down);
      stroke-width: 1.8;
    }
    .fixed-note {
      margin: 0;
      font-size: var(--text-xs);
    }

    @media (pointer: coarse) {
      .disclose,
      .node-row,
      .pruned {
        min-height: var(--touch-min, 44px);
      }
    }
    @media (prefers-reduced-motion: reduce) {
      .fill,
      .chev {
        transition: none;
      }
      .line {
        animation: none;
      }
    }
  `,
})
export class LiveProgress {
  /** The followed job. Or give `progress` and `status` instead. */
  readonly handle = input<JobHandle | null>(null);
  /** A bare progress document, for progress that is not a job (the backfill). */
  readonly progress = input<JobProgressDoc | null>(null);
  /** The status of a bare progress document. */
  readonly status = input<JobStatus | null>(null);
  readonly label = input(msg('Job'));
  /** The result read after the job, to show a failed read with Try again. */
  readonly result = input<JobResult<unknown> | null>(null);
  /** Leave out the head line (status and label) when the page has its own. */
  readonly headless = input(false, { transform: booleanAttribute });
  /** Open every step from the start. */
  readonly open = input(false, { transform: booleanAttribute });
  /** Turns a raw failure into plain words (the lab's `jobErrorText`). */
  readonly plain = input<PlainError>(plainAsIs);
  /** Offer "Cancel and run again" on a stalled job (the page handles `rerun`). */
  readonly canRerun = input(false, { transform: booleanAttribute });
  /** Asked to cancel a stalled job and start it again. */
  readonly rerun = output<void>();

  protected readonly words = PROGRESS_WORDS;
  protected readonly barId = `live-progress-${nextId}`;
  protected readonly treeId = `live-progress-tree-${nextId++}`;

  /** The browser clock, ticking each second; "ago" adds the server skew. */
  private readonly now = signal(Date.now());

  protected readonly view = computed(() => {
    const h = this.handle();
    if (h) {
      const status = h.status();
      const done = h.done();
      return {
        id: h.jobId,
        status,
        running: status === 'running' && !done,
        ended: done || isEnded(status),
        tree: h.tree?.() ?? null,
        path: h.steps?.() ?? [],
        fraction: h.tree?.()?.fraction ?? h.progress(),
        eta: h.eta?.() ?? null,
        message: h.message(),
        error: h.error(),
        errorDetail: h.errorDetail(),
        updatedAt: h.updatedAt?.() ?? null,
        aliveAt: h.aliveAt?.() ?? null,
        skew: h.skewMs?.() ?? 0,
        cancellable: h.cancellable?.() ?? null,
        cancelRequested: h.cancelRequested?.() ?? false,
        stalledSince: h.stalledSince?.() ?? null,
        stalledStep: h.stalledStep?.() ?? null,
        contactLost: h.contactLost?.() ?? false,
        lane: (h.event() as { lane?: string | null } | null)?.lane ?? null,
        place: queuePlace(h.event()),
      };
    }
    const tree = this.progress();
    const status = this.status();
    return {
      id: 'bare',
      status,
      running: status === 'running',
      ended: isEnded(status),
      tree,
      path: activePath(tree),
      fraction: tree?.fraction ?? 0,
      eta: tree?.eta_seconds ?? null,
      message: null,
      error: null,
      errorDetail: null,
      updatedAt: tree?.updated_at ?? null,
      aliveAt: tree?.alive_at ?? null,
      skew: 0,
      cancellable: null as boolean | null,
      cancelRequested: false,
      stalledSince: null as string | null,
      stalledStep: null as string | null,
      contactLost: false,
      lane: null,
      place: null,
    };
  });

  /** The highest fraction seen while running: the bar never moves back. */
  protected readonly shown = linkedSignal<{ id: string; running: boolean; f: number }, number>({
    source: () => {
      const v = this.view();
      return { id: v.id, running: v.running, f: clamp(v.fraction) };
    },
    computation: (src, prev) =>
      src.running && prev && prev.source.id === src.id && prev.source.running
        ? Math.max(prev.value, src.f)
        : src.f,
  });

  protected readonly percent = computed(() => percentText(this.shown()));

  protected readonly headText = computed(() => {
    const v = this.view();
    if (v.status === 'running' && !v.ended) return t(this.label());
    const h = { status: () => v.status, message: () => v.message };
    return `${t(this.label())}: ${jobText(h, v.lane, v.place)}`;
  });

  protected readonly etaLine = computed(() => {
    if (this.serverStalled()) return null; // counted from units that stopped moving
    const eta = this.view().eta;
    return eta != null && eta >= 0 ? overallEtaText(eta) : null;
  });

  private readonly nodes = computed(() => pathNodes(this.view().tree?.root, this.view().path));

  protected readonly lines = computed<PathLine[]>(() => {
    const path = this.view().path;
    const nodes = this.nodes();
    const out: PathLine[] = [];
    path.forEach((step, i) => {
      // A list of tasks ("Folds: 0 of 4 folds") followed by its numbered
      // task ("Fold 1 of 4") says the same thing twice: keep the task.
      if (i > 0 && isTaskList(step, path[i + 1])) return;
      const text = stepLine(step, path[i - 1]);
      const eta = nodes[i]?.eta_seconds;
      if (out.length < MAX_LINES) {
        out.push({
          key: step.key,
          text,
          detail: step.detail && step.total != null ? step.detail : null,
          eta: eta != null ? stepEtaText(eta) : null,
          level: out.length,
        });
      } else {
        // Deeper levels fold into the last line.
        const last = out[out.length - 1];
        last.text = `${last.text}, ${text}`;
      }
    });
    return out;
  });

  protected readonly valueText = computed(() => {
    const lines = this.lines().map((l) => l.text);
    const pct = t('{pct} percent', { pct: this.percent().replace('%', '') });
    return lines.length ? `${pct}. ${lines.join(', ')}` : pct;
  });

  protected readonly segment = computed(() => indeterminateSegment(this.view().tree, this.shown()));

  private readonly serverNow = computed(() => this.now() + this.view().skew);

  protected readonly updated = computed(() => {
    const at = ms(this.view().updatedAt);
    return at === null ? null : updatedText((this.serverNow() - at) / 1000);
  });

  protected readonly gone = computed(() => {
    const v = this.view();
    const quiet = silentFor(v.aliveAt, this.serverNow());
    return quiet === null ? null : goneText(quiet);
  });

  /** The server's stall mark (P49): it outlives a reload and names the step. */
  protected readonly serverStalled = computed(() => {
    const v = this.view();
    const since = ms(v.stalledSince);
    if (!v.running || since === null) return null;
    return serverStalledText((this.serverNow() - since) / 1000, v.stalledStep);
  });

  protected readonly stalled = computed(() => {
    const v = this.view();
    const nodes = this.nodes();
    const quiet = stalledFor(v.tree, nodes[nodes.length - 1] ?? null, this.serverNow());
    return quiet === null ? null : stalledText(quiet, v.path[v.path.length - 1] ?? null);
  });

  protected readonly failedInTree = computed(() =>
    this.view().status === 'failed' ? failedNode(this.view().tree?.root) : null,
  );

  /** Every step, open when asked or when a step failed. */
  protected readonly treeOpen = linkedSignal(() => this.open() || !!this.failedInTree());

  protected readonly showActions = computed(() => {
    const v = this.view();
    return !v.ended && v.cancellable !== false && !v.cancelRequested;
  });

  /** What the polite live region last said. */
  protected readonly said = signal('');
  private lastSaidAt = 0;
  private pending: ReturnType<typeof setTimeout> | undefined;
  private readonly announceKey = computed(() =>
    this.view()
      .path.map((s) => s.key)
      .join('/'),
  );

  constructor() {
    const view = inject(DOCUMENT).defaultView;
    const timer = view?.setInterval(() => this.now.set(Date.now()), 1000);
    inject(DestroyRef).onDestroy(() => {
      if (timer !== undefined) view?.clearInterval(timer);
      clearTimeout(this.pending);
    });
    effect(() => {
      this.announceKey();
      if (!this.view().running) {
        // An ended job says nothing more; its outcome line is enough.
        clearTimeout(this.pending);
        this.said.set('');
        return;
      }
      untracked(() => this.announce());
    });
  }

  protected retry(): void {
    this.handle()?.retryNow?.();
  }

  protected statusWord(n: ProgressNode): string {
    return PROGRESS_WORDS.status[n.status] ?? n.status;
  }

  protected nodeMeta(n: ProgressNode): string | null {
    if (n.status === 'done' || n.status === 'failed' || n.status === 'cancelled') {
      const s = nodeSeconds(n, this.serverNow());
      return s === null ? null : durationText(s);
    }
    if (n.status === 'running') return countText(n as ProgressStep);
    return null;
  }

  protected pruned(n: ProgressNode): string {
    return prunedText(n.hidden_done ?? 0, n.unit);
  }

  /** Says the current step, at most once every 10 s; a later change waits its turn. */
  private announce(): void {
    if (!untracked(this.view).running) return;
    clearTimeout(this.pending);
    const wait = this.lastSaidAt + ANNOUNCE_GAP_MS - Date.now();
    const say = () => {
      const text = announcement(untracked(this.view).path);
      if (!text || text === untracked(this.said)) return;
      this.lastSaidAt = Date.now();
      this.said.set(text);
    };
    if (this.lastSaidAt === 0 || wait <= 0) say();
    else this.pending = setTimeout(say, wait);
  }
}

function isEnded(status: JobStatus | null): boolean {
  return !!status && TERMINAL_JOB_STATUSES.includes(status);
}

function clamp(f: number): number {
  return Math.min(1, Math.max(0, Number.isFinite(f) ? f : 0));
}
