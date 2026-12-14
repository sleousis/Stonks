import { book } from '../../../testing/portfolio-fixtures';
import { PORTFOLIO_COLUMNS, followingText, portfolioDetail } from './portfolio-columns';

describe('portfolio columns', () => {
  it('puts the name, value and day change first, the detail last', () => {
    expect(PORTFOLIO_COLUMNS.map((c) => c.key)).toEqual([
      'name',
      'value',
      'day_change_pct',
      'total_return',
      'total_return_label',
      'cash',
      'holdings',
      'following',
    ]);
    const priority = Object.fromEntries(PORTFOLIO_COLUMNS.map((c) => [c.key, c.priority ?? 2]));
    expect(priority).toMatchObject({ name: 1, value: 1, day_change_pct: 1 });
  });

  it('reads money in the book currency and returns as signed percents', () => {
    const byKey = Object.fromEntries(PORTFOLIO_COLUMNS.map((c) => [c.key, c]));
    const eur = book({ id: 'pf_1', name: 'Euro', base_currency: 'EUR' });
    expect(byKey['value'].format).toBe('money');
    expect(byKey['value'].currency?.(eur)).toBe('EUR');
    expect(byKey['cash'].currency?.(eur)).toBe('EUR');
    expect(byKey['day_change_pct'].format).toBe('signedPercent');
    expect(byKey['total_return'].format).toBe('signedPercent');
    expect(byKey['holdings'].format).toBe('integer');
  });

  it('counts the strategies followed, and names them in words', () => {
    const p = book({ id: 'pf_1', name: 'Main', following: ['Momentum', 'ETF trend'] });
    const col = PORTFOLIO_COLUMNS.find((c) => c.key === 'following')!;
    expect(col.value?.(p)).toBe(2);
    expect(followingText(p)).toBe('Momentum, ETF trend');
    expect(followingText(book({ id: 'pf_2', name: 'New' }))).toBe('No strategy yet');
  });

  it('groups the detail: what the book holds, then what it is', () => {
    const p = book({
      id: 'pf_1',
      name: 'Main',
      value: 10_500,
      cash: 2_000,
      holdings: 2,
      following: ['Momentum'],
      created_at: '2026-09-01T00:00:00Z',
    });
    const groups = portfolioDetail(p);
    expect(groups.map((g) => g.title)).toEqual(['Following', 'Book']);
    const book_ = groups[1].items.map((i) => i.label);
    expect(book_).toEqual(['Kind', 'Base currency', 'Starting cash', 'Opened']);
    expect(groups[1].items[0].text).toBe('Paper, simulated fills');
    expect(groups[1].items[2].text).toBe('$10,000.00');
  });
});
