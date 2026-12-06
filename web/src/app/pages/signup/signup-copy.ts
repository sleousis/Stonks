import { ApiError } from '../../core/http/api-error';

/**
 * The open sign-up copy deck (docs/design/open-signup.md, section 11), word
 * for word. Strings with `{...}` take data through the helpers below. One
 * place, so the pages, the sign-in screens and the tests read the same
 * words (REQ-ACCT-SIGNUP-31).
 */
export const COPY = {
  L1: 'Create account',
  L2: "New to Stonks? Create an account. It's free and starts with paper money.",
  L3: 'Paper first. Live only after checks.',
  L4: 'New here? Create an account',
  L5: 'Forgot your password?',
  F1: 'Create your Stonks account',
  F2: 'You start with paper money, the lab and screens. Real money needs an admin to allow it, a broker and every live check.',
  F3: { label: 'Email', help: 'We send a link to confirm it.' },
  F4: { label: 'Name', help: 'Shown to admins and in your portfolios.' },
  F5: { label: 'Password', help: 'At least 12 characters. A short sentence works well.' },
  F6: 'I accept the Terms and the Privacy notice.',
  F7: 'I understand trading can lose money and Stonks gives no financial advice.',
  F8: { idle: 'Create account', busy: 'Creating account' },
  F9: 'You will set up an authenticator app when you first sign in.',
  D1: 'Check your email',
  D2a: 'We sent a link to the email you entered. It works for 24 hours.',
  D2b: { send: 'Send it again', other: 'Use a different email' },
  D3: 'Need an account? Ask an admin.',
  D4: 'Sign-up is closed right now. Ask an admin for an account.',
  D5: 'Enter an email address like name@example.com.',
  D6: "We can't accept this email provider. Use another address.",
  D7: { short: 'Use at least 12 characters.', long: 'Use at most 256 characters.' },
  D8: 'This password is too common or has appeared in a data leak. Choose another one.',
  D10: 'Accept this to create an account.',
  D11: "We couldn't check that you are a person. Try the check again.",
  D12: { title: 'Confirm your email', action: 'Confirm my email', busy: 'Confirming' },
  D12a: { body: 'Email confirmed. Sign in to set up your authenticator app.', action: 'Sign in' },
  D13: 'This link was already used. If your email is confirmed, you can sign in.',
  D14: {
    body: "This link has expired or was replaced by a newer one. Enter your email and we'll send a new link.",
    action: 'Send new link',
  },
  D15: {
    body: 'Confirm your email first. Check your inbox for our link.',
    action: 'Send the link again',
  },
  D16: 'Your account is waiting for an admin to approve it.',
  D17: {
    email: "An admin will review your account. We'll email you when it's ready.",
    noEmail: 'An admin will review your account. Try signing in later.',
  },
  D18: "This server can't send email. Ask an admin to reset your password.",
  D18a: 'If that email has an account, we sent a link. It works for 30 minutes.',
  D18b: {
    title: 'Choose a new password',
    action: 'Set password',
    done: 'Password changed. Sign in with your new password.',
  },
  D19: 'Live trading needs the Trader role. Ask an admin.',
  D20: "We couldn't reach Stonks. Check your connection and try again.",
  D22: 'You are the only admin. Make someone else an admin first.',
  D24: 'No new sign-ups. New accounts show here.',
  C1: { action: 'Accept and continue', signOut: 'Sign out' },
  P1: {
    action: 'Download my data',
    help: "We'll ask for a code from your authenticator app. The file is ready for 7 days.",
  },
  P2: { title: 'Delete your account?', action: 'Delete account' },
  P3: "This deletes your email, name, password, follows, alerts, watchlists, broker connections and the notes you wrote. It can't be undone. Kept without your name: your orders and fills, your alert feed and the security log. Download your data first. Type DELETE to confirm.",
  P4: 'Your account is deleted.',
  A1: {
    view: 'New sign-ups',
    pending: 'Waiting for approval',
    approve: 'Approve',
    disable: 'Disable',
    delete: 'Delete',
  },
} as const;

/** D2: the address the person typed, from the form, never from the server. */
export function sentTo(email: string): string {
  return `We sent a link to ${email}. It works for 24 hours.`;
}

/** D2b while the 60 s wait runs. */
export function sendAgainIn(seconds: number): string {
  return `Send again in ${seconds} s`;
}

/** D9, with the minutes from `Retry-After` (at least 1). */
export function tooManyTries(minutes: number): string {
  const n = Math.max(1, Math.ceil(minutes));
  return `Too many tries. Try again in ${n} ${n === 1 ? 'minute' : 'minutes'}.`;
}

/** D21, for one portfolio that blocks deletion. */
export function deletionBlocked(portfolio: string, stage: string): string {
  return `Close your live portfolio first: ${portfolio} is at the ${stage} stage. Move it back to broker paper or cancel its open orders.`;
}

