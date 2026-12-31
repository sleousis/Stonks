import type { Permission } from '../core/auth/permissions';
import type { Feature } from '../core/features/feature-flags.service';
import { msg } from '../core/i18n/translate';

/**
 * The workspaces across the top of the console. Each holds a handful of
 * pages, shown as tabs in the chrome bar:
 * - `Trade`: your day, your orders and your journal;
 * - `Markets`: prices, lists, events, screens and options;
 * - `Strategies`: find, build and test strategies;
 * - `Portfolio`: your money, the road to real money and Stop and resume;
 * - `System`: the operator pages, admins only;
 * - `Account`: the avatar menu only, never a tab row.
 */
export type Workspace = 'Trade' | 'Markets' | 'Strategies' | 'Portfolio' | 'System' | 'Account';

/** The workspaces with tabs, in the switcher's order. */
export type TabWorkspace = Exclude<Workspace, 'Account'>;

/** The workspaces in the switcher, in order, with a one-line blurb. */
export const WORKSPACES: readonly { name: TabWorkspace; blurb: string }[] = [
  { name: 'Trade', blurb: msg('Your day, your orders and your journal') },
  { name: 'Markets', blurb: msg('Prices, lists, events and screens') },
  { name: 'Strategies', blurb: msg('Find, build and test strategies') },
  { name: 'Portfolio', blurb: msg('Your money and the road to real money') },
  { name: 'System', blurb: msg('Health, schedule, data and people') },
];

/** The workspace names, marked for the catalogue; shown as `{{ ws.name | t }}`. */
export const WORKSPACE_WORDS: readonly string[] = [
  msg('Trade'),
  msg('Markets'),
  msg('Strategies'),
  msg('Portfolio'),
  msg('System'),
  msg('Account'),
];

/** One page in the navigation. `key` is the "g then key" keyboard shortcut. */
export interface NavItem {
  path: string;
  label: string;
  key?: string;
  workspace: Workspace;
  /** Shown only to users with this permission (the page is for doing, not reading). */
  permission?: Permission;
  /** Shown to admins only (the route or the API still checks). */
  adminOnly?: boolean;
  /** Hidden while the server has this feature off (F42). */
  feature?: Feature;
  /** Shown only while the Stop trading control shows (F101: one rule for the strip, the palette and the tab). */
  stopGated?: boolean;
  /**
   * Other addresses this item holds, so the right tab stays marked: pages
   * that fold into it (Broker connections into Going live) and old
   * addresses that still open.
   */
  also?: readonly string[];
  /** Extra words that find it in the command palette, in English and Greek. */
  keywords?: readonly string[];
}

/**
 * The navigation, by workspace and in tab order (the critique's simplified
 * information architecture, 2026-12-05). Words follow
 * docs/design/vocabulary.md: "live" only for real money.
 */
