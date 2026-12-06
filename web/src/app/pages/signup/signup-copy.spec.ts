import { ApiError } from '../../core/http/api-error';
import {
  COPY,
  consentLead,
  deletionBlocked,
  documentList,
  fieldCodes,
  fieldMessage,
  formMessage,
  problemCode,
  sentTo,
  tokenFromFragment,
  tooManyTries,
} from './signup-copy';

const problem = (status: number, extra: Record<string, unknown>) =>
  new ApiError(status, 't', 'server words', [], null, null, { status, title: 't', ...extra });

describe('open sign-up copy (REQ-ACCT-SIGNUP-31)', () => {
  it('has no em dashes and no uppercase shouting', () => {
    const all = JSON.stringify(COPY);
    expect(all).not.toContain('—');
    expect(all).not.toMatch(/\b[A-Z]{4,}\b(?<!DELETE)/);
  });

  it('fills the strings that take data', () => {
    expect(sentTo('ana@example.com')).toBe(
      'We sent a link to ana@example.com. It works for 24 hours.',
    );
    expect(tooManyTries(0.2)).toBe('Too many tries. Try again in 1 minute.');
    expect(tooManyTries(10)).toBe('Too many tries. Try again in 10 minutes.');
    expect(deletionBlocked('Main', 'live_small')).toContain('Main is at the live_small stage');
    expect(consentLead(documentList(['terms', 'risk']), 2)).toBe(
      'We updated the Terms and the Risk notice. Read them and accept to continue.',
    );
    expect(consentLead(documentList(['risk']))).toBe(
      'We updated the Risk notice. Read it and accept to continue.',
    );
  });
});

describe('reading refusals', () => {
  it('finds the code in the problem field or the detail prefix', () => {
    expect(problemCode(problem(403, { detail: 'email_unverified: confirm first' }))).toBe(
      'email_unverified',
    );
    expect(problemCode(new ApiError(403, 't', 'm', [], 'signup_closed'))).toBe('signup_closed');
    expect(problemCode(new Error('x'))).toBeNull();
  });

  it('maps 422 field codes to their field and words', () => {
    const err = problem(422, {
      errors: [
        { loc: ['body', 'password'], msg: 'too common', type: 'password_common' },
        { loc: ['body', 'email'], code: 'email_domain_blocked', msg: 'nope' },
      ],
    });
    expect(fieldCodes(err)).toEqual({
      password: 'password_common',
      email: 'email_domain_blocked',
    });
    expect(fieldMessage('password_common')).toBe(COPY.D8);
    expect(fieldMessage('email_domain_blocked')).toBe(COPY.D6);
    expect(fieldCodes(problem(422, { detail: 'password_common: x' }))).toEqual({
      password: 'password_common',
    });
  });

  it('says offline, rate limited and closed in the deck words', () => {
    expect(formMessage(new ApiError(0, 't', 'm'))).toBe(COPY.D20);
    expect(formMessage(problem(429, { retry_after: 300 }))).toBe(
      'Too many tries. Try again in 5 minutes.',
    );
    expect(formMessage(problem(403, { detail: 'signup_closed: no' }))).toBe(COPY.D4);
  });

  it('reads the token from the fragment only', () => {
    expect(tokenFromFragment('t=abc')).toBe('abc');
    expect(tokenFromFragment('#t=abc&x=1')).toBe('abc');
    expect(tokenFromFragment('')).toBeNull();
    expect(tokenFromFragment(null)).toBeNull();
  });
});
