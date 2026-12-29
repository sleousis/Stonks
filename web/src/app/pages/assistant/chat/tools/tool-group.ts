import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
  untracked,
} from '@angular/core';

import type { ToolRow } from '../chat-state';
import { COPY } from '../copy';
import { formatDuration } from '../live-clock';
import { ViewPrefs } from '../view-prefs';
import { fallbackLabel, finishedDuration, toolStatus, ToolRowView } from './tool-row';

/** Three or more calls of one tool in a row fold to "{label} {n} times" (spec 4.5). */
export const SAME_TOOL_RUN = 3;

/** "4 steps, 3.1 s, 1 change" for a finished run of tool rows (spec 9.4). */
export function groupSummary(rows: readonly ToolRow[]): string {
  const ms = rows.reduce((sum, r) => sum + (finishedDuration(r) ?? 0), 0);
  const changes = rows.filter((r) => r.meta?.change).length;
  return COPY['C-TOOL-summary'](rows.length, (ms / 1000).toFixed(1), changes);
}

export type ToolSegment =
  { kind: 'one'; row: ToolRow } | { kind: 'same'; key: string; label: string; rows: ToolRow[] };

/**
 * Split a group into single rows and runs of the same tool. A run folds only
 * when all of its calls are finished, so a running call always shows.
 */
export function toolSegments(rows: readonly ToolRow[]): ToolSegment[] {
  const out: ToolSegment[] = [];
  let i = 0;
  while (i < rows.length) {
    let j = i + 1;
    while (j < rows.length && rows[j].name === rows[i].name) j++;
    const run = rows.slice(i, j);
    const finished = run.every((r) => {
      const st = toolStatus(r);
      return st !== 'running' && st !== 'waiting';
    });
    if (run.length >= SAME_TOOL_RUN && finished) {
      const label = run[0].meta?.label || fallbackLabel(run[0].name);
      out.push({ kind: 'same', key: run[0].id, label, rows: run });
    } else {
      for (const row of run) out.push({ kind: 'one', row });
    }
    i = j;
  }
  return out;
}

/**
 * Consecutive tool rows of an answer, a list (spec 4.5, CHAT-A11Y-8). The
 * turn you watched stays open when it ends and folds to its summary when the
 * next turn starts, never while focus is inside it (F6). History turns load
 * folded. Change lines stay visible when folded (CHAT-TOOL-15). Verbose
 * opens everything.
 */
