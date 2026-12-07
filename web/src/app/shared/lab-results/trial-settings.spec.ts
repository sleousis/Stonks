import type { ParameterInfo } from '../../api/models';
import {
  TRIED_WORDS,
  type TrialRow,
  bestTrialIndex,
  columnDigits,
  formatSetting,
  orderTrials,
  rangePosition,
  rangeWords,
  scoreBar,
  scoreNoteText,
  scoreText,
  searchedText,
  settingGroups,
  settingLabel,
} from './trial-settings';

function param(over: Partial<ParameterInfo> & { name: string }): ParameterInfo {
  return { kind: 'float', tunable: true, description: '', ...over };
}

function trial(i: number, score: number | null, over: Partial<TrialRow> = {}): TrialRow {
  return { trial_index: i, params: {}, score, status: score === null ? 'failed' : 'ok', ...over };
}

describe('settingLabel', () => {
  it('humanizes names and keeps the known short names upper case', () => {
    expect(settingLabel('base_bars')).toBe('Base bars');
    expect(settingLabel('min_rr')).toBe('Min R:R');
    expect(settingLabel('min_rs_rank')).toBe('Min RS rank');
    expect(settingLabel('stop_atr_mult')).toBe('Stop ATR mult');
    expect(settingLabel('trail_ema')).toBe('Trail EMA');
    expect(settingLabel('vix_stress')).toBe('VIX stress');
    expect(settingLabel('sma200_rising_bars')).toBe('SMA200 rising bars');
    expect(settingLabel('breakeven_at_1r')).toBe('Breakeven at 1R');
  });

  it('spells out vol', () => {
    expect(settingLabel('vol_mult')).toBe('Volume mult');
  });
});

describe('formatSetting', () => {
  it('reads booleans as On and Off', () => {
    expect(formatSetting(true).text).toBe('On');
    expect(formatSetting(false).text).toBe('Off');
  });

  it('keeps integers plain', () => {
    expect(formatSetting(63, param({ name: 'b', kind: 'int' })).text).toBe('63');
  });

  it('shows fractions as percents with at most one decimal', () => {
    const p = param({ name: 'x', unit: 'fraction' });
    expect(formatSetting(0.0136436, p).text).toBe('1.4%');
    expect(formatSetting(0.171482, p).text).toBe('17.1%');
    expect(formatSetting(0.25, p).text).toBe('25%');
  });

  it('gives multiples an x and three significant digits', () => {
    expect(formatSetting(2.78049, param({ name: 'v', unit: 'times' })).text).toBe('2.78x');
    expect(formatSetting(1.5, param({ name: 'v', unit: 'times' })).text).toBe('1.5x');
  });

  it('keeps three significant digits on other decimals, 100 or more as a whole number', () => {
    expect(formatSetting(4.67294, param({ name: 'r' })).text).toBe('4.67');
    expect(formatSetting(80.2201, param({ name: 'r' })).text).toBe('80.2');
    expect(formatSetting(1234.56, param({ name: 'r' })).text).toBe('1,235');
  });

  it('splits comma lists into tags in words', () => {
    const v = formatSetting('breakout,range_breakout,oversold_rebound');
    expect(v.tags).toEqual(['Breakout', 'Range breakout', 'Oversold rebound']);
  });

  it('sets tickers in the ticker face', () => {
    expect(formatSetting('SPY.US')).toEqual({ text: 'SPY.US', ticker: true });
    expect(formatSetting('VIX.INDX').ticker).toBe(true);
    expect(formatSetting('AAPL.US,MSFT.US').tags).toEqual(['AAPL.US', 'MSFT.US']);
  });

  it('shows the en dash when nothing is set', () => {
    expect(formatSetting('')).toEqual({ text: '–', empty: true });
    expect(formatSetting(null).empty).toBe(true);
  });
});

describe('columnDigits', () => {
  it('stays at three digits when the values read differently', () => {
    expect(columnDigits([4.67294, 1.56], param({ name: 'r' }))).toBe(3);
  });

  it('adds a digit when two different values would read the same', () => {
    const p = param({ name: 'r' });
    const digits = columnDigits([4.671, 4.674], p);
    expect(digits).toBe(4);
    expect(formatSetting(4.671, p, digits).text).not.toBe(formatSetting(4.674, p, digits).text);
  });

  it('adds a decimal to percents that would read the same', () => {
    const p = param({ name: 'f', unit: 'fraction' });
    const digits = columnDigits([0.0136, 0.0138], p);
    expect(formatSetting(0.0136, p, digits).text).toBe('1.36%');
  });

  it('ignores equal values', () => {
    expect(columnDigits([2, 2, 2], param({ name: 'r' }))).toBe(3);
  });
});

describe('rangePosition and rangeWords', () => {
  const p = param({ name: 'b', bounds: [15, 65] });

  it('places a value between its bounds, clamped', () => {
    expect(rangePosition(40, p)).toBeCloseTo(0.5);
    expect(rangePosition(15, p)).toBe(0);
    expect(rangePosition(80, p)).toBe(1);
  });

  it('is null without numeric bounds or a number', () => {
    expect(rangePosition(40, param({ name: 'x' }))).toBeNull();
    expect(rangePosition('a', p)).toBeNull();
    expect(rangePosition(1, param({ name: 'x', bounds: ['a', 'b'] }))).toBeNull();
  });

  it('says the third in words', () => {
    expect(rangeWords(0.1)).toBe('near the low end');
    expect(rangeWords(0.5)).toBe('mid range');
    expect(rangeWords(0.9)).toBe('near the high end');
    expect(rangeWords(null)).toBe('');
  });
});

