import { HttpErrorResponse, HttpHeaders } from '@angular/common/http';

import { toApiError } from './api-error';
import { ERROR_CODES } from './error-codes.gen';
import { activeLanguage } from '../i18n/language';
import { loadGreek } from '../i18n/translate';
import { codeAction, nextStep, saysNextStep, withNextStep } from './next-step';

const STATUSES = [400, 401, 403, 404, 405, 409, 410, 413, 415, 422, 429, 500, 501, 502, 503, 504];
/** Words of the API that no screen may show. */
const API_SPEAK = /Retry-After|Idempotency|blockers|used_by|the detail\b|[a-z]_[a-z]/;

function failed(status: number, body: Record<string, unknown>, headers = {}) {
  return toApiError(
    new HttpErrorResponse({
      status,
      error: { title: 'x', status, ...body },
      headers: new HttpHeaders(headers),
    }),
  );
}

describe("a broker's refusal in Greek (REQ-LEAD-BRK-9)", () => {
  beforeAll(() => loadGreek());
  afterEach(() => activeLanguage.set('en'));

  it('reads in the console language and gets no second next step', () => {
    const detail = 'The broker did not answer. Try again in a few minutes.';
    expect(failed(502, { detail }).message).toBe(detail);
    activeLanguage.set('el');
    expect(failed(502, { detail }).message).toBe(
      'Ο χρηματιστής δεν απάντησε. Δοκιμάστε ξανά σε λίγα λεπτά.',
    );
  });

  it('still says what to do when the sentence does not', () => {
    activeLanguage.set('el');
    expect(failed(422, { detail: 'The broker refused this request.' }).message).toBe(
      'Ο χρηματιστής αρνήθηκε αυτό το αίτημα. Ελέγξτε τη φόρμα και δοκιμάστε ξανά.',
    );
  });
});

describe('every failure says what to do next (REQ-UX-COPY-11)', () => {
  it('for every code the API lists, with a server sentence and without one', () => {
    for (const [code, info] of Object.entries(ERROR_CODES)) {
      for (const detail of ['something is wrong', code, undefined]) {
        const { message } = failed(info.status, { code, detail });
        expect(saysNextStep(message), `${code}: ${message}`).toBe(true);
        expect(message, code).not.toMatch(API_SPEAK);
      }
    }
  });

  it('never speaks of request headers', () => {
    const detail = 'the Idempotency-Key header is missing';
    expect(failed(400, { code: 'idempotency_key_required', detail }).message).toBe(
      'Nothing was changed. Reload the page and try again.',
    );
  });

  it('for every status, also when the code is not known', () => {
    for (const status of STATUSES) {
      for (const body of [{}, { detail: 'the book is closed' }, { code: 'brand_new' }]) {
        const { message } = failed(status, body);
        expect(saysNextStep(message), `${status}: ${message}`).toBe(true);
      }
    }
  });

  it('never shows only an error code (REQ-PORT-UX-8)', () => {
    expect(failed(409, { detail: 'order_refused' }).message).toBe(
      'The order was refused by a halt, a risk rule or the live stage. Change the order and check it again.',
    );
    expect(failed(409, { detail: 'brand_new_code' }).message).toBe(
      'Nothing was changed. Reload the page and try again.',
    );
  });

  it('leaves a server sentence alone when it already says the step', () => {
    for (const text of [
      'a tick is running now; try again when it has finished',
      'no price for X in the lake: check the ticker',
      'the app needs a key. Ask your admin to set it up.',
      'Prepare first, then restart',
    ]) {
      expect(withNextStep(text, 'Reload the page.'), text).toBe(
        saysNextStep(text) ? text : `${text}. Reload the page.`,
      );
    }
    expect(saysNextStep('no price for X in the lake: check the ticker')).toBe(true);
    expect(saysNextStep('the run is in use')).toBe(false);
    expect(saysNextStep('the stop price is too close')).toBe(false);
  });

  it('makes two sentences, and keeps a ticker or a path as it is', () => {
    expect(withNextStep('the lake is busy', 'Wait.')).toBe('The lake is busy. Wait.');
    expect(withNextStep('brk-b.US has no price', 'Wait.')).toBe('brk-b.US has no price. Wait.');
  });

  it('says how long to wait when the server does', () => {
    expect(nextStep(429, 'rate_limited', 20)).toBe('Wait 20 seconds, then try again.');
    expect(nextStep(503, 'lake_busy', 1)).toBe('Wait a moment, then try again.');
    expect(nextStep(429, 'rate_limited', 60)).toBe('Wait a minute, then try again.');
    expect(nextStep(429, 'rate_limited', 290)).toBe('Wait 5 minutes, then try again.');
    expect(nextStep(429, 'quota_exceeded', 6 * 3600)).toBe('Try again in about 6 hours.');
    // A wait on an answer that another try does not fix says nothing.
    expect(nextStep(409, 'order_refused', 30)).toBe('Change the order and check it again.');
    const busy = failed(
      503,
      { code: 'lake_busy', detail: 'the lake is busy' },
      { 'Retry-After': '5' },
    );
    expect(busy.message).toBe('The lake is busy. Wait 5 seconds, then try again.');
  });

  it('has no step of its own for an unknown or a generic code', () => {
    expect(codeAction('brand_new')).toBeNull();
    expect(codeAction('not_found')).toBeNull();
    expect(codeAction(null)).toBeNull();
  });
});
