// Fails when console text marked for the catalogue has no Greek text
// (REQ-QUAL-I18N-9). Marked text is a string literal in t('...'), msg('...')
// or a template's '...' | t. The Greek lives in src/app/core/i18n/el.json,
// keyed by the English text. Also fails on an empty Greek text, and on
// a key whose {named} values differ from the English. Run by `npm run lint`.
//
// It also looks for English that is NOT marked: words between tags in a
// template (an .html file or an inline `template:`) and the static
// aria-label, title, placeholder and alt attributes. Tickers, code names
// and the brand words in ALLOW_WORDS are skipped, and so are the exact texts
// in ALLOW_TEXTS (code examples, a hidden honeypot). A file whose first lines
// say `check-i18n: skip file` (a spec stand-in) is not scanned for it.
// Unmarked text fails the check too (REQ-QUAL-I18N-6).
//
// English built in TypeScript counts as well: the words given to a toast,
// to a signal's set(), to a label, title, message or another key people
// read, a returned sentence, and a template string with words in it. Mark it
// with t() or msg(). For text that is not for people, or that never changes
// with the language, put `i18n-ok: <why>` in a comment on the statement.
//
// The languages come from src/app/core/i18n/languages.json. Every one but
// English has a catalogue <code>.json next to it, and each is checked.
//
//   node scripts/check-i18n.mjs                    check
//   node scripts/check-i18n.mjs --missing          print the missing keys as JSON
//   node scripts/check-i18n.mjs --unmarked [path]  list unmarked template text
//   node scripts/check-i18n.mjs --warn-unmarked    only warn on unmarked text
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative, sep } from 'node:path';
import { pathToFileURL } from 'node:url';

import ts from 'typescript';

const ROOT = 'src/app';
const I18N = 'src/app/core/i18n';
const CATALOGUE = `${I18N}/el.json`;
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

/** Words that stay as they are in every language: brands, keys, units, codes. */
export const ALLOW_WORDS = new Set([
  'Stonks',
  'Telegram',
  'Google',
  'IBKR',
  'Interactive',
  'Brokers',
  'Alpaca',
  'eToro',
  'DEGIRO',
  'EODHD',
  'SnapTrade',
  'GitHub',
  'API',
  'MCP',
  'CSV',
  'JSON',
  'PDF',
  'URL',
  'ID',
  'Esc',
  'Ctrl',
  'Alt',
  'Shift',
  'Enter',
  'Tab',
  'AAPL',
  'US',
  'USD',
  'EUR',
  'GBP',
  'UTC',
  'ISO',
  'Wi-Fi',
  'iOS',
  'Android',
  'TOTP',
  'IBAN',
  'Sharpe',
  'CAGR',
  'SELL',
  'BUY',
  'LSE',
  'DE',
  'EU',
  'https',
  'GBX',
  'IP',
  'UK',
  'TSX',
  'KB',
  'MB',
  'GB',
  'TWR',
  'Calmar',
  'Sortino',
  'ICIR',
  'VaR',
  'ES',
]);

/**
 * Exact texts (as the check prints them) that are not prose: a code example
 * in a placeholder, a CSV header, a hidden honeypot field no person sees.
 */
export const ALLOW_TEXTS = new Set([
  'placeholder="$close / Ref($close, 20) - 1"',
  'placeholder="date,ticker,action"',
  // The signup honeypot (REQ-ACCT-SIGNUP-21): hidden from people and readers.
  'Website',
]);

/** A file that says this near its top is not scanned for unmarked text. */
const SKIP_FILE = 'check-i18n: skip file';

/** Static attributes whose value people read or hear. */
const READ_ATTRS = /\s(aria-label|title|placeholder|alt)\s*=\s*"([^"]*)"/g;

/** Same-length blanks, so offsets (and line numbers) stay true. */
function blank(text) {
  return text.replace(/[^\n]/g, ' ');
}