describe('searchedText', () => {
  it('names the range in the setting own units', () => {
    expect(
      searchedText(param({ name: 'b', kind: 'int', bounds: [15, 65], unit: 'sessions' })),
    ).toBe('Searched 15 to 65 sessions.');
    expect(searchedText(param({ name: 'f', bounds: [0.01, 0.1], unit: 'fraction' }))).toBe(
      'Searched 1% to 10%.',
    );
    expect(searchedText(param({ name: 'c', kind: 'categorical' }))).toBe('');
  });
});

describe('settingGroups', () => {
  it('groups by area in spec order and puts the rest under Settings', () => {
    const params = [
      param({ name: 'setups', group: 'Setups' }),
      param({ name: 'base_bars', group: 'Breakout' }),
      param({ name: 'loose' }),
      param({ name: 'vol_mult', group: 'Breakout' }),
    ];
    expect(settingGroups(['vol_mult', 'setups', 'loose', 'unknown', 'base_bars'], params)).toEqual([
      { label: 'Setups', names: ['setups'] },
      { label: 'Breakout', names: ['base_bars', 'vol_mult'] },
      { label: 'Settings', names: ['loose', 'unknown'] },
    ]);
  });
});

describe('scores', () => {
  it('shows two decimals or the en dash', () => {
    expect(scoreText(1.4234)).toBe('1.42');
    expect(scoreText(null)).toBe('–');
  });

  it('takes the server best, else the highest score that ran', () => {
    expect(bestTrialIndex({ trials: [], best_index: 4 })).toBe(4);
    const trials = [trial(0, 0.2), trial(1, 0.9), trial(2, null)];
    expect(bestTrialIndex({ trials })).toBe(1);
    expect(bestTrialIndex({ trials: [trial(0, null)] })).toBeNull();
  });

  it('draws the bar from zero, to the left for a loss', () => {
    expect(scoreBar(1, [0, 1, 2])).toEqual({ start: 0, width: 50, negative: false });
    expect(scoreBar(-1, [-1, 1])).toEqual({ start: 0, width: 50, negative: true });
    expect(scoreBar(0, [0, 0])).toBeNull();
    expect(scoreBar(null, [1])).toBeNull();
  });
});

describe('scoreNoteText', () => {
  it('explains no trades as a warning', () => {
    const note = scoreNoteText('no_trades', [trial(0, 0), trial(1, 0)]);
    expect(note?.tone).toBe('warn');
    expect(note?.text).toMatch(/^No trades in the train window, so every trial scored 0\./);
  });

  it('counts the trials without trades', () => {
    const trials = [trial(0, 0, { n_trades: 0 }), trial(1, 0.5, { n_trades: 3 }), trial(2, null)];
    expect(scoreNoteText('some_no_trades', trials)?.text).toBe(
      '1 of 2 trials made no trades and scored 0.',
    );
  });

  it('hedges when trade counts are unknown', () => {
    expect(scoreNoteText('all_zero', [trial(0, 0), trial(1, 0)])?.text).toBe(
      'Every trial scored 0. That usually means no trades in the train window.',
    );
  });

  it('names the equal score', () => {
    expect(scoreNoteText('all_equal', [trial(0, 0.5), trial(1, 0.5)])?.text).toBe(
      'Every trial scored 0.50. The settings tried did not change the result.',
    );
  });

  it('says setting tried where trial is kept for On trial', () => {
    expect(scoreNoteText('all_zero', [trial(0, 0), trial(1, 0)], TRIED_WORDS)?.text).toBe(
      'Every setting tried scored 0. That usually means no trades in the train window.',
    );
  });

  it('says nothing without a note', () => {
    expect(scoreNoteText(null, [])).toBeNull();
  });
});

describe('orderTrials', () => {
  const trials = [trial(0, 0.2), trial(1, null), trial(2, 0.9), trial(3, 0.5)];

  it('sorts scores high to low with failed trials last', () => {
    const rows = orderTrials(trials, { key: 'score', dir: 'desc' }, null);
    expect(rows.map((t) => t.trial_index)).toEqual([2, 3, 0, 1]);
  });

  it('keeps failed trials last when sorting low to high', () => {
    const rows = orderTrials(trials, { key: 'score', dir: 'asc' }, null);
    expect(rows.map((t) => t.trial_index)).toEqual([0, 3, 2, 1]);
  });

  it('pins the best first under any sort', () => {
    const rows = orderTrials(trials, { key: 'trial', dir: 'asc' }, 2);
    expect(rows.map((t) => t.trial_index)).toEqual([2, 0, 1, 3]);
  });

  it('sorts by a setting', () => {
    const rows = orderTrials(
      [trial(0, 1, { params: { b: 30 } }), trial(1, 1, { params: { b: 10 } })],
      { key: 'b', dir: 'asc' },
      null,
    );
    expect(rows.map((t) => t.trial_index)).toEqual([1, 0]);
  });
});
