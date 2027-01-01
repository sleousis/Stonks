import type { ApiScope, MeView, Role } from '../../api/models';
import { t } from '../i18n/translate';
import type { RoutePermission } from './route-permissions.gen';

/**
 * Who may do what, mirrored from the server's policy (`stonks.auth.policy`)
 * so the console can hide or disable actions the user lacks. The server
 * still decides: this only saves a trader from filling in a form that ends
 * in a 403. Routes name their permission in openapi.json (`x-permission`),
 * collected in `route-permissions.gen.ts`: that file gives the permission
 * names, and `permissions.spec.ts` checks every route's permission has a
 * rule here, so a new server permission fails the build until it does.
 *
 * Step-up (a fresh second factor) is not checked here: the session
 * interceptor asks for a code when the API wants one.
 */
export type Permission =
  RoutePermission | 'subscription.auto_enable' | 'killswitch.global' | 'trading.stop_all';

interface Rule {
  roles: readonly Role[];
  /** Any one of these credential scopes grants it. */
  scopes: readonly ApiScope[];
  /** Only a signed-in browser session, never an API token. */
  sessionOnly?: boolean;
}

const ALL: readonly Role[] = ['viewer', 'trader', 'admin', 'deputy'];
/** Everyone but the deputy, who only stops trading (REQ-OPS-ABS-2). */
const USERS: readonly Role[] = ['viewer', 'trader', 'admin'];
const TRADERS: readonly Role[] = ['trader', 'admin'];
const ADMINS: readonly Role[] = ['admin'];
const ALL_SCOPES: readonly ApiScope[] = [
  'read',
  'paper',
  'trade',
  'lab',
  'admin',
  'lab_worker',
  'deploy_agent',
  'status_probe',
  'stop',
];