/** C1, for the documents that changed ("Read them" when there are several). */
export function consentLead(documents: string, count = 1): string {
  return `We updated ${documents}. Read ${count > 1 ? 'them' : 'it'} and accept to continue.`;
}

/** A2: the admin's notification line. */
export function waitsForApproval(name: string): string {
  return `New account waits for approval: ${name}.`;
}

/** The legal documents, by kind, as the person reads their names. */
export const LEGAL_NAMES = {
  terms: 'the Terms',
  privacy: 'the Privacy notice',
  risk: 'the Risk notice',
} as const;

/** "the Terms and the Risk notice". */
export function documentList(kinds: readonly (keyof typeof LEGAL_NAMES)[]): string {
  const names = kinds.map((k) => LEGAL_NAMES[k]);
  if (names.length <= 1) return names[0] ?? '';
  return `${names.slice(0, -1).join(', ')} and ${names.at(-1)}`;
}

/**
 * The stable code of a refusal: the problem's `code` field, or the
 * `code: message` prefix the auth layer writes into `detail`.
 */
export function problemCode(err: unknown): string | null {
  if (!(err instanceof ApiError)) return null;
  // The detail's prefix is the specific code; the `code` field may only name the status.
  const detail = err.problem['detail'];
  const match = typeof detail === 'string' ? /^([a-z_]+):/.exec(detail) : null;
  return match?.[1] ?? err.code;
}

/** Field codes of a 422 (`email_invalid`, `password_common`...), by field name. */
export function fieldCodes(err: unknown): Record<string, string> {
  if (!(err instanceof ApiError)) return {};
  const out: Record<string, string> = {};
  const raw = err.problem['errors'];
  if (Array.isArray(raw)) {
    for (const entry of raw as Record<string, unknown>[]) {
      const loc = Array.isArray(entry['loc']) ? (entry['loc'] as unknown[]) : [];
      const field = String(loc.filter((p) => p !== 'body').at(-1) ?? entry['field'] ?? '');
      const code = [entry['code'], entry['type'], entry['msg']].find(
        (c): c is string => typeof c === 'string' && /^[a-z_]+$/.test(c),
      );
      if (field && code) out[field] = code;
    }
  }
  // A single field code sent as the problem's own code.
  const code = problemCode(err);
  if (code && FIELD_OF[code] && !out[FIELD_OF[code]]) out[FIELD_OF[code]] = code;
  return out;
}

/** Which form field a field code belongs to. */
const FIELD_OF: Readonly<Record<string, string>> = {
  email_invalid: 'email',
  email_domain_blocked: 'email',
  password_too_short: 'password',
  password_too_long: 'password',
  password_common: 'password',
  consent_missing: 'accept_terms',
  captcha_failed: 'captcha_token',
};

/** The words for a field code from the server. */
export function fieldMessage(code: string): string | null {
  switch (code) {
    case 'email_invalid':
    case 'value_error':
      return COPY.D5;
    case 'email_domain_blocked':
      return COPY.D6;
    case 'password_too_short':
      return COPY.D7.short;
    case 'password_too_long':
      return COPY.D7.long;
    case 'password_common':
      return COPY.D8;
    case 'consent_missing':
      return COPY.D10;
    case 'captcha_failed':
      return COPY.D11;
    default:
      return null;
  }
}

/** Seconds from a `Retry-After`-like value on the error, if the server sent one. */
export function retryAfterSeconds(err: unknown): number | null {
  if (!(err instanceof ApiError)) return null;
  const raw = err.problem['retry_after'];
  const n = typeof raw === 'number' ? raw : typeof raw === 'string' ? Number(raw) : NaN;
  return Number.isFinite(n) && n > 0 ? n : null;
}

/**
 * The one form-level sentence for a failed public call: offline (D20), rate
 * limited (D9), closed (D4), or the server's own words.
 */
export function formMessage(err: unknown): string {
  if (err instanceof ApiError && err.isNetwork) return COPY.D20;
  const code = problemCode(err);
  if (code === 'rate_limited' || (err instanceof ApiError && err.status === 429)) {
    return tooManyTries((retryAfterSeconds(err) ?? 60) / 60);
  }
  if (code === 'signup_closed') return COPY.D4;
  if (code === 'captcha_failed') return COPY.D11;
  if (err instanceof ApiError) return err.message;
  return COPY.D20;
}

/** The token from a link's fragment (`#t=...`), never from the query. */
export function tokenFromFragment(fragment: string | null | undefined): string | null {
  if (!fragment) return null;
  const params = new URLSearchParams(fragment.replace(/^#/, ''));
  const token = params.get('t')?.trim();
  return token ? token : null;
}
