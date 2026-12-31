import type {
  ConnectionView,
  GatewayHealthView,
  PortfolioBrokerView,
  ProviderView,
  SubscriptionView,
} from '../../api/models';
import type { PortfolioRef } from '../../api/portfolios.service';
import { PATH_KEYS, pathView, walkedPath } from '../../../testing/path-fixtures';
import { book } from '../../../testing/portfolio-fixtures';
import { type GoingLiveFacts, atBroker, goingLiveSteps } from './going-live-steps';

const IBKR: ProviderView = {
  name: 'ibkr',
  display_name: 'Interactive Brokers',
  auth_flow: 'api_key',
  capabilities: ['read_positions', 'trade'],
  credential_fields: [],
  can_trade: true,
  enabled: true,
  has_paper: true,
  needs_gateway: true,
};

const SNAP: ProviderView = {
  ...IBKR,
  name: 'snaptrade',
  display_name: 'SnapTrade',
  can_trade: false,
  needs_gateway: false,
};

const ETORO: ProviderView = {
  ...IBKR,
  name: 'etoro',
  display_name: 'eToro',
  credential_fields: ['api_key', 'user_key'],
  needs_gateway: false,
};

function conn(over: Partial<ConnectionView> = {}): ConnectionView {
  return {
    id: 'con_1',
    provider: 'ibkr',
    label: null,
    status: 'active',
    last_sync_at: null,
    last_sync_status: null,
    sync_state: 'never_synced',
    last_error: null,
    consecutive_failures: 0,
    next_sync_at: null,
    created_at: '2026-09-01T00:00:00Z',
    updated_at: '2026-09-01T00:00:00Z',
    ...over,
  };
}

function link(over: Partial<PortfolioBrokerView> = {}): PortfolioBrokerView {
  return {
    portfolio_id: 'pf_b',
    portfolio_name: 'Sam at IBKR',
    mode: 'paper',
    status: 'connected',
    ...over,
  };
}

/** What the server tells everyone: their own portfolios, never a gateway. */
function health(...portfolios: PortfolioBrokerView[]): GatewayHealthView {
  return { configured: true, gateways: [], portfolios };
}

function follow(over: Partial<SubscriptionView> = {}): SubscriptionView {
  return {
    id: 'sub_1',
    strategy_id: 'momentum_1a2b3c4d',
    strategy_name: 'Momentum 1a2b',
    portfolio_id: 'pf_b',
    mode: 'paper',
    enabled: true,
    weight: 1,
    paper_days_completed: 20,
    paper_days_required: 20,
    auto_blockers: [],
    auto_enabled_at: null,
    paused_reason: null,
    strategy_status: 'active',
    created_at: '2026-09-01T00:00:00Z',
    updated_at: '2026-09-01T00:00:00Z',
    ...over,
  } as SubscriptionView;
}

const BROKER = book({
  id: 'pf_b',
  name: 'Sam at IBKR',
  kind: 'broker',
  trading: 'live',
  broker_connection_id: 'con_1',
});

function facts(over: Partial<GoingLiveFacts> = {}): GoingLiveFacts {
  return {
    portfolio: BROKER,
    isAdmin: false,
    gateways: health(link()),
    connections: [conn()],
    providers: [IBKR, SNAP],
    path: pathView(),
    report: {
      portfolio_id: 'pf_b',
      from_stage: 'broker_paper',
      target: 'live_small',
      passed: false,
      checks: [
        { name: 'allocation_set', passed: false, detail: '' },
        { name: 'clean_sessions', passed: true, detail: '' },
      ],
      metrics: {},
      computed_at: '2026-09-27T20:00:00Z',
    },
    allocation: {
      portfolio_id: 'pf_b',
      amount: null,
      currency: null,
      reason: null,
      updated_at: null,
      updated_by: null,
    },
    profile: null,
    rules: {
      portfolio_id: 'pf_b',
      safeguards: [
        { name: 'capital_ramp', on: true, settings: {} },
        { name: 'price_band', on: false, settings: {} },
      ],
      account_rules_on: true,
      profile_set: false,
      account_rules: [],
    },
    follows: [follow()],
    previewedAt: null,
    ...over,
  };
}

const byKey = (f: GoingLiveFacts) => Object.fromEntries(goingLiveSteps(f).map((s) => [s.key, s]));

