import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { TrialRerunView } from '../../api/models';
import { formatPercent } from '../../core/format/format';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { DayPipe } from '../../shared/format.pipes';

/**
 * What the weekly rerun of the version on trial says (REQ-LEAD-GAP-9): when
 * it ran, and each past day that revised data moved, with its old and its
 * new value. The line itself is on the chart above.
 */
@Component({
  selector: 'app-trial-rerun',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, DayPipe],
  template: `
    @let r = rerun();
    <h3>{{ "Rerun with today's data" | t }}</h3>
    <p class="muted">
      {{
        'Once a week the version on trial runs again over its days on trial, since {day}. It changes nothing and counts as no new test.'
          | t: { day: (r.since | day) }
      }}
    </p>
    @if (r.missing) {
      <p role="status">
        {{
          (r.points.length
            ? 'The line is from the rerun before, since the last one failed. The next one runs on Saturday.'
            : 'The last rerun failed, so there is no line yet. The next one runs on Saturday.'
          ) | t
        }}
      </p>
    }
    @if (moves().length) {
      <p>{{ 'Prices or figures corrected later moved these days:' | t }}</p>
      <table class="moves">
        <caption class="visually-hidden">
          {{
            'Days that corrected data moved' | t
          }}
        </caption>
        <thead>
          <tr>
            <th scope="col">{{ 'Day' | t }}</th>
            <th scope="col" class="right">{{ 'Before' | t }}</th>
            <th scope="col" class="right">{{ 'Now' | t }}</th>
          </tr>
        </thead>
        <tbody>
          @for (m of moves(); track $index) {
            <tr>
              <th scope="row" class="num">{{ m.day | day }}</th>
              <td class="num right">{{ m.before }}</td>
              <td class="num right">{{ m.now }}</td>
            </tr>
          }
        </tbody>
      </table>
    } @else if (!r.missing) {
      <p>{{ 'No past day has moved, so no later correction changed this result.' | t }}</p>
    }
  `,
  styles: `
    :host {
      display: grid;
      gap: var(--space-2);
      min-width: 0;
      margin-top: var(--space-4);
      padding-top: var(--space-3);
      border-top: 1px solid var(--rule-strong);
    }
    h3 {
      margin: 0;
      font-size: var(--text-md);
    }
    p {
      max-width: var(--measure);
      margin: 0;
    }
    .moves {
      width: 100%;
      max-width: 460px;
      border-collapse: collapse;
      font-size: var(--text-sm);
    }
    th,
    td {
      padding: var(--space-2) var(--space-3) var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
      text-align: left;
      font-weight: inherit;
    }
    thead th {
      color: var(--ink-2);
    }
    .right {
      text-align: right;
    }
  `,
})
export class TrialRerun {
  readonly rerun = input.required<TrialRerunView>();

  /** Newest day first: the return since the start of the trial, before and now. */
  protected readonly moves = computed(() =>
    [...this.rerun().moves]
      .sort((a, b) => b.day.localeCompare(a.day))
      .map((m) => ({ day: m.day, before: growth(m.old), now: growth(m.new) })),
  );
}

function growth(value: number): string {
  return formatPercent(value - 1, { signed: true });
}
