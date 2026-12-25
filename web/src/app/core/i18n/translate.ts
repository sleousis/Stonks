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
// The Greek catalogue is its own lazy chunk, so English readers never
// download it: loadGreek() fetches it, and the app waits for it at startup
// when the console speaks Greek (LanguageService, app.config).

import { signal } from '@angular/core';

import { activeLanguage } from './language';

const greek = signal<Readonly<Record<string, string>>>({});
let loading: Promise<void> | null = null;

/** Fetches the Greek catalogue once; later calls share the same load. */
export function loadGreek(): Promise<void> {
  loading ??= import('./el.json').then(
    (m) => greek.set(m.default as Record<string, string>),
    (err: unknown) => {
      loading = null;
      throw err;
    },
  );
  return loading;
}

/** Named values; a missing one (null or undefined) fills in as nothing. */
export type MessageValues = Readonly<Record<string, string | number | null | undefined>>;

/** The text in the console language, with any {named} values filled in. */
export function t(text: string, values?: MessageValues): string {
  const out = activeLanguage() === 'el' ? (greek()[text] ?? text) : text;
  return values ? fill(out, values) : out;
}

/** Marks English text for the catalogue; translate it where it is shown. */
export function msg(text: string): string {
  return text;
}

/** True when the loaded catalogue has a Greek text for this English text. */
export function hasGreek(text: string): boolean {
  return Object.prototype.hasOwnProperty.call(greek(), text);
}

/** A value that ends with a full stop ("1 λ.") also ends its sentence. */
function fill(text: string, values: MessageValues): string {
  return text.replace(/\{(\w+)\}(\.?)/g, (whole, name: string, stop: string) => {
    if (!(name in values)) return whole;
    const value = String(values[name] ?? '');
    return value.endsWith('.') ? value : value + stop;
  });
}
