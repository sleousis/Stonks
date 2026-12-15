import type { IndicatorKind, RuleSpecDoc } from './rule-spec';
import { toDoc } from './rule-spec';
import {
  MAX_TUNABLES,
  defaultRange,
  dropIndicatorTunables,
  pruneTunables,
  regimeOf,
  setTrend,
  setTuneRange,
  setVix,
  trendOf,
  tunableFor,
  tunablesOf,
  tuneIndicator,
  vixOf,
} from './rule-extras';

const KINDS: IndicatorKind[] = [
  { kind: 'sma', label: 'SMA', description: '', period: { min: 1, max: 1000 }, sources: null },
  { kind: 'rsi', label: 'RSI', description: '', period: { min: 2, max: 1000 }, sources: null },
  { kind: 'close', label: 'Close', description: '', period: null, sources: null },
];

function doc(): RuleSpecDoc {
  return toDoc({
    version: 1,
    name: 't',
    indicators: [
      { id: 'fast', kind: 'sma', period: 10 },
      { id: 'slow', kind: 'sma', period: 50 },
      { id: 'rsi', kind: 'rsi', period: 14 },
      { id: 'mid', kind: 'sma', period: 20 },
    ],
    entry: {
      type: 'compare',
      left: { type: 'indicator', id: 'fast' },
      op: '>',
      right: { type: 'indicator', id: 'slow' },
    },
    rank: { by: 'fast' },
  });
}

describe('tunable periods (REQ-STRAT-STUDIO-20)', () => {
  it('marks a period tunable with a range around it, and unmarks it', () => {
    const on = tuneIndicator(doc(), 1, true, KINDS);
    expect(tunablesOf(on)).toEqual([{ path: 'indicators[1].period', low: 25, high: 75 }]);
    expect(tunableFor(on, 1)?.low).toBe(25);
    const off = tuneIndicator(on, 1, false, KINDS);
    expect(tunablesOf(off)).toEqual([]);
    expect('tunables' in off).toBe(false); // left out of the JSON when none
  });

  it('keeps the range inside the kind bounds', () => {
    expect(defaultRange(1, { min: 1, max: 1000 })).toEqual({ low: 1, high: 2 });
    expect(defaultRange(1000, { min: 1, max: 1000 })).toEqual({ low: 500, high: 1000 });
  });

  it('takes at most three (STRAT6)', () => {
    let d = doc();
    for (const i of [0, 1, 2, 3]) d = tuneIndicator(d, i, true, KINDS);
    expect(tunablesOf(d)).toHaveLength(MAX_TUNABLES);
    expect(tunableFor(d, 3)).toBeUndefined();
  });

  it('edits one bound', () => {
    const d = setTuneRange(tuneIndicator(doc(), 0, true, KINDS), 0, 'high', 30);
    expect(tunableFor(d, 0)).toEqual({ path: 'indicators[0].period', low: 5, high: 30 });
  });

  it('follows its indicator when one before it is removed', () => {
    let d = tuneIndicator(doc(), 0, true, KINDS);
    d = tuneIndicator(d, 2, true, KINDS);
    d = { ...d, indicators: d.indicators.filter((_, i) => i !== 1) };
    d = dropIndicatorTunables(d, 1);
    expect(tunablesOf(d).map((t) => t.path)).toEqual([
      'indicators[0].period',
      'indicators[1].period',
    ]);
    d = dropIndicatorTunables({ ...d, indicators: d.indicators.slice(1) }, 0);
    expect(tunablesOf(d).map((t) => t.path)).toEqual(['indicators[0].period']);
  });

  it('drops a tunable whose indicator lost its period', () => {
    const d = tuneIndicator(doc(), 0, true, KINDS);
    const closed = { ...d, indicators: [{ id: 'fast', kind: 'close' }, ...d.indicators.slice(1)] };
    expect(tunablesOf(pruneTunables(closed))).toEqual([]);
  });
});

describe('market filter (REQ-STRAT-STUDIO-21)', () => {
  it('adds and removes the trend sign and the VIX sign', () => {
    let d = setTrend(doc(), { kind: 'price_trend', ticker: 'SPY.US', sma: 200 });
    d = setVix(d, 25);
    expect(regimeOf(d)?.k).toBe(1);
    expect(trendOf(d)).toEqual({ kind: 'price_trend', ticker: 'SPY.US', sma: 200 });
    expect(vixOf(d)).toBe(25);
    expect(regimeOf(d)?.conditions[1]).toMatchObject({
      kind: 'macro',
      indicator: 'vix_spot',
      transform: 'level',
      risk_off_when: 'above',
    });
    d = setTrend(d, null);
    expect(trendOf(d)).toBeNull();
    d = setVix(d, null);
    expect(regimeOf(d)).toBeNull();
    expect('regime' in d).toBe(false);
  });
});
