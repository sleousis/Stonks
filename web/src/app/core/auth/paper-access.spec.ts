import type { MeView } from '../../api/models';
import { ADMIN, TRADER } from '../../../testing/auth-fixtures';
import {
  FOLLOW_ON_PAPER,
  OPEN_PAPER_PORTFOLIO,
  changePortfolioPermission,
  followPermission,
} from './paper-access';
import { allowed } from './permissions';
import { ROUTE_PERMISSIONS } from './route-permissions.gen';

const VIEWER: MeView = { ...TRADER, role: 'viewer', scopes: ['read', 'paper'] };
const DEPUTY: MeView = { ...TRADER, role: 'deputy', scopes: ['read', 'stop'] };
const PAPER = { kind: 'simulated' };
const BROKER = { kind: 'broker' };

describe('paper access (U-02)', () => {
  it('asks for the permission the server routes ask for', () => {
    expect(ROUTE_PERMISSIONS['POST /api/portfolios']).toBe(OPEN_PAPER_PORTFOLIO);
    expect(ROUTE_PERMISSIONS['POST /api/subscriptions']).toBe(FOLLOW_ON_PAPER);
    expect(ROUTE_PERMISSIONS['PATCH /api/portfolios/{portfolio_id}']).toBe(
      changePortfolioPermission(PAPER),
    );
    for (const route of [
      'PUT /api/portfolios/{portfolio_id}/status',
      'PUT /api/portfolios/{portfolio_id}/risk-limits',
      'PUT /api/portfolios/{portfolio_id}/trading-scope',
      'POST /api/portfolios/{portfolio_id}/shares',
    ] as const) {
      expect(ROUTE_PERMISSIONS[route], route).toBe(changePortfolioPermission(PAPER));
    }
  });

  it('opens alerts and Paper to everyone but the deputy', () => {
    for (const mode of ['notify', 'paper'] as const) {
      for (const me of [VIEWER, TRADER, ADMIN]) {
        expect(allowed(me, followPermission(mode, PAPER)), `${me.role} ${mode}`).toBe(true);
        expect(allowed(me, followPermission(mode, null)), `${me.role} ${mode}`).toBe(true);
      }
      expect(allowed(DEPUTY, followPermission(mode, PAPER))).toBe(false);
    }
  });

  it('keeps every follow that can reach a broker with traders', () => {
    for (const permission of [
      followPermission('approve', PAPER),
      followPermission('auto', PAPER),
      followPermission('paper', BROKER),
      followPermission('notify', BROKER),
      followPermission('paper', undefined),
      changePortfolioPermission(BROKER),
    ]) {
      expect(allowed(VIEWER, permission)).toBe(false);
      expect(allowed(TRADER, permission)).toBe(true);
    }
  });
});
