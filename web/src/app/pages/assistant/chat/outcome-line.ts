import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { Outcome } from '../../../api/assistant-events';
import { COPY } from './copy';

/** The outcome line of every finished turn, built from the audit, never from model text (R2.1). */
export function outcomeText(o: Outcome): string {
  if (o.suggestedOrders > 0) return COPY['C-OUT-3'](o.suggestedOrders);
  if (o.changes.length)
    return COPY['C-OUT-2'](o.changes.length, o.changes.map((c) => c.summary).join(', '));
  return COPY['C-OUT-1'];
}

@Component({
  selector: 'app-outcome-line',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<p class="outcome">{{ text() }}</p>`,
  styles: `
    .outcome {
      margin: var(--space-2) 0 0;
      color: var(--muted);
      font-size: var(--text-xs);
      overflow-wrap: anywhere;
    }
  `,
})
export class OutcomeLine {
  readonly outcome = input.required<Outcome>();
  protected readonly text = computed(() => outcomeText(this.outcome()));
}
