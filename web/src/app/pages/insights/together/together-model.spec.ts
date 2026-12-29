import type { TogetherView } from '../../../api/models';
import {
  alikeWord,
  blocksOf,
  gridRows,
  ledgerEntries,
  noFigureText,
  pairWord,
  parseNames,
  scaleOf,
  serializeNames,
  shade,
  verdict,
} from './together-model';
import { TOGETHER } from './together.fixtures';

describe('what moves together, in words and rows', () => {
  it('lists what acts like one first by its risk, with its holdings under it', () => {
    const entries = ledgerEntries(TOGETHER);
    expect(entries.map((e) => e.tickers)).toEqual([
      ['NVDA.US', 'AMD.US'],
      ['SPY.US'],
      ['XEL.US'],
      ['GLD.US'],
    ]);
    const chips = entries[0];
    expect(chips.group?.risk_share).toBe(0.66);
    expect(chips.rows.map((r) => r.ticker)).toEqual(['NVDA.US', 'AMD.US']);
    expect(entries[1].group).toBeNull();
  });

  it('puts money and risk on one scale, so the two bars compare', () => {
    // the group's 66% of the risk is the longest bar on either side
    expect(scaleOf(TOGETHER)).toBe(0.66);
    expect(scaleOf({ ...TOGETHER, holdings: [], groups: [], cash: null })).toBe(1);
  });

  it('says how alike two names are in one word', () => {
    expect([0.92, 0.7, 0.4, 0.1, -0.1, -0.5].map(alikeWord)).toEqual([
      'Very alike',
      'Alike',
      'Somewhat alike',
      'Hardly alike',
      'Hardly alike',
      'Opposite ways',
    ]);
  });

  it('shades stronger for more alike, and marks opposite apart', () => {
    expect([0.05, 0.25, 0.45, 0.7, 0.95].map((v) => shade(v))).toEqual([0, 1, 2, 3, 4]);
    expect(shade(-0.5)).toBe(2);
  });

  it('builds a triangle: each pair once, the name at the end of its row', () => {
    const rows = gridRows(TOGETHER);
    expect(rows.map((r) => r.ticker)).toEqual(TOGETHER.order);
    expect(rows.map((r) => r.cells.length)).toEqual([0, 1, 2, 3, 4]);
    const nvda = rows[1];
    expect(nvda.cells[0].pair.alike).toBe(0.82);
    // the outline of the group: left, bottom, and the step at the end
    expect(nvda.cells[0].edges).toBe('left bottom');
    expect(rows[0].edges).toBe('bottom');
    expect(nvda.edges).toBe('left');
    expect(rows[2].edges).toBe('');
  });

  it('outlines a group only when its names stand side by side', () => {
    expect(blocksOf(['A', 'B', 'C', 'D'], [{ tickers: ['B', 'C'] }])).toEqual([[1, 2]]);
    expect(blocksOf(['A', 'B', 'C', 'D'], [{ tickers: ['A', 'C'] }])).toEqual([]);
    // a member past the largest names is not in the grid
    expect(blocksOf(['A', 'B'], [{ tickers: ['B', 'Z'] }])).toEqual([]);
  });

  it('opens with the count, and says who carries the most', () => {
    expect(verdict({ ...TOGETHER, left_out: [] })).toBe(
      'Your 5 holdings spread risk like 2.4 unrelated ones. NVDA.US carries 38.0% of the risk with 20.0% of the money.',
    );
    expect(verdict(TOGETHER)).toContain(
      'The 5 holdings with a figure spread risk like 2.4 unrelated ones.',
    );
  });

  it('keeps quiet when too little could be measured', () => {
    const blind: TogetherView = {
      ...TOGETHER,
      whole: { ...TOGETHER.whole, independent_bets: null, measured_share: 0.55 },
    };
    expect(verdict(blind)).toBe(
      'Only 55% of the invested money has enough price history, too little for one figure.',
    );
    expect(verdict({ ...TOGETHER, holdings: [] })).toBeNull();
  });

  it('says why a name has no figure, with the numbers', () => {
    const base = { ticker: 'NEW.US', days: 14, needed: 40, first_day: '2026-12-01' };
    expect(noFigureText({ ...base, reason: 'short_history' })).toBe(
      '14 days of returns in this period, 40 are needed.',
    );
    expect(noFigureText({ ...base, reason: 'starts_late' })).toContain('2026-12-01');
    expect(noFigureText({ ...base, reason: 'no_rate', currency: 'CHF', days: 0 })).toBe(
      'There is no exchange rate from CHF.',
    );
    expect(noFigureText({ ...base, reason: 'no_rate', currency: 'CHF', days: 9 })).toBe(
      'Too few of these days have an exchange rate from CHF.',
    );
    expect(noFigureText({ ...base, reason: 'no_prices' })).toBe('Stonks has no prices for it.');
  });

  it('reads the pair with the companies two funds share', () => {
    expect(pairWord(TOGETHER.pairs[0])).toBe('Very alike');
  });

  it('keeps typed names and amounts in the address and back', () => {
    const names = [{ ticker: 'AAPL.US', amount: 500 }, { ticker: 'MSFT.US' }];
    expect(serializeNames(names)).toBe('AAPL.US:500,MSFT.US');
    expect(parseNames('AAPL.US:500,MSFT.US')).toEqual(names);
    expect(parseNames(' aapl.us, ,<b>,AAPL.US')).toEqual([{ ticker: 'AAPL.US' }]);
    expect(parseNames('A.US:-5')).toEqual([{ ticker: 'A.US' }]);
    expect(parseNames(undefined)).toEqual([]);
  });
});