/** True when a piece of text holds a word that needs a translation. */
export function needsWords(text) {
  const tokens = text.match(/[\w.'’-]+/g) ?? [];
  return tokens.some((token) => {
    const w = token.replace(/^[.'’-]+|[.'’-]+$/g, '');
    if (!/[A-Za-z]{2}/.test(w) || ALLOW_WORDS.has(w)) return false;
    // A ticker (AAPL.US), a code name (pf_default, momentum-v3) or a
    // number with a unit (5m, 10s) is not prose.
    if (/[_.]|\d/.test(w)) return false;
    return true;
  });
}

const BLOCKS =
  /@(else if|if|else|for|switch|case|default|defer|let|placeholder|loading|empty|boundary|error)\b/g;

/** Blank the control flow headers: `@if (a; as b) {`, `@let x = y;`, `@else {`. */
function blankControlFlow(s) {
  let out = '';
  let i = 0;
  for (const m of s.matchAll(BLOCKS)) {
    if (m.index < i) continue;
    out += s.slice(i, m.index);
    let j = m.index + m[0].length;
    if (m[1] === 'let') {
      const end = s.indexOf(';', j);
      j = end < 0 ? s.length : end + 1;
    } else {
      while (j < s.length && /\s/.test(s[j])) j++;
      if (s[j] === '(') {
        let depth = 0;
        for (; j < s.length; j++) {
          if (s[j] === '(') depth++;
          else if (s[j] === ')' && --depth === 0) {
            j++;
            break;
          }
        }
      }
    }
    out += blank(s.slice(m.index, j));
    i = j;
  }
  return out + s.slice(i);
}

/**
 * Unmarked English in one template: text between tags and the static
 * attributes people read. `offset` is where the template starts in its file.
 */
export function unmarkedInTemplate(html, offset = 0) {
  let s = html;
  // Comments, interpolations, control flow headers and code-only elements go first.
  s = s.replace(/<!--[\s\S]*?-->/g, blank);
  s = s.replace(/\{\{[\s\S]*?\}\}/g, blank);
  s = blankControlFlow(s);
  s = s.replace(/<(svg|style|code|kbd|pre|script)\b[\s\S]*?<\/\1>/gi, blank);
  const found = [];
  // A tag, with quoted attribute values that may hold '>' ([hidden]="n > 0").
  const tagRe = /<[A-Za-z/!][^>"']*(?:(?:"[^"]*"|'[^']*')[^>"']*)*>/g;
  let last = 0;
  const textAt = (from, to) => {
    const raw = s.slice(from, to);
    const text = raw
      .replace(/[{}]/g, ' ')
      .replace(/&[a-z]+;|&#\d+;/g, ' ')
      .trim();
    if (text && needsWords(text)) {
      found.push({ at: offset + from + raw.search(/\S/), text: text.replace(/\s+/g, ' ') });
    }
  };
  for (const m of s.matchAll(tagRe)) {
    textAt(last, m.index);
    for (const a of m[0].matchAll(READ_ATTRS)) {
      if (needsWords(a[2])) {
        found.push({ at: offset + m.index + a.index, text: `${a[1]}="${a[2]}"` });
      }
    }
    last = m.index + m[0].length;
  }
  textAt(last, s.length);
  return found;
}

/** Every unmarked text in a source file, with its line number. */
export function unmarkedTexts(source, isHtml) {
  const found = [];
  if (source.slice(0, 2000).includes(SKIP_FILE)) return [];
  if (isHtml) {
    found.push(...unmarkedInTemplate(source));
  } else {
    for (const m of source.matchAll(/\btemplate\s*:\s*`((?:\\.|[^`\\])*)`/g)) {
      found.push(...unmarkedInTemplate(m[1], m.index + m[0].indexOf('`') + 1));
    }
  }
  return found
    .filter(({ text }) => !ALLOW_TEXTS.has(text))
    .map(({ at, text }) => ({ line: source.slice(0, at).split('\n').length, text }));
}