export const NAV_ITEMS: readonly NavItem[] = [
  // Trade: your day, your orders and your journal.
  {
    path: '/',
    label: msg('Today'),
    key: 'm',
    workspace: 'Trade',
    keywords: [msg('home'), msg('day')],
  },
  {
    // Approvals is an Orders tab now, so the badge for waiting tickets sits here (F1).
    path: '/orders',
    label: msg('Orders'),
    key: 'o',
    workspace: 'Trade',
    also: ['/tickets'],
    keywords: [msg('trades'), msg('fills'), msg('approvals'), msg('tickets'), msg('trading runs')],
  },
  {
    path: '/journal',
    label: msg('Journal'),
    key: 't',
    workspace: 'Trade',
    also: ['/trades'],
    keywords: [
      msg('round trips'),
      msg('playbooks'),
      msg('review'),
      msg('costs'),
      msg('trade costs'),
      msg('slippage'),
    ],
  },

  // Markets: prices, lists, events, screens and options (F30).
  {
    path: '/charts',
    label: msg('Charts'),
    key: 'z',
    workspace: 'Markets',
    keywords: [msg('price')],
  },
  {
    path: '/watchlists',
    label: msg('Watchlists'),
    key: 'x',
    workspace: 'Markets',
    keywords: [msg('tickers'), msg('lists'), msg('my lists')],
  },
  {
    path: '/calendar',
    label: msg('Calendar'),
    workspace: 'Markets',
    keywords: [
      msg('earnings'),
      msg('dividends'),
      msg('economic'),
      msg('news'),
      msg('sentiment'),
      msg('market calendar'),
    ],
  },
  {
    path: '/screener',
    label: msg('Screener'),
    key: 'f',
    workspace: 'Markets',
    keywords: [msg('screen'), msg('filter'), msg('fundamentals')],
  },
  {
    path: '/options',
    label: msg('Options'),
    workspace: 'Markets',
    feature: 'options',
    keywords: [
      msg('chain'),
      msg('greeks'),
      msg('payoff'),
      msg('calls'),
      msg('puts'),
      msg('implied vol'),
    ],
  },

  // Strategies: find, build and test strategies.
  {
    // One list with the views All, Ranked, On trial and To review (F2, F13).
    path: '/strategies',
    label: msg('Strategies'),
    key: 's',
    workspace: 'Strategies',
    also: ['/leaderboard', '/paper', '/shadow', '/go-live'],
    keywords: [msg('follow'), msg('ranked'), msg('on trial'), msg('to review')],
  },
  {
    path: '/studio',
    label: msg('Strategy Studio'),
    key: 'u',
    workspace: 'Strategies',
    permission: 'lab.run',
    keywords: [msg('studio'), 'build', msg('build a strategy'), msg('rules'), msg('new strategy')],
  },
  {
    path: '/lab',
    label: msg('Lab'),
    key: 'l',
    workspace: 'Strategies',
    permission: 'lab.run',
    keywords: [msg('backtest'), msg('test in the lab')],
  },
  {
    // Made and used in research (F62, owner's choice): every lab user sees them.
    path: '/universes',
    label: msg('Universes'),
    key: 'v',
    workspace: 'Strategies',
    permission: 'lab.run',
    keywords: [msg('universe'), msg('index'), msg('baskets')],
  },
  {
    path: '/strategies/models',
    also: ['/ops/models'],
    label: msg('Model versions'),
    workspace: 'Strategies',
    adminOnly: true,
    feature: 'models',
    keywords: [msg('retrain'), msg('candidates'), msg('swap')],
  },
  {
    path: '/assistant',
    label: msg('Assistant'),
    key: 'y',
    workspace: 'Strategies',
    feature: 'assistant',
    keywords: [msg('chat'), msg('ask'), msg('ai')],
  },

  // Portfolio: your money, the road to real money and Stop and resume.
  {
    path: '/insights',
    label: msg('Overview'),
    key: 'e',
    workspace: 'Portfolio',
    keywords: [
      msg('portfolio'),
      msg('insights'),
      msg('risk'),
      msg('value'),
      msg('tax'),
      msg('cash flows'),
      msg('correlation'),
      msg('diversification'),
      msg('moves together'),
    ],
  },
  {
    // Moved from Profile (F3): your books sit with your money.
    path: '/portfolios',
    label: msg('Portfolios'),
    workspace: 'Portfolio',
    keywords: [msg('books'), msg('new portfolio'), msg('rename'), msg('paper portfolio')],
  },
  {
    // A set amount on a schedule (Gap 2 of docs/requirements/lead.md).
    path: '/plans',
    label: msg('Regular investing'),
    workspace: 'Portfolio',
    keywords: [msg('plan'), msg('monthly'), msg('savings plan'), msg('deposit'), msg('reminder')],
  },
  {
    // Broker connections and real-money settings fold into it (F3).
    path: '/going-live',
    label: msg('Going live'),
    workspace: 'Portfolio',
    also: ['/connections', '/profile/live'],
    keywords: [
      msg('real money'),
      msg('broker'),
      msg('broker connections'),
      msg('checklist'),
      msg('stage'),
    ],
  },
  {
    // The same place for every role (F33); admins also get every scope in System.
    path: '/ops/halts',
    label: msg('Stop and resume'),
    key: 'k',
    workspace: 'Portfolio',
    permission: 'killswitch.user',
    stopGated: true,
    keywords: [msg('halts'), 'kill switch', msg('stop trading'), msg('resume'), msg('breaker')],
  },

  // System: the operator pages, admins only.
  {
    // Health, with what the old Dashboard added (F22). One name: Dashboard (ux-ease).
    path: '/health',
    label: msg('Dashboard'),
    key: 'h',
    workspace: 'System',
    adminOnly: true,
    also: ['/dashboard', '/ops/logs'],
    keywords: [
      msg('health'),
      msg('overview'),
      msg('system overview'),
      msg('status'),
      msg('checks'),
    ],
  },
  {
    path: '/ops/schedule',
    label: msg('Schedule'),
    key: 'j',
    workspace: 'System',
    adminOnly: true,
    // Deploys (automatic updates) sits beside the schedule and backups.
    also: ['/ops/deploys'],
    keywords: [msg('backups'), msg('scheduler')],
  },
  {
    // Every background job with its live progress (docs/design/live-progress.md).
    path: '/ops/jobs',
    label: msg('Jobs'),
    workspace: 'System',
    adminOnly: true,
    keywords: [
      msg('jobs'),
      msg('progress'),
      msg('running'),
      msg('background'),
      msg('lab runs'),
      msg('queue'),
    ],
  },
  {
    path: '/data',
    label: msg('Data'),
    key: 'a',
    workspace: 'System',
    adminOnly: true,
    also: ['/ops/data-quality'],
    keywords: [
      msg('prices'),
      msg('update data'),
      msg('data quality'),
      msg('backfill'),
      msg('vendor calls'),
    ],
  },
  {
    path: '/live',
    label: msg('Intraday engine'),
    workspace: 'System',
    adminOnly: true,
    feature: 'intraday',
    keywords: [msg('intraday'), msg('stream'), msg('latency'), msg('engine')],
  },
  {
    path: '/ops/halts/all',
    label: msg('Halts'),
    workspace: 'System',
    adminOnly: true,
    keywords: [msg('all halts'), 'kill switch', msg('stop trading'), msg('resume'), msg('breaker')],
  },
  {
    path: '/admin/users',
    label: msg('People'),
    key: 'r',
    workspace: 'System',
    adminOnly: true,
    // The audit log opens from People (the System row keeps to eight tabs, F28).
    also: ['/admin/audit'],
    keywords: [
      msg('users'),
      msg('roles'),
      msg('add person'),
      msg('invite'),
      msg('new sign-ups'),
      msg('sign-ups'),
      msg('approve account'),
      msg('waiting for approval'),
      msg('audit log'),
      msg('who did what'),
    ],
  },
  {
    // Moved from Account > Settings (F24).
    path: '/ops/settings',
    label: msg('Settings'),
    key: ',',
    workspace: 'System',
    adminOnly: true,
    keywords: [
      msg('system settings'),
      msg('risk policy'),
      msg('trading run'),
      msg('alert routing'),
      msg('cost models'),
      msg('data plan'),
      msg('data licence'),
    ],
  },

  // Account: the avatar menu only.
  {
    path: '/profile',
    label: msg('Profile'),
    key: 'p',
    workspace: 'Account',
    // Old /settings links: Display and the trader's own limits (F24).
    also: ['/settings'],
    keywords: [
      msg('password'),
      msg('security'),
      msg('display'),
      msg('settings'),
      msg('api tokens'),
      msg('my data'),
      msg('download my data'),
      msg('export'),
      msg('delete account'),
      msg('limits'),
    ],
  },
  {
    // The bell opens the feed too; the menu, the palette and g n find it.
    path: '/notifications',
    label: msg('Notifications'),
    key: 'n',
    workspace: 'Account',
    keywords: [msg('alerts'), msg('feed'), msg('bell'), msg('delivery')],
  },
  {
    // One press from the menus and first in the search box (REQ-UX-NAV-14).
    path: '/notifications/price-alerts',
    label: msg('Price alerts'),
    workspace: 'Account',
    keywords: [
      msg('alerts'),
      msg('alert me'),
      msg('target price'),
      msg('price level'),
      msg('new alert'),
    ],
  },
  {
    path: '/whats-new',
    label: msg("What's new"),
    workspace: 'Account',
    keywords: [msg('updates'), msg('changes'), msg('news'), msg('version'), msg('release')],
  },
  {
    path: '/welcome',
    label: msg('Get set up'),
    workspace: 'Account',
    keywords: [msg('start'), msg('guide'), msg('welcome')],
  },
  {
    path: '/help/glossary',
    label: msg('Help'),
    key: 'i',
    workspace: 'Account',
    also: ['/help'],
    keywords: [msg('glossary'), msg('words'), msg('definitions'), msg('how do i')],
  },
];

