import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { FillView } from '../../api/models';
import {
  formatDateTime,
  formatMoney,
  formatPrice,
  formatNumber,
  formatQuantity,
} from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import {
  type DetailGroup,
  DetailGroups,
  type DetailItem,
} from '../../shared/ui/data-table/row-detail';

/** What the fee was charged in: the broker's currency, else the fill's own. */
export function feeCurrency(f: FillView): string | null {
  return f.fee_currency ?? f.currency ?? null;
}

/**
 * A commission charged in another currency, in the portfolio's own at the
 * rate stored with the fill (REQ-EXEC-ORD-7). Nothing to add when the fee is
 * already in it, and "Not known yet" while no rate is stored.
 */
export function feeInBookCurrency(f: FillView, book: string | undefined): DetailItem[] {
  const own = f.fee_currency;
  if (!own || !book || own.toUpperCase() === book.toUpperCase()) return [];
  const rate = f.fee_fx_rate;
  return [
    {
      label: t('Fee in {currency}', { currency: book }),
      text:
        rate === null || rate === undefined
          ? t('Not known yet')
          : t('{amount} at {rate}', {
              amount: formatMoney(f.fee * rate, { currency: book }),
              rate: formatNumber(rate, { digits: 4 }),
            }),
      figure: true,
    },
  ];
}

/**
 * A fill's row detail: the figures in full, then where it came from, with
 * links to its order and the trading run that placed it (or "By hand").
 */
@Component({
  selector: 'app-fill-source',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, DetailGroups, TranslatePipe],
  template: `
    <app-detail-groups [groups]="groups()" />
    <p class="links">
      <a class="cell-link" [routerLink]="['/orders', fill().order_client_id]">{{
        'Open the order' | t
      }}</a>
      @if (fill().tick_id) {
        <a class="cell-link" [routerLink]="['/orders/ticks', fill().tick_id]">{{
          'Open the trading run' | t
        }}</a>
      }
    </p>
  `,
  styles: `
    .links {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2) var(--space-5);
      margin-top: var(--space-3);
    }
    .links a {
      display: inline-flex;
      align-items: center;
      min-height: 44px;
    }
  `,
})
export class FillSource {
  readonly fill = input.required<FillView>();
  private readonly book = inject(PortfolioContextService);

  protected readonly groups = computed<DetailGroup[]>(() => {
    const f = this.fill();
    return [
      {
        title: t('Fill'),
        items: [
          { label: t('Quantity'), text: formatQuantity(f.quantity), figure: true },
          { label: t('Price'), text: formatPrice(f.price, f.currency), figure: true },
          {
            label: t('Fee'),
            text: formatMoney(f.fee, { currency: feeCurrency(f) }),
            figure: true,
          },
          ...feeInBookCurrency(f, this.book.current()?.base_currency),
          { label: t('Filled'), text: formatDateTime(f.filled_at), figure: true },
        ],
      },
      {
        title: t('Source'),
        items: [{ label: t('Placed by'), text: f.tick_id ? t('A trading run') : t('By hand') }],
      },
    ];
  });
}
