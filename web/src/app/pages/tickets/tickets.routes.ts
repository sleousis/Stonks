import type { Routes } from '@angular/router';

/**
 * Approvals is a tab of Orders now (F36). Old /tickets links, including the
 * ones the server writes into alerts, land there.
 */
export default [{ path: '**', redirectTo: '/orders/approvals' }] satisfies Routes;
