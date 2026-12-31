import { indicatorWords, intervalWord, toDoc } from './rule-spec';
import { RSI_TEMPLATE_SPEC } from '../../../testing/studio-fixtures';

describe('rule spec words (NB-08)', () => {
  it('names measures and candles in words', () => {
    expect(indicatorWords({ id: 'rsi14', kind: 'rsi', period: 14 }, '1d', 'RSI')).toBe(
      'RSI over 14 days',
    );
    expect(
      indicatorWords({ id: 'sma50', kind: 'sma', period: 50, source: 'close' }, '1w', 'Average'),
    ).toBe('Average over 50 weeks');
    expect(indicatorWords({ id: 'c', kind: 'close' }, '1d', 'Closing price')).toBe('Closing price');
    expect(intervalWord('1d')).toBe('1 day');
  });
});

describe('rule spec helpers', () => {
  it('round-trips a template spec unchanged', () => {
    expect(toDoc(RSI_TEMPLATE_SPEC)).toEqual({ ...RSI_TEMPLATE_SPEC, description: '' });
  });

  it('fills a partial spec with defaults but keeps unknown keys for the API', () => {
    const doc = toDoc({ indicators: [{ id: 'x', kind: 'close' }], bogus: 1 });
    expect(doc.version).toBe(1);
    expect(doc.interval).toBe('1d');
    expect(doc.indicators).toEqual([{ id: 'x', kind: 'close' }]);
    expect(doc.exit).toBeNull();
    expect(doc['bogus']).toBe(1);
  });
});
