import { activeFormat, browserFormat } from '../../core/format/format';
import { type MarketHours, marketRail, msToNextMinute, regularHours } from './market-clock';

const BERLIN = 'Europe/Berlin';
const at = (iso: string) => Date.parse(iso);

/** Mon 7 Dec 2026 (winter: New York 09:30 is 15:30 in Berlin), then Tue 8 Dec. */
const MONDAY: MarketHours = {
  today: { date: '2026-12-07', open: '2026-12-07T14:30:00Z', close: '2026-12-07T21:00:00Z' },
  next: { date: '2026-12-08', open: '2026-12-08T14:30:00Z', close: '2026-12-08T21:00:00Z' },
};

describe('marketRail', () => {
  beforeEach(() => activeFormat.set({ locale: 'en-GB', timeZone: BERLIN, dateStyle: 'iso' }));
  afterEach(() => activeFormat.set(browserFormat()));

  it('shows the market open, the real time and the close, in the visitor zone', () => {
    const r = marketRail(MONDAY, at('2026-12-07T17:42:00Z'), BERLIN);
    expect(r.open).toBe(true);
    expect(r.state).toBe('US market open');
    expect(r.next).toBe('Closes 22:00');
    expect([r.openTime, r.nowTime, r.closeTime]).toEqual(['15:30', '18:42', '22:00']);
    // The rail runs 14:30 to 22:45: the open an hour in, the close 45 minutes before the end.
    expect(r.at.open).toBeCloseTo(60 / 495, 5);
    expect(r.at.close).toBeCloseTo(450 / 495, 5);
    expect(r.at.now).toBeCloseTo(252 / 495, 5);
    expect(r.traded).toBeCloseTo(192 / 390, 5);
    expect(r.aria).toBe(
      'US market open. Closes 22:00. Now 18:42, your time (Europe/Berlin). Today: open 15:30, close 22:00.',
    );
  });

  it('says when it opens later the same day', () => {
    const r = marketRail(MONDAY, at('2026-12-07T08:05:00Z'), BERLIN);
    expect(r.open).toBe(false);
    expect(r.state).toBe('US market closed');
    expect(r.next).toBe('Opens 15:30');
    expect(r.nowTime).toBe('09:05');
    expect(r.at.now).toBe(0);
    expect(r.traded).toBe(0);
  });

  it('names the day of the next open once the session is over', () => {
    const after = marketRail(MONDAY, at('2026-12-07T21:20:00Z'), BERLIN);
    expect(after.open).toBe(false);
    expect(after.next).toBe('Opens Tue 15:30');
    expect(after.traded).toBe(1);
    // Past the rail's end the rail shows the next session, now before its start.
    const late = marketRail(MONDAY, at('2026-12-07T22:30:00Z'), BERLIN);
    expect(late.next).toBe('Opens Tue 15:30');
    expect(late.nowTime).toBe('23:30');
    expect(late.at.now).toBe(0);
    expect(late.aria).toContain('Tue: open 15:30, close 22:00.');
  });

  it('skips a holiday and shows an early close from the calendar', () => {
    const thanksgiving: MarketHours = {
      today: null,
      next: { date: '2026-11-27', open: '2026-11-27T14:30:00Z', close: '2026-11-27T18:00:00Z' },
    };
    const r = marketRail(thanksgiving, at('2026-11-26T16:00:00Z'), BERLIN);
    expect(r.state).toBe('US market closed');
    expect(r.next).toBe('Opens Fri 15:30');
    expect(r.closeTime).toBe('19:00');
  });
});

describe('regularHours', () => {
  it('gives the 09:30 to 16:00 New York weekday session, with US daylight saving', () => {
    // Mon 9 Mar 2026: New York is on summer time, Berlin not yet (the gap weeks).
    const gap = regularHours(at('2026-03-09T12:00:00Z'));
    expect(gap.today).toEqual({
      date: '2026-03-09',
      open: '2026-03-09T13:30:00.000Z',
      close: '2026-03-09T20:00:00.000Z',
    });
    expect(gap.next.date).toBe('2026-03-10');
    const winter = regularHours(at('2026-12-07T10:00:00Z'));
    expect(winter.today?.open).toBe('2026-12-07T14:30:00.000Z');
  });

  it('has no session today at the weekend and opens on Monday', () => {
    const sat = regularHours(at('2026-12-05T15:00:00Z'));
    expect(sat.today).toBeNull();
    expect(sat.next.date).toBe('2026-12-07');
    // Friday evening in New York is still Friday there.
    const fri = regularHours(at('2026-12-05T03:00:00Z'));
    expect(fri.today?.date).toBe('2026-12-04');
  });
});

describe('msToNextMinute', () => {
  it('waits for the minute to turn over', () => {
    expect(msToNextMinute(at('2026-12-07T17:42:15Z'))).toBe(45_000);
    expect(msToNextMinute(at('2026-12-07T17:42:00Z'))).toBe(60_000);
  });
});
