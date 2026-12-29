import { openWord, plainValue } from './open-enum';

/** REQ-API-CONTRACT-9: a value the console does not know shows as plain text. */
describe('openWord', () => {
  const words = { shadow: 'On trial', active: 'Approved' } as const;

  it('gives the known word for a known value', () => {
    expect(openWord(words, 'active')).toBe('Approved');
  });

  it('shows a value it does not know as plain text instead of failing', () => {
    expect(openWord(words, 'paused_by_owner')).toBe('Paused by owner');
    expect(openWord(words, 'gateway_readonly')).toBe('Gateway readonly');
  });

  it('gives an empty string for no value', () => {
    expect(openWord(words, null)).toBe('');
    expect(openWord(words, undefined)).toBe('');
    expect(openWord(words, '')).toBe('');
  });

  it('never reads a key from the object prototype', () => {
    expect(openWord(words, 'constructor')).toBe('Constructor');
    expect(openWord(words, 'toString')).toBe('ToString');
  });
});

describe('plainValue', () => {
  it('turns an API key into words', () => {
    expect(plainValue('needs_recheck')).toBe('Needs recheck');
    expect(plainValue('day-loss')).toBe('Day loss');
    expect(plainValue('  ')).toBe('');
  });
});
