import { STATUS_FILTERS, verdictTone } from './strategy-format';

describe('STATUS_FILTERS', () => {
  it('reads All, Approved, On trial, Retired (B1)', () => {
    expect(STATUS_FILTERS.map((f) => f.label)).toEqual(['All', 'Approved', 'On trial', 'Retired']);
  });
});

describe('verdictTone', () => {
  it('gives every verdict level one callout tone', () => {
    expect(verdictTone('worth')).toBe('gain');
    expect(verdictTone('promising')).toBe('warn');
    expect(verdictTone('not_yet')).toBe('loss');
    expect(verdictTone('on_trial')).toBe('info');
  });
});
