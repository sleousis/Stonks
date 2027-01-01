import { searchWords } from '../core/commands/search-words';
import {
  NAV_ITEMS,
  WORKSPACES,
  itemForUrl,
  navItemVisible,
  navViewer,
  workspaceForUrl,
  workspacesForUrl,
} from './nav-items';

describe('nav items', () => {
  it('has the workspaces of the simplified information architecture, in order', () => {
    expect(WORKSPACES.map((w) => w.name)).toEqual([
      'Trade',
      'Markets',
      'Strategies',
      'Portfolio',
      'System',
    ]);
    const tabs = (ws: string) => NAV_ITEMS.filter((i) => i.workspace === ws).map((i) => i.label);
    expect(tabs('Trade')).toEqual(['Today', 'Orders', 'Journal']);
    expect(tabs('Markets')).toEqual(['Charts', 'Watchlists', 'Calendar', 'Screener', 'Options']);
    expect(tabs('Strategies')).toEqual([
      'Strategies',
      'Strategy Studio',
      'Lab',
      'Universes',
      'Model versions',
      'Assistant',
    ]);
    expect(tabs('Portfolio')).toEqual([
      'Overview',
      'Portfolios',
      'Regular investing',
      'Going live',
      'Stop and resume',
    ]);
    expect(tabs('System')).toEqual([
      'Dashboard',
      'Schedule',
      'Jobs',
      'Data',
      'Intraday engine',
      'Halts',
      'People',
      'Settings',
    ]);
    expect(tabs('Account')).toEqual([
      'Profile',
      'Notifications',
      'Price alerts',
      "What's new",
      'Get set up',
      'Help',
    ]);
  });

  it('finds the workspace of the page on screen, by the longest matching path', () => {
    expect(workspaceForUrl('/')).toBe('Trade');
    expect(workspaceForUrl('/orders/fills')).toBe('Trade');
    expect(workspaceForUrl('/orders/c-123')).toBe('Trade');
    expect(workspaceForUrl('/journal/trades/7')).toBe('Trade');
    expect(workspaceForUrl('/charts/AAA.US')).toBe('Markets');
    expect(workspaceForUrl('/watchlists')).toBe('Markets');
    expect(workspaceForUrl('/strategies/momentum_1a2b3c4d')).toBe('Strategies');
    expect(workspaceForUrl('/lab/ledger?x=1')).toBe('Strategies');
    expect(workspaceForUrl('/universes/sp500')).toBe('Strategies');
    expect(workspaceForUrl('/ops/models')).toBe('Strategies');
    expect(workspaceForUrl('/insights/tax')).toBe('Portfolio');
    expect(workspaceForUrl('/ops/halts')).toBe('Portfolio');
    expect(workspaceForUrl('/portfolios')).toBe('Portfolio');
    expect(workspaceForUrl('/ops/halts/all')).toBe('System');
    expect(workspaceForUrl('/ops/schedule')).toBe('System');
    expect(workspaceForUrl('/ops/jobs')).toBe('System');
    expect(workspaceForUrl('/ops/settings')).toBe('System');
    expect(workspaceForUrl('/notifications/settings')).toBe('Account');
    expect(workspaceForUrl('/nowhere')).toBeNull();
    expect(workspacesForUrl('/nowhere')).toEqual([]);
  });

  it('keeps the right tab marked on pages that folded into another', () => {
    expect(itemForUrl('/tickets')?.label).toBe('Orders');
    expect(itemForUrl('/connections/import')?.label).toBe('Going live');
    expect(itemForUrl('/profile/live/pf_1')?.label).toBe('Going live');
    expect(itemForUrl('/profile')?.label).toBe('Profile');
    expect(itemForUrl('/ops/data-quality')?.label).toBe('Data');
    expect(itemForUrl('/settings')?.label).toBe('Profile');
    expect(itemForUrl('/help')?.label).toBe('Help');
  });

  it('finds the item of a sub-page', () => {
    expect(itemForUrl('/orders/ticks')?.label).toBe('Orders');
    expect(itemForUrl('/')?.label).toBe('Today');
    expect(itemForUrl('/nowhere')).toBeNull();
  });

  it('keeps every workspace to a handful of tabs (F28)', () => {
    for (const ws of WORKSPACES) {
      const items = NAV_ITEMS.filter((i) => i.workspace === ws.name);
      expect(items.length).toBeGreaterThan(0);
      expect(items.length).toBeLessThanOrEqual(ws.name === 'System' ? 8 : 6);
    }
  });

  it('keeps every page path once, and every shortcut once', () => {
    const paths = NAV_ITEMS.map((i) => i.path);
    expect(new Set(paths).size).toBe(paths.length);
    const keys = NAV_ITEMS.flatMap((i) => (i.key ? [i.key] : []));
    expect(new Set(keys).size).toBe(keys.length);
  });

  it('keeps "live" for real money only (F13)', () => {
    const labels = NAV_ITEMS.map((i) => i.label);
    for (const old of [
      // Renamed by docs/design/ux-ease.md: Lists, Users, System settings.
      'Lists',
      'Users',
      'System settings',
      'Trial results',
      'Strategy review',
      'Leaderboard',
      'Insights',
      'Trade costs',
      'Approvals',
      'Research',
    ]) {
      expect(labels).not.toContain(old);
    }
    const live = NAV_ITEMS.filter((i) => /\blive\b/i.test(i.label)).map((i) => i.label);
    expect(live).toEqual(['Going live']);
  });

  it('uses one name per page and keeps the old word as a palette keyword (ux-ease)', () => {
    const byPath = (path: string) => NAV_ITEMS.find((i) => i.path === path)!;
    const cases: [string, string, string][] = [
      ['/health', 'Dashboard', 'overview'],
      ['/watchlists', 'Watchlists', 'lists'],
      ['/admin/users', 'People', 'users'],
      ['/ops/settings', 'Settings', 'system settings'],
    ];
    for (const [path, label, old] of cases) {
      expect(byPath(path).label, path).toBe(label);
      expect(searchWords({ id: `page.${path}` }), path).toContain(old);
    }
    // Portfolio's Overview is the only Overview left.
    expect(NAV_ITEMS.filter((i) => i.label === 'Overview').map((i) => i.path)).toEqual([
      '/insights',
    ]);
  });

  it('hides an item whose feature is off', () => {
    const assistant = NAV_ITEMS.find((i) => i.path === '/assistant')!;
    const viewer = { can: () => true, isAdmin: () => false };
    expect(navItemVisible(assistant, viewer)).toBe(true);
    expect(navItemVisible(assistant, { ...viewer, hasFeature: () => false })).toBe(false);
  });

  it('shows Stop and resume by the same rule as the Stop button (F101)', () => {
    const stop = NAV_ITEMS.find((i) => i.path === '/ops/halts')!;
    const viewer = { can: () => true, isAdmin: () => false };
    expect(navItemVisible(stop, { ...viewer, stopShown: () => true })).toBe(true);
    expect(navItemVisible(stop, { ...viewer, stopShown: () => false })).toBe(false);
    expect(navItemVisible(stop, { ...viewer, can: () => false })).toBe(false);
  });

  it('shows everything under open reads, and follows the Stop rule once signed in', () => {
    const stop = NAV_ITEMS.find((i) => i.path === '/ops/halts')!;
    const session = {
      me: () => null,
      canRead: () => true,
      can: () => false,
      isAdmin: () => false,
    };
    expect(navItemVisible(stop, navViewer(session, undefined, { show: () => false }))).toBe(true);
    const signedIn = { ...session, me: () => ({}), can: () => true };
    expect(navItemVisible(stop, navViewer(signedIn, undefined, { show: () => false }))).toBe(false);
  });
});
