import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { Widget } from '../../../../api/assistant-events';
import { isAppPath } from '../../../../shared/markdown/sanitize';
import { COPY } from '../copy';
import { asEmpty } from './widget-data';
import { WIDGET_STYLES } from './widget-styles';
import { msg, t } from '../../../../core/i18n/translate';

/** The next steps the server's empty shaper sends (widgets/empty.py), marked for Greek. */
export const EMPTY_NEXT_STEPS: readonly string[] = [
  msg('Fetch prices for it in Data.'),
  msg('Positions appear after the first fill.'),
  msg('Orders appear when a strategy or you place one.'),
  msg('Fills appear after an order executes.'),
  msg('Create one in the Studio.'),
  msg('Create one in Portfolios.'),
  msg('Try a wider range or another name.'),
  msg('Nothing here yet.'),
];

/**
 * An empty tool result as an empty state with the reason and the next step,
 * never a blank card or a "0" (CHAT-STATE-6, C-TOOL-11).
 */
@Component({
  selector: 'app-empty-result',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink],
  template: `
    @if (data(); as d) {
      <div class="empty" role="note">
        <p class="what">{{ what() }}</p>
        @if (d.nextStep) {
          <p class="next">
            @if (d.link && internal(d.link)) {
              <a [routerLink]="d.link">{{ next() }}</a>
            } @else {
              {{ next() }}
            }
          </p>
        }
      </div>
    }
  `,
  styles: [
    WIDGET_STYLES,
    `
      .empty {
        padding: var(--space-3) var(--space-4);
        border: 1px dashed var(--rule-control);
        border-radius: var(--r-sheet);
      }
      .what {
        margin: 0;
        font-weight: var(--weight-label);
      }
      .next {
        margin: var(--space-1) 0 0;
        color: var(--ink-2);
        font-size: var(--text-sm);
      }
      a {
        color: var(--accent);
      }
    `,
  ],
})
export class EmptyResult {
  readonly widget = input.required<Widget>();
  protected readonly data = computed(() => asEmpty(this.widget().data));
  protected readonly what = computed(() => {
    const d = this.data();
    return d ? COPY['C-TOOL-11'](d.thing, d.subject) : '';
  });
  /** The server's English next step, in the reader's language when it is known. */
  protected readonly next = computed(() => {
    const step = this.data()?.nextStep ?? '';
    return EMPTY_NEXT_STEPS.includes(step) ? t(step) : step;
  });
  protected internal(link: string): boolean {
    return isAppPath(link);
  }
}

export function acceptsEmpty(w: Widget): boolean {
  return asEmpty(w.data) !== null;
}
