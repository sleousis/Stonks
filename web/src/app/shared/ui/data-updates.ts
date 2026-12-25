import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { DataUpdate } from '../../api/models';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { DayPipe } from '../format.pipes';

/** What reads the data: the consequence a stale kind has for it. */
export type DataUpdatesSubject = 'strategy' | 'screen' | 'universe';

export const KIND_LABELS: Readonly<Record<DataUpdate['kind'], string>> = {
  index_membership: msg('Index members'),
  fundamentals: msg('Company figures'),
  calendars: msg('Calendars'),
};

const CONSEQUENCE: Readonly<Record<DataUpdatesSubject, string>> = {
  strategy: msg('Until they update, this strategy opens no new positions. Its exits go on.'),
  screen: msg('Matches that depend on them may be out of date.'),
  universe: msg('Its members may be out of date.'),
};

/**
 * When the index members, company figures or calendars a strategy, screen
 * or universe reads last updated (REQ-DATA-LOSS-7). A kind past its set
 * age turns into an orange warning that says what it means here. Renders
 * nothing when the thing reads none of them.
 *
 *   <app-data-updates subject="strategy" [updates]="s.data_updates ?? []" />
 */
@Component({
  selector: 'app-data-updates',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [DayPipe, TranslatePipe],
  template: `
    @if (updates().length) {
      @if (stale().length) {
        <div class="callout stale" data-tone="warn" role="status">
          <p class="callout-title">{{ 'Data stopped updating' | t }}</p>
          @for (u of stale(); track u.kind) {
            <p>
              {{
                '{what} last updated {date}, more than {days} days ago.'
                  | t
                    : {
                        what: (labels[u.kind] | t),
                        date: (u.last_update_at | day),
                        days: u.max_age_days,
                      }
              }}
            </p>
          }
          <p>{{ consequence() | t }}</p>
        </div>
      }
      <dl class="updates" [attr.aria-label]="'Data last updated' | t">
        @for (u of updates(); track u.kind) {
          <div class="update" [class.is-stale]="u.stale">
            <dt>{{ labels[u.kind] | t }}</dt>
            <dd class="num">
              {{ u.last_update_at ? (u.last_update_at | day) : ('No record' | t) }}
            </dd>
          </div>
        }
      </dl>
    }
  `,
  styles: `
    :host {
      display: block;
    }
    :host(:empty) {
      display: none;
    }
    .stale {
      margin-block-end: var(--space-3);
      overflow-wrap: anywhere;
    }
    .updates {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2) var(--space-6);
      margin: 0;
    }
    .update {
      display: flex;
      align-items: baseline;
      gap: var(--space-2);
      min-width: 0;
    }
    dt {
      color: var(--muted);
    }
    dd {
      margin: 0;
    }
    .is-stale dd {
      color: var(--warn);
    }
  `,
})
export class DataUpdates {
  readonly updates = input<readonly DataUpdate[]>([]);
  readonly subject = input.required<DataUpdatesSubject>();

  protected readonly labels = KIND_LABELS;
  protected readonly stale = computed(() => this.updates().filter((u) => u.stale));
  protected readonly consequence = computed(() => CONSEQUENCE[this.subject()]);
}