/** What the nav needs to know about the user. `SessionService` fits. */
export interface NavViewer {
  can(permission: Permission): boolean;
  isAdmin(): boolean;
  /** False when the server has the feature off. Missing: every feature counts as on. */
  hasFeature?(feature: Feature): boolean;
  /** Whether the Stop trading control shows. Missing: it shows. */
  stopShown?(): boolean;
}

/**
 * The viewer the nav, the palette and the shortcuts filter with. Open reads
 * (the dev profile, nobody signed in) show everything, as the server lets
 * every call through there. `features` hides items whose feature is off,
 * `stop` hides Stop and resume while there is nothing to stop.
 */
export function navViewer(
  session: {
    me(): unknown;
    canRead(): boolean;
    can(permission: Permission): boolean;
    isAdmin(): boolean;
  },
  features?: { on(feature: Feature): boolean },
  stop?: { show(): boolean },
): NavViewer {
  const open = () => session.me() === null && session.canRead();
  return {
    can: (permission) => open() || session.can(permission),
    isAdmin: () => open() || session.isAdmin(),
    hasFeature: (feature) => features?.on(feature) ?? true,
    stopShown: () => open() || (stop?.show() ?? true),
  };
}

/** May this user see the item? Reads signals, so it is reactive inside `computed()`. */
export function navItemVisible(item: NavItem, viewer: NavViewer): boolean {
  if (item.adminOnly && !viewer.isAdmin()) return false;
  if (item.permission && !viewer.can(item.permission)) return false;
  if (item.feature && viewer.hasFeature && !viewer.hasFeature(item.feature)) return false;
  if (item.stopGated && viewer.stopShown && !viewer.stopShown()) return false;
  return true;
}

