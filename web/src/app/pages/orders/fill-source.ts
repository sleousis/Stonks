import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { FillView } from '../../api/models';
import { formatDateTime, formatMoney, formatNumber } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { DetailGroups, type DetailGroup } from '../../shared/ui/data-table/row-detail';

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

  protected readonly groups = computed<DetailGroup[]>(() => {
    const f = this.fill();
    return [
      {
        title: t('Fill'),
        items: [
          { label: t('Quantity'), text: formatNumber(f.quantity, { digits: 6 }), figure: true },
          { label: t('Price'), text: formatMoney(f.price), figure: true },
          { label: t('Fee'), text: formatMoney(f.fee), figure: true },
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
