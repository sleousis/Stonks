import type { AbstractControl, ValidationErrors } from '@angular/forms';

/**
 * One address in any script (REQ-QUAL-I18N-8): a mailbox name and a
 * dotted domain, each in letters of any language. Angular's
 * `Validators.email` takes ASCII only, so `zoë@example.com` or
 * `χρήστης@παράδειγμα.ελ` would be refused before the server could check
 * them. The server (`stonks.signup.email_policy`) has the last word.
 */
const LOCAL = /^[^\s@<>()[\]\\,;:"]+$/u;
const LABEL = /^[\p{L}\p{N}](?:[\p{L}\p{N}\p{M}-]*[\p{L}\p{N}\p{M}])?$/u;

export function anyEmail(control: AbstractControl): ValidationErrors | null {
  const value = String(control.value ?? '').trim();
  if (!value) return null;
  const at = value.lastIndexOf('@');
  const local = value.slice(0, at);
  const labels = value.slice(at + 1).split('.');
  const ok =
    at > 0 &&
    local.length <= 64 &&
    LOCAL.test(local) &&
    !local.startsWith('.') &&
    !local.endsWith('.') &&
    !local.includes('..') &&
    labels.length >= 2 &&
    labels.every((label) => label.length <= 63 && LABEL.test(label));
  return ok ? null : { email: true };
}
