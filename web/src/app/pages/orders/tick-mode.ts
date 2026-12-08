import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { TickRun, TickSummary } from '../../api/models';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ModeStamp } from '../../shared/ui/mode-stamp';

/** A rehearsal, or where the orders went. */
export type TickMode = 'dry' | 'paper' | 'live';

/**
 * How a trading run ran, from its summary: `dry_run` and `broker_mode`
 * (`paper` or `live`). Runs recorded before the server kept them give null,
 * and nothing is shown for them.
 */
export function tickMode(summary: TickSummary | null | undefined): TickMode | null {
  if (!summary) return null;
  if (summary['dry_run'] === true) return 'dry';
  const mode = summary['broker_mode'];
  if (mode === 'live' || mode === 'paper') return mode;
  return null;
}

/**
 * The trading date of the newest real run in `runs` (newest first): a real
 * run may not go behind it, the server refuses that. Failed runs and runs
 * known to be dry runs do not count.
 */
export function latestRealRunDay(runs: readonly TickRun[]): string | null {
  const run = runs.find(
    (r) =>
      !!r.as_of && r.status !== 'error' && r.status !== 'running' && tickMode(r.summary) !== 'dry',
  );
  return run?.as_of ?? null;
}

/**
 * "Dry run" for a rehearsal, else the PAPER or LIVE stamp of the broker the
 * orders went to. Used by the trading run list and a run's page.
 *
 *   <app-tick-mode [summary]="t.summary" />
 */
@Component({
  selector: 'app-tick-mode',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ModeStamp, TranslatePipe],
  template: `
    @switch (mode()) {
      @case ('dry') {
        <span class="dry">{{ 'Dry run, nothing sent' | t }}</span>
      }
      @case ('live') {
        <app-mode-stamp [live]="true" />
      }
      @case ('paper') {
        <app-mode-stamp [live]="false" />
      }
    }
  `,
  styles: `
    :host {
      display: inline-flex;
      align-items: center;
      vertical-align: middle;
    }
    :host:empty {
      display: none;
    }
    .dry {
      padding: 0 var(--space-2);
      border: 1px dashed var(--rule-control, var(--rule));
      border-radius: var(--r-tag);
      color: var(--ink-2);
      font-size: var(--text-xs);
      font-weight: var(--weight-medium);
      white-space: nowrap;
    }
  `,
})
export class TickModeTag {
  readonly summary = input<TickSummary | null | undefined>(null);
  protected readonly mode = computed(() => tickMode(this.summary()));
}
