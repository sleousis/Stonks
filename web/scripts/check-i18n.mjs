// Fails when console text marked for the catalogue has no Greek text
// (REQ-QUAL-I18N-9). Marked text is a string literal in t('...'), msg('...')
// or a template's '...' | t. The Greek lives in src/app/core/i18n/el.json,
// keyed by the English text. Also fails on an empty Greek text, and on
// a key whose {named} values differ from the English. Run by `npm run lint`.
//
//   node scripts/check-i18n.mjs            check
//   node scripts/check-i18n.mjs --missing  print the missing keys as JSON
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative, sep } from 'node:path';
import { pathToFileURL } from 'node:url';

const ROOT = 'src/app';
const CATALOGUE = 'src/app/core/i18n/el.json';
const SKIP_DIRS = new Set(['generated']);

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) {
      if (!SKIP_DIRS.has(name)) walk(path, out);
    } else if (/\.(ts|html)$/.test(name) && !name.endsWith('.spec.ts')) {
      out.push(path);
    }
  }
  return out;
}

/** A single- or double-quoted literal, with escapes. */
const LITERAL = String.raw`'((?:[^'\\\n]|\\.)*)'|"((?:[^"\\\n]|\\.)*)"`;
const PATTERNS = [
  new RegExp(String.raw`(?<![\w.$])(?:t|msg)\(\s*(?:${LITERAL})`, 'g'),
  new RegExp(String.raw`(?:${LITERAL})\s*\|\s*t\b(?!\w)`, 'g'),
];

function unescape(text) {
  return text.replace(/\\(.)/g, '$1');
}

/** Every marked English text in one source file. */
export function markedTexts(source) {
  const found = [];
  for (const re of PATTERNS) {
    for (const m of source.matchAll(re)) {
      const text = m[1] ?? m[2];
      if (text !== undefined && text.trim()) found.push(unescape(text));
    }
  }
  return found;
}

function names(text) {
  return [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort().join(',');
}

/** Problems for these marked texts against a catalogue. */
export function problems(marked, catalogue) {
  const out = [];
  for (const [text, where] of marked) {
    if (!Object.prototype.hasOwnProperty.call(catalogue, text)) {
      out.push(`${where}: no Greek text for ${JSON.stringify(text)}`);
    }
  }
  for (const [key, value] of Object.entries(catalogue)) {
    if (typeof value !== 'string' || !value.trim()) {
      out.push(`${CATALOGUE}: empty Greek text for ${JSON.stringify(key)}`);
    } else if (names(key) !== names(value)) {
      out.push(`${CATALOGUE}: the Greek for ${JSON.stringify(key)} names other values`);
    }
  }
  return out;
}

function main() {
  const catalogue = JSON.parse(readFileSync(CATALOGUE, 'utf8'));
  const marked = new Map();
  for (const file of walk(ROOT)) {
    const where = relative('.', file).split(sep).join('/');
    for (const text of markedTexts(readFileSync(file, 'utf8'))) {
      if (!marked.has(text)) marked.set(text, where);
    }
  }
  const found = problems(marked, catalogue);
  if (process.argv.includes('--missing')) {
    const missing = [...marked.keys()].filter(
      (k) => !Object.prototype.hasOwnProperty.call(catalogue, k),
    );
    console.log(JSON.stringify(missing, null, 2));
    return;
  }
  if (found.length) {
    console.error(found.join('\n'));
    console.error(`\n${found.length} text(s) need Greek in ${CATALOGUE} (REQ-QUAL-I18N-9).`);
    process.exit(1);
  }
  console.log(`check-i18n: ${marked.size} marked texts, all with Greek.`);
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) main();