@Component({
  selector: 'app-tool-group',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ToolRowView],
  host: {
    '(focusin)': 'focusInside.set(true)',
    '(focusout)': 'onFocusOut($event)',
  },
  template: `
    @if (folded()) {
      <button
        type="button"
        class="summary"
        [attr.aria-expanded]="false"
        (click)="expanded.set(true)"
      >
        <span class="chev" aria-hidden="true">
          <svg viewBox="0 0 12 12" width="12" height="12"><path d="M4.5 3 7.5 6 4.5 9" /></svg>
        </span>
        <span>{{ summary() }}</span>
      </button>
      @for (r of rows(); track r.id) {
        @if (r.meta?.change; as change) {
          <p class="change">{{ change.summary }}</p>
        }
      }
    } @else {
      @if (rows().length > 1 && !running() && !watched() && !verbose()) {
        <button
          type="button"
          class="summary"
          [attr.aria-expanded]="true"
          (click)="expanded.set(false)"
        >
          <span class="chev turned" aria-hidden="true">
            <svg viewBox="0 0 12 12" width="12" height="12"><path d="M4.5 3 7.5 6 4.5 9" /></svg>
          </span>
          <span>{{ summary() }}</span>
        </button>
      }
      <div role="list" class="list">
        @for (seg of segments(); track seg.kind === 'one' ? seg.row.id : 'same:' + seg.key) {
          @if (seg.kind === 'one') {
            <app-tool-row [row]="seg.row" [fetchFull]="fetchFull()" (undo)="undo.emit($event)" />
          } @else if (isOpen(seg.key)) {
            <div role="listitem" class="same">
              <button
                type="button"
                class="summary sub"
                [attr.aria-expanded]="true"
                (click)="toggleRun(seg.key)"
              >
                <span class="chev turned" aria-hidden="true">
                  <svg viewBox="0 0 12 12" width="12" height="12">
                    <path d="M4.5 3 7.5 6 4.5 9" />
                  </svg>
                </span>
                <span>{{ runLabel(seg.label, seg.rows.length) }}</span>
              </button>
              <div role="list">
                @for (r of seg.rows; track r.id) {
                  <app-tool-row [row]="r" [fetchFull]="fetchFull()" (undo)="undo.emit($event)" />
                }
              </div>
            </div>
          } @else {
            <div role="listitem" class="same">
              <button
                type="button"
                class="summary sub"
                [attr.aria-expanded]="false"
                (click)="toggleRun(seg.key)"
              >
                <span class="chev" aria-hidden="true">
                  <svg viewBox="0 0 12 12" width="12" height="12">
                    <path d="M4.5 3 7.5 6 4.5 9" />
                  </svg>
                </span>
                <span>{{ runLabel(seg.label, seg.rows.length) }}</span>
                <span class="dur" aria-hidden="true">{{ runDuration(seg.rows) }}</span>
              </button>
              @for (r of seg.rows; track r.id) {
                @if (r.meta?.change; as change) {
                  <p class="change">{{ change.summary }}</p>
                }
              }
            </div>
          }
        }
      </div>
    }
  `,
  styles: `
    :host {
      display: block;
      margin: var(--space-2) 0;
      border-top: 1px solid var(--rule);
    }
    .summary {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      width: 100%;
      min-height: 36px;
      padding: 0 var(--space-1);
      border: 0;
      border-bottom: 1px solid var(--rule);
      background: transparent;
      color: var(--ink-2);
      font: inherit;
      font-size: var(--text-sm);
      font-variant-numeric: tabular-nums;
      text-align: left;
      cursor: pointer;
    }
    .summary:hover {
      background: var(--hover);
    }
    .summary:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    @media (pointer: coarse) {
      .summary {
        min-height: var(--touch-min);
      }
    }
    .chev {
      display: inline-grid;
      place-items: center;
      width: 12px;
      color: var(--muted);
      transition: transform var(--dur-fast) var(--ease-out);
    }
    .chev svg {
      fill: none;
      stroke: currentColor;
      stroke-width: 1.5;
      stroke-linecap: round;
      stroke-linejoin: round;
    }
    .chev.turned {
      transform: rotate(90deg);
    }
    .dur {
      margin-left: auto;
      color: var(--muted);
      font-family: var(--font-mono);
      font-size: var(--text-2xs);
      font-variant-numeric: tabular-nums;
    }
    .change {
      margin: var(--space-1) 0;
      padding-left: calc(12px + var(--space-3));
      font-size: var(--text-sm);
      font-weight: var(--weight-medium);
      overflow-wrap: anywhere;
    }
    @media (prefers-reduced-motion: reduce) {
      .chev {
        transition: none;
      }
    }
  `,
})
export class ToolGroup {
  readonly rows = input.required<readonly ToolRow[]>();
  /** The answer still streams. */
  readonly running = input(false);
  /** This answer is the turn you watched live: it stays open until the next turn (F6). */
  readonly watched = input(false);
  readonly fetchFull = input<((id: string) => Promise<string | null>) | null>(null);
  readonly undo = output<string>();

  private readonly prefs = inject(ViewPrefs);
  protected readonly verbose = this.prefs.verbose;
  protected readonly expanded = signal(false);
  protected readonly focusInside = signal(false);
  private readonly openRuns = signal<ReadonlySet<string>>(new Set());

  private readonly foldable = computed(
    () => !this.running() && !this.watched() && this.rows().length > 1 && !this.verbose(),
  );
  protected readonly folded = computed(() => this.foldable() && !this.expanded());
  protected readonly summary = computed(() => groupSummary(this.rows()));
  protected readonly segments = computed(() => toolSegments(this.rows()));

  constructor() {
    // Never fold under the reader's focus: a group that would fold with focus inside stays open.
    effect(() => {
      if (this.foldable() && untracked(() => this.focusInside())) {
        untracked(() => this.expanded.set(true));
      }
    });
  }

  protected onFocusOut(e: FocusEvent): void {
    const next = e.relatedTarget as Node | null;
    const host = e.currentTarget as HTMLElement | null;
    if (!next || !host?.contains(next)) this.focusInside.set(false);
  }

  /** Unfold whatever hides the card of a tool call: "Show data" on a figure (CHAT-GRND-1). */
  reveal(id: string): void {
    if (!this.rows().some((r) => r.id === id)) return;
    this.expanded.set(true);
    for (const seg of this.segments()) {
      if (seg.kind === 'one' || !seg.rows.some((r) => r.id === id)) continue;
      this.openRuns.update((s) => new Set(s).add(seg.key));
    }
  }

  protected isOpen(key: string): boolean {
    return this.verbose() || this.openRuns().has(key);
  }

  protected toggleRun(key: string): void {
    this.openRuns.update((s) => {
      const next = new Set(s);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }

  protected runLabel(label: string, n: number): string {
    return COPY['C-TOOL-25'](label, n);
  }

  protected runDuration(rows: readonly ToolRow[]): string {
    return formatDuration(rows.reduce((sum, r) => sum + (finishedDuration(r) ?? 0), 0));
  }
}
