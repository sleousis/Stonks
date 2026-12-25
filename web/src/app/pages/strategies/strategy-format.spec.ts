import {
  STATUS_FILTERS,
  builtByAnotherMember,
  knownLimits,
  notifiedWords,
  verdictTone,
} from './strategy-format';

describe('STATUS_FILTERS', () => {
  it('reads All, Approved, On trial, Retired (B1)', () => {
    expect(STATUS_FILTERS.map((f) => f.label)).toEqual(['All', 'Approved', 'On trial', 'Retired']);
  });
});

describe('verdictTone', () => {
  it('gives every verdict level one callout tone', () => {
    expect(verdictTone('worth')).toBe('gain');
    expect(verdictTone('promising')).toBe('info');
    expect(verdictTone('not_yet')).toBe('loss');
    expect(verdictTone('on_trial')).toBe('info');
  });
});

describe('knownLimits (REQ-STRAT-INV-5)', () => {
  const card = {
    applicable_asset_classes: ['equity'],
    metadata: { label_horizon_bars: 5 },
    provenance: { premortem: '  Chop in sideways markets.  ' },
  };

  it('lists asset classes, horizon, where it fails and minimum capital', () => {
    const rows = knownLimits(card, { min_capital: 2500, currency: 'USD' });
    expect(rows.map((r) => r.label)).toEqual([
      'Trades only',
      'Holds for',
      'Where it can fail',
      'Needs at least',
    ]);
    expect(rows[0].text).toBe('Stocks');
    expect(rows[1].text).toBe('5 periods');
    expect(rows[2].text).toBe('Chop in sideways markets.');
    expect(rows[3].text).toContain('2');
  });

  it('falls back to the approval checklist premortem and leaves out what is not recorded', () => {
    const rows = knownLimits(
      {
        applicable_asset_classes: [],
        metadata: { label_horizon_bars: 1 },
        provenance: { premortem: ' ' },
      },
      { premortem: 'Crowded trade.', min_capital: null },
    );
    expect(rows.map((r) => [r.label, r.text, r.figure])).toEqual([
      ['Holds for', '1 period', true],
      ['Where it can fail', 'Crowded trade.', false],
    ]);
  });

  it('is empty when nothing is recorded, so the page says No limits recorded', () => {
    expect(knownLimits(null, null)).toEqual([]);
    expect(
      knownLimits(
        { applicable_asset_classes: [], metadata: { label_horizon_bars: 0 }, provenance: null },
        null,
      ),
    ).toEqual([]);
  });
});

describe('builtByAnotherMember (REQ-STRAT-SEC-10)', () => {
  it('marks a strategy another person made', () => {
    expect(builtByAnotherMember('usr_bob', 'usr_alice')).toBe(true);
  });

  it('never marks your own, a source or an unknown maker', () => {
    expect(builtByAnotherMember('usr_alice', 'usr_alice')).toBe(false);
    for (const source of ['lab', 'studio', 'starter', 'system']) {
      expect(builtByAnotherMember(source, 'usr_alice')).toBe(false);
    }
    expect(builtByAnotherMember(null, 'usr_alice')).toBe(false);
    expect(builtByAnotherMember(undefined, null)).toBe(false);
  });
});

describe('notifiedWords (REQ-STRAT-STATE-9)', () => {
  it('says when nobody was told', () => {
    expect(notifiedWords({ people: 0, you: false })).toBe('Nobody else was told.');
  });

  it('counts the people told and says when you are one of them', () => {
    expect(notifiedWords({ people: 1, you: false })).toBe('Stonks told 1 person who follows it.');
    expect(notifiedWords({ people: 3, you: false })).toBe('Stonks told 3 people who follow it.');
    expect(notifiedWords({ people: 1, you: true })).toBe(
      'Stonks told you, as the owner of a follow it changed.',
    );
    expect(notifiedWords({ people: 2, you: true })).toBe(
      'Stonks told 2 people who follow it, you among them.',
    );
  });

  it('says nothing for an answer without the count', () => {
    expect(notifiedWords(null)).toBe('');
  });
});
