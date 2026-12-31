import { describe, expect, it } from 'vitest';

import { logTitle } from './log-words';

// REQ-OPS-OBS-22
describe('logTitle', () => {
  it('says a known line as a sentence', () => {
    expect(logTitle('options.rate_curve.flat_fallback')).toBe(
      'Options: no recent interest rates for this date, so one fixed rate was used.',
    );
    expect(logTitle('scheduler.none')).toBe('No scheduler runs, so planned jobs do not start.');
    expect(logTitle('notify')).toBe(
      'Stonks wrote an alert for the admins. Open the line to read it.',
    );
  });

  it('names the part and reads the rest as words, never a code', () => {
    expect(logTitle('tick.auto_pause_failed')).toBe('Trading run: auto pause failed');
    expect(logTitle('mail_domain.check_failed')).toBe('Mail domain check failed');
    for (const code of ['ibkr.borrow.hard_without_fee', 'bars_skipped_bad_close', 'started']) {
      expect(logTitle(code)).not.toMatch(/[._]/);
    }
  });

  it('leaves a sentence from a library alone', () => {
    expect(logTitle('Connection pool is full, discarding connection.')).toBe(
      'Connection pool is full, discarding connection.',
    );
  });
});
