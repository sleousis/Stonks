import { ChangeDetectionStrategy, Component, input } from '@angular/core';

import type { AlertTriggerView } from '../../api/models';
import { formatPrice } from '../../core/format/format';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { DateTimePipe, DayPipe } from '../format.pipes';

/**
 * The alert's price next to the latest close, each with its time, so nobody
 * takes yesterday's alert price for today's (REQ-UX-XAREA-5). On the ticker
 * page and on the order ticket an alert opens.
 */
@Component({
  selector: 'app-alert-prices',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, DayPipe, DateTimePipe],
  template: `
    @let a = trigger();
    <dl>
      <div data-fact="alert">
        <dt>{{ 'Price at the alert' | t }}</dt>
        <dd>
          @if (a.price !== null) {
            <span class="num">{{ price(a.price, a.currency) }}</span>
            <span class="when">{{ 'close of {day}' | t: { day: a.price_as_of | day } }}</span>
          } @else {
            {{ 'Not known' | t }}
          }
          <span class="when">{{ 'alert sent {time}' | t: { time: a.fired_at | dateTime } }}</span>
        </dd>
      </div>
      <div data-fact="last">
        <dt>{{ 'Last close' | t }}</dt>
        <dd>
          @if (a.last_price !== null) {
            <span class="num">{{ price(a.last_price, a.currency) }}</span>
            <span class="when">{{ 'close of {day}' | t: { day: a.last_price_as_of | day } }}</span>
          } @else {
            {{ 'Not known' | t }}
          }
        </dd>
      </div>
    </dl>
  `,
  styles: `
    dl {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2) var(--space-6);
      margin: 0;
    }
    dt {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    dd {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: 0 var(--space-2);
      margin: 0;
      color: var(--ink);
    }
    .num {
      font-weight: var(--weight-semibold);
    }
    .when {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
  `,
})
export class AlertPrices {
  readonly trigger = input.required<AlertTriggerView>();
  protected readonly price = formatPrice;
}
