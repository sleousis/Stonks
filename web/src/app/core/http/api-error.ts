import { HttpErrorResponse } from '@angular/common/http';

import type { ProblemDetails } from '../../api/generated/types.gen';
import { SOURCE, activeLanguage } from '../i18n/language';
import { msg, t } from '../i18n/translate';
import { errorCode, errorCodesReady } from './error-codes';
import { codeAction, nextStep, speaksApi, translatedWithNextStep } from './next-step';

export interface FieldError {
  field: string;
  message: string;
}

/**
 * Every failed API call surfaces as an ApiError. `message` is ready to show
 * to the trader: the API's problem-details `detail` (or `title`), plus a hint
 * for the cases the trader can fix from the console.
 */
/**
 * Stable codes the auth layer puts at the start of `detail`
 * (`mfa_required: ...`), with what the trader should read instead.
 */
const AUTH_CODE_MESSAGES: Readonly<Record<string, string>> = {
  not_authenticated: msg('You are signed out. Sign in again.'),
  invalid_credentials: msg('That did not match. Try again.'),
  mfa_required: msg('Finish signing in with your code.'),
  mfa_locked: msg(
    'Too many wrong codes, so codes are off for this account. Ask an admin to reset your authenticator app.',
  ),
  step_up_required: msg('Confirm it is you with a code from your authenticator app.'),
  too_many_attempts: msg('Too many tries. Wait a few minutes, then try again.'),
  csrf_failed: msg('Your session is out of date. Reload the page.'),
  forbidden: msg('Your role cannot do this. Ask an admin if you need it.'),
  not_configured: msg(
    'This server is missing a setting or key that this needs. Ask your admin to set it up.',
  ),
};

export type AuthCode = keyof typeof AUTH_CODE_MESSAGES;

/** The one sentence for a request that never reached Stonks, on every form. */
export const UNREACHABLE_MESSAGE = msg(
  "Can't reach Stonks. Check your connection or Tailscale, then try again.",
);
/** `ApiError.code` of work that is too long for a request: start it as a job instead. */
export const NEEDS_JOB_CODE = 'needs_job';
/** `ApiError.code` of a request that never reached Stonks. */
export const UNREACHABLE_CODE = 'unreachable';
/** A read with no answer after the load deadline (REQ-UX-PAGE-6). */
export const LOAD_TIMEOUT_CODE = 'load_timeout';
const LOAD_TIMEOUT_MESSAGE = msg('Stonks did not answer in time. Try again.');

/**
 * What became of a write that lost its connection (REQ-UX-RESIL-9), read
 * back from the server, never by sending it again. The write outcome
 * interceptor puts one of these codes on the error.
 */
export const WRITE_OUTCOME_MESSAGES: Readonly<Record<string, string>> = {
  write_not_received: msg(
    'This did not reach Stonks, so nothing was changed. Check your connection or Tailscale, then try again.',
  ),
  write_running: msg(
    'Stonks got this and is still working on it. Wait a moment and reload to see the result before you try again.',
  ),
  write_unknown: msg(
    "Can't reach Stonks, so it is not known whether this went through. Reload once you are connected and check before you try again.",
  ),
};

/** Nobody can say yet whether the write went through: check before trying again. */
export const UNKNOWN_OUTCOMES: ReadonlySet<string | null> = new Set([
  'write_running',
  'write_unknown',
]);

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly title: string,
    message: string,
    readonly fieldErrors: readonly FieldError[] = [],
    /** The problem's stable code (`mfa_required`, `step_up_required`...), else null. */
    readonly code: string | null = null,
    /** On a 401 `mfa_required`: which second-factor screen comes next. */
    readonly nextStep: 'enrol' | 'verify' | null = null,
    /** The whole problem body, for routes that send extra fields (`risk_adjustments`). */
    readonly problem: Readonly<Record<string, unknown>> = {},
  ) {
    super(message);
    this.name = 'ApiError';
  }

  get isAuth(): boolean {
    return this.status === 401;
  }

  /**
   * The request never got an answer from Stonks: status 0 (offline, DNS,
   * TLS, a dropped connection), a proxy's 502, 503 or 504 without a Stonks
   * problem body, or a read that timed out.
   */
  get isNetwork(): boolean {
    return this.status === 0 || this.code === UNREACHABLE_CODE;
  }
}

