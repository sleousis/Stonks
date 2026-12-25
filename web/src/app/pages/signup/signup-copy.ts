import { ApiError, UNREACHABLE_MESSAGE } from '../../core/http/api-error';
import { msg, t } from '../../core/i18n/translate';

/**
 * The open sign-up copy deck (docs/design/open-signup.md, section 11), word
 * for word. Strings with `{...}` take data through the helpers below. One
 * place, so the pages, the sign-in screens and the tests read the same
 * words (REQ-ACCT-SIGNUP-31).
 */
export const COPY = {
  L1: msg('Create account'),
  L2: msg("New to Stonks? Create an account. It's free and starts with paper money."),
  L3: msg('Paper first. Live only after checks.'),
  L4: msg('New here? Create an account'),
  L5: msg('Forgot your password?'),
  F1: msg('Create your Stonks account'),
  F2: msg(
    'You start with paper money, the lab and screens. Real money is your own responsibility: it needs a broker and every live check.',
  ),
  F3: { label: msg('Email'), help: msg('We send a link to confirm it.') },
  F4: { label: msg('Name'), help: msg('Shown to admins and in your portfolios.') },
  F5: { label: msg('Password'), help: msg('At least 12 characters. A short sentence works well.') },
  /** One box for the terms and the risk (REQ-ACCT-REG-6). */
  F6: msg(
    'I accept the Terms and the Privacy notice, and I understand trading can lose money and Stonks gives no financial advice.',
  ),
  F8: { idle: msg('Create account'), busy: msg('Creating account') },
  F9: msg('You will set up an authenticator app when you first sign in.'),
  D1: msg('Check your email'),
  D2a: msg('We sent a link to the email you entered. It works for 24 hours.'),
  D2b: { send: msg('Send it again'), other: msg('Use a different email') },
  D3: msg('Need an account? Ask an admin.'),
  D4: msg('Sign-up is closed right now. Ask an admin for an account.'),
  D5: msg('Enter an email address like name@example.com.'),
  D6: msg("We can't accept this email provider. Use another address."),
  D7: { short: msg('Use at least 12 characters.'), long: msg('Use at most 256 characters.') },
  D8: msg('This password is too common or has appeared in a data leak. Choose another one.'),
  D8b: msg('Choose a different password, not the one you were given.'),
  D10: msg('Accept this to create an account.'),
  D11: msg("We couldn't check that you are a person. Try the check again."),
  D12: {
    title: msg('Confirm your email'),
    action: msg('Confirm my email'),
    busy: msg('Confirming'),
  },
  D12a: {
    body: msg('Email confirmed. Sign in to set up your authenticator app.'),
  },
  D13: msg('This link was already used. If your email is confirmed, you can sign in.'),
  D13a: { body: msg('This link was already used. You are signed in.'), action: msg('Go to Today') },
  D14: {
    body: msg(
      "This link has expired or was replaced by a newer one. Enter your email and we'll send a new link.",
    ),
    action: msg('Send new link'),
  },
  D15: {
    body: msg('Confirm your email first. Check your inbox for our link.'),
    action: msg('Send the link again'),
  },
  D16: msg('Your account is waiting for an admin to approve it.'),
  D17: {
    email: msg("An admin will review your account. We'll email you when it's ready."),
    noEmail: msg('An admin will review your account. Try signing in later.'),
  },
  D18: msg("This server can't send email. Ask an admin to reset your password."),
  D18a: msg('If that email has an account, we sent a link. It works for 30 minutes.'),
  D18b: {
    title: msg('Choose a new password'),
    action: msg('Set password'),
    done: msg('Password changed. Sign in with your new password.'),
  },
  D18c: {
    title: msg('Choose your password'),
    lead: msg('An admin made an account for you. Choose a password only you know.'),
    doneTitle: msg('Your account is ready'),
    done: msg('Sign in with your email and this password. You set up your authenticator app next.'),
    used: msg('This link was already used. If you chose a password, you can sign in.'),
    invalid: msg(
      'This link has expired or was replaced by a newer one. Ask the admin who invited you for a new one.',
    ),
  },
  D19: msg('Live trading needs the Trader role. Ask an admin.'),
  D20: UNREACHABLE_MESSAGE,
  D22: msg('You are the only admin. Make someone else an admin first.'),
  D24: msg('No new sign-ups. New accounts show here.'),
  C1: {
    action: msg('Accept and continue'),
    orders: msg('Close a position first'),
    stop: msg('Stop trading first'),
    look: msg('Look around without accepting'),
    lookHelp: msg('You can read everything. Changing anything asks you to accept first.'),
    remove: msg('Delete my account'),
    signOut: msg('Sign out'),
  },
  P1: {
    action: msg('Download my data'),
    help: msg("We'll ask for a code from your authenticator app. The file is ready for 24 hours."),
  },
  P2: { title: msg('Delete your account?'), action: msg('Delete account') },
  P3: msg(
    "This signs you out everywhere, turns off your follows and cancels your working paper orders now. Sign in within 7 days to keep your account. After that we delete your email, name, password, follows, alerts, watchlists, broker connections and the notes you wrote. It can't be undone. Kept without your name: your orders and fills, your alert feed and the security log. Download your data first.",
  ),
  P4: msg('Your account will be deleted in 7 days. Sign in before then to keep it.'),
  P5: {
    title: msg('Keep your account?'),
    help: msg(
      'Signing in keeps it. The strategies you followed stay off until you turn them on again.',
    ),
    keep: msg('Keep my account'),
    leave: msg('Delete it as planned'),
  },
  A1: {
    view: msg('New sign-ups'),
    pending: msg('Waiting for approval'),
    approve: msg('Approve'),
    disable: msg('Disable'),
    delete: msg('Delete'),
  },
} as const;

