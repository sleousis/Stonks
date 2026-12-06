import type { AbstractControl, ValidationErrors, ValidatorFn } from '@angular/forms';

/** Mirrors `stonks.auth.passwords` (MIN_LENGTH, MAX_LENGTH); the server has the last word. */
export const PASSWORD_MIN = 12;
export const PASSWORD_MAX = 256;

/** Letters and digits that cannot be misread (no 0/O, 1/l/I) when read out or typed. */
const ALPHABET = 'abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789';

/**
 * A strong first password for an admin to share: four groups of five from
 * an unambiguous alphabet (over 100 bits), e.g. `h7Kpq-x2MfT-...`.
 */
export function generatePassword(randomByte: () => number = cryptoByte): string {
  const groups: string[] = [];
  for (let g = 0; g < 4; g++) {
    let group = '';
    while (group.length < 5) {
      const byte = randomByte();
      // Rejection sampling keeps every character equally likely.
      if (byte < 256 - (256 % ALPHABET.length)) group += ALPHABET[byte % ALPHABET.length];
    }
    groups.push(group);
  }
  return groups.join('-');
}

function cryptoByte(): number {
  return crypto.getRandomValues(new Uint8Array(1))[0];
}

/** Group validator: `field` must equal `other` (password and its repeat). */
export function sameAs(field: string, other: string): ValidatorFn {
  return (group: AbstractControl): ValidationErrors | null => {
    const a = group.get(field)?.value;
    const b = group.get(other)?.value;
    return a && b && a !== b ? { mismatch: true } : null;
  };
}

/** Length the way the server counts it: code points after NFKC normalization. */
export function passwordLength(value: string): number {
  return [...value.normalize('NFKC')].length;
}

/** The one rule a password must meet here: its length. No composition rules (NIST 800-63B). */
export function passwordLengthProblem(
  value: string,
  min = PASSWORD_MIN,
  max = PASSWORD_MAX,
): 'too_short' | 'too_long' | null {
  const n = passwordLength(value);
  if (n < min) return 'too_short';
  if (n > max) return 'too_long';
  return null;
}

/** Form validator for a new password: `{ password: 'too_short' | 'too_long' }`. Empty passes. */
export function passwordPolicy(min = PASSWORD_MIN, max = PASSWORD_MAX): ValidatorFn {
  return (control: AbstractControl): ValidationErrors | null => {
    const value = String(control.value ?? '');
    if (!value) return null;
    const problem = passwordLengthProblem(value, min, max);
    return problem ? { password: problem } : null;
  };
}
