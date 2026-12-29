import { formatMetric, metricLabel, splitMetrics } from './metrics';

describe('formatMetric', () => {
  it('shows held-out and stitched returns and drawdowns as percentages', () => {
    expect(formatMetric('max_drawdown_oos', -0.171)).toBe(formatMetric('max_drawdown', -0.171));
    expect(formatMetric('max_drawdown_oos', -0.171)).toContain('%');
    expect(formatMetric('final_return_oos', 0.25)).toContain('%');
    expect(formatMetric('cagr_oos_stitched', 0.1)).toContain('%');
  });

  it('keeps plain numbers plain', () => {
    expect(formatMetric('sharpe_oos', 1.234)).not.toContain('%');
    expect(formatMetric('n_trades', 5)).toBe('5');
  });
});

describe('metricLabel', () => {
  it('labels the walk-forward and stability figures in words', () => {
    for (const key of ['sharpe_std', 'n_windows', 'fold0_oos_score', 'fold2_cagr_is']) {
      expect(metricLabel(key)).not.toMatch(/_|\bN\b|std|oos|\bis\b/i);
    }
  });

  it('labels the look-ahead figures in words and leads with what changed', () => {
    const metrics = {
      cuts: 3,
      signals_checked: 24,
      lookahead_mismatches: 9,
      lookahead_share: 0.375,
      random_signals: 9,
      warmup_bars: 250,
      warmup_checked: 24,
      warmup_mismatches: 4,
      warmup_share: 0.1667,
    };
    const { key, rest } = splitMetrics('lookahead', metrics);
    expect(key.map((m) => m.label)).toEqual([
      'Days checked',
      'Signals checked',
      'Signals that changed',
      'Signals that came out at random',
    ]);
    for (const m of [...key, ...rest])
      expect(m.label).not.toMatch(/cuts|lookahead|warmup|mismatch/i);
  });
});
