import { inject } from '@angular/core';
import { type CanActivateFn, Router, type Routes } from '@angular/router';
import { msg } from '../../core/i18n/translate';
import { confirmUnsavedChanges } from '../../core/router/unsaved-changes';

/**
 * `/orders?tab=approvals` is the address the shell and old links use for
 * the Approvals view (/approvals, /orders/drafts). It lands on the view's own
 * address, so the tab row marks it and the back button works.
 */
export const approvalsTab: CanActivateFn = (route) =>
  route.queryParamMap.get('tab') === 'approvals'
    ? inject(Router).createUrlTree(['/orders/approvals'])
    : true;

export default [
  {
    path: '',
    loadComponent: () => import('./orders.page').then((m) => m.OrdersPage),
    children: [
      {
        path: '',
        title: msg('Orders'),
        canActivate: [approvalsTab],
        loadComponent: () => import('./orders-list.page').then((m) => m.OrdersListPage),
      },
      {
        // The one inbox of orders that wait for a person (F1, F36).
        path: 'approvals',
        title: msg('Approvals'),
        loadComponent: () => import('../tickets/tickets.page').then((m) => m.TicketsPage),
      },
      {
        path: 'new',
        title: msg('New order'),
        loadComponent: () => import('./manual-ticket.page').then((m) => m.ManualTicketPage),
        canDeactivate: [confirmUnsavedChanges],
      },
      {
        path: 'rebalance',
        title: msg('Rebalance'),
        loadComponent: () => import('./rebalance.page').then((m) => m.RebalancePage),
      },
      // Suggested orders wait in Approvals, a tab of Orders (F9, F36). The
      // approvalsTab guard then lands it on /orders/approvals.
      { path: 'drafts', redirectTo: '/orders?tab=approvals' },
      {
        path: 'fills',
        title: msg('Fills'),
        loadComponent: () => import('./fills.page').then((m) => m.FillsPage),
      },
      {
        path: 'ticks',
        title: msg('Trading runs'),
        loadComponent: () => import('./ticks.page').then((m) => m.TicksPage),
      },
      {
        path: 'ticks/:id',
        title: msg('Trading run'),
        loadComponent: () => import('./tick-detail.page').then((m) => m.TickDetailPage),
      },
    ],
  },
  {
    // One order and its costs (F17): under Orders, so the nav keeps its
    // place. Last, so the views above win their names. The old
    // /trades/orders/:clientId address redirects here (app.routes.ts).
    path: ':clientId',
    title: msg('Order'),
    loadComponent: () => import('../trades/trade-order.page').then((m) => m.TradeOrderPage),
  },
] satisfies Routes;
