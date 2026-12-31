import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { TicketView } from '../../api/tickets.service';
import { formatMoney } from '../../core/format/format';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { SideTag } from '../../shared/ui/side-tag';
import { StatusPill } from '../../shared/ui/status-pill';
import { sharedTicketDetail, sharedTicketLook } from './ticket-words';

/**
 * The order tickets of portfolios other people share with you
 * (REQ-EXEC-TKT-18): what was decided and what became of it, read only.
 * There is no Approve or Reject here, and none of these orders counts as
 * waiting for you.
 */
@Component({
  selector: 'app-shared-tickets',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, DataTable, TableCell, SideTag, StatusPill],
  template: `
    <section class="page-section" aria-labelledby="shared-tickets">
      <header class="section-head">
        <h2 id="shared-tickets">
          {{ 'Shared with you' | t }} <span class="count num">{{ tickets().length }}</span>
        </h2>
        <span class="head-note">{{ 'You can read these. Only their owner decides.' | t }}</span>
      </header>
      <app-data-table
        urlKey="shared"
        [caption]="'Orders of portfolios shared with you, newest first' | t"
        [rows]="rows()"
        [columns]="columns"
        [rowKey]="key"
      >
        <ng-template appCell="ticker" [appCellOf]="rows()" let-t>
          <span class="order-cell"
            ><app-side-tag [side]="t.side" /> <span class="ticker">{{ t.ticker }}</span></span
          >
        </ng-template>
        <ng-template appCell="status" [appCellOf]="rows()" let-t>
          @let l = look(t.status);
          <app-status-pill [status]="t.status" [label]="l.label" [tone]="l.tone" [form]="l.form" />
        </ng-template>
      </app-data-table>
    </section>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .head-note {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .order-cell {
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
    }
  `,
})
export class SharedTickets {
  readonly tickets = input.required<readonly TicketView[]>();
  protected readonly rows = computed(() => [...this.tickets()]);
  protected readonly key = (t: TicketView) => t.id;
  protected readonly look = sharedTicketLook;
  protected readonly columns: readonly TableColumn<TicketView>[] = [
    { key: 'ticker', label: msg('Order'), mobile: 'title', priority: 1, hoist: 'never' },
    {
      key: 'status',
      label: msg('Status'),
      priority: 1,
      hoist: 'never',
      facet: true,
      mobile: 'inline',
      value: (t) => sharedTicketLook(t.status).label,
    },
    {
      key: 'detail',
      label: msg('What happened'),
      priority: 1,
      mobile: 'inline',
      value: sharedTicketDetail,
    },
    {
      key: 'notional',
      label: msg('About'),
      mobile: 'figure',
      value: (t) => formatMoney(t.notional, { currency: t.shared_currency ?? undefined }),
    },
    { key: 'quantity', label: msg('Quantity'), format: 'number' },
    { key: 'portfolio_name', label: msg('Portfolio'), hoist: 'never' },
    { key: 'shared_by', label: msg('Shared by'), hoist: 'never' },
    { key: 'as_of', label: msg('Decided'), format: 'date' },
  ];
}
