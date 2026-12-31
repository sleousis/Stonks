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
// And it looks for English sentences in code: a literal of three words or
// more in a .ts file, and any words with a space inside a template's {{ }} or
// [binding]="...", that are not marked and have no Greek text either
// (REQ-QUAL-I18N-11). Text for the log, a thrown Error or a server's audit
// record is marked with `// check-i18n: not shown` on its line.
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
const ERROR_CODES = 'src/app/core/http/error-codes.gen.ts';
const SKIP_DIRS = new Set(['generated']);

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    // Stand-ins for the specs: no person sees them.
    if (/(?:fixtures|(?:^|[/\\])testing)\.ts$/.test(path)) continue;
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
  // Region formats, each named in its own language.
  'English (United States)',
  'English (United Kingdom)',
  'Français (France)',
  'Español (España)',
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

const NOT_SHOWN_NOTE = 'check-i18n: not shown';

/** Letters-only words, without the pieces of a path, a selector or a key. */
function plainWords(text) {
  return text.match(/(?<![\w/.:#@$[-])[A-Za-z][a-z]+(?![\w/:#=\](-])/g) ?? [];
}

/** True for text that reads as a sentence, not as code, CSS or a typed phrase. */
export function readsAsSentence(raw) {
  if (/[;<>=[\]_*|\\]|--|\bvar\(|\burn:|\bpx\b|\w\(\)/.test(raw.replace(/\$\{[^}]*\}/g, '')))
    return false;
  const text = raw.replace(/\$\{[^}]*\}/g, '{x}');
  // Code words and selectors start in lower case and end without a full stop.
  if (!/^\s*[A-Z{,]/.test(text) && !/[.!?]$/.test(text)) return false;
  return plainWords(text.replace(/\{\w+\}/g, ' ')).length >= 3;
}

/** `source` with comments, templates, styles and template placeholders' code blanked. */
function codeOnly(source) {
  return (
    source
      .replace(/\/\*[\s\S]*?\*\//g, blank)
      // Other names of a glossary word: only matched, never shown.
      .replace(/\baliases: \[[^\]]*\]/g, blank)
      .replace(/\b(?:template|styles)\s*:\s*`(?:\\.|[^`\\])*`/g, blank)
      .replace(/(^|[\s{(,;])\/\/[^\n]*/g, (m) => (m.includes(NOT_SHOWN_NOTE) ? m : blank(m)))
  );
}

const ANY_LITERAL =
  /`((?:\\.|\$\{[^{}`]*\}|[^`\\])*)`|(?<![\w.$])'((?:[^'\\\n]|\\.)*)'|"((?:[^"\\\n]|\\.)*)"/g;

/**
 * English in code that no page can show in Greek: sentences in .ts literals
 * and words in a template's expressions, unmarked and unknown to the catalogue.
 */
export function looseTexts(source, isHtml, catalogue) {
  const found = [];
  const known = (text) => Object.prototype.hasOwnProperty.call(catalogue, unescape(text));
  const lines = source.split('\n');
  const add = (at, text) => {
    const line = source.slice(0, at).split('\n').length;
    if (ALLOW_TEXTS.has(text)) return;
    if (lines[line - 1].includes(NOT_SHOWN_NOTE) || lines[line - 2]?.includes(NOT_SHOWN_NOTE))
      return;
    // The reason beside another check's text holds for this one too.
    if (lines.slice(Math.max(0, line - 4), line).some((l) => l.includes(OK))) return;
    found.push({ line, text: text.replace(/\s+/g, ' ').trim() });
  };
  if (source.slice(0, 2000).includes(SKIP_FILE)) return [];
  const templates = isHtml
    ? [{ html: source, offset: 0 }]
    : [...source.matchAll(/\btemplate\s*:\s*`((?:\\.|[^`\\])*)`/g)].map((m) => ({
        html: m[1],
        offset: m.index + m[0].indexOf('`') + 1,
      }));
  for (const { html, offset } of templates) {
    for (const e of html.matchAll(
      /\{\{([\s\S]*?)\}\}|\[(?!class|style|id\]|attr\.aria-(?:describedby|labelledby|controls|owns)|attr\.d\]|describedBy\])[\w.-]+\]\s*=\s*"([^"]*)"/g,
    )) {
      const code = e[1] ?? e[2];
      const start = offset + e.index + e[0].indexOf(code);
      for (const l of code.matchAll(/'((?:[^'\\\n]|\\.)*)'|"((?:[^"\\\n]|\\.)*)"/g)) {
        const text = l[1] ?? l[2];
        // A typed command ('/link ') stays as it is.
        if (!/\s/.test(text) || text.startsWith('/') || !needsWords(text) || known(text)) continue;
        if (/^\s*\|\s*t\b/.test(code.slice(l.index + l[0].length))) continue;
        add(start + l.index, text);
      }
    }
  }
  if (!isHtml) {
    const code = codeOnly(source);
    for (const m of code.matchAll(ANY_LITERAL)) {
      const raw = m[1] ?? m[2] ?? m[3] ?? '';
      const before = code.slice(Math.max(0, m.index - 60), m.index);
      if (/(?<![\w.$])(?:t|msg)\(\s*$/.test(before)) continue;
      if (/(?:Error|warn|error|log|debug|info)\(\s*$/.test(before)) continue;
      if (/(?<![\w.$])t\(/.test(raw) || !readsAsSentence(raw) || known(raw)) continue;
      add(m.index, raw);
    }
  }
  return found;
}

/** The sentences of the generated problem codes the console may show (next-step.ts). */
export function shownErrorTexts(source) {
  const shown = new Set();
  for (const m of source.matchAll(/^ {2}\w+: \{([\s\S]*?)^ {2}\},/gm)) {
    const entry = m[1];
    if (/generic: true/.test(entry)) continue;
    const read = (field) => {
      const l = new RegExp(String.raw`\b${field}:\s*(?:${LITERAL})`).exec(entry);
      return l ? unescape(l[1] ?? l[2]) : '';
    };
    const meaning = read('meaning');
    const action = read('action');
    if (meaning && !/Retry-After|Idempotency/i.test(meaning)) shown.add(meaning);
    if (
      action &&
      !/Retry-After|Idempotency|\bblockers\b|\bused_by\b|\bthe detail\b|\bfields? listed\b|_/.test(
        action,
      )
    ) {
      shown.add(action);
    }
  }
  return [...shown];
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
  const greek = languages.find((l) => l.path === CATALOGUE).texts;
  const marked = new Map();
  const unmarked = [];
  const loose = [];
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
    if (where === ERROR_CODES || NOT_SHOWN.test(where)) continue;
    for (const u of looseTexts(source, file.endsWith('.html'), greek)) {
      loose.push(`${where}:${u.line}: ${u.text}`);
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
  // Problem codes come from openapi.json: the two sentences each can show.
  const codes = readFileSync(ERROR_CODES, 'utf8');
  for (const text of shownErrorTexts(codes)) {
    if (!Object.prototype.hasOwnProperty.call(greek, text)) loose.push(`${ERROR_CODES}: ${text}`);
  }
  if (loose.length) {
    console.error(loose.join('\n'));
    console.error(
      `\n${loose.length} English text(s) in code can never show in Greek. Pass each through` +
        ` t('...') or mark it with msg('...') (REQ-QUAL-I18N-11).`,
    );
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
