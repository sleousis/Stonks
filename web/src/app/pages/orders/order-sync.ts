import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { OrderSyncView, UnknownOrderView } from '../../api/models';
import { formatAgo, formatDateTime, formatQuantity } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/**
 * Whether the orders below are what the broker has now (REQ-EXEC-ORD-13):
 * orders the broker has not confirmed come first, with what Stonks does
 * about them, then the last broker sync when it is older than 15 minutes.
 * Shows nothing on a paper book and while both are fine.
 */
@Component({
  selector: 'app-order-sync',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, TranslatePipe],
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
      @if (stale(); as line) {
        <p class="stale" role="status">{{ line }}</p>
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
    .stale {
      margin: 0 0 var(--space-3);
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

  protected readonly stale = computed(() => {
    const s = this.sync();
    if (!s?.stale) return null;
    return s.last_sync_at
      ? t('Last broker sync: {time}, {age}. Fills since then are not shown yet.', {
          time: formatDateTime(s.last_sync_at),
          age: formatAgo(s.last_sync_at),
        })
      : t('Stonks has not read this broker account yet, so fills may be missing here.');
  });

  protected what(o: UnknownOrderView): string {
    const values = { quantity: formatQuantity(o.quantity), ticker: o.ticker };
    return o.side === 'sell'
      ? t('Sell {quantity} {ticker}', values)
      : t('Buy {quantity} {ticker}', values);
  }
}
