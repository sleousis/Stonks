import { msg, t } from '../i18n/translate';
import { errorCode, errorCodesReady } from './error-codes';

/**
 * What the person can do after a failure (REQ-UX-COPY-11). Every message
 * that comes from a failed request ends with one of these, unless the server's
 * own sentence already says it.
 */

/**
 * The API's list words some actions for people who write scripts ("the time
 * in Retry-After", "each item in blockers"). These are the same steps for
 * someone looking at the console.
 */
const CONSOLE_ACTIONS: Readonly<Record<string, string>> = {
  assistant: msg('Change your message and try again.'),
  auto_blocked: msg('Finish what is still missing, then try again.'),
  idempotency_key_in_flight: msg('Wait a moment, then reload to see the result.'),
  idempotency_key_required: msg('Reload the page and try again.'),
  idempotency_key_reused: msg('Reload the page and try again.'),
  lake_busy: msg('Wait a moment, then try again.'),
  lake_unavailable: msg('Stonks tries again by itself. If it stays like this, tell your admin.'),
  live_portfolio: msg('Move each portfolio that trades real money back to paper first.'),
  needs_job: msg('Start it as a background job.'),
  order_refused: msg('Change the order and check it again.'),
  quota_exceeded: msg('Wait until it resets, then try again.'),
  rate_limited: msg('Wait a moment, then try again.'),
  real_money_locked: msg('Finish the open steps in Going live, then try again.'),
  state_busy: msg('Wait a moment, then try again.'),
  still_reading: msg('Wait a moment, then try again.'),
  universe_in_use: msg('Point what uses it at another universe, then delete it.'),
  upstream_unavailable: msg('Try again in a minute.'),
  upstream_failed: msg('Try again later. If it keeps happening, tell your admin.'),
};

/** Words of the API that mean nothing on a screen. */
const API_WORDS =
  /Retry-After|Idempotency|\bblockers\b|\bused_by\b|\bthe detail\b|\bfields? listed\b|_/;

/** True for a sentence about the API's own headers, which no page shows. */
export function speaksApi(text: string): boolean {
  return /Retry-After|Idempotency/i.test(text);
}

/** The step for a problem code, or null for an unknown or a generic one. */
export function codeAction(code: string | null | undefined): string | null {
  const info = errorCode(code);
  if (!info || info.generic) return null;
  const own = CONSOLE_ACTIONS[code!];
  if (own) return t(own);
  return API_WORDS.test(info.action) ? null : t(info.action);
}

/** Codes whose `Retry-After` says when the same request works again. */
const WAIT_CODES = new Set([
  'rate_limited',
  'quota_exceeded',
  'lake_busy',
  'state_busy',
  'still_reading',
  'starting',
  'busy',
]);

/** "Wait 20 seconds, then try again.", from the answer's `Retry-After`, or null. */
function waitStep(status: number, code: string | null, seconds: number): string | null {
  if (!(seconds > 0) || !(status === 429 || WAIT_CODES.has(code ?? ''))) return null;
  if (seconds === 1) return t('Wait a moment, then try again.');
  if (seconds < 60) {
    return t('Wait {n} seconds, then try again.', { n: Math.ceil(seconds) });
  }
  const minutes = Math.ceil(seconds / 60);
  if (minutes === 1) return t('Wait a minute, then try again.');
  if (minutes <= 90) return t('Wait {n} minutes, then try again.', { n: minutes });
  return t('Try again in about {n} hours.', { n: Math.round(minutes / 60) });
}

/** What to do about a failed request: from its wait, else its code, else its status. */
export function nextStep(status: number, code: string | null, retryAfter = NaN): string {
  const told = waitStep(status, code, retryAfter) ?? codeAction(code);
  if (told) return told;
  // The list of codes is still on its way: a server fault with a code may have
  // gone through (`timeout`), so never "try again" alone.
  if (status >= 500 && code && !errorCodesReady()) {
    return t('Reload the page to see where it stands, then try again.');
  }
  if (status === 400 || status === 422) return t('Check the form and try again.');
  if (status === 401) return t('Sign in again.');
  if (status === 403) return t('Ask an admin if you need it.');
  if (status === 404 || status === 410) return t('Reload the page to see what is there now.');
  if (status === 409) return t('Reload the page to see where it stands, then try again.');
  if (status === 413) return t('Send a smaller file.');
  if (status === 429 || status === 503) return t('Wait a moment, then try again.');
  if (status >= 500) return t('Try again. If it keeps happening, tell your admin.');
  return t('Reload the page and try again.');
}

/** An instruction at the start of a sentence or of one of its parts. */
const STEP = new RegExp(
  String.raw`(?:^|[.;:,!?]\s+|\b(?:then|or|and|please|to|first|instead)\s+)(?:please\s+)?` +
    `(?:accept|add|allow|answer|approve|ask|attach|buy|cancel|change|check|choose|clear|close|` +
    `confirm|connect|copy|create|delete|enter|fill|finish|fix|free|give|go to|leave|lower|make|` +
    `move|open|pick|place|press|read|record|reload|remove|rename|resume|retry|review|run|save|say|` +
    String.raw`select|send|set|shorten|sign|start|stop|switch|tell|tick|try|turn|type|update|use|wait|write)\b`,
  'i',
);

/** True when a sentence already tells the person what to do. */
export function saysNextStep(text: string): boolean {
  return STEP.test(text);
}

/**
 * A sentence of the server's in the console language when the catalogue has
 * it, and what to do next when its English does not say.
 */
export function translatedWithNextStep(text: string, step: string): string {
  return saysNextStep(text) ? t(text) : withNextStep(t(text), step);
}

/** "strategy is already active" and a step as two sentences. */
export function withNextStep(text: string, step: string): string {
  const plain = text.trim();
  if (saysNextStep(plain)) return plain;
  // An id, a ticker or a path keeps its letters.
  const first = plain.split(/\s/, 1)[0];
  const start = /^[a-z]+[,;:]?$/.test(first) ? plain[0].toUpperCase() + plain.slice(1) : plain;
  return `${start}${/[.!?]$/.test(start) ? '' : '.'} ${step}`;
}
