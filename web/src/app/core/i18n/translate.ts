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

import EL from './el.json';
import { activeLanguage } from './language';

const GREEK: Readonly<Record<string, string>> = EL;

export type MessageValues = Readonly<Record<string, string | number>>;

/** The text in the console language, with any {named} values filled in. */
export function t(text: string, values?: MessageValues): string {
  const out = activeLanguage() === 'el' ? (GREEK[text] ?? text) : text;
  return values ? fill(out, values) : out;
}

/** Marks English text for the catalogue; translate it where it is shown. */
export function msg(text: string): string {
  return text;
}

/** True when the catalogue has a Greek text for this English text. */
export function hasGreek(text: string): boolean {
  return Object.prototype.hasOwnProperty.call(GREEK, text);
}

function fill(text: string, values: MessageValues): string {
  return text.replace(/\{(\w+)\}/g, (whole, name: string) =>
    name in values ? String(values[name]) : whole,
  );
}