describe('goingLiveSteps', () => {
  const GATES = PATH_KEYS.slice(0, -1);
  const ALL = [...GATES, 'profile', 'safeguards', 'preview', 'stage_live_small', 'mode'];

  it('is one list: the server gates and the console steps, each once (U-15)', () => {
    expect(goingLiveSteps(facts()).map((s) => s.key)).toEqual(ALL);
  });

  it('says what is done and what is not, with a link to each', () => {
    const s = byKey(facts());
    expect(s['broker'].state).toBe('done');
    expect(s['broker'].detail).toContain('Interactive Brokers');
    expect(s['paper_days']).toMatchObject({ state: 'done', detail: '20 of 20 paper days.' });
    expect(s['broker_paper_sessions']).toMatchObject({ state: 'todo' });
    expect(s['broker_paper_sessions'].detail).toContain('3 of 20 sessions');
    expect(s['stage_live_small']).toMatchObject({
      state: 'todo',
      detail: 'Still needed: Allocation set.',
      link: { path: '/going-live', query: { portfolio: 'pf_b' }, fragment: 'stage' },
    });
    expect(s['allocation']).toMatchObject({
      state: 'todo',
      // A section of this same page now (F3).
      link: { path: '/going-live', query: { portfolio: 'pf_b' }, fragment: 'allocation' },
    });
    expect(s['profile'].state).toBe('todo');
    expect(s['safeguards']).toMatchObject({ state: 'admin' });
    expect(s['safeguards'].detail).toContain('1 of 2 are on');
    expect(s['preview'].state).toBe('todo');
    expect(s['mode'].state).toBe('todo');
    expect(s['mode'].detail).toContain('Alerts only or Paper');
  });

  it('leaves the admin their own commands: no shell words for a trader', () => {
    const s = byKey(facts());
    expect(s['kill_switch_drill']).toMatchObject({ state: 'admin', link: null });
    expect(s['kill_switch_drill'].detail).not.toContain('stonks');
    expect(s['rehearsals'].detail).not.toContain('stonks');
  });

  it('marks everything done on a portfolio at a Real money stage', () => {
    const s = byKey(
      facts({
        path: walkedPath(),
        allocation: { ...facts().allocation!, amount: 2500, currency: 'USD' },
        profile: { portfolio_id: 'pf_b', jurisdiction: 'us' },
        rules: {
          ...facts().rules!,
          safeguards: [{ name: 'capital_ramp', on: true, settings: {} }],
        },
        follows: [follow({ mode: 'approve' })],
        previewedAt: '2026-09-27T10:00:00Z',
      }),
    );
    expect(Object.values(s).every((step) => step.state === 'done')).toBe(true);
    expect(s['allocation'].detail).toContain('$2,500');
    expect(s['mode'].detail).toContain('1 follow here uses Approve each trade or Automatic');
  });

  it('is not Broker connected: Done while the server link waits (U-15)', () => {
    const none = byKey(facts({ gateways: { configured: false, gateways: [] } }));
    expect(none['gateway']).toBeUndefined();
    expect(none['broker']).toMatchObject({ state: 'admin', link: null, title: 'Broker connected' });
    expect(none['broker'].detail).toBe('Your admin connects the server to Interactive Brokers.');
    const admin = byKey(facts({ isAdmin: true, gateways: { configured: false, gateways: [] } }));
    expect(admin['broker'].link).toMatchObject({ path: '/health' });
    const down = byKey(facts({ gateways: health(link({ status: 'unavailable' })) }));
    expect(down['broker'].detail).toContain('down right now');
    const other = byKey(facts({ gateways: health() }));
    expect(other['broker'].detail).toContain('not for this portfolio');
  });

  it('asks nothing of the server for eToro, which trades over its own API', () => {
    const s = byKey(
      facts({
        gateways: { configured: false, gateways: [] },
        connections: [conn({ provider: 'etoro' })],
        providers: [IBKR, SNAP, ETORO],
      }),
    );
    expect(s['broker'].state).toBe('done');
    expect(s['broker'].detail).toContain('Linked to eToro');
  });

  it('names eToro among the brokers that can trade', () => {
    const s = byKey(facts({ portfolio: book({ id: 'pf_p', name: 'Paper' }) }));
    expect(s['broker'].detail).toContain('Interactive Brokers or eToro');
  });

  it('refuses a read-only broker as the link to real money', () => {
    const s = byKey(facts({ connections: [conn({ provider: 'snaptrade' })] }));
    expect(s['broker'].state).toBe('todo');
    expect(s['broker'].detail).toContain('SnapTrade only reads');
  });

  it('lists every step of a paper portfolio, the ones that need a broker locked (F34)', () => {
    const later = { state: 'later' as const, action: null, place: null };
    const steps = goingLiveSteps(
      facts({
        portfolio: book({ id: 'pf_p', name: 'Paper' }),
        report: undefined,
        path: pathView(
          { stage: 'sim_paper' },
          {
            broker: { state: 'todo', place: 'connections' },
            stage_gateway_readonly: { state: 'todo', place: 'stage' },
            stage_broker_paper: later,
            broker_paper_sessions: later,
            stage_live_small: later,
          },
        ),
      }),
    );
    expect(steps.map((s) => s.key)).toEqual(ALL);
    const s = Object.fromEntries(steps.map((x) => [x.key, x]));
    expect(s['broker'].state).toBe('todo');
    expect(s['broker'].link).toMatchObject({ path: '/connections' });
    for (const key of ALL.slice(ALL.indexOf('stage_gateway_readonly'), -1)) {
      expect(s[key].state).toBe('locked');
      expect(s[key].link).toBeNull();
      expect(s[key].detail.length).toBeGreaterThan(10);
    }
    expect(s['preview'].detail).toContain('never sends an order');
  });

  it('says where to switch a follow', () => {
    expect(byKey(facts())['mode'].detail).toContain(
      'Switch a follow on Today or on the strategy page.',
    );
  });

  it('checks while the facts load', () => {
    expect(goingLiveSteps(facts({ path: undefined }))).toEqual([]);
    const s = byKey(facts({ allocation: undefined, follows: undefined }));
    expect(s['allocation'].state).toBe('checking');
    expect(s['mode'].state).toBe('checking');
  });

  it('sends a portfolio with no follows to the strategies first', () => {
    const s = byKey(facts({ follows: [] }));
    expect(s['mode'].link).toMatchObject({ path: '/strategies' });
  });
});

describe('atBroker', () => {
  it('counts a broker portfolio at every stage, not only at real money', () => {
    const paper: PortfolioRef = { ...BROKER, trading: 'paper', live_stage: 'broker_paper' };
    expect(atBroker(paper)).toBe(true);
    expect(atBroker(BROKER)).toBe(true);
    expect(atBroker(book({ id: 'pf_s', name: 'Sim' }))).toBe(false);
  });
});
