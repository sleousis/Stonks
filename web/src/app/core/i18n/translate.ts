// Console text through the one message catalogue (REQ-QUAL-I18N-6, -9).
//
//   t('Today')                         translated now, in code
//   {{ 'Today' | t }}                  translated in a template (TranslatePipe)
//   label: msg('Orders')               marked for the catalogue, translated
//                                      where it is shown ({{ item.label | t }})
//
// The key is the English text itself, so English needs no catalogue and a
// sentence with no Greek yet still reads in English. Named values go in
// braces: t('{count} approved', { count: 4 }). `npm run lint` fails when a
// marked text has no Greek in el.json (scripts/check-i18n.mjs).
//
// Each catalogue is its own lazy chunk, so English readers never download
// one: loadLanguage() fetches it, and the app waits for it at startup when
// the console does not speak English (LanguageService, app.config).

import { signal } from '@angular/core';

import { type Language, SOURCE, activeLanguage } from './language';

type Catalogue = Readonly<Record<string, string>>;

const catalogues = signal<Readonly<Record<Language, Catalogue>>>({});
const loading = new Map<Language, Promise<void>>();

/** Fetches a language's catalogue once; later calls share the same load. */
export function loadLanguage(language: Language): Promise<void> {
  if (language === SOURCE) return Promise.resolve();
  let load = loading.get(language);
  if (!load) {
    load = import(`./${language}.json`).then(
      (m: { default: Catalogue }) => addCatalogue(language, m.default),
      (err: unknown) => {
        loading.delete(language);
        throw err;
      },
    );
    loading.set(language, load);
  }
  return load;
}

export function loadGreek(): Promise<void> {
  return loadLanguage('el');
}

/** Puts a language's texts in place. */
export function addCatalogue(language: Language, texts: Catalogue): void {
  catalogues.update((all) => ({ ...all, [language]: texts }));
}

/** Named values; a missing one (null or undefined) fills in as nothing. */
export type MessageValues = Readonly<Record<string, string | number | null | undefined>>;

/** The text in the console language, with any {named} values filled in. */
export function t(text: string, values?: MessageValues): string {
  const language = activeLanguage();
  const out = language === SOURCE ? text : (catalogues()[language]?.[text] ?? text);
  return values ? fill(out, values) : out;
}

/** Marks English text for the catalogue; translate it where it is shown. */
export function msg(text: string): string {
  return text;
}

/** True when the loaded catalogue has a Greek text for this English text. */
export function hasGreek(text: string): boolean {
  return Object.prototype.hasOwnProperty.call(catalogues()['el'] ?? {}, text);
}

/** A value that ends with a full stop ("1 λ.") also ends its sentence. */
function fill(text: string, values: MessageValues): string {
  return text.replace(/\{(\w+)\}(\.?)/g, (whole, name: string, stop: string) => {
    if (!(name in values)) return whole;
    const value = String(values[name] ?? '');
    return value.endsWith('.') ? value : value + stop;
  });
}
