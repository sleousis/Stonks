import { CHAIN, PAYOFF } from './options-test-fixtures';
import {
  backtestErrors,
  boundText,
  buildBacktestRequest,
  chainLayout,
  checkLabel,
  costText,
  defaultBacktestForm,
  inTheMoney,
  ivReason,
  legText,
  paramLabel,
  phoneColumnTerms,
  payoffGeometry,
  expectedMoveText,
  skewGeometry,
  volText,
  sortChainRows,
  splitTickers,
  structureLabel,
} from './options-view';

describe('options view helpers', () => {
  it('names the explained columns a phone shows, once each', () => {
    expect(phoneColumnTerms('both')).toEqual([{ label: 'Delta', term: 'delta' }]);
    expect(phoneColumnTerms('calls')).toEqual([
      { label: 'IV', term: 'implied_volatility' },
      { label: 'Delta', term: 'delta' },
    ]);
  });

  it('mirrors calls and puts around the strike, bid nearest it', () => {
    const both = chainLayout('both');
    expect(both.calls.map((c) => c.label)).toEqual([
      'Call open interest',
      'Call vega',
      'Call theta',
      'Call gamma',
      'Call delta',
      'Call IV',
      'Call ask',
      'Call bid',
    ]);
    expect(both.puts[0].label).toBe('Put bid');
    expect(both.puts.filter((c) => c.phone).map((c) => c.short)).toEqual(['Bid', 'Ask', 'Delta']);
    expect(both.puts.filter((c) => c.tablet).map((c) => c.short)).toEqual([
      'Bid',
      'Ask',
      'IV',
      'Delta',
    ]);
    const puts = chainLayout('puts');
    expect(puts.calls).toEqual([]);
    expect(puts.puts.map((c) => c.label)).toEqual([
      'Bid',
      'Ask',
      'IV',
      'Delta',
      'Gamma',
      'Theta',
      'Vega',
      'Open interest',
    ]);
    expect(puts.puts[0].show(CHAIN.rows[0])).not.toBe('');
  });

  it('sorts the chain by any column, as the old sortable table did', () => {
    const { calls, puts } = chainLayout('both');
    const cells = [...calls, ...puts];
    const strikes = (rows: typeof CHAIN.rows) => rows.map((r) => r.strike);
    expect(strikes(sortChainRows(CHAIN.rows, null, cells))).toEqual(strikes(CHAIN.rows));
    const down = sortChainRows(CHAIN.rows, { key: 'strike', dir: 'desc' }, cells);
    expect(strikes(down)).toEqual([...strikes(CHAIN.rows)].sort((a, b) => b - a));
    const byBid = sortChainRows(CHAIN.rows, { key: 'call:bid', dir: 'desc' }, cells);
    const bids = byBid.map((r) => r.call?.bid ?? null).filter((b): b is number => b !== null);
    expect(bids).toEqual([...bids].sort((a, b) => b - a));
  });

  it('marks calls below the price and puts above it as in the money', () => {
    expect(inTheMoney('call', 90, 100)).toBe(true);
    expect(inTheMoney('call', 110, 100)).toBe(false);
    expect(inTheMoney('put', 110, 100)).toBe(true);
    expect(inTheMoney('put', 90, null)).toBe(false);
  });
  it('names structures, parameters and checks plainly', () => {
    expect(structureLabel('bull_call_spread')).toBe('Bull call spread');
    expect(paramLabel('dte')).toBe('Days to expiry');
    expect(paramLabel('wing_delta')).toBe('Wing delta');
    expect(paramLabel('other_thing')).toBe('Other thing');
    expect(checkLabel('fill_stress')).toBe('Wider fills');
    expect(checkLabel('new_check')).toBe('New check');
  });

  it('describes legs, bounds and cost', () => {
    expect(legText(PAYOFF.legs[0], 'USD')).toBe('Buy 1 call $100.00, 2026-04-17');
    expect(legText(PAYOFF.legs[1], 'USD')).toBe('Sell 1 call $110.00, 2026-04-17');
    expect(
      legText({ instrument: 'AAPL.US', kind: 'shares', quantity: 100, price: 100 }, 'USD'),
    ).toBe('Hold 100 shares of AAPL.US');
    expect(boundText(null, 'USD')).toBe('Unlimited');
    expect(boundText(800, 'USD')).toBe('$800.00');
    expect(costText(200, 'USD')).toBe('Debit $200.00');
    expect(costText(-150, 'USD')).toBe('Credit $150.00');
  });

  it('scales the payoff so gain and loss meet on the zero line', () => {
    const g = payoffGeometry(PAYOFF.points, 100, 'USD')!;
    expect(g.line.startsWith('M64.0,')).toBe(true);
    expect(g.line.split('L')).toHaveLength(PAYOFF.points.length);
    expect(g.gain.endsWith('Z')).toBe(true);
    expect(g.zeroY).toBeGreaterThan(12);
    expect(g.zeroY).toBeLessThan(252);
    expect(g.spotX).toBeCloseTo(64 + (30 / 60) * 560, 5);
    expect(g.xTicks.length).toBeGreaterThan(2);
    expect(g.yTicks.some((t) => Math.abs(t.y - g.zeroY) < 1e-6)).toBe(true);
    expect(payoffGeometry(PAYOFF.points, 500, 'USD')!.spotX).toBeNull();
    expect(payoffGeometry([{ spot: 1, profit: 0 }], 1, 'USD')).toBeNull();
    const flat = payoffGeometry(
      [
        { spot: 1, profit: 0 },
        { spot: 2, profit: 0 },
      ],
      null,
      'USD',
    )!;
    expect(flat.line).toContain('L');
  });

  it('draws the value before expiry on the same scale, the range taking it in', () => {
    const today = PAYOFF.points.map((p) => ({ spot: p.spot, profit: p.profit + 900 }));
    const g = payoffGeometry(PAYOFF.points, 100, 'USD', undefined, [today])!;
    expect(g.others).toHaveLength(1);
    expect(g.others[0].split('L')).toHaveLength(PAYOFF.points.length);
    // 1700 is now the top of the range, so the expiry line's top sits lower.
    const top = Math.min(...g.yTicks.map((t) => t.y));
    expect(top).toBeGreaterThanOrEqual(12);
    expect(payoffGeometry(PAYOFF.points, 100, 'USD')!.others).toEqual([]);
  });

  it('writes the expected move and a vol, with a dash for none', () => {
    expect(expectedMoveText(4.2, 0.0415, 'USD')).toBe('±$4.20 (±4.2%)');
    expect(expectedMoveText(4.2, null, 'USD')).toBe('±$4.20');
    expect(expectedMoveText(null, null, 'USD')).toBe('–');
    expect(volText(0.2534)).toBe('25.3%');
    expect(volText(null)).toBe('–');
  });

  it('scales a skew, puts and calls as their own lines', () => {
    const g = skewGeometry(
      [
        { strike: 80, iv: 0.35, right: 'put' },
        { strike: 90, iv: 0.3, right: 'put' },
        { strike: 100, iv: 0.25, right: 'call' },
        { strike: 110, iv: 0.24, right: 'call' },
      ],
      95,
    )!;
    expect(g.puts.startsWith('M52.0,')).toBe(true);
    expect(g.puts.split('L')).toHaveLength(2);
    expect(g.calls.split('L')).toHaveLength(2);
    expect(g.dots.map((d) => d.right)).toEqual(['put', 'put', 'call', 'call']);
    // The put wing is higher on screen (a smaller y) than the call wing.
    expect(g.dots[0].y).toBeLessThan(g.dots[3].y);
    expect(g.spotX).toBeCloseTo(52 + (15 / 30) * 572, 5);
    expect(g.yTicks.every((t) => t.label.endsWith('%'))).toBe(true);
    expect(skewGeometry([{ strike: 1, iv: 0.2, right: 'call' }], 1)).toBeNull();
    expect(
      skewGeometry(
        [
          { strike: 1, iv: 0.2, right: 'call' },
          { strike: 2, iv: 0.2, right: 'call' },
        ],
        9,
      )!.spotX,
    ).toBeNull();
  });

  it('checks the backtest form in words and builds the request', () => {
    const empty = backtestErrors({ ...defaultBacktestForm(), cash: null });
    expect(Object.keys(empty).sort()).toEqual(['cash', 'end', 'start', 'strategy', 'underlyings']);
    const f = {
      strategy: 'cash_secured_put',
      underlyings: 'aapl.us, MSFT.US aapl.us',
      start: '2026-03-01',
      end: '2026-01-01',
      cash: 5000,
      validation: false,
    };
    expect(backtestErrors(f)).toEqual({ end: 'The last day comes after the first.' });
    expect(splitTickers(f.underlyings)).toEqual(['AAPL.US', 'MSFT.US']);
    const many = Array.from({ length: 11 }, (_, i) => `T${i}.US`).join(',');
    expect(backtestErrors({ ...f, end: '2026-04-01', underlyings: many })['underlyings']).toContain(
      'At most 10',
    );
    expect(buildBacktestRequest({ ...f, end: '2026-04-01' }, { delta: 0.3 })).toEqual({
      strategy: 'cash_secured_put',
      underlyings: ['AAPL.US', 'MSFT.US'],
      start: '2026-03-01',
      end: '2026-04-01',
      cash: 5000,
      params: { delta: 0.3 },
      validation: false,
    });
  });

  it('gives a reason for an IV that could not be solved, and only for IV', () => {
    const call = { ...CHAIN.rows[0].call!, iv: null, iv_reason: 'no_two_sided_quote' as const };
    const row = { ...CHAIN.rows[0], call };
    const cells = chainLayout('both').calls;
    const iv = cells.find((c) => c.key === 'call:iv')!;
    expect(iv.show(row)).not.toContain('0');
    expect(iv.why(row)).toContain('Nobody quotes both a bid and an ask');
    expect(iv.why(CHAIN.rows[0])).toBeNull();
    expect(cells.find((c) => c.key === 'call:bid')!.why(row)).toBeNull();
    expect(ivReason({ ...call, iv_reason: 'below_intrinsic' })).toContain('at or below');
    expect(ivReason({ ...call, iv_reason: null })).toContain('No volatility gives this price');
    expect(ivReason(null)).toBeNull();
  });

  it('keeps bid, ask, IV and delta when not every column is asked for (F74)', () => {
    const { calls, puts } = chainLayout('both', false);
    expect(puts.map((c) => c.short)).toEqual(['Bid', 'Ask', 'IV', 'Delta']);
    expect(calls.map((c) => c.short)).toEqual(['Delta', 'IV', 'Ask', 'Bid']);
    expect(chainLayout('calls', false).puts).toHaveLength(4);
  });
});
