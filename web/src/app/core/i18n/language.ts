// The console language (REQ-QUAL-I18N-9). English is the source text; every
// other language comes from its catalogue. A new one needs no code
// (REQ-QUAL-I18N-6): add it to languages.json and put its texts in
// <code>.json next to it. The active language is a signal, so
// templates and computed() values that translate re-render when it changes.
// LanguageService (language.service.ts) is the only writer. Date words
// follow it through wordsLocale() in format.ts.

import { signal } from '@angular/core';

import languages from './languages.json';

/** The code of a language the console speaks: `en`, `el` (owner decision QUAL10). */
export type Language = string;

/** The language of the texts in the code, which needs no catalogue. */
export const SOURCE: Language = 'en';

/** Offered in Profile, each named in its own language. */
export const LANGUAGES: readonly { value: Language; label: string; locale: string }[] = languages;

export function isLanguage(value: unknown): value is Language {
  return LANGUAGES.some((l) => l.value === value);
}

/** The browser's first language when the console speaks it, else English. */
export function browserLanguage(
  languages: readonly string[] = globalThis.navigator?.languages ?? [],
): Language {
  const [code] = (languages[0] ?? '').toLowerCase().split('-');
  return isLanguage(code) ? code : SOURCE;
}

/** Written only by LanguageService; read by t() and the date formatters. */
export const activeLanguage = signal<Language>(browserLanguage());
