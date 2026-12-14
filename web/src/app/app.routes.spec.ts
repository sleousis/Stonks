import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, type Route, type Routes, provideRouter } from '@angular/router';

import type { MeView } from './api/models';
import { routes } from './app.routes';
import { adminGuard } from './core/auth/auth.guards';
import { consentGuard } from './core/auth/consent.guard';
import { passwordGuard } from './core/auth/password.guard';
import { type Permission, allowed } from './core/auth/permissions';
import { SessionService } from './core/auth/session.service';
import opsRoutes from './pages/ops/ops.routes';
import ordersRoutes from './pages/orders/orders.routes';
import settingsRoutes from './pages/settings/settings.routes';
import strategiesRoutes from './pages/strategies/strategies.routes';
import { NAV_ITEMS } from './shell/nav-items';
import { ADMIN, TRADER } from '../testing/auth-fixtures';

/**
 * Nav items whose route stays open while the nav shows them to fewer
 * people: the page itself says what each person may do, and the API checks.
 */
const OPEN_TO_TRADERS = new Set(['/data', '/universes', '/ops/halts', '/ops/jobs']);

function guarded(route: Route | undefined): boolean {
  return !!route?.canActivate?.includes(adminGuard);
}

/** The route for a nav path, top level or one ops child, and whether a guard covers it. */
function adminGuarded(path: string): boolean {
  const bare = path.replace(/^\//, '');
  const [first, ...rest] = bare.split('/');
  if (guarded(routes.find((r) => r.path === bare))) return true;
  if (guarded(routes.find((r) => r.path === first))) return true;
  if (first === 'ops' && rest.length)
    return guarded(opsRoutes.find((r) => r.path === rest.join('/')));
  if (first === 'strategies' && rest.length)
    return guarded(strategiesRoutes.find((r) => r.path === rest.join('/')));
  return false;
}

describe('app routes', () => {
  it('guards every admin-only nav page', () => {
    const open = NAV_ITEMS.filter((i) => i.adminOnly && !OPEN_TO_TRADERS.has(i.path))
      .map((i) => i.path)
      .filter((p) => !adminGuarded(p));
    expect(open).toEqual([]);
  });

  it('leaves Stop and resume open for a trader, and guards every scope for admins', () => {
    expect(adminGuarded('/ops/halts')).toBe(false);
    expect(adminGuarded('/ops/halts/all')).toBe(true);
    expect(adminGuarded('/ops/settings')).toBe(true);
  });

  it('shows every admin-guarded page only to admins in the nav', () => {
    const shownToAll = NAV_ITEMS.filter((i) => !i.adminOnly)
      .map((i) => i.path)
      .filter((p) => adminGuarded(p));
    expect(shownToAll).toEqual([]);
  });

  it('asks for the current notices on every app page, never on the public ones', () => {
    const pages = routes.filter((r) => r.redirectTo === undefined);
    const unguarded = pages
      .filter((r) => !r.data?.['public'])
      .filter((r) => !r.canActivate?.includes(consentGuard))
      .map((r) => r.path);
    expect(unguarded).toEqual([]);
    for (const path of ['login', 'landing', 'signup', 'password', 'legal']) {
      const route = routes.find((r) => r.path === path)!;
      expect(route.data?.['public']).toBe(true);
      expect(route.canActivate ?? []).not.toContain(consentGuard);
    }
    // Sign-in first: the consent check runs before the page's own guard.
    expect(routes.find((r) => r.path === 'admin/users')?.canActivate?.slice(0, 2)).toEqual([
      passwordGuard,
      consentGuard,
    ]);
  });

  it('drops the not-advice line only from pages with no strategy, signal or result (REQ-QUAL-COMP-1)', () => {
    const without = routes.filter((r) => r.data?.['disclaimer'] === false).map((r) => r.path);
    expect(without.sort()).toEqual(
      [
        'admin/audit',
        'admin/users',
        'data',
        'health',
        'help',
        'no-access',
        'profile',
        'settings',
        'whats-new',
        '**',
      ].sort(),
    );
  });

  it('opens an order under Orders, after the Orders views', () => {
    const paths = ordersRoutes.map((r) => r.path);
    expect(paths.at(-1)).toBe(':clientId');
  });
});

@Component({ selector: 'app-stub', template: '<h1>Page</h1>' })
class Stub {}

/**
 * The app's redirects over stub pages: every moved page lands where the
 * critique's information architecture put it (2026-12-05), with its query.
 */
describe('moved pages', () => {
  const me = signal<MeView | null>(TRADER);

  /** The app's redirect routes, plus a stub for every page they land on. */
  function stubbed(): Routes {
    const redirects = routes.filter((r) => r.redirectTo !== undefined);
    const pages = [
      'health',
      'strategies',
      'strategies/:id',
      'journal',
      'orders',
      'orders/:clientId',
      'notifications/price-alerts',
      'ops/settings',
      'strategies/models',
      'going-live',
      'profile',
      '',
    ].map((path) => ({ path, pathMatch: 'full' as const, component: Stub }));
    // /settings with the real guard from settings.routes.ts.
    const settings: Route = {
      ...settingsRoutes[0],
      path: 'settings',
      loadComponent: undefined,
      component: Stub,
    };
    // /ops/models with the real redirect from ops.routes.ts.
    const ops: Route = { path: 'ops', children: opsRoutes.filter((r) => r.redirectTo) };
    return [...redirects, ...pages, settings, ops];
  }

  beforeEach(() => {
    me.set(TRADER);
    TestBed.configureTestingModule({
      providers: [
        provideRouter(stubbed()),
        {
          provide: SessionService,
          useValue: {
            me,
            canRead: () => true,
            isAdmin: () => me()?.role === 'admin',
            can: (p: Permission) => allowed(me(), p),
            load: () => Promise.resolve('signed-in'),
          },
        },
      ],
    });
  });

  async function land(url: string): Promise<string> {
    const router = TestBed.inject(Router);
    await router.navigateByUrl(url);
    return router.url;
  }

  it('sends the Dashboard to System > Overview (F22)', async () => {
    expect(await land('/dashboard?portfolio_id=pf_1')).toBe('/health?portfolio_id=pf_1');
  });

  it('opens Leaderboard, Trial results and Strategy review as Strategies views (F2)', async () => {
    expect(await land('/leaderboard')).toBe('/strategies?view=ranked');
    expect(await land('/paper')).toBe('/strategies?view=on-trial');
    expect(await land('/shadow?strategy=mom')).toBe('/strategies?strategy=mom&view=on-trial');
    expect(await land('/go-live')).toBe('/strategies?view=review');
  });

  it("sends an old /go-live?strategy= link to that strategy's Review tab", async () => {
    expect(await land('/go-live?strategy=value_1a2b3c4d')).toBe(
      '/strategies/value_1a2b3c4d?tab=review',
    );
  });

  it('opens an order under Orders and Trade costs as the Journal Costs tab (F16, F17)', async () => {
    expect(await land('/trades/orders/c-123')).toBe('/orders/c-123');
    expect(await land('/trades')).toBe('/journal?tab=costs');
  });

  it('opens Approvals as a tab of Orders', async () => {
    expect(await land('/approvals')).toBe('/orders?tab=approvals');
  });

  it('keeps the older notification links working', async () => {
    expect(await land('/alerts')).toBe('/notifications/price-alerts');
    expect(await land('/signals?strategy=mom_1')).toBe('/strategies/mom_1');
    expect(await land('/subscriptions')).toBe('/');
  });

  it('sends System settings to /ops/settings and a trader from /settings to Profile (F24)', async () => {
    expect(await land('/settings?tab=system')).toBe('/ops/settings');
    expect(await land('/settings')).toBe('/profile#display');
    // Your own limits are on Going live now (F3).
    expect(await land('/settings?tab=risk')).toBe('/going-live#limits');
  });

  it('sends an admin from /settings to Display on Profile too', async () => {
    me.set(ADMIN);
    expect(await land('/settings')).toBe('/profile#display');
    expect(await land('/settings?tab=system')).toBe('/ops/settings');
  });

  it('sends the old Model versions address under Strategies (F62)', async () => {
    me.set(ADMIN);
    expect(await land('/ops/models')).toBe('/strategies/models');
  });
});

describe('orders child routes', () => {
  it('redirects old suggested-order links to Approvals', () => {
    const shell = ordersRoutes[0];
    const drafts = shell.children?.find((r) => r.path === 'drafts');
    expect(drafts?.redirectTo).toBe('/orders?tab=approvals');
  });
});