/** Does `base` hold `path` (the page itself or a page below it)? */
function under(base: string, path: string): boolean {
  return base === '/' ? path === '/' : path === base || path.startsWith(base + '/');
}

/** How closely `item` holds `path`: the length of its longest matching address, or -1. */
function reach(item: NavItem, path: string): number {
  let best = -1;
  for (const base of [item.path, ...(item.also ?? [])]) {
    if (under(base, path) && base.length > best) best = base.length;
  }
  return best;
}

function bare(url: string): string {
  return url.split(/[?#]/)[0] || '/';
}

/** The item that matches `url` best (the longest address that prefixes it) among `items`. */
export function itemForUrl(url: string, items: readonly NavItem[] = NAV_ITEMS): NavItem | null {
  const path = bare(url);
  let best: NavItem | null = null;
  let length = -1;
  for (const item of items) {
    const r = reach(item, path);
    if (r > length) {
      best = item;
      length = r;
    }
  }
  return best;
}

/**
 * The workspaces whose item matches `url` best (the longest address that
 * prefixes it). Two items that hold the same address give both.
 */
export function workspacesForUrl(url: string, items: readonly NavItem[] = NAV_ITEMS): Workspace[] {
  const path = bare(url);
  let best = -1;
  let found: Workspace[] = [];
  for (const item of items) {
    const r = reach(item, path);
    if (r < 0) continue;
    if (r > best) {
      best = r;
      found = [item.workspace];
    } else if (r === best && !found.includes(item.workspace)) {
      found.push(item.workspace);
    }
  }
  return found;
}

/** The first workspace whose item matches `url` best, or null. */
export function workspaceForUrl(
  url: string,
  items: readonly NavItem[] = NAV_ITEMS,
): Workspace | null {
  return workspacesForUrl(url, items)[0] ?? null;
}
