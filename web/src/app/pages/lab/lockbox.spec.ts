import { ApiError } from '../../core/http/api-error';
import {
  dayBefore,
  fallbackLockboxStart,
  isLockboxRefusal,
  labWindow,
  reachesLockbox,
} from './lockbox';

const TODAY = new Date(Date.UTC(2026, 11, 9));
const REFUSAL =
  'the window reaches into the lockbox, the last 12 months from 2025-12-09, which lab runs and ' +
  'sweeps never read: end it before 2025-12-09, or ask an admin to open the lockbox with a reason';

describe('lockbox (REQ-LAB-DATA-12)', () => {
  it('guesses the start like the server: the same day 12 months back, in UTC', () => {
    expect(fallbackLockboxStart(TODAY)).toBe('2025-12-09');
    // 29 February minus a year: the last day of February, as the server does.
    expect(fallbackLockboxStart(new Date(Date.UTC(2028, 1, 29)))).toBe('2027-02-28');
    expect(fallbackLockboxStart(new Date(Date.UTC(2026, 2, 31)), 1)).toBe('2026-02-28');
    // 00:30 in Berlin is still the day before in UTC, like the server's today.
    expect(fallbackLockboxStart(new Date('2026-12-08T23:30:00Z'))).toBe('2025-12-08');
  });

  it('ends a lab window the day before the lockbox', () => {
    expect(dayBefore('2025-12-09')).toBe('2025-12-08');
    expect(dayBefore('2025-03-01')).toBe('2025-02-28');
    expect(labWindow('2025-12-09', TODAY)).toEqual({ start: '2023-12-08', end: '2025-12-08' });
    expect(labWindow('2025-12-09', TODAY, 3)).toEqual({ start: '2025-09-08', end: '2025-12-08' });
    // No lockbox: up to today.
    expect(labWindow(null, TODAY)).toEqual({ start: '2024-12-09', end: '2026-12-09' });
  });

  it('knows a window that reaches into it', () => {
    expect(reachesLockbox('2025-12-08', '2025-12-09')).toBe(false);
    expect(reachesLockbox('2025-12-09', '2025-12-09')).toBe(true);
    expect(reachesLockbox('2026-12-09', '2025-12-09')).toBe(true);
    expect(reachesLockbox('2026-12-09', null)).toBe(false);
    expect(reachesLockbox('', '2025-12-09')).toBe(false);
  });

  it("knows the server's refusal", () => {
    const refusal = new ApiError(422, 'Check what you entered', REFUSAL, [], null, null, {
      detail: REFUSAL,
    });
    expect(isLockboxRefusal(refusal)).toBe(true);
    expect(isLockboxRefusal(new ApiError(422, 'x', 'the window is too long'))).toBe(false);
    expect(isLockboxRefusal(new ApiError(403, 'x', 'only an admin can open the lockbox'))).toBe(
      false,
    );
    expect(isLockboxRefusal(new Error('lockbox'))).toBe(false);
  });
});