export const POLICY: Readonly<Record<Permission, Rule>> = {
  // Routes open to anyone: sign-up, the password reset and signing in itself.
  public: { roles: ALL, scopes: ALL_SCOPES },
  'auth.sign_in': { roles: ALL, scopes: ALL_SCOPES },
  'data.read': { roles: ALL, scopes: ['read'] },
  'portfolio.manage': { roles: TRADERS, scopes: ['trade'] },
  'portfolio.trade': { roles: TRADERS, scopes: ['trade'] },
  'subscription.auto_enable': { roles: TRADERS, scopes: ['trade'] },
  'connection.manage': { roles: TRADERS, scopes: ['trade'] },
  'lab.run': { roles: TRADERS, scopes: ['lab'] },
  // Press Stop trading. The deputy may, for every portfolio, and nothing else.
  'trading.stop': { roles: ['trader', 'admin', 'deputy'], scopes: ['trade', 'stop'] },
  'trading.stop_all': { roles: ['admin', 'deputy'], scopes: ['admin', 'stop'] },
  'killswitch.user': { roles: TRADERS, scopes: ['trade'] },
  'killswitch.resume': { roles: TRADERS, scopes: ['trade'] },
  'risk.reset': { roles: TRADERS, scopes: ['trade'] },
  'notifications.manage': { roles: TRADERS, scopes: ['trade'] },
  // Your own push devices, Telegram link and quiet hours: they touch only you.
  'notifications.self': { roles: USERS, scopes: ['read', 'paper', 'trade'] },
  'killswitch.global': { roles: ADMINS, scopes: ['admin'] },
  'strategy.promote': { roles: TRADERS, scopes: ['trade', 'admin'] },
  'strategy.go_live': { roles: TRADERS, scopes: ['trade', 'admin'] },
  'strategy.trial': { roles: TRADERS, scopes: ['lab', 'admin'] },
  'strategy.lockbox': { roles: TRADERS, scopes: ['lab'], sessionOnly: true },
  'strategy.accept_change': { roles: TRADERS, scopes: ['lab'], sessionOnly: true },
  'universe.admin': { roles: ADMINS, scopes: ['admin'] },
  'operations.run': { roles: ADMINS, scopes: ['admin'] },
  'backups.restore': { roles: ADMINS, scopes: ['admin'] },
  'portfolio.totals': { roles: ADMINS, scopes: ['admin'] },
  'users.read': { roles: ADMINS, scopes: ['admin'] },
  'users.manage': { roles: ADMINS, scopes: ['admin'] },
  // The people portal: a confirmation email or a test notification for a person.
  'users.support': { roles: ADMINS, scopes: ['admin'] },
  'audit.read': { roles: ADMINS, scopes: ['admin'] },
  'tokens.manage': { roles: USERS, scopes: ['read'], sessionOnly: true },
  'tokens.revoke': { roles: USERS, scopes: ALL_SCOPES },
  'mfa.recovery_codes': { roles: ALL, scopes: ['read'] },
  'password.change': { roles: ALL, scopes: ['read'] },
  // End your own sessions, tokens or Telegram link: asks for a fresh code.
  'access.end': { roles: ALL, scopes: ['read'], sessionOnly: true },
  'orders.approve': { roles: TRADERS, scopes: ['trade'], sessionOnly: true },
  // Let one blocked manual order through once (REQ-PORT-PRE-11).
  'risk.override': { roles: TRADERS, scopes: ['trade'], sessionOnly: true },
  'live.manage': { roles: TRADERS, scopes: ['trade'] },
  // Make a sealed record of your own portfolio public (REQ-LEAD-PUB-1).
  'records.publish': { roles: TRADERS, scopes: ['trade'], sessionOnly: true },
  'lab.worker': { roles: ADMINS, scopes: ['lab_worker'] },
  'status.read': { roles: ADMINS, scopes: ['status_probe', 'admin'] },
  'settings.read': { roles: ADMINS, scopes: ['admin'] },
  'settings.manage': { roles: ADMINS, scopes: ['admin'] },
  // Open sign-up: paper portfolios and notify or paper follows for every role
  // (no money moves); the person's own consents, export and deletion.
  'paper.manage': { roles: USERS, scopes: ['paper', 'trade'] },
  'account.self': { roles: ALL, scopes: ['read'], sessionOnly: true },
  'account.export': { roles: ALL, scopes: ['read'], sessionOnly: true },
  'account.delete': { roles: ALL, scopes: ['read'], sessionOnly: true },
  // Automatic deploys on the home PC: the deployer's machine token, and the
  // admins' Deploys view (roll back also needs a fresh second factor).
  'deploy.agent': { roles: ADMINS, scopes: ['deploy_agent'] },
  'deploy.manage': { roles: ADMINS, scopes: ['admin'] },
  'deploy.rollback': { roles: ADMINS, scopes: ['admin'] },
  'app.restart': { roles: ADMINS, scopes: ['admin', 'deploy_agent'] },
  // The Platform tab: host, GPU, containers and redacted log tails.
  'platform.read': { roles: ADMINS, scopes: ['admin'], sessionOnly: true },
};

/** Being a trader would be enough for this: a viewer can ask for that role. */
export function traderMay(permission: Permission): boolean {
  return POLICY[permission].roles.includes('trader');
}

/** True when `me` holds `permission` (false when nobody is signed in). */
export function allowed(me: MeView | null, permission: Permission): boolean {
  return denial(me, permission) === null;
}

/**
 * {@link denial} for an action whose button is left out: it names the role
 * and says how to get it (REQ-LAB-ROLE-12).
 */
export function roleRequest(me: MeView | null, permission: Permission): string | null {
  const why = denial(me, permission);
  const roles = POLICY[permission].roles;
  return why !== null && me && !roles.includes(me.role) && roles.includes('trader')
    ? t('This needs the Trader role. Ask an admin to give it to you.')
    : why;
}

/**
 * Why `me` may not do this, in a few plain words for a hint under a disabled
 * button, or null when allowed.
 */
export function denial(me: MeView | null, permission: Permission): string | null {
  const rule = POLICY[permission];
  if (!me) return t('Sign in to do this.');
  if (!rule.roles.includes(me.role)) {
    if (rule.roles.includes('viewer')) return t('Your role only stops trading.');
    return rule.roles.includes('trader') ? t('Traders and admins only.') : t('Admins only.');
  }
  if (!me.scopes.some((s) => rule.scopes.includes(s))) {
    return t('Your API token does not allow this. Sign in instead.');
  }
  if (rule.sessionOnly && me.via !== 'session') return t('Sign in with your password to do this.');
  return null;
}
