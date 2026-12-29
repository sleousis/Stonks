import { INSIGHTS, POLICY } from './insights.fixtures';
import { limitRows, noLimitText } from './limit-rows';

function byKey(rows: ReturnType<typeof limitRows>) {
  return Object.fromEntries(rows.map((r) => [r.key, r]));
}

describe('limitRows', () => {
  it('puts each measure next to its limit with a status', () => {
    const rows = byKey(limitRows(INSIGHTS, POLICY));
    expect(rows['top_weight']).toMatchObject({ now: '50.0%', limit: '50.0%', status: 'near' });
    expect(rows['positions']).toMatchObject({ now: '3', limit: '10', status: 'ok' });
    expect(rows['class:crypto']).toMatchObject({ now: '10.0%', limit: '5.0%', status: 'over' });
    expect(rows['gross']).toMatchObject({ now: '80.0%', limit: '150.0%', status: 'ok' });
    expect(rows['volatility']).toMatchObject({ now: '22.0%', limit: '25.0%', status: 'near' });
    expect(rows['drawdown']).toMatchObject({ now: '5.0%', limit: '20.0%', status: 'ok' });
    expect(rows['sector']).toMatchObject({ now: '60.0%', limit: 'No limit', status: 'none' });
    expect(rows['violations']).toBeUndefined();
    expect(rows['gross'].usage).toBeCloseTo(0.8 / 1.5);
  });

  it('treats a 100% holding cap as no limit', () => {
    const rows = byKey(limitRows(INSIGHTS, { ...POLICY, max_weight_per_ticker: 1 }));
    expect(rows['top_weight'].status).toBe('none');
  });

  it('folds the measures without a limit into one sentence', () => {
    const rows = limitRows(INSIGHTS, { ...POLICY, rules: {} });
    expect(noLimitText(rows)).toBe(
      'Not limited by the system: sector, exposure, volatility or drawdown.',
    );
    expect(noLimitText(rows.filter((r) => r.key === 'positions'))).toBe('');
  });

  it('reads a net exposure range and flags a book below it', () => {
    const policy = { ...POLICY, rules: { net_exposure: { min_net: 0.9, max_net: 1.2 } } };
    const net = byKey(limitRows(INSIGHTS, policy))['net'];
    expect(net.limit).toBe('90.0% to 120.0%');
    expect(net.status).toBe('over');
  });

  it('never calls a limit clear when its measure has no reading', () => {
    const insights = { ...INSIGHTS, risk: { ...INSIGHTS.risk, history: null } };
    const rows = byKey(limitRows(insights, POLICY));
    expect(rows['drawdown']).toMatchObject({ now: '–', limit: '20.0%', status: 'unknown' });
    expect(rows['volatility'].status).toBe('near'); // from the holdings, still read
    const policy = {
      ...POLICY,
      cash_buffer_fraction: 0.05,
      rules: { net_exposure: { min_net: 0.2 } },
    };
    const loading = byKey(limitRows(null, policy));
    expect(loading['cash'].status).toBe('unknown');
    expect(loading['net'].status).toBe('unknown');
    expect(loading['positions'].status).toBe('unknown');
  });

  it('reads an all-cash book as nothing held, and one it could not value as unread', () => {
    const cash = {
      ...INSIGHTS,
      allocation: { ...INSIGHTS.allocation, sector: [{ key: 'cash', value: 100, weight: 1 }] },
      risk: {
        ...INSIGHTS.risk,
        concentration: { ...INSIGHTS.risk.concentration, holdings: 0, top_weight: null },
      },
    } as typeof INSIGHTS;
    const policy = { ...POLICY, rules: { sector_cap: { max_weight_per_sector: 0.4 } } };
    const held = byKey(limitRows({ ...cash, unpriced: [], unconverted: [] }, policy));
    expect(held['top_weight']).toMatchObject({ now: '0.0%', status: 'ok' });
    expect(held['sector']).toMatchObject({ now: '0.0%', status: 'ok' });
    const unread = byKey(limitRows({ ...cash, unpriced: [], unconverted: ['7203.TSE'] }, policy));
    expect(unread['top_weight'].status).toBe('unknown');
    expect(unread['sector'].status).toBe('unknown');
  });

  it('shows no readings while the inputs load', () => {
    const rows = limitRows(null, null);
    expect(rows.every((r) => r.usage === null)).toBe(true);
    expect(byKey(rows)['positions'].limit).toBe('No limit');
  });
});
