import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';

import { TicketCountService } from '../../core/tickets/ticket-count.service';

import { type PageTab, PageTabs } from '../../shared/ui/page-tabs';

/**
 * The views under Orders (F36): views only, never actions. New order and
 * Rebalance are header actions. Approvals is the one inbox of orders that
 * wait for a person, at `/orders/approvals` (the old /tickets, /approvals,
 * /orders/drafts and `/orders?tab=approvals` addresses land there). Trading
 * runs is a tab so a run's page keeps its place.
 */
export const ORDERS_TABS: readonly PageTab[] = [
  { path: '/orders', label: 'Orders', exact: true },
  { path: '/orders/approvals', label: 'Approvals', exact: true },
  { path: '/orders/fills', label: 'Fills', exact: false },
  { path: '/orders/ticks', label: 'Trading runs', exact: false },
];

/**
 * The tab bar of the Orders views: the console's one tab style
 * (`<app-page-tabs>`, M4), plain links with the current one marked by
 * aria-current.
 */
@Component({
  selector: 'app-orders-tabs',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [PageTabs],
  template: `<app-page-tabs label="Orders views" [tabs]="tabs()" />`,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
  `,
})
export class OrdersTabs {
  private readonly count = inject(TicketCountService);
  /** Approvals carries the waiting count the shell keeps fresh for traders. */
  protected readonly tabs = computed<readonly PageTab[]>(() => {
    const waiting = this.count.waiting();
    return ORDERS_TABS.map((t) =>
      t.path === '/orders/approvals' ? { ...t, badge: waiting || null } : t,
    );
  });
}