/** Property keys whose value people read. */
const READ_KEYS = new Set([
  'label',
  'title',
  'message',
  'hint',
  'description',
  'placeholder',
  'caption',
  'confirmLabel',
  'cancelLabel',
  'note',
  'summary',
  'heading',
  'subtitle',
  'emptyMessage',
  'zeroNote',
  'sub',
  'missing',
  'group',
  'text',
  'detail',
  'reason',
  'lead',
  'tip',
  'error',
]);
/** Test stand-ins and generated code hold no text a person reads. */
const NOT_SHOWN = /(fixtures|testing|\.gen)\.ts$/;
const OK = 'i18n-ok';
/** Markup, styles, addresses, file names and code, not prose. */
const CODE = /[<>{}#;=|\\]|^\s*\/|\w\/\w|\w-\w*-|\.\w{2,4}$|\w\(/;
const TWO_WORDS = /[A-Za-z]{2,}[,.]? [A-Za-z]{2,}/;

/** The strings an expression can turn into: both sides of ?:, ??, || and +. */
function literalsOf(node) {
  if (ts.isStringLiteralLike(node) || ts.isTemplateExpression(node)) return [node];
  if (ts.isParenthesizedExpression(node) || ts.isAsExpression(node)) {
    return literalsOf(node.expression);
  }
  if (ts.isConditionalExpression(node)) {
    return [...literalsOf(node.whenTrue), ...literalsOf(node.whenFalse)];
  }
  if (ts.isBinaryExpression(node) && ['??', '||', '+'].includes(node.operatorToken.getText())) {
    return [...literalsOf(node.left), ...literalsOf(node.right)];
  }
  return [];
}

/** A literal's words; the values of a template string read as `…`. */
function wordsOf(node) {
  if (!ts.isTemplateExpression(node)) return node.text;
  return [node.head.text, ...node.templateSpans.map((s) => s.literal.text)].join('…');
}

/** Unmarked English in a TypeScript file's code (its templates apart). */
export function unmarkedInCode(source, fileName = 'x.ts') {
  if (NOT_SHOWN.test(fileName) || source.slice(0, 2000).includes(SKIP_FILE)) return [];
  const file = ts.createSourceFile(fileName, source, ts.ScriptTarget.Latest, true);
  const found = new Map();
  const add = (node, { sentence = false } = {}) => {
    for (const literal of literalsOf(node)) {
      const text = wordsOf(literal).replace(/\s+/g, ' ').trim();
      if (!needsWords(text) || ALLOW_TEXTS.has(text) || CODE.test(text)) continue;
      // One lower-case word is a code or a key, not a text.
      if (!/\s/.test(text) && !/^[A-Z]/.test(text)) continue;
      if (sentence && !TWO_WORDS.test(text)) continue;
      const line = file.getLineAndCharacterOfPosition(literal.getStart()).line + 1;
      found.set(literal.getStart(), { line, text });
    }
  };
  const visit = (node) => {
    // A comment in front of it says why it stays English.
    if (source.slice(node.getFullStart(), node.getStart(file)).includes(OK)) return;
    if (ts.isDecorator(node) || ts.isThrowStatement(node) || ts.isTypeNode(node)) return;
    if (ts.isPropertyAssignment(node) && READ_KEYS.has(node.name.text)) add(node.initializer);
    if (ts.isReturnStatement(node) && node.expression) add(node.expression, { sentence: true });
    if (ts.isTemplateExpression(node)) add(node, { sentence: true });
    if (ts.isCallExpression(node) && ts.isPropertyAccessExpression(node.expression)) {
      const { expression: on, name } = node.expression;
      if (on.getText() === 'console') return;
      if (/toasts?$/i.test(on.getText())) node.arguments.slice(0, 2).forEach((a) => add(a));
      else if (name.text === 'set' && node.arguments.length === 1) {
        add(node.arguments[0], { sentence: true });
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(file);
  return [...found.values()].sort((a, b) => a.line - b.line);
}

function names(text) {
  return [...text.matchAll(/\{(\w+)\}/g)]
    .map((m) => m[1])
    .sort()
    .join(',');
}

/** Problems for these marked texts against one language's catalogue. */
export function problems(marked, catalogue, language = 'Greek', path = CATALOGUE) {
  const out = [];
  for (const [text, where] of marked) {
    if (!Object.prototype.hasOwnProperty.call(catalogue, text)) {
      out.push(`${where}: no ${language} text for ${JSON.stringify(text)}`);
    }
  }
  for (const [key, value] of Object.entries(catalogue)) {
    if (typeof value !== 'string' || !value.trim()) {
      out.push(`${path}: empty ${language} text for ${JSON.stringify(key)}`);
    } else if (names(key) !== names(value)) {
      out.push(`${path}: the ${language} for ${JSON.stringify(key)} names other values`);
    }
  }
  return out;
}

/** The languages of the console, and the catalogue of each but English. */
function catalogues() {
  const listed = JSON.parse(readFileSync(`${I18N}/languages.json`, 'utf8'));
  return listed
    .filter((l) => l.value !== 'en')
    .map((l) => {
      const path = `${I18N}/${l.value}.json`;
      const language = l.value === 'el' ? 'Greek' : l.label;
      return { language, path, texts: JSON.parse(readFileSync(path, 'utf8')) };
    });
}

function main() {
  const args = process.argv.slice(2);
  const languages = catalogues();
  const marked = new Map();
  const unmarked = [];
  const scopes = args.filter((a) => !a.startsWith('--')).map((a) => a.split(/[\/]/).join('/'));
  for (const file of walk(ROOT)) {
    const where = relative('.', file).split(sep).join('/');
    const source = readFileSync(file, 'utf8');
    for (const text of markedTexts(source)) {
      if (!marked.has(text)) marked.set(text, where);
    }
    if (scopes.length && !scopes.some((s) => where.startsWith(s))) continue;
    for (const u of unmarkedTexts(source, file.endsWith('.html'))) {
      unmarked.push(`${where}:${u.line}: ${u.text}`);
    }
    if (file.endsWith('.ts')) {
      for (const u of unmarkedInCode(source, where)) {
        unmarked.push(`${where}:${u.line}: ${u.text}`);
      }
    }
  }
  if (args.includes('--unmarked')) {
    console.log(unmarked.join('\n'));
    console.log(`\n${unmarked.length} unmarked text(s).`);
    return;
  }
  const found = languages.flatMap((l) => problems(marked, l.texts, l.language, l.path));
  if (process.argv.includes('--missing')) {
    const missing = [...marked.keys()].filter((k) =>
      languages.some((l) => !Object.prototype.hasOwnProperty.call(l.texts, k)),
    );
    console.log(JSON.stringify(missing, null, 2));
    return;
  }
  if (found.length) {
    console.error(found.join('\n'));
    console.error(`\n${found.length} text(s) need a translation (REQ-QUAL-I18N-9).`);
    process.exit(1);
  }
  if (unmarked.length) {
    if (!args.includes('--warn-unmarked')) {
      console.error(unmarked.join('\n'));
      console.error(
        `\n${unmarked.length} text(s) are not marked for the catalogue. Wrap each in` +
          ` {{ '...' | t }}, t('...') or msg('...'), or say why not` +
          ` (\`i18n-ok: reason\`, ALLOW_WORDS) (REQ-QUAL-I18N-6).`,
      );
      process.exit(1);
    }
    console.warn(`check-i18n: warning, ${unmarked.length} template text(s) not marked.`);
  }
  console.log(`check-i18n: ${marked.size} marked texts, all with Greek.`);
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) main();