/** Build an ApiError from an error body (usually ProblemDetails) and the HTTP response. */
export function toApiError(body: unknown, response?: unknown): ApiError {
  if (body instanceof ApiError) return body;
  if (body instanceof HttpErrorResponse) return toApiError(body.error, body);

  const status =
    response instanceof HttpErrorResponse
      ? response.status
      : isProblem(body)
        ? body.status
        : typeof (response as { status?: unknown })?.status === 'number'
          ? (response as { status: number }).status
          : 0;

  if (status === 0 || (status >= 500 && !isProblem(body))) {
    // Never reached Stonks: offline, DNS, TLS, or a proxy (Tailscale, Caddy,
    // the dev server) answering for it. Stonks' own errors are problem bodies.
    const code = bodyCode(body);
    const outcome = code && code in WRITE_OUTCOME_MESSAGES ? code : null;
    const message = outcome
      ? t(WRITE_OUTCOME_MESSAGES[outcome])
      : code === LOAD_TIMEOUT_CODE
        ? t(LOAD_TIMEOUT_MESSAGE)
        : t(UNREACHABLE_MESSAGE);
    return new ApiError(status, t('Cannot reach Stonks'), message, [], outcome ?? UNREACHABLE_CODE);
  }

  const problem = isProblem(body) ? (body as ProblemDetails & Record<string, unknown>) : null;
  const fieldErrors = (problem?.errors ?? []).map(toFieldError);
  const code = authCode(problem?.detail) ?? bodyCode(body);
  // The title comes from the status, whatever the server sent (docs/design/ux-ease.md, Copy rules).
  const title = statusTitle(status, code);
  // A refusal the server wrote in both languages needs no catalogue.
  const said = activeLanguage() === SOURCE ? null : problem?.said?.[activeLanguage()];
  let message =
    said ||
    plainMessage(
      problem?.detail || (typeof body === 'string' && body.trim()) || problem?.title || '',
      status,
      code,
      retryAfter(response),
    );

  if (code && code in AUTH_CODE_MESSAGES) {
    return new ApiError(
      status,
      title,
      (code === 'too_many_attempts' && waitSentence(response)) || t(AUTH_CODE_MESSAGES[code]),
      fieldErrors,
      code,
      nextStepOf(body),
      problem ?? {},
    );
  }

  if (fieldErrors.length) {
    message = fieldErrors.map(fieldSentence).join(' ');
  }
  return new ApiError(status, title, message, fieldErrors, code, null, problem ?? {});
}

/**
 * A stable machine code sent as its own problem field (`"code": "..."`),
 * for servers that send one. Unknown codes are kept on the error but do not
 * change the message.
 */
function bodyCode(body: unknown): string | null {
  const raw = typeof body === 'object' && body !== null ? (body as { code?: unknown }).code : null;
  return typeof raw === 'string' && /^[a-z_]+$/.test(raw) ? raw : null;
}

/**
 * "Too many tries. Wait 5 minutes, then try again.", from the answer's
 * `Retry-After` seconds (REQ-ACCT-UX-7), or null when it names no wait.
 */
function waitSentence(response: unknown): string | null {
  const seconds = retryAfter(response);
  if (!(seconds > 0)) return null;
  const n = Math.ceil(seconds / 60);
  return n === 1
    ? t('Too many tries. Wait a minute, then try again.')
    : t('Too many tries. Wait {n} minutes, then try again.', { n });
}

/** The answer's `Retry-After` in seconds, or NaN. */
function retryAfter(response: unknown): number {
  const headers = (response as { headers?: { get?: (name: string) => string | null } } | null)
    ?.headers;
  return Number(headers?.get?.('Retry-After') ?? NaN);
}

/** `next_step` on a 401 `mfa_required` problem (`enrol` or `verify`), else null. */
function nextStepOf(body: unknown): 'enrol' | 'verify' | null {
  const raw =
    typeof body === 'object' && body !== null ? (body as { next_step?: unknown }).next_step : null;
  return raw === 'enrol' || raw === 'verify' ? raw : null;
}

function authCode(detail: string | null | undefined): AuthCode | null {
  const match = /^([a-z_]+)(?::|$)/.exec(detail ?? '');
  return match && match[1] in AUTH_CODE_MESSAGES ? match[1] : null;
}

/** A user-facing message for anything thrown (ApiError, Error, or unknown). */
export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof HttpErrorResponse) return toApiError(error).message;
  // A fault in the page's own code: its text is for the log.
  const fault = error instanceof TypeError || error instanceof ReferenceError;
  if (error instanceof Error && error.message && !fault) return error.message;
  return t('Something went wrong. Reload the page and try again.');
}

function isProblem(body: unknown): body is ProblemDetails {
  return (
    typeof body === 'object' &&
    body !== null &&
    typeof (body as ProblemDetails).title === 'string' &&
    typeof (body as ProblemDetails).status === 'number'
  );
}

function toFieldError(raw: Record<string, unknown>): FieldError {
  // A rule of Stonks' own names its field and says why (`{field, code, message}`).
  if (typeof raw['field'] === 'string' && typeof raw['message'] === 'string') {
    return { field: raw['field'], message: raw['message'] };
  }
  const loc = Array.isArray(raw['loc']) ? (raw['loc'] as unknown[]) : [];
  // Drop the "body"/"query" prefix FastAPI puts first.
  const path = loc.filter((p, i) => !(i === 0 && (p === 'body' || p === 'query' || p === 'path')));
  return {
    field: path.join('.') || 'request',
    message: String(raw['msg'] ?? 'is invalid'),
  };
}

