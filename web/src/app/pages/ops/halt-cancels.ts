import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { HaltView } from '../../api/models';
import { formatQuantity } from '../../core/format/format';
import {
  CANCEL_STATUS_LABEL,
  type HaltCancel,
  cancelNextStep,
  haltCancelText,
} from '../../core/halts/halt-cancels';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/**
 * What became of each broker order Stop trading set out to cancel
 * (REQ-PORT-HALT-9): one line that counts them, then each order with its
 * result, and the next step after a failure. Failures lead.
 */
@Component({
  selector: 'app-halt-cancels',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    @if (summary(); as said) {
      <p class="sum" role="status">{{ said }}</p>
    }
    @if (rows().length) {
      <ul [attr.aria-label]="'Orders at your broker' | t">
        @for (c of rows(); track c.client_id) {
          <li [attr.data-status]="c.status">
            <span class="order">{{ name(c) }}</span>
            <strong class="result">{{ label[c.status] | t }}</strong>
            @if (next(c); as step) {
              <span class="step">{{ step }}</span>
            }
          </li>
        }
      </ul>
    }
  `,
  styles: `
    .sum {
      margin: var(--space-3) 0 var(--space-1);
      font-size: var(--text-sm);
    }
    ul {
      display: grid;
      gap: var(--space-1);
      margin: 0;
      padding: 0;
      list-style: none;
      font-size: var(--text-sm);
    }
    li {
      display: flex;
      flex-wrap: wrap;
      gap: 0 var(--space-3);
    }
    .order,
    .step {
      min-width: 0;
      overflow-wrap: anywhere;
    }
    .result {
      font-weight: var(--weight-medium);
    }
    li[data-status='failed'] .result {
      color: var(--down);
    }
    .step {
      color: var(--muted);
    }
  `,
})
export class HaltCancels {
  readonly halt = input.required<HaltView>();

  protected readonly label = CANCEL_STATUS_LABEL;
  protected readonly next = cancelNextStep;
  protected readonly summary = computed(() => haltCancelText(this.halt()));
  protected readonly rows = computed(() => {
    const all = this.halt().cancels ?? [];
    return [
      ...all.filter((c) => c.status === 'failed'),
      ...all.filter((c) => c.status !== 'failed'),
    ];
  });

  /** "Buy 10 AAPL.US", or the order's id when the ledger has no such order. */
  protected name(c: HaltCancel): string {
    if (!c.ticker || !c.side || c.quantity === null) return c.client_id;
    const values = { quantity: formatQuantity(c.quantity), ticker: c.ticker };
    return c.side === 'buy'
      ? t('Buy {quantity} {ticker}', values)
      : t('Sell {quantity} {ticker}', values);
  }
}
