import { ApiError, errorMessage } from '../http/api-error';
import { msg, t } from '../i18n/translate';

/** Wrong codes in a row before the hint: one or two are typing slips. */
export const HINT_AFTER = 3;

const CLOCK_HINT = msg(
  "Your phone's clock may be off, and then every code fails. Turn on automatic date and time in the phone's settings, then enter the next code.",
);

/**
 * Counts wrong app codes in a row on one code screen (REQ-ACCT-MFA-11). A
 * code lasts 30 seconds, so a phone clock that drifted further fails every
 * code however carefully it is typed. From the third one the message says
 * so and how to fix it. Recovery codes and lost connections do not count.
 */
export class WrongCodes {
  private inARow = 0;

  reset(): void {
    this.inARow = 0;
  }

  /** The message to show for a refused app code. */
  message(err: unknown): string {
    const text = errorMessage(err);
    if (!(err instanceof ApiError) || err.code !== 'invalid_credentials') return text;
    this.inARow += 1;
    return this.inARow < HINT_AFTER ? text : `${text} ${t(CLOCK_HINT)}`;
  }
}
