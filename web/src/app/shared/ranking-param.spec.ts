import { rankingParam } from './ranking-param';

describe('rankingParam', () => {
  it('names the ranking and the version a strategy holds', () => {
    const text = `ranking:${JSON.stringify({ id: 'rks_1a', version: 3, name: 'Trend, calm', spec: {} })}`;
    expect(rankingParam(text)).toBe('Trend, calm, version 3');
  });

  it('leaves every other value alone and never throws on a broken one', () => {
    expect(rankingParam('mom_12_1')).toBeNull();
    expect(rankingParam(0.2)).toBeNull();
    expect(rankingParam('ranking:{')).toBe('A ranking');
    expect(rankingParam('ranking:{}')).toBe('A ranking');
  });
});
