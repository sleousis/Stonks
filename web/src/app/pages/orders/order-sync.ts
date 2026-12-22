import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { OrderSyncView, UnknownOrderView } from '../../api/models';
import { formatAgo, formatQuantity } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { AsOf } from '../../shared/ui/states';

/**
 * Whether the orders below are what the broker has now (REQ-EXEC-ORD-13):
 * orders the broker has not confirmed come first, with what Stonks does
 * about them, then the last broker sync when it is older than 15 minutes.
 * Shows nothing on a paper book and while both are fine.
 */
@Component({
  selector: 'app-order-sync',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [AsOf, RouterLink, TranslatePipe],
  template: `
    @if (sync()) {
      @if (unknown().length) {
        <div class="callout unknown" data-tone="warn" role="status">
          <p class="callout-title">{{ title() }}</p>
          <p>
            {{
              'The broker did not confirm or refuse it. Stonks asks the broker again at every check, and sends no new order in this portfolio until it knows.'
                | t
            }}
          </p>
          <ul>
            @for (o of unknown(); track o.client_id) {
              <li>
                <a [routerLink]="['/orders', o.client_id]">{{ what(o) }}</a>
              </li>
            }
          </ul>
        </div>
      }
      @if (sync()?.stale) {
        @if (sync()?.last_sync_at; as at) {
          <app-as-of class="sync" [day]="at" time [stale]="true" [why]="late()" />
        } @else {
          <p class="sync never" role="status">
            {{ 'Stonks has not read this broker account yet, so fills may be missing here.' | t }}
          </p>
        }
      }
    }
  `,
  styles: `
    :host {
      display: block;
    }
    :host:empty {
      display: none;
    }
    .unknown {
      margin-bottom: var(--space-3);
    }
    .unknown ul {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .unknown a {
      display: inline-flex;
      align-items: center;
      min-height: 44px;
    }
    .sync {
      margin: 0 0 var(--space-3);
    }
    .never {
      color: var(--ink-2);
      font-size: var(--text-md);
    }
  `,
})
export class OrderSync {
  readonly sync = input<OrderSyncView | null>(null);

  protected readonly unknown = computed(() => this.sync()?.unknown ?? []);

  protected readonly title = computed(() => {
    const n = this.unknown().length;
    return n === 1
      ? t('1 order has an unknown state at the broker')
      : t('{n} orders have an unknown state at the broker', { n });
  });

  /** A broker sync older than its limit (REQ-UX-STATE-2). */
  protected readonly late = computed(() =>
    t('Last broker sync {age}. Fills since then are not shown yet.', {
      age: formatAgo(this.sync()?.last_sync_at),
    }),
  );

  protected what(o: UnknownOrderView): string {
    const values = { quantity: formatQuantity(o.quantity), ticker: o.ticker };
    return o.side === 'sell'
      ? t('Sell {quantity} {ticker}', values)
      : t('Buy {quantity} {ticker}', values);
  }
}
