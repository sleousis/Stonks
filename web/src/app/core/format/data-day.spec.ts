import { isStaleDay, oldestDay } from './data-day';

describe('isStaleDay (REQ-UX-STATE-2)', () => {
  const at = (day: string) => new Date(`${day}T12:00:00Z`);

  it('is fresh for today, yesterday and for Friday read on Monday', () => {
    expect(isStaleDay('2026-12-11', at('2026-12-11'))).toBe(false);
    expect(isStaleDay('2026-12-10', at('2026-12-11'))).toBe(false);
    expect(isStaleDay('2026-12-11', at('2026-12-14'))).toBe(false);
    expect(isStaleDay('2026-12-12', at('2026-12-14'))).toBe(false);
  });

  it('is stale past one trading day, over a weekend and over weeks', () => {
    expect(isStaleDay('2026-12-09', at('2026-12-11'))).toBe(true);
    expect(isStaleDay('2026-12-11', at('2026-12-15'))).toBe(true);
    expect(isStaleDay('2026-12-10', at('2026-12-14'))).toBe(true);
    expect(isStaleDay('2026-11-02', at('2026-12-14'))).toBe(true);
    expect(isStaleDay('2026-12-09T22:15:00Z', at('2026-12-11'))).toBe(true);
  });

  it('never calls a missing, broken or later day stale', () => {
    expect(isStaleDay(null)).toBe(false);
    expect(isStaleDay('soon')).toBe(false);
    expect(isStaleDay('2026-12-20', at('2026-12-14'))).toBe(false);
  });

  it('takes the oldest of several days', () => {
    expect(oldestDay(['2026-12-11', null, '2026-12-09', undefined])).toBe('2026-12-09');
    expect(oldestDay([])).toBeNull();
  });
});
