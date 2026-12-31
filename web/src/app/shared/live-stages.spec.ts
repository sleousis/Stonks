import { checkText } from './live-stages';

describe('checkText (U-15)', () => {
  const drill = (over = {}) => ({
    name: 'kill_switch_drill',
    detail: 'no passing Stop trading drill yet: run `stonks halts drill`',
    passed: false,
    ...over,
  });

  it('says a counted check as a count', () => {
    const sessions = {
      name: 'sessions',
      detail: '0 sessions recorded in live_small',
      passed: false,
      value: 0,
      required: 60,
    };
    expect(checkText(sessions, false)).toBe('0 of 60');
  });

  it('shows a command to an admin only', () => {
    expect(checkText(drill(), false)).toBe('Not done yet. Your admin runs it.');
    expect(checkText(drill(), true)).toContain('stonks halts drill');
    const old = drill({ detail: 'last Stop trading drill failed 3 days ago: fix it', value: 3 });
    expect(checkText(old, false)).toBe('last Stop trading drill failed 3 days ago');
  });

  it('says a clean replay by its sessions', () => {
    const detail = '1 strategy replayed without a problem over 5 sessions';
    expect(checkText({ name: 'recent_replay', detail, passed: true }, false)).toBe(
      'The last 5 sessions replay without a problem.',
    );
  });

  it('puts a stage id in trader words', () => {
    expect(checkText({ name: 'top_stage', detail: 'live_scale is the top' }, false)).toBe(
      'Real money, full is the top',
    );
  });
});
