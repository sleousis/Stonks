import { ChangeDetectionStrategy, Component, input } from '@angular/core';

import { StatusPill } from '../../shared/ui/status-pill';
import type { Decision } from './decision';

/**
 * A strategy's one decision pill (F14) and, with `evidence`, the one line
 * that backs it. An approval by override has its own words (U-14).
 *
 *   <app-decision-pill [decision]="d" evidence />
 */
@Component({
  selector: 'app-decision-pill',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [StatusPill],
  template: `
    @let d = decision();
    <span class="head">
      <app-status-pill [status]="d.id" [label]="d.label" [tone]="d.tone" />
    </span>
    @if (evidence() && d.evidence) {
      <span class="evidence">{{ d.evidence }}</span>
    }
  `,
  styles: `
    :host {
      display: inline-grid;
      gap: 2px;
      min-width: 0;
    }
    .head {
      display: inline-flex;
      align-items: center;
      flex-wrap: wrap;
      gap: var(--space-2);
    }
    .evidence {
      color: var(--muted);
      font-size: var(--text-sm);
      white-space: normal;
    }
  `,
})
export class DecisionPill {
  readonly decision = input.required<Decision>();
  /** Show the evidence line under the pill. */
  readonly evidence = input(false, { transform: (v: boolean | '') => v !== false });
}
