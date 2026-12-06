import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { Widget } from '../../../../api/assistant-events';
import { isAppPath } from '../../../../shared/markdown/sanitize';
import { COPY } from '../copy';
import { asEmpty } from './widget-data';
import { WIDGET_STYLES } from './widget-styles';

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
              <a [routerLink]="d.link">{{ d.nextStep }}</a>
            } @else {
              {{ d.nextStep }}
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
  protected internal(link: string): boolean {
    return isAppPath(link);
  }
}

export function acceptsEmpty(w: Widget): boolean {
  return asEmpty(w.data) !== null;
}
