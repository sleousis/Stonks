import type { Routes } from '@angular/router';

import { adminGuard } from './core/auth/auth.guards';

/**
 * One lazy route file per page (`pages/<name>/<name>.routes.ts`). Page agents
 * add child routes inside their own route file, not here.
 *
 * Every route needs a signed-in user (or open reads in dev): app.config.ts
 * wraps this list with `protectRoutes()`. Mark a page `data: { public: true }`
 * to skip that, and `bare: true` to show it without the app frame.
 */
export const routes: Routes = [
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
  { path: '', pathMatch: 'full', loadChildren: () => import('./pages/home/home.routes') },
  { path: 'profile', loadChildren: () => import('./pages/profile/profile.routes') },
  { path: 'insights', loadChildren: () => import('./pages/insights/insights.routes') },
  // 13: the first-run guide, watchlists and price charts
  { path: 'welcome', loadChildren: () => import('./pages/welcome/welcome.routes') },
  // 23.17: the demo portfolio (sample data, never a real book)
  { path: 'demo', loadChildren: () => import('./pages/demo/demo.routes') },
  { path: 'watchlists', loadChildren: () => import('./pages/watchlists/watchlists.routes') },
  { path: 'charts', loadChildren: () => import('./pages/charts/charts.routes') },
  {
    path: 'leaderboard',
    title: 'Leaderboard',
    loadComponent: () =>
      import('./pages/strategies/leaderboard.page').then((m) => m.LeaderboardPage),
  },
  {
    path: 'admin/users',
    canActivate: [adminGuard],
    loadChildren: () => import('./pages/admin-users/admin-users.routes'),
  },
  // ---------------------------------------------------------------------------
  {
    path: 'dashboard',
    canActivate: [adminGuard],
    loadChildren: () => import('./pages/dashboard/dashboard.routes'),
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
  { path: 'approvals', pathMatch: 'full', redirectTo: '/tickets' },
  { path: 'subscriptions', pathMatch: 'full', redirectTo: '/' },
  { path: 'studio', loadChildren: () => import('./pages/studio/studio.routes') },
  { path: 'lab', loadChildren: () => import('./pages/lab/lab.routes') },
  { path: 'data', loadChildren: () => import('./pages/data/data.routes') },
  { path: 'orders', loadChildren: () => import('./pages/orders/orders.routes') },
  // 19.8: order tickets and suggested orders that wait for approval (F9)
  { path: 'tickets', loadChildren: () => import('./pages/tickets/tickets.routes') },
  // F52: the checklist of every step from paper to real money, per portfolio
  { path: 'going-live', loadChildren: () => import('./pages/going-live/going-live.routes') },
  // The Paper trading page (UX-09). Old /shadow links land on it.
  { path: 'paper', loadChildren: () => import('./pages/shadow/shadow.routes') },
  { path: 'shadow', redirectTo: 'paper' },
  // The admin's approval queue: go-live.routes.ts guards it for admins.
  { path: 'go-live', loadChildren: () => import('./pages/go-live/go-live.routes') },
  {
    path: 'health',
    canActivate: [adminGuard],
    loadChildren: () => import('./pages/health/health.routes'),
  },
  // 21.3.4: the live intraday engine, its stream and speed
  {
    path: 'live',
    canActivate: [adminGuard],
    loadChildren: () => import('./pages/live/live.routes'),
  },
  { path: 'settings', loadChildren: () => import('./pages/settings/settings.routes') },
  // ops: halts, schedule and backups, data quality, universes
  { path: 'ops', loadChildren: () => import('./pages/ops/ops.routes') },
  { path: 'universes', loadChildren: () => import('./pages/universes/universes.routes') },
  { path: 'help', loadChildren: () => import('./pages/help/help.routes') },
  // 18.2: broker connections, the notification feed, trade costs and journal
  { path: 'connections', loadChildren: () => import('./pages/connections/connections.routes') },
  {
    path: 'notifications',
    loadChildren: () => import('./pages/notifications/notifications.routes'),
  },
  { path: 'trades', loadChildren: () => import('./pages/trades/trades.routes') },
  { path: 'journal', loadChildren: () => import('./pages/journal/journal.routes') },
  // 20: the AI assistant
  { path: 'assistant', loadChildren: () => import('./pages/assistant/assistant.routes') },
  // 20.7 and 20.8: event calendars and news, the screener
  { path: 'calendar', loadChildren: () => import('./pages/calendar/calendar.routes') },
  { path: 'screener', loadChildren: () => import('./pages/screener/screener.routes') },
  // 17.6: options research (nothing trades options)
  { path: 'options', loadChildren: () => import('./pages/options/options.routes') },
  {
    path: 'no-access',
    title: 'No access',
    loadComponent: () => import('./pages/no-access.page').then((m) => m.NoAccessPage),
  },
  {
    path: '**',
    title: 'Not found',
    loadComponent: () => import('./pages/not-found.page').then((m) => m.NotFoundPage),
  },
];
