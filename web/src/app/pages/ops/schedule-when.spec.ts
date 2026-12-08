import { shortWhen } from './schedule-when';

describe('shortWhen', () => {
  it('says a market session trigger in a few words', () => {
    expect(shortWhen('45 minutes before the New York market opens, on trading days')).toBe(
      '45 min before US open',
    );
    expect(shortWhen('30 minutes after the New York market closes, on trading days')).toBe(
      '30 min after US close',
    );
    expect(shortWhen('2 hours after the London market closes, on trading days')).toBe(
      '2 h after London close',
    );
    expect(shortWhen('When the New York market closes, on trading days')).toBe('At US close');
  });

  it('keeps a daily time, in the zone the full sentence already uses', () => {
    expect(shortWhen('Every day at 05:30 (04:30 UTC)')).toBe('Daily 05:30');
    expect(shortWhen('Every day at 05:00 UTC')).toBe('Daily 05:00 UTC');
    expect(shortWhen('Sundays at 08:00 (07:00 UTC)')).toBe('Sundays 08:00');
    expect(shortWhen('Every New York trading day at 06:00 (05:00 UTC)')).toBe(
      'US trading days 06:00',
    );
  });

  it('shortens an interval', () => {
    expect(shortWhen('Every 4 hours')).toBe('Every 4 h');
    expect(shortWhen('Every minute')).toBe('Every min');
    expect(shortWhen('Every 15 minutes')).toBe('Every 15 min');
  });

  it('leaves words it does not know as they are', () => {
    expect(shortWhen('XNYS close + 45 min on trading days')).toBe(
      'XNYS close + 45 min on trading days',
    );
  });
});
