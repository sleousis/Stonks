import { ChangeDetectionStrategy, Component, computed, input, output, signal } from '@angular/core';

import type { ToolRow } from '../chat-state';
import { COPY } from '../copy';
import { ToolRowView } from './tool-row';

/** "4 steps, 3.1 s, 1 change" for a finished run of tool rows (spec 9.4). */
export function groupSummary(rows: readonly ToolRow[]): string {
  const ms = rows.reduce(
    (sum, r) => sum + (r.meta?.durationMs ?? (r.endedAt !== null ? r.endedAt - r.startedAt : 0)),
    0,
  );
  const changes = rows.filter((r) => r.meta?.change).length;
  return COPY['C-TOOL-summary'](rows.length, (ms / 1000).toFixed(1), changes);
}

/**
 * Consecutive tool rows of an answer. While the turn runs every row shows;
 * after it ends several rows fold into one summary row that opens them
 * (CHAT-A11Y-8). Change lines stay visible when folded (CHAT-TOOL-15).
 */
@Component({
  selector: 'app-tool-group',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ToolRowView],
  template: `
    @if (folded()) {
      <button
        type="button"
        class="summary"
        [attr.aria-expanded]="false"
        (click)="expanded.set(true)"
      >
        <span class="chev" aria-hidden="true">▸</span>
        <span>{{ summary() }}</span>
      </button>
      @for (r of rows(); track r.id) {
        @if (r.meta?.change; as change) {
          <p class="change">{{ change.summary }}</p>
        }
      }
    } @else {
      @if (rows().length > 1 && !running()) {
        <button
          type="button"
          class="summary"
          [attr.aria-expanded]="true"
          (click)="expanded.set(false)"
        >
          <span class="chev" aria-hidden="true">▾</span>
          <span>{{ summary() }}</span>
        </button>
      }
      @for (r of rows(); track r.id) {
        <app-tool-row
          [row]="r"
          [turnRunning]="running()"
          [now]="now()"
          [fetchFull]="fetchFull()"
          (stop)="stop.emit()"
          (undo)="undo.emit($event)"
        />
      }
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
      width: 1em;
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .change {
      margin: var(--space-1) 0;
      padding-left: calc(1em + var(--space-3));
      font-size: var(--text-sm);
      font-weight: var(--weight-medium);
      overflow-wrap: anywhere;
    }
  `,
})
export class ToolGroup {
  readonly rows = input.required<readonly ToolRow[]>();
  readonly running = input(false);
  readonly now = input(0);
  readonly fetchFull = input<((id: string) => Promise<string | null>) | null>(null);
  readonly stop = output<void>();
  readonly undo = output<string>();

  protected readonly expanded = signal(false);
  protected readonly folded = computed(
    () => !this.running() && this.rows().length > 1 && !this.expanded(),
  );
  protected readonly summary = computed(() => groupSummary(this.rows()));
}
