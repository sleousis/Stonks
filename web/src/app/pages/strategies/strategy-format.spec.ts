import {
  STATUS_FILTERS,
  builtByAnotherMember,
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
