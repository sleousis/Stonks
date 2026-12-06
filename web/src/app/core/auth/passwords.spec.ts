import { FormControl } from '@angular/forms';

import {
  PASSWORD_MIN,
  generatePassword,
  passwordLength,
  passwordLengthProblem,
  passwordPolicy,
} from './passwords';

describe('generatePassword', () => {
  it('makes four groups of five unambiguous characters, long enough to use', () => {
    const pw = generatePassword();
    expect(pw).toMatch(/^([A-Za-z2-9]{5}-){3}[A-Za-z2-9]{5}$/);
    expect(pw).not.toMatch(/[01lIoO]/);
    expect(pw.length).toBeGreaterThanOrEqual(PASSWORD_MIN);
  });

  it('skips bytes that would bias the alphabet', () => {
    const bytes = [255, 0, 1, 2, 3, 4];
    let i = 0;
    const pw = generatePassword(() => bytes[i++ % bytes.length]);
    // 255 is rejected, so the first group starts with the alphabet's first letters.
    expect(pw.slice(0, 5)).toBe('abcde');
  });
});

describe('password policy (NIST 800-63B, REQ-ACCT-SIGNUP-5)', () => {
  it('counts code points after NFKC, so emoji and accents count as one each', () => {
    expect(passwordLength('ﬁ')).toBe(2); // the ligature normalizes to "fi"
    expect(passwordLength('😀😀')).toBe(2);
  });

  it('says too short or too long, and nothing about composition', () => {
    expect(passwordLengthProblem('short')).toBe('too_short');
    expect(passwordLengthProblem('a'.repeat(257))).toBe('too_long');
    expect(passwordLengthProblem('all lowercase words here')).toBeNull();
    expect(passwordLengthProblem('😀'.repeat(12))).toBeNull();
  });

  it('validates a form control the same way', () => {
    const v = passwordPolicy();
    expect(v(new FormControl('short'))).toEqual({ password: 'too_short' });
    expect(v(new FormControl('a long enough sentence'))).toBeNull();
    // Empty is the required validator's job.
    expect(v(new FormControl(''))).toBeNull();
  });
});
