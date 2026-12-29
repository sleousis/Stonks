import { t } from '../i18n/translate';

/**
 * Open enums (REQ-API-CONTRACT-9). The generated client types an enum as a
 * closed union, but the server may add a value (a new job state, order
 * status or mode) before the console knows it. A word map looks values up
 * with `openWord`, or falls back to `plainValue`, so an unknown value shows
 * as plain text, never as a blank or an error. New values are listed under "New API values" in CHANGELOG.md.
 */

/** An API key in plain words: `needs_recheck` reads "Needs recheck". */
export function plainValue(value: string): string {
  const words = value.replace(/[_-]+/g, ' ').trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : '';
}

/**
 * The translated word for `value` from `words`, or the value itself in
 * plain words when the map does not know it.
 */
export function openWord(
  words: Readonly<Record<string, string>>,
  value: string | null | undefined,
): string {
  if (!value) return '';
  const known = Object.prototype.hasOwnProperty.call(words, value) ? words[value] : undefined;
  return known ? t(known) : plainValue(value);
}