/** The toast title for a status: what happened, in the vocabulary's words (Copy rules). */
function statusTitle(status: number, code: string | null): string {
  switch (status) {
    case 400:
    case 422:
      return t('Check what you entered');
    case 401:
      return t('Sign in again');
    case 403:
      // Seen only when the code prompt was closed: the interceptor asks first.
      return code === 'step_up_required'
        ? t('This needs a code from your authenticator app')
        : t('You do not have access to this');
    case 404:
      return t('This no longer exists');
    case 409:
      // Refused orders, promotions, auto mode and resumes: never "already done".
      return t('This was not done');
    case 413:
      return t('This is too large');
    case 429:
      return t('Too many tries');
    case 503:
      if (code === 'not_configured') return t('This is not set up yet');
      return t('Stonks is busy. Try again in a minute');
    default:
      return status >= 500
        ? t('Something went wrong on the server. Try again')
        : t('This was not done');
  }
}

/** Server messages that are only an HTTP status name: they say nothing a person can act on. */
const BARE_STATUS = new Set([
  'bad request',
  'unauthorized',
  'not authorized',
  'forbidden',
  'not found',
  'conflict',
  'unprocessable entity',
  'unprocessable content',
  'invalid request',
  'validation failed',
  'too many requests',
  'internal server error',
  'server error',
  'bad gateway',
  'service unavailable',
  'gateway timeout',
]);

/** What to do, for a status whose server message was only its name (or nothing). */
function statusHint(status: number): string {
  if (status === 400 || status === 422) return t('Check the form and try again.');
  if (status === 401) return t('Your session ended. Sign in again.');
  if (status === 403) return t('Ask an admin if you need it.');
  if (status === 404) {
    return t('It may have been removed. Reload the page to see what is there now.');
  }
  if (status === 503) return t('Nothing was changed. Wait a moment, then try again.');
  if (status >= 500) {
    return t('Nothing was changed. Try again. If it keeps happening, tell your admin.');
  }
  return t('Nothing was changed. Reload the page and try again.');
}

/**
 * Ids a person cannot use: `sub_...`, `pf_...`, `tk_...`, UUIDs and hex
 * strings of 8 or more characters with a letter and a digit.
 */
const ID_PATTERN =
  /\b(?:sub|pf|tk)_[A-Za-z0-9_-]+|\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b|\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{8,}\b/gi;

/** Drop ids from a message, and any bracket that held only ids and their labels. */
export function stripIds(text: string): string {
  return text
    .replace(/\s*\(([^()]*)\)/g, (whole, inner: string) =>
      new RegExp(ID_PATTERN.source, 'i').test(inner) ? '' : whole,
    )
    .replace(ID_PATTERN, '')
    .replace(/\s+([.,;:])/g, '$1')
    .replace(/\s{2,}/g, ' ')
    .trim();
}

/**
 * The copy for a problem code from the API's one list of codes
 * (REQ-API-ERR-6): what it means and what to do. Null for an unknown code
 * and for a generic one, which says no more than its status.
 */
export function codeCopy(code: string | null | undefined): string | null {
  const info = errorCode(code);
  if (!info || info.generic) return null;
  // A meaning about request headers says nothing on a screen.
  const meaning = speaksApi(info.meaning) ? t('Nothing was changed.') : t(info.meaning);
  return `${meaning} ${codeAction(code) ?? nextStep(info.status, null)}`;
}

/**
 * The server's message without ids, and what to do next when it does not say
 * (REQ-UX-COPY-11). When it was only a status name or a code
 * (`order_refused`): the copy for its code, else what to do for its status.
 */
function plainMessage(raw: string, status: number, code: string | null, wait: number): string {
  const text = stripIds(raw);
  const bare = text.toLowerCase().replace(/[.!]+$/, '');
  if (!text || speaksApi(text) || BARE_STATUS.has(bare) || /^[a-z]+(?:_[a-z]+)+$/.test(bare)) {
    const copy = codeCopy(code ?? bare);
    if (copy) return copy;
    // Before the list of codes is here, say no more than is known.
    return code && !errorCodesReady() ? nextStep(status, code, wait) : statusHint(status);
  }
  // A broker's refusal is a sentence of the catalogue, so it reads in Greek too.
  return translatedWithNextStep(text, nextStep(status, code, wait));
}

/** "start_date" and "tickers.0" read "Start date" and "Tickers". */
export function fieldLabel(field: string): string {
  const part = field
    .split('.')
    .filter((p) => p && !/^\d+$/.test(p))
    .pop();
  if (!part || part === 'request') return '';
  const words = part
    .replace(/([a-z])([A-Z])/g, '$1 $2')
    .replace(/[_-]+/g, ' ')
    .trim()
    .toLowerCase();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** "Fill in Start date." or "Tickers: string should match pattern." */
function fieldSentence(e: FieldError): string {
  const label = fieldLabel(e.field);
  const text = stripIds(e.message).replace(/[.\s]+$/, '');
  if (label && /^field required$/i.test(text)) return t('Fill in {label}.', { label });
  if (!label) return `${text.charAt(0).toUpperCase()}${text.slice(1)}.`;
  return `${label}: ${text.charAt(0).toLowerCase()}${text.slice(1)}.`;
}
