/**
 * Pure helpers behind `<app-ticker-input>`: splitting typed or pasted
 * lists, merging with dedupe and a cap, and the plain sentences the field
 * reports, in the console language. No components, so the rules are
 * tested on their own.
 */

import { msg, t } from '../../../core/i18n/translate';

/** The counted words in the console language. */
const COUNT_WORDS: Readonly<Record<string, readonly [string, string]>> = {
  ticker: [msg('{n} ticker'), msg('{n} tickers')],
  code: [msg('{n} code'), msg('{n} codes')],
};

/** What separates tickers in pasted or typed text. */
const SEPARATORS = /[\s,;]+/;
/** Separators that commit what was typed before them (a space does not: names have spaces). */
const TYPED_SEPARATORS = /[,;\n\r\t]/;

/** Tokens of a pasted or typed list, upper-cased, deduped, in order. */
export function splitTickers(text: string): string[] {
  const seen = new Set<string>();
  for (const raw of text.split(SEPARATORS)) {
    const token = raw
      .trim()
      .replace(/^["'$]+|["']+$/g, '')
      .toUpperCase();
    if (token) seen.add(token);
  }
  return [...seen];
}

/** True when pasted text is a list (more than one token, or a separator in it). */
export function looksLikeList(text: string): boolean {
  return /[\s,;]/.test(text.trim());
}

/**
 * Typed text split at a comma, semicolon or new line: the tokens before the
 * last such separator are complete; the rest stays in the field.
 */
export function takeTyped(text: string): { complete: string[]; rest: string } {
  let last = -1;
  for (let i = 0; i < text.length; i++) {
    if (TYPED_SEPARATORS.test(text[i])) last = i;
  }
  if (last < 0) return { complete: [], rest: text };
  return { complete: splitTickers(text.slice(0, last)), rest: text.slice(last + 1).trimStart() };
}

/** The code before the exchange: "AAPL" for AAPL.US. */
export function codeOf(id: string): string {
  const dot = id.lastIndexOf('.');
  return (dot > 0 ? id.slice(0, dot) : id).toUpperCase();
}

/**
 * The instrument a typed token means among search results (best first):
 * the exact id, else the first whose code is the token when the token has
 * no exchange ("aapl" is AAPL.US). Null when none does.
 */
export function pickMatch(token: string, ids: readonly string[]): string | null {
  const t = token.trim().toUpperCase();
  if (!t) return null;
  const exact = ids.find((id) => id.toUpperCase() === t);
  if (exact) return exact;
  if (t.includes('.')) return null;
  return ids.find((id) => codeOf(id) === t) ?? null;
}

export interface MergeResult {
  tickers: string[];
  /** New tickers that went in. */
  added: string[];
  /** Already in the list (or repeated in the batch). */
  duplicates: number;
  /** Left out because of the cap. */
  overMax: number;
}

/**
 * `incoming` appended to `current`, deduped case-insensitively, and capped
 * at `max` (null: no cap). Order is kept: current first, then the new ones.
 */
export function mergeTickers(
  current: readonly string[],
  incoming: readonly string[],
  max: number | null = null,
): MergeResult {
  const seen = new Set(current.map((t) => t.toUpperCase()));
  const tickers = [...current];
  const added: string[] = [];
  let duplicates = 0;
  let overMax = 0;
  for (const raw of incoming) {
    const t = raw.trim();
    if (!t) continue;
    const key = t.toUpperCase();
    if (seen.has(key)) {
      duplicates++;
      continue;
    }
    if (max != null && tickers.length >= max) {
      overMax++;
      continue;
    }
    seen.add(key);
    tickers.push(t);
    added.push(t);
  }
  return { tickers, added, duplicates, overMax };
}

/** "Added 503, 2 already in the list", plus the cap when it bit. */
export function mergeMessage(
  r: Pick<MergeResult, 'added' | 'duplicates' | 'overMax'>,
  max: number | null,
  from = '',
): string {
  const parts: string[] = [];
  const n = r.added.length;
  if (n === 0) parts.push(t('Nothing new added'));
  else parts.push(from ? t('Added {n} from {name}', { n, name: from }) : t('Added {n}', { n }));
  if (r.duplicates) parts.push(t('{n} already in the list', { n: r.duplicates }));
  let text = parts.join(', ') + '.';
  if (r.overMax) {
    text += ` ${t('{over} left out: this field takes at most {count}.', {
      over: r.overMax,
      count: countLabel(max ?? 0),
    })}`;
  }
  return text;
}

/** "1 ticker", "12 tickers". */
export function plural(n: number, word: string): string {
  return n === 1 ? word : `${word}s`;
}

/** "12 tickers" with the number. */
export function countLabel(n: number, word = 'ticker'): string {
  const forms = COUNT_WORDS[word];
  if (forms) return t(n === 1 ? forms[0] : forms[1], { n });
  return `${n} ${plural(n, word)}`;
}