/** D2: the address the person typed, from the form, never from the server. */
export function sentTo(email: string): string {
  return t('We sent a link to {email}. It works for 24 hours.', { email });
}

/** D2b while the 60 s wait runs. */
export function sendAgainIn(seconds: number): string {
  return t('Send again in {seconds} s', { seconds });
}

/** P5: the day an account its owner asked to delete goes (REQ-UX-STATE-5). */
export function deletionDay(date: string): string {
  return t('Your account will be deleted on {date}. Keep it?', { date });
}

/** D9, with the minutes from `Retry-After` (at least 1). */
export function tooManyTries(minutes: number): string {
  const n = Math.max(1, Math.ceil(minutes));
  return n === 1
    ? t('Too many tries. Try again in {n} minute.', { n })
    : t('Too many tries. Try again in {n} minutes.', { n });
}

/** D21, for one portfolio that blocks deletion. */
export function deletionBlocked(portfolio: string, stage: string): string {
  return t(
    'Close your live portfolio first: {portfolio} is at the {stage} stage. Move it back to broker paper or cancel its open orders.',
    { portfolio, stage },
  );
}

/** C1, for the documents that changed ("Read them" when there are several). */
export function consentLead(documents: string, count = 1): string {
  return count > 1
    ? t('We updated {documents}. Read them and accept to continue.', { documents })
    : t('We updated {documents}. Read it and accept to continue.', { documents });
}

/** A2: the admin's notification line. */
export function waitsForApproval(name: string): string {
  return t('New account waits for approval: {name}.', { name });
}

/** The legal documents, by kind, as the person reads their names. */
export const LEGAL_NAMES = {
  terms: msg('the Terms'),
  privacy: msg('the Privacy notice'),
  risk: msg('the Risk notice'),
} as const;

/** "the Terms and the Risk notice". */
export function documentList(kinds: readonly (keyof typeof LEGAL_NAMES)[]): string {
  const names = kinds.map((k) => t(LEGAL_NAMES[k]));
  if (names.length <= 1) return names[0] ?? '';
  return t('{first} and {last}', {
    first: names.slice(0, -1).join(', '),
    last: names.at(-1) ?? '',
  });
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
  password_unchanged: 'password',
  consent_missing: 'accept_terms',
  captcha_failed: 'captcha_token',
};

/** The words for a field code from the server. */
export function fieldMessage(code: string): string | null {
  switch (code) {
    case 'email_invalid':
    case 'value_error':
      return t(COPY.D5);
    case 'email_domain_blocked':
      return t(COPY.D6);
    case 'password_too_short':
      return t(COPY.D7.short);
    case 'password_too_long':
      return t(COPY.D7.long);
    case 'password_common':
      return t(COPY.D8);
    case 'password_unchanged':
      return t(COPY.D8b);
    case 'consent_missing':
      return t(COPY.D10);
    case 'captcha_failed':
      return t(COPY.D11);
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
  if (err instanceof ApiError && err.isNetwork) return t(COPY.D20);
  const code = problemCode(err);
  if (code === 'rate_limited' || (err instanceof ApiError && err.status === 429)) {
    return tooManyTries((retryAfterSeconds(err) ?? 60) / 60);
  }
  if (code === 'signup_closed') return t(COPY.D4);
  if (code === 'captcha_failed') return t(COPY.D11);
  if (err instanceof ApiError) return err.message;
  return t(COPY.D20);
}

/** The token from a link's fragment (`#t=...`), never from the query. */
export function tokenFromFragment(fragment: string | null | undefined): string | null {
  if (!fragment) return null;
  const params = new URLSearchParams(fragment.replace(/^#/, ''));
  const token = params.get('t')?.trim();
  return token ? token : null;
}
