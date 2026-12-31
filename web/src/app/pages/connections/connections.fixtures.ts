import { signal } from '@angular/core';

import type {
  ConnectedAccountView,
  ConnectionView,
  ExchangeStateView,
  ProviderView,
  StatementPresetView,
} from '../../api/models';
import type { Permission } from '../../core/auth/permissions';

export const ALPACA: ProviderView = {
  name: 'alpaca',
  display_name: 'Alpaca',
  auth_flow: 'api_key',
  capabilities: ['read_activity', 'read_balances', 'read_positions', 'trade'],
  credential_fields: ['api_key', 'secret_key'],
  can_trade: true,
  enabled: true,
  has_paper: true,
  needs_gateway: false,
};

export const SNAPTRADE: ProviderView = {
  name: 'snaptrade',
  display_name: 'SnapTrade',
  auth_flow: 'portal',
  capabilities: ['read_activity', 'read_balances', 'read_positions'],
  credential_fields: [],
  can_trade: false,
  enabled: true,
  has_paper: false,
  needs_gateway: false,
};

export const ETORO: ProviderView = {
  name: 'etoro',
  display_name: 'eToro',
  auth_flow: 'api_key',
  capabilities: ['read_activity', 'read_balances', 'read_positions', 'trade'],
  credential_fields: ['api_key', 'user_key'],
  can_trade: true,
  enabled: true,
  has_paper: true,
  needs_gateway: false,
};

export const KRAKEN: ProviderView = {
  name: 'kraken',
  display_name: 'Kraken',
  auth_flow: 'api_key',
  capabilities: ['read_activity', 'read_balances', 'read_positions', 'trade'],
  credential_fields: ['api_key', 'private_key'],
  can_trade: true,
  enabled: true,
  has_paper: false,
  needs_gateway: false,
  exchange: {
    legal_entity: 'Payward Europe Solutions Limited',
    home_state: 'IE',
    authority: 'Central Bank of Ireland (CBI)',
    checked_on: '2026-12-25',
    keys_url: 'https://www.kraken.com/u/security/api',
    confirm_withdrawal: false,
    coin_currencies: ['EUR', 'USD', 'GBP', 'CHF'],
    history_permission: 'Query ledger entries',
  },
};

/** The checks of a Kraken connection, all fine. */
export function exchangeState(over: Partial<ExchangeStateView> = {}): ExchangeStateView {
  return {
    legal_entity: 'Payward Europe Solutions Limited',
    home_state: 'IE',
    keys_url: 'https://www.kraken.com/u/security/api',
    key_outcome: 'ok',
    key_checked_at: '2026-12-25T09:00:00Z',
    remove: [],
    needs_confirmation: false,
    history_permission: null,
    confirmed_at: null,
    register_outcome: 'listed',
    register_checked_at: '2026-12-25T09:00:00Z',
    register_date: '2026-12-22',
    stopped: 'none',
    reasons: [],
    ...over,
  };
}

export function connection(over: Partial<ConnectionView> = {}): ConnectionView {
  return {
    id: 'con_1',
    provider: 'alpaca',
    label: null,
    status: 'active',
    last_sync_at: null,
    last_sync_status: null,
    sync_state: 'never_synced',
    last_error: null,
    consecutive_failures: 0,
    next_sync_at: null,
    created_at: '2026-09-26T09:00:00Z',
    updated_at: '2026-09-26T09:00:00Z',
    accounts_count: 0,
    ...over,
  };
}

export function account(over: Partial<ConnectedAccountView> = {}): ConnectedAccountView {
  return {
    connection_id: 'con_1',
    external_account_id: 'acc_1',
    name: 'Individual',
    institution: 'Alpaca',
    number_mask: '1234',
    currency: 'USD',
    portfolio_id: null,
    ...over,
  };
}

/** A SessionService stand-in that grants everything, or nothing (a viewer). */
export function sessionStub(allowed: boolean) {
  return {
    can: (permission: Permission) => allowed || !permission,
    whyNot: (permission: Permission) => (allowed || !permission ? null : 'Traders only.'),
    me: signal(null),
    // Read by the session interceptor on every unsafe call.
    csrfToken: () => null,
    status: signal('signed-in'),
  };
}

/** The DEGIRO export presets, as GET /api/statement-imports/presets lists them. */
export const DEGIRO_PRESETS: StatementPresetView[] = [
  {
    id: 'degiro_transactions',
    broker: 'DEGIRO',
    label: 'Transactions',
    kind: 'activities',
    how_to_export: 'In the DEGIRO web trader open Inbox, then Transactions.',
  },
  {
    id: 'degiro_account',
    broker: 'DEGIRO',
    label: 'Account statement',
    kind: 'activities',
    how_to_export: 'In the DEGIRO web trader open Inbox, then Account statement.',
  },
  {
    id: 'degiro_portfolio',
    broker: 'DEGIRO',
    label: 'Portfolio',
    kind: 'holdings',
    how_to_export: 'In the DEGIRO web trader open Portfolio and choose Export.',
  },
];
