import type { MeView } from '../../api/models';
import { ADMIN, TRADER } from '../../../testing/auth-fixtures';
import { POLICY, allowed, denial } from './permissions';
import { ROUTE_PERMISSIONS } from './route-permissions.gen';

const VIEWER: MeView = { ...TRADER, role: 'viewer', scopes: ['read'] };

describe('permissions', () => {
  it('has a rule for every permission a route asks for', () => {
    for (const permission of Object.values(ROUTE_PERMISSIONS)) {
      expect(POLICY[permission], permission).toBeDefined();
    }
  });

  it('reads the route permissions from the contract', () => {
    // Approving can start real money: its own permission, with step-up on the server (STRAT3).
    expect(ROUTE_PERMISSIONS['POST /api/strategies/{strategy_id}/promote']).toBe(
      'strategy.go_live',
    );
    expect(ROUTE_PERMISSIONS['POST /api/ticks']).toBe('operations.run');
  });

  it('lets traders approve strategies and override their own order alone (S10)', () => {
    for (const p of ['strategy.go_live', 'strategy.promote', 'risk.override'] as const) {
      expect(allowed(TRADER, p), p).toBe(true);
      expect(allowed(ADMIN, p), p).toBe(true);
      expect(denial(VIEWER, p), p).toBe('Traders and admins only.');
    }
  });

  it('keeps universes and operations with admins', () => {
    expect(allowed(ADMIN, 'universe.admin')).toBe(true);
    expect(allowed(TRADER, 'universe.admin')).toBe(false);
    expect(allowed(VIEWER, 'operations.run')).toBe(false);
    expect(denial(TRADER, 'operations.run')).toBe('Admins only.');
  });

  it('lets traders run the lab and manage connections, not viewers', () => {
    expect(allowed(TRADER, 'lab.run')).toBe(true);
    expect(allowed(TRADER, 'connection.manage')).toBe(true);
    expect(denial(VIEWER, 'lab.run')).toBe('Traders and admins only.');
  });

  it('checks the credential scopes, not only the role', () => {
    const readOnlyToken: MeView = { ...ADMIN, via: 'token', scopes: ['read'] };
    expect(allowed(readOnlyToken, 'strategy.promote')).toBe(false);
    expect(denial(readOnlyToken, 'strategy.promote')).toContain('API token');
  });

  it('keeps token management to browser sessions', () => {
    expect(allowed(TRADER, 'tokens.manage')).toBe(true);
    expect(allowed({ ...TRADER, via: 'token' }, 'tokens.manage')).toBe(false);
  });

  it('lets a deputy stop trading and nothing that raises risk (REQ-OPS-ABS-2)', () => {
    const deputy: MeView = { ...TRADER, role: 'deputy', scopes: ['read', 'stop'] };
    const held = (Object.keys(POLICY) as (keyof typeof POLICY)[]).filter((p) => allowed(deputy, p));
    expect(held.sort()).toEqual([
      'access.end',
      'account.delete',
      'account.export',
      'account.self',
      'auth.sign_in',
      'data.read',
      'mfa.recovery_codes',
      'password.change',
      'public',
      'trading.stop',
      'trading.stop_all',
    ]);
  });

  it('denies everything when nobody is signed in', () => {
    expect(allowed(null, 'data.read')).toBe(false);
    expect(denial(null, 'lab.run')).toBe('Sign in to do this.');
  });
});
