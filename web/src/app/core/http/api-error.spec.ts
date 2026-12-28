import { HttpErrorResponse, HttpHeaders } from '@angular/common/http';

import { ApiError, codeCopy, errorMessage, toApiError } from './api-error';
import { ERROR_CODES } from './error-codes.gen';
import { activeLanguage } from '../i18n/language';

describe('toApiError', () => {
  it('uses the problem-details detail as the message', () => {
    const body = { title: 'Conflict', status: 409, detail: 'strategy is already active' };
    const err = toApiError(body, new HttpErrorResponse({ status: 409, error: body }));
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(409);
    // The title comes from the status, never the server's HTTP name (ux-ease, Copy rules).
    expect(err.title).toBe('This was not done');
    expect(err.message).toBe(
      'Strategy is already active. Reload the page to see where it stands, then try again.',
    );
  });

  it('keeps the whole problem body for extra fields', () => {
    const err = toApiError(
      { title: 'Conflict', status: 409, code: 'order_refused', risk_adjustments: [{ rule: 'x' }] },
      { status: 409 },
    );
    expect(err.code).toBe('order_refused');
    expect(err.problem['risk_adjustments']).toEqual([{ rule: 'x' }]);
    expect(toApiError('plain', { status: 500 }).problem).toEqual({});
  });

  it('says a refusal the server wrote in both languages in the one on screen', () => {
    const body = {
      title: 'Invalid request',
      status: 422,
      detail: 'Test at most 5 names.',
      said: { en: 'Test at most 5 names.', el: 'Δοκιμάστε το πολύ 5 τίτλους.' },
    };
    expect(toApiError(body, { status: 422 }).message).toContain('Test at most 5 names.');
    activeLanguage.set('el');
    try {
      expect(toApiError(body, { status: 422 }).message).toBe('Δοκιμάστε το πολύ 5 τίτλους.');
    } finally {
      activeLanguage.set('en');
    }
  });

  it('never shows an HTTP status name: a bare one becomes what to do', () => {
    const err = toApiError({ title: 'Not Found', status: 404 });
    expect(err.status).toBe(404);
    expect(err.title).toBe('This no longer exists');
    expect(err.message).not.toMatch(/not found/i);
    const crash = toApiError({
      title: 'Internal Server Error',
      status: 500,
      detail: 'internal server error',
    });
    expect(crash.title).toBe('Something went wrong on the server. Try again');
    expect(crash.message).not.toMatch(/internal server error/i);
  });

  it('titles every status from the Copy rules table, whatever the server sent', () => {
    const cases: [number, string][] = [
      [400, 'Check what you entered'],
      [422, 'Check what you entered'],
      [401, 'Sign in again'],
      [403, 'You do not have access to this'],
      [404, 'This no longer exists'],
      [409, 'This was not done'],
      [503, 'Stonks is busy. Try again in a minute'],
      [500, 'Something went wrong on the server. Try again'],
      [502, 'Something went wrong on the server. Try again'],
    ];
    for (const [status, title] of cases) {
      const err = toApiError({ title: 'Forbidden', status, detail: 'x happened' }, { status });
      expect(err.title, String(status)).toBe(title);
      expect(err.title).not.toMatch(/Conflict|Forbidden|Invalid request|Bad request|HTTP/);
    }
  });

  it('titles a closed code prompt by what it needs (403 step_up_required)', () => {
    const err = toApiError({
      title: 'Forbidden',
      status: 403,
      detail: 'step_up_required: approving needs a fresh second factor',
    });
    expect(err.title).toBe('This needs a code from your authenticator app');
  });

  it('a refused order reads "This was not done", never "already done"', () => {
    const err = toApiError(
      { title: 'Conflict', status: 409, code: 'order_refused', detail: 'order refused by risk' },
      { status: 409 },
    );
    expect(err.title).toBe('This was not done');
  });

  it('strips ids a person cannot use from the message', () => {
    const err = toApiError(
      {
        title: 'Conflict',
        status: 409,
        detail:
          'portfolio pf_65e4069a9c46 already follows sub_1a2b3c4d (ticket tk_9f8e7d6c5b4a, run 3fa85f6457174562b3fc2c963f66afa6)',
      },
      { status: 409 },
    );
    expect(err.message).not.toMatch(/pf_|sub_|tk_|[0-9a-f]{8,}/);
    expect(err.message).toMatch(/portfolio already follows/i);
    expect(err.message).not.toMatch(/\s{2,}|\(\s*\)|\(\s*,/);
  });

  it('lists field errors from a 422 without the body/query prefix', () => {
    const body = {
      title: 'Invalid request',
      status: 422,
      detail: 'validation failed',
      errors: [
        { loc: ['body', 'tickers', 0], msg: 'String should match pattern', type: 'x' },
        { loc: ['query', 'limit'], msg: 'Input should be greater than 0', type: 'y' },
      ],
    };
    const err = toApiError(body, new HttpErrorResponse({ status: 422, error: body }));
    expect(err.fieldErrors).toEqual([
      { field: 'tickers.0', message: 'String should match pattern' },
      { field: 'limit', message: 'Input should be greater than 0' },
    ]);
    // Field words, never API names, and no "validation failed" prefix.
    expect(err.title).toBe('Check what you entered');
    expect(err.message).toBe(
      'Tickers: string should match pattern. Limit: input should be greater than 0.',
    );
  });

  it('reads the field and the reason of a rule of Stonks itself', () => {
    const body = {
      title: 'Invalid request',
      status: 422,
      detail: 'This looks like a key.',
      errors: [
        { field: 'secret_keys.place', code: 'looks_like_a_key', message: 'This looks like a key.' },
      ],
    };
    const err = toApiError(body, { status: 422 });
    expect(err.fieldErrors).toEqual([
      { field: 'secret_keys.place', message: 'This looks like a key.' },
    ]);
    expect(err.message).toBe('Place: this looks like a key.');
  });

  it('asks to fill in a missing field by its words', () => {
    const body = {
      title: 'Invalid request',
      status: 422,
      detail: 'validation failed',
      errors: [{ loc: ['body', 'start_date'], msg: 'Field required', type: 'missing' }],
    };
    const err = toApiError(body, { status: 422 });
    expect(err.message).toBe('Fill in Start date.');
    expect(err.message).not.toContain('start_date');
  });

  it('adds a sign-in hint to 401s', () => {
    const body = { title: 'Unauthorized', status: 401, detail: 'missing or invalid bearer token' };
    const err = toApiError(body, new HttpErrorResponse({ status: 401, error: body }));
    expect(err.isAuth).toBe(true);
    // The title says what to do; the message is not repeated.
    expect(err.title).toBe('Sign in again');
    expect(err.message).toBe('Missing or invalid bearer token. Sign in again.');
  });

  it('reads the auth code at the start of the detail and says it plainly', () => {
    const cases: [number, string, string, string][] = [
      [401, 'mfa_required: finish signing in', 'mfa_required', 'Finish signing in with your code.'],
      [
        401,
        'not_authenticated: missing or invalid credentials',
        'not_authenticated',
        'You are signed out. Sign in again.',
      ],
      [401, 'invalid_credentials', 'invalid_credentials', 'That did not match. Try again.'],
      [
        403,
        'step_up_required: users.manage needs a fresh second factor',
        'step_up_required',
        'Confirm it is you with a code from your authenticator app.',
      ],
      [
        429,
        'too_many_attempts: too many failed attempts; try again later',
        'too_many_attempts',
        'Too many tries. Wait a few minutes, then try again.',
      ],
      [
        403,
        'csrf_failed: bad token',
        'csrf_failed',
        'Your session is out of date. Reload the page.',
      ],
      [
        403,
        'forbidden: users.read is not allowed',
        'forbidden',
        'Your role cannot do this. Ask an admin if you need it.',
      ],
    ];
    for (const [status, detail, code, message] of cases) {
      const body = { title: 'x', status, detail };
      const err = toApiError(body, new HttpErrorResponse({ status, error: body }));
      expect(err.code).toBe(code);
      expect(err.message).toBe(message);
    }
  });

  it('says how long to wait after too many tries, from Retry-After (REQ-ACCT-UX-7)', () => {
    const body = { title: 'Too Many Requests', status: 429, code: 'too_many_attempts' };
    const after = (wait: string) =>
      toApiError(
        new HttpErrorResponse({
          status: 429,
          error: body,
          headers: new HttpHeaders({ 'Retry-After': wait }),
        }),
      ).message;
    expect(after('290')).toBe('Too many tries. Wait 5 minutes, then try again.');
    expect(after('40')).toBe('Too many tries. Wait a minute, then try again.');
    expect(after('soon')).toBe('Too many tries. Wait a few minutes, then try again.');
    // The generated client hands the body and the response apart.
    expect(
      toApiError(body, { status: 429, headers: new Headers({ 'Retry-After': '120' }) }),
    ).toEqual(
      expect.objectContaining({ message: 'Too many tries. Wait 2 minutes, then try again.' }),
    );
  });

  it('says a missing server setting plainly, with who can fix it (REQ-ACCT-UX-7)', () => {
    const body = {
      title: 'Not configured',
      status: 503,
      code: 'not_configured',
      detail: 'STONKS_SECRET_KEYS is not set',
    };
    const err = toApiError(new HttpErrorResponse({ status: 503, error: body }));
    expect(err.code).toBe('not_configured');
    expect(err.isNetwork).toBe(false);
    expect(err.title).toBe('This is not set up yet');
    expect(err.message).toBe(
      'This server is missing a setting or key that this needs. Ask your admin to set it up.',
    );
  });

  it('has no code when the detail does not start with one', () => {
    const body = { title: 'Conflict', status: 409, detail: 'strategy is already active' };
    expect(toApiError(body).code).toBeNull();
  });

  const UNREACHABLE = "Can't reach Stonks. Check your connection or Tailscale, then try again.";

  it('explains a network failure (status 0)', () => {
    const err = toApiError(new ProgressEvent('error'), new HttpErrorResponse({ status: 0 }));
    expect(err.isNetwork).toBe(true);
    expect(err.code).toBe('unreachable');
    expect(err.message).toBe(UNREACHABLE);
    expect(err.message).not.toMatch(/stonks serve|`|admin/);
  });

  it('reads a proxy 502, 503 or 504 with no Stonks problem as unreachable', () => {
    for (const status of [502, 503, 504]) {
      for (const body of ['<html>Bad Gateway</html>', '', null]) {
        const err = toApiError(new HttpErrorResponse({ status, error: body }));
        expect(err.isNetwork).toBe(true);
        expect(err.message).toBe(UNREACHABLE);
        expect(err.message).not.toContain('Nothing was changed');
      }
    }
  });

  it("keeps Stonks' own 503 problem as its own message", () => {
    const body = { title: 'Service Unavailable', status: 503, detail: 'the lake is busy' };
    const err = toApiError(new HttpErrorResponse({ status: 503, error: body }));
    expect(err.isNetwork).toBe(false);
    expect(err.message).toBe('The lake is busy. Wait a moment, then try again.');
  });

  it('says what became of a write that lost its connection', () => {
    const cases: [string, RegExp][] = [
      ['write_not_received', /did not reach Stonks, so nothing was changed/],
      ['write_running', /still working on it/],
      ['write_unknown', /not known whether this went through/],
    ];
    for (const [code, message] of cases) {
      const err = toApiError(new HttpErrorResponse({ status: 0, error: { code } }));
      expect(err.code).toBe(code);
      expect(err.isNetwork).toBe(true);
      expect(err.message).toMatch(message);
    }
  });

  it('says a read that timed out did not answer in time', () => {
    const err = toApiError(new HttpErrorResponse({ status: 0, error: { code: 'load_timeout' } }));
    expect(err.isNetwork).toBe(true);
    expect(err.message).toBe('Stonks did not answer in time. Try again.');
  });

  it('reads a separate problem code field', () => {
    const body = {
      title: 'Forbidden',
      status: 403,
      detail: 'fresh code needed',
      code: 'step_up_required',
    };
    const err = toApiError(body);
    expect(err.code).toBe('step_up_required');
    expect(err.message).toContain('authenticator');
  });

  it('keeps an unknown code but the API message', () => {
    const body = { title: 'Conflict', status: 409, detail: 'gate refused', code: 'gate_failed' };
    const err = toApiError(body);
    expect(err.code).toBe('gate_failed');
    expect(err.message).toBe(
      'Gate refused. Reload the page to see where it stands, then try again.',
    );
  });

  it('uses a plain-text error body, unless it is only a status name', () => {
    expect(toApiError('broker is down', new HttpErrorResponse({ status: 409 })).message).toBe(
      'Broker is down. Reload the page to see where it stands, then try again.',
    );
    const err = toApiError('conflict', new HttpErrorResponse({ status: 409 }));
    expect(err.message).toBe('Nothing was changed. Reload the page and try again.');
    expect(err.title).toBe('This was not done');
  });

  it('accepts an HttpErrorResponse directly', () => {
    const res = new HttpErrorResponse({
      status: 503,
      error: { title: 'Service Unavailable', status: 503, detail: 'API token not configured' },
    });
    expect(toApiError(res).message).toBe(
      'API token not configured. Wait a moment, then try again.',
    );
  });
});

describe('errorMessage', () => {
  it('handles ApiError, Error and unknown values', () => {
    expect(errorMessage(new ApiError(409, 'Conflict', 'already active'))).toBe('already active');
    expect(errorMessage(new Error('boom'))).toBe('boom');
    expect(errorMessage(42)).toBe('Something went wrong. Reload the page and try again.');
    expect(errorMessage(new TypeError('x is undefined'))).toBe(errorMessage(42));
  });
});

describe('codeCopy (REQ-API-ERR-6)', () => {
  it('has copy for every code the API lists', () => {
    for (const [code, info] of Object.entries(ERROR_CODES)) {
      expect(info.meaning.length).toBeGreaterThan(0);
      expect(codeCopy(code) === null).toBe(info.generic);
    }
  });

  it('says what a busy lake means and what to do when the server only named the status', () => {
    const err = toApiError(
      { title: 'Service Unavailable', status: 503, code: 'lake_busy' },
      {
        status: 503,
      },
    );
    expect(err.code).toBe('lake_busy');
    expect(err.message).toBe(codeCopy('lake_busy'));
    expect(err.message).toBe(
      'The market data store is busy with another write. Wait a moment, then try again.',
    );
  });

  it('keeps the status wording for a generic code and the server sentence when there is one', () => {
    const generic = toApiError(
      { title: 'Not Found', status: 404, code: 'not_found' },
      {
        status: 404,
      },
    );
    expect(generic.message).toBe(
      'It may have been removed. Reload the page to see what is there now.',
    );
    const told = toApiError(
      { title: 'Service Unavailable', status: 503, code: 'timeout', detail: 'it may still finish' },
      { status: 503 },
    );
    expect(told.message).toBe(
      'It may still finish. Reload in a moment to see whether it went through before you try again.',
    );
    expect(codeCopy('no_such_code')).toBeNull();
  });
});
