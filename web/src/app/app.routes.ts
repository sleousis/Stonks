import { inject } from '@angular/core';
import { type Params, type RedirectFunction, Router, type Routes } from '@angular/router';

import { adminGuard } from './core/auth/auth.guards';
import { consentGuard } from './core/auth/consent.guard';
import { passwordGuard } from './core/auth/password.guard';
import { msg } from './core/i18n/translate';

/**
 * A redirect for a page that moved: to `path` with `extra` query values,
 * keeping the old address's own query (a strategy filter, a portfolio).
 */
export function movedTo(path: string, extra: Params = {}): RedirectFunction {
  return ({ queryParams }) =>
    inject(Router).createUrlTree([path], { queryParams: { ...queryParams, ...extra } });
}

/**
 * One lazy route file per page (`pages/<name>/<name>.routes.ts`). Page agents
 * add child routes inside their own route file, not here.
 *
 * Every route needs a signed-in user (or open reads in dev): app.config.ts
 * wraps this list with `protectRoutes()`. Mark a page `data: { public: true }`
 * to skip that, and `bare: true` to show it without the app frame. The
 * not-advice line shows under every framed page; `disclaimer: false` drops it
 * from a page that never shows a strategy, signal, backtest or result.
 */
/**
 * Every app page asks for an own password (REQ-ACCT-AUTH-12) and the
 * current notices first (open sign-up, 5.8): `protectRoutes()` puts
 * `authGuard` in front, so the order is sign-in, password, consent, then
 * the page's own guards.
 */
export function withConsent(list: Routes): Routes {
  return list.map((route) =>
    route.data?.['public'] || route.redirectTo !== undefined
      ? route
      : { ...route, canActivate: [passwordGuard, consentGuard, ...(route.canActivate ?? [])] },
  );
}

