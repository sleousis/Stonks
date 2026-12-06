// The console language (REQ-QUAL-I18N-9). English is the source text; Greek
// comes from the one catalogue, el.json. The active language is a signal, so
// templates and computed() values that translate re-render when it changes.
// LanguageService (language.service.ts) is the only writer. Date words
// follow it through wordsLocale() in format.ts.

import { signal } from '@angular/core';

/** The languages the console speaks (owner decision QUAL10). */
export type Language = 'en' | 'el';

/** Offered in Profile, each named in its own language. */
export const LANGUAGES: readonly { value: Language; label: string; locale: string }[] = [
  { value: 'en', label: 'English', locale: 'en-US' },
  { value: 'el', label: 'Ελληνικά', locale: 'el-GR' },
];

export function isLanguage(value: unknown): value is Language {
  return value === 'en' || value === 'el';
}

/** Greek for a browser whose first language is Greek, else English. */
export function browserLanguage(
  languages: readonly string[] = globalThis.navigator?.languages ?? [],
): Language {
  const first = (languages[0] ?? '').toLowerCase();
  return first === 'el' || first.startsWith('el-') ? 'el' : 'en';
}

/** Written only by LanguageService; read by t() and the date formatters. */
export const activeLanguage = signal<Language>(browserLanguage());
