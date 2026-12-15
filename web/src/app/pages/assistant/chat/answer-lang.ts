/**
 * The language of an answer, when it can be told (CHAT-A11Y-20, WCAG 3.1.2).
 * An answer in another language than the console's carries a lang attribute,
 * so a screen reader reads it with the right voice. Only clear cases count:
 * a script that belongs to one language (Greek, Japanese, Korean, Thai, ...)
 * or Latin text full of common English words. Anything else gives null and
 * the answer keeps the page's language.
 */

const KANA = /[\p{Script=Hiragana}\p{Script=Katakana}]/u;
const HAN = /\p{Script=Han}/u;

/** Scripts that name one language. Han alone is Chinese; with kana it is Japanese. */
const SCRIPTS: readonly (readonly [RegExp, string])[] = [
  [/\p{Script=Greek}/u, 'el'],
  [/[\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Han}]/u, 'ja'],
  [/\p{Script=Hangul}/u, 'ko'],
  [/\p{Script=Thai}/u, 'th'],
  [/\p{Script=Hebrew}/u, 'he'],
  [/\p{Script=Armenian}/u, 'hy'],
  [/\p{Script=Georgian}/u, 'ka'],
  [HAN, 'zh'],
];

const ENGLISH = new Set(
  (
    'the and is are was were of to in on for with this that it its you your ' +
    'be by at from as has have had not or but if can will would there their'
  ).split(' '),
);

/** Fewer letters than this and the answer is too short to tell. */
const MIN_LETTERS = 12;
/** Share of the letters one script must hold. */
const SCRIPT_SHARE = 0.6;
/** Latin words needed before English is tried, and the share of common words. */
const MIN_WORDS = 8;
const ENGLISH_SHARE = 0.15;

/** Drop code, links and URLs: they are not the answer's language. */
function prose(text: string): string {
  return text
    .replace(/```[\s\S]*?(```|$)/g, ' ')
    .replace(/`[^`]*`/g, ' ')
    .replace(/\]\([^)]*\)/g, ' ')
    .replace(/https?:\/\/\S+/g, ' ');
}

export function detectLang(text: string): string | null {
  const body = prose(text);
  const letters = Array.from(body.matchAll(/\p{L}/gu), (m) => m[0]);
  if (letters.length < MIN_LETTERS) return null;
  const hasKana = letters.some((c) => KANA.test(c));
  for (const [script, lang] of SCRIPTS) {
    if ((lang === 'ja' && !hasKana) || (lang === 'zh' && hasKana)) continue;
    const share = letters.filter((c) => script.test(c)).length / letters.length;
    if (share >= SCRIPT_SHARE) return lang;
  }
  const latin = letters.filter((c) => /\p{Script=Latin}/u.test(c)).length / letters.length;
  if (latin < SCRIPT_SHARE) return null;
  const words = body.toLowerCase().match(/\p{Script=Latin}+/gu) ?? [];
  if (words.length < MIN_WORDS) return null;
  const common = words.filter((w) => ENGLISH.has(w)).length;
  return common / words.length >= ENGLISH_SHARE ? 'en' : null;
}

/** The lang attribute for an answer: its language when known and not the console's. */
export function answerLang(text: string, consoleLanguage: string): string | null {
  const lang = detectLang(text);
  return lang && lang !== consoleLanguage ? lang : null;
}