export const routes: Routes = withConsent([
  // Sign-in and the trader's own pages (S9) --------------------------------
  {
    path: 'login',
    data: { public: true, bare: true },
    loadChildren: () => import('./pages/login/login.routes'),
  },
  // Where signed-out visitors land: a sample day and the sign-in ticket.
  {
    path: 'landing',
    data: { public: true, bare: true },
    loadChildren: () => import('./pages/landing/landing.routes'),
  },
  // Open sign-up (docs/design/open-signup.md): create an account, confirm the
  // email, wait for an admin, reset a password, read the notices.
  {
    path: 'signup',
    data: { public: true, bare: true },
    loadChildren: () => import('./pages/signup/signup.routes'),
  },
  {
    path: 'password',
    data: { public: true, bare: true },
    loadChildren: () => import('./pages/password/password.routes'),
  },
  // Emailed links that prove a mailbox: a lost second factor reset
  // (REQ-ACCT-REG-15) and a new alert address (REQ-NOTIF-MAIL-8).
  {
    path: 'recovery/confirm',
    title: msg('Reset two-step sign-in'),
    data: { public: true, bare: true, kind: 'mfa-recovery' },
    loadComponent: () =>
      import('./pages/link-confirm/link-confirm.page').then((m) => m.LinkConfirmPage),
  },
  {
    path: 'alert-email/confirm',
    title: msg('Confirm the alert address'),
    data: { public: true, bare: true, kind: 'alert-email' },
    loadComponent: () =>
      import('./pages/link-confirm/link-confirm.page').then((m) => m.LinkConfirmPage),
  },
  // The notices and the contact page (REQ-QUAL-COMP-7).
  {
    path: 'legal',
    data: { public: true, bare: true },
    loadChildren: () => import('./pages/legal/legal.routes'),
  },
  { path: '', pathMatch: 'full', loadChildren: () => import('./pages/home/home.routes') },
  {
    path: 'profile',
    data: { disclaimer: false },
    loadChildren: () => import('./pages/profile/profile.routes'),
  },
  // Your portfolios, moved from Profile to the Portfolio workspace (F3).
  { path: 'portfolios', loadChildren: () => import('./pages/portfolios/portfolios.routes') },
  { path: 'insights', loadChildren: () => import('./pages/insights/insights.routes') },
  // 13: the first-run guide, watchlists and price charts
  { path: 'welcome', loadChildren: () => import('./pages/welcome/welcome.routes') },
  // 23.17: the demo portfolio (sample data, never a real book)
  { path: 'demo', loadChildren: () => import('./pages/demo/demo.routes') },
  { path: 'watchlists', loadChildren: () => import('./pages/watchlists/watchlists.routes') },
  { path: 'charts', loadChildren: () => import('./pages/charts/charts.routes') },
  {
    path: 'admin/users',
    data: { disclaimer: false },
    canActivate: [adminGuard],
    loadChildren: () => import('./pages/admin-users/admin-users.routes'),
  },
  {
    path: 'admin/audit',
    data: { disclaimer: false },
    canActivate: [adminGuard],
    loadChildren: () => import('./pages/admin-audit/admin-audit.routes'),
  },
  // ---------------------------------------------------------------------------
  // Pages that moved in the 2026-12-05 information architecture. Old links,
  // bookmarks and notifications keep working.
  // The Dashboard folded into System > Overview (F22).
  { path: 'dashboard', pathMatch: 'full', redirectTo: movedTo('/health') },
  // Leaderboard, Trial results and Strategy review are views of Strategies (F2, F13).
  {
    path: 'leaderboard',
    pathMatch: 'full',
    redirectTo: movedTo('/strategies', { view: 'ranked' }),
  },
  { path: 'paper', pathMatch: 'full', redirectTo: movedTo('/strategies', { view: 'on-trial' }) },
  { path: 'shadow', pathMatch: 'full', redirectTo: movedTo('/strategies', { view: 'on-trial' }) },
  {
    // An old `/go-live?strategy=<id>` link opens that strategy's Review tab.
    path: 'go-live',
    pathMatch: 'full',
    redirectTo: ({ queryParams }) => {
      const { strategy, ...rest } = queryParams;
      const router = inject(Router);
      return typeof strategy === 'string' && strategy
        ? router.createUrlTree(['/strategies', strategy], { queryParams: { tab: 'review' } })
        : router.createUrlTree(['/strategies'], { queryParams: { ...rest, view: 'review' } });
    },
  },
  // Trade costs is the Journal's Costs tab, and an order opens under Orders (F16, F17).
  { path: 'trades', pathMatch: 'full', redirectTo: movedTo('/journal', { tab: 'costs' }) },
  {
    path: 'trades/orders/:clientId',
    redirectTo: ({ params, queryParams }) =>
      inject(Router).createUrlTree(['/orders', params['clientId']], { queryParams }),
  },
  { path: 'strategies', loadChildren: () => import('./pages/strategies/strategies.routes') },
  // Signal notifications written before 2026-09-29 link to /signals, which
  // never had a page: open the strategy they name.
  {
    path: 'signals',
    pathMatch: 'full',
    redirectTo: ({ queryParams }) => {
      const id = queryParams['strategy'];
      return typeof id === 'string' && id ? `/strategies/${encodeURIComponent(id)}` : '/';
    },
  },
  // Older notifications link to pages that never existed: open the page
  // the notify layer links to now.
  { path: 'alerts', pathMatch: 'full', redirectTo: '/notifications/price-alerts' },
  // Approvals is a tab of Orders (F1, F36).
  {
    path: 'approvals',
    pathMatch: 'full',
    redirectTo: movedTo('/orders', { tab: 'approvals' }),
  },
  { path: 'subscriptions', pathMatch: 'full', redirectTo: '/' },
  // A deputy's one page, without the app frame (REQ-OPS-ABS-1).
  {
    path: 'deputy',
    data: { bare: true },
    loadChildren: () => import('./pages/deputy/deputy.routes'),
  },
  { path: 'studio', loadChildren: () => import('./pages/studio/studio.routes') },
  { path: 'lab', loadChildren: () => import('./pages/lab/lab.routes') },
  {
    path: 'data',
    data: { disclaimer: false },
    loadChildren: () => import('./pages/data/data.routes'),
  },
  { path: 'orders', loadChildren: () => import('./pages/orders/orders.routes') },
  // 19.8: order tickets and suggested orders that wait for approval (F9)
  { path: 'tickets', loadChildren: () => import('./pages/tickets/tickets.routes') },
  // F52: the checklist of every step from paper to real money, per portfolio
  { path: 'going-live', loadChildren: () => import('./pages/going-live/going-live.routes') },
  {
    path: 'health',
    data: { disclaimer: false },
    canActivate: [adminGuard],
    loadChildren: () => import('./pages/health/health.routes'),
  },
  // 21.3.4: the live intraday engine, its stream and speed
  {
    path: 'live',
    canActivate: [adminGuard],
    loadChildren: () => import('./pages/live/live.routes'),
  },
  {
    path: 'settings',
    data: { disclaimer: false },
    loadChildren: () => import('./pages/settings/settings.routes'),
  },
  // ops: halts, schedule and backups, data quality, model versions, system settings
  { path: 'ops', loadChildren: () => import('./pages/ops/ops.routes') },
  { path: 'universes', loadChildren: () => import('./pages/universes/universes.routes') },
  {
    path: 'whats-new',
    data: { disclaimer: false },
    loadChildren: () => import('./pages/whats-new/whats-new.routes'),
  },
  {
    path: 'help',
    data: { disclaimer: false },
    loadChildren: () => import('./pages/help/help.routes'),
  },
  // 18.2: broker connections, the notification feed and the journal
  { path: 'connections', loadChildren: () => import('./pages/connections/connections.routes') },
  {
    path: 'notifications',
    loadChildren: () => import('./pages/notifications/notifications.routes'),
  },
  { path: 'journal', loadChildren: () => import('./pages/journal/journal.routes') },
  // Regular investing plans (Gap 2 of docs/requirements/lead.md)
  { path: 'plans', loadChildren: () => import('./pages/plans/plans.routes') },
  // 20: the AI assistant
  { path: 'assistant', loadChildren: () => import('./pages/assistant/assistant.routes') },
  // 20.7 and 20.8: event calendars and news, the screener
  { path: 'calendar', loadChildren: () => import('./pages/calendar/calendar.routes') },
  { path: 'screener', loadChildren: () => import('./pages/screener/screener.routes') },
  // 17.6: options research and strategies on paper (no real money)
  { path: 'options', loadChildren: () => import('./pages/options/options.routes') },
  {
    path: 'no-access',
    title: msg('No access'),
    data: { disclaimer: false },
    loadComponent: () => import('./pages/no-access.page').then((m) => m.NoAccessPage),
  },
  {
    path: '**',
    title: msg('Not found'),
    data: { disclaimer: false },
    loadComponent: () => import('./pages/not-found.page').then((m) => m.NotFoundPage),
  },
]);
