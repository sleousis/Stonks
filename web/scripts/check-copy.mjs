// Fails when trader-facing copy sends people to a terminal or a config file
// (finding UI-09), or uses the system's names instead of trader words
// (UX-09, UX-49, docs/design/vocabulary.md): "tick", "ingest", "shadow",
// "promote", "register", class paths. "Retire" is a trader word now. Scans
// templates (.html) and string literals in .ts files under src/app, skipping
// comments, specs, styles and the generated client, then the Greek catalogue's
// English keys, the app manifest and index.html. Run by `npm run lint`.
//
// Four more rules hold the same text to the rest of the copy rules:
// - live: "live" only with the words that make it real money (REQ-UX-MONEY-5)
// - id: no internal id, typed or printed from a field (REQ-UX-COPY-4)
// - dash, plural, case: no em dash, a singular beside every counted plural,
//   sentence case (REQ-UX-COPY-6)
//
//   node scripts/check-copy.mjs                 every file
//   node scripts/check-copy.mjs src/app/pages/lab   only files under these paths
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative, sep } from 'node:path';
import { pathToFileURL } from 'node:url';

import { markedTexts } from './check-i18n.mjs';

// The words and the live phrases, shared with tools/copy_check.py, which holds
// the CLI, alerts, Telegram, the assistant, MCP and the guides to them.
const SHARED = JSON.parse(readFileSync(new URL('./copy-words.json', import.meta.url), 'utf8'));

const ROOT = 'src/app';
const MANIFEST = 'public/manifest.webmanifest';
const PAGE = 'src/index.html';
const CATALOGUE = 'src/app/core/i18n/el.json';
const SKIP_DIRS = new Set(['generated']);

/** What a trader must never be asked to type or edit. Checked on all visible text. */
export const RULES = [
  {
    id: 'cli',
    re: /\bstonks\s+(serve|tick|lab|ingest|audit|golive|db|universe|registry|halts|backup|schedule|health|pnl|report|mcp)\b/i,
  },
  { id: 'env', re: /\bSTONKS_[A-Z_]+/ },
  {
    id: 'config',
    re: /\[(api|lab|production|golive|studio|risk|notify|ingest|brokers?|scheduler|ops)(\.[a-z_]+)*\]/,
  },
  { id: 'terminal', re: /\b(command line|from a terminal|in a terminal)\b/i },
  { id: 'toml', re: /\b[a-z_]+\.toml\b/ },
];

/**
 * System words with a trader word in the words table (docs/ui.md). Checked
 * on prose only: template text, visible attributes and string literals with
 * a space, after dropping paths and code-like tokens.
 */
export const WORD_RULES = SHARED.words.map((r) => ({ ...r, re: new RegExp(r.re, 'i') }));

/**
 * The phrases where "live" does mean real money at a broker. Everything else
 * that says "live" is flagged: prices stream, an engine runs, a strategy is
 * approved. The verb ("how long they live") is no claim either.
 */
const LIVE_PHRASES = [
  ...SHARED.live.map((re) => new RegExp(re, 'gi')),
  // The stamp itself, as it is printed.
  /\bLIVE\b/g,
];
/** A simulated thing on a live account is a contradiction. */
const FAKE_LIVE = /\b(simulated|practice)\b[^.,]*\blive\b/i;

/** The first "live" in a text that is not real money, or null. */
export function wrongLive(text) {
  for (const line of text.split('\n')) {
    const fake = FAKE_LIVE.exec(line);
    if (fake) return fake[0];
    // A stamp or a table cell that is the word alone is checked where it is drawn.
    if (/^\W*live\W*$/i.test(line)) continue;
    // Code inside a template literal, not words.
    if (/===|\?\.|\? '|\)\s*\{\s*$/.test(line)) continue;
    const rest = LIVE_PHRASES.reduce((s, re) => s.replace(re, ' '), line);
    if (/\blive\b/i.test(rest)) return line.trim().slice(0, 60);
  }
  return null;
}

/**
 * Files allowed to use a system word, with the reason. Keep this short: a
 * page a trader can open is never on it.
 */
export const ALLOW = {
  // The glossary explains the system's names on purpose ("also called ...").
  'src/app/core/help/glossary.ts': [
    'live',
    'tick',
    'shadow',
    'promote',
    'retire',
    'ingest',
    'register',
    'model-book',
    'kill-switch',
  ],
  // Search keywords: people may still type the old name to find the page.
  'src/app/shell/nav-items.ts': ['kill-switch'],
  // Admins only: the start command an operator copies when the scheduler is stopped (F93).
  'src/app/pages/ops/schedule.page.ts': ['cli'],
  // Admins only: the drill command an operator copies for the controls review (PORT8).
  'src/app/pages/ops/controls-review-card.ts': ['cli'],
  // Admins only: the one command that loads option chains, shown on an empty
  // options page to admins and never to a trader (REQ-ADV-OPTVIEW-14).
  'src/app/pages/options/options.page.ts': ['ingest'],
  'src/app/shell/shell-commands.ts': ['kill-switch'],
  // The code the server stores on a cancelled order, matched to show plain words instead.
  'src/app/shared/broker-words.ts': ['kill-switch'],
  // Admins only: the one setting that connects the Platform tab to the monitor.
  'src/app/pages/health/platform-state.ts': ['env'],
  // Names people gave: a universe, a factor, an engine or an engine book.
  'src/app/pages/charts/instrument-facts.ts': ['id'],
  'src/app/pages/lab/factors/factor-detail.page.ts': ['id'],
  'src/app/pages/lab/lab-run-form.html': ['id'],
  'src/app/pages/lab/research/research.page.ts': ['id'],
  'src/app/pages/lab/simple-test-form.ts': ['id'],
  'src/app/pages/lab/sweep-form.html': ['id'],
  'src/app/pages/live/engine-control-panel.ts': ['id'],
  'src/app/pages/live/live.page.html': ['id'],
  'src/app/pages/portfolios/engine-books-panel.ts': ['id'],
  'src/app/pages/screener/screener.page.html': ['id'],
  'src/app/pages/universes/universe-detail.page.html': ['id'],
  'src/app/pages/universes/universe-editor.html': ['id'],
  'src/app/pages/universes/universes.page.html': ['id'],
  // A ticker is the id.
  'src/app/pages/data/instrument-search.ts': ['id'],
  'src/app/shared/ui/ticker-input/ticker-input.ts': ['id'],
  'src/app/shared/ui/ticker-input/ticker-source-picker.ts': ['id'],
};

/**
 * The pages of a first session (REQ-UX-COPY-12): landing, sign-up, Today,
 * the demo, the strategy list and page with its Follow panel, and alerts.
 */
export const FIRST_SESSION = [
  'src/app/pages/landing/',
  'src/app/pages/signup/',
  'src/app/pages/welcome/',
  'src/app/pages/home/',
  'src/app/pages/demo/',
  'src/app/pages/strategies/strategies.page',
  'src/app/pages/strategies/views/',
  'src/app/pages/strategies/follow-panel.ts',
  'src/app/pages/strategies/stage-bar.ts',
  'src/app/pages/notifications/',
];

export const isFirstSession = (file) =>
  FIRST_SESSION.some((prefix) => file.split(sep).join('/').startsWith(prefix));

/**
 * Words a newcomer must not meet bare on those pages (REQ-UX-COPY-12): a
 * help tip beside the word (`<app-help-tip term="...">` naming it or one
 * of `tips`) explains it. "Approve" and "auto" are fine as verbs and as
 * the follow names ("Approve each trade", "Automatic"); the mode codes are
 * not.
 */
export const NEWCOMER_WORDS = [
  { id: 'shadow', re: /\bshadow\b/i, tips: [] },
  { id: 'tick', re: /\bticks?\b/i, tips: [] },
  { id: 'survival-suite', re: /\bsurvival (suite|tests?)\b/i, tips: ['robustness_tests'] },
  { id: 'deflated-sharpe', re: /\bdeflated sharpe\b/i, tips: ['deflated_sharpe'] },
  { id: 'pbo', re: /\bPBO\b/, tips: ['pbo'] },
  { id: 'stage-gate', re: /\bstage gates?\b/i, tips: ['go_live_check', 'portfolio_stage'] },
  { id: 'notify', re: /\bnotify\b/i, tips: ['signals_only'] },
  { id: 'auto-mode', re: /\bauto\b(?!-)/i, tips: ['auto'] },
  { id: 'approve-mode', re: /\bapprove mode\b|\bmode:? approve\b/i, tips: ['approve'] },
];

/** The words a help tip in this source explains, as written in `term="..."`. */
function tipTerms(source) {
  return [...source.matchAll(/<app-help-tip\b[^>]*\bterm="([^"]+)"/g)].map((m) => m[1]);
}

/** Bare newcomer words on a first-session page, as `newcomer: id: "word"`. */
export function newcomerProblems(file, source) {
  if (!isFirstSession(file)) return [];
  const words = scrub(prose(file, source).replace(/\bAlso called [^.]*\./g, ' '));
  const tips = tipTerms(source);
  const found = [];
  for (const rule of NEWCOMER_WORDS) {
    const m = rule.re.exec(words);
    if (!m) continue;
    const explained = tips.some((t) => rule.tips.includes(t) || rule.re.test(t.replace(/_/g, ' ')));
    if (!explained)
      found.push(`newcomer: ${rule.id}: "${m[0]}" (use a glossary word or add a help tip)`);
  }
  return found;
}

/** Counted texts where the number is never 1, with the reason. */
export const ALWAYS_MANY = new Set([
  // Shown for 2 or more: the file has its own sentence for one.
  '{n} halts active.',
  'Clear {n} halts?',
  'Fix the {n} highlighted fields to run it.',
  'Show the {n} failed updates',
  '{n} tickers match no instrument. Fix or remove them.',
  '{n} strategies',
  'Tried {n} times',
  'Over the same {n} days, from the same cash.',
  '{n} orders in {portfolio}',
  '{label} {n} times',
  // A plan date is missed only after more than 5 trading days.
  'Stonks was off for {n} trading days after the date, more than {max}, so nothing was bought',
  'the date could not be worked for {n} trading days, more than {max}, so nothing was bought',
  // A ratio, or a count in the hundreds.
  'You hold losers {n} times longer than winners.',
  '{n} times its usual day',
  '{n} tokens',
  '~{n} tokens',
  'Search {n} strategies',
  'A large screen: {n} candidates. It runs in the background.',
  '{n} evaluations on {data}, 1 signal.',
  '{n} evaluations on {data}, {signals} signals.',
  'Show the {count} presets',
  // One second, minute or hour has its own words: "Wait a moment", "Wait a minute".
  'Wait {n} seconds, then try again.',
  'Try again in about {n} hours.',
  // A limit or a waiting time from the settings, many days or minutes long.
  'Say what to look for in {n} characters or more.',
  'Show between 1 and {n} rows, or leave it empty for all.',
  'Running, but nothing was stored for {n} minutes.',
  'in {n} sessions',
  'A strategy has its {n} paper days. It can trade a broker account now.',
  'After {n} paper days you can let a strategy trade a broker account.',
  'Approval needs {n} days on trial.',
  'Your {n} paper days only open Approve each trade and Automatic for you.',
  'More modes unlock with a broker portfolio after {n} paper days.',
  'More modes unlock after {n} paper days.',
]);

/** Names that keep their capital in the middle of a text: people, products, pages, keys. */
const NAMES = new Set(
  (
    'Stonks Telegram Google Apple Outlook Windows Alpaca Interactive Brokers Python ' +
    'Greek English United States Kingdom European Union Health Care Home Screen Technology ' +
    'Sharpe Monte Carlo Esc Tab Enter Shift Alt Ctrl Up Down Left Right Space Page End ' +
    // Pages, as the menu spells them.
    'Today Approvals Strategies Lab Studio Data Universes Orders Settings Profile Calendar Watchlists ' +
    // Follow modes.
    'Automatic ' +
    // Products and tests named after a paper.
    'Authenticator Microsoft KeePassXC Ente Auth Reality Check Chrome Edge Firefox Safari Tue Nov ' +
    // Cities with an exchange, and days.
    'New York Mexico City Tel Aviv Hong Kong Monday Friday ' +
    // A field of the form the text is about.
    'Description'
  ).split(' '),
);
const SMALL = new Set('a an the and or of to in on at for with by from your'.split(' '));

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) {
      if (!SKIP_DIRS.has(name)) walk(path, out);
    } else if (
      /\.(html|ts)$/.test(name) &&
      !/\.spec\.ts$/.test(name) &&
      !/(\.gen|fixtures)\.ts$/.test(name)
    ) {
      out.push(path);
    }
  }
  return out;
}

/**
 * Drop HTML comments with a plain scan (no regex): a comment runs from
 * `<!--` to the first `-->` or `--!>`, or to the end of the file.
 */
export function stripHtmlComments(source) {
  let out = '';
  let i = 0;
  for (;;) {
    const open = source.indexOf('<!--', i);
    if (open === -1) return out + source.slice(i);
    out += source.slice(i, open);
    const ends = ['-->', '--!>']
      .map((end) => [source.indexOf(end, open + 4), end.length])
      .filter(([at]) => at !== -1);
    if (ends.length === 0) return out;
    const [at, len] = ends.reduce((a, b) => (b[0] < a[0] ? b : a));
    i = at + len;
  }
}

function stripCode(source) {
  return source.replace(/\/\*[\s\S]*?\*\//g, '').replace(/(^|[^:'"`\\])\/\/.*$/gm, '$1');
}

const STRING_RE = /'(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*"|`(?:\\.|[^`\\])*`/g;

/** The text a trader can see: template text, or string literals outside comments. */
export function visibleText(source, isHtml) {
  if (isHtml) return stripHtmlComments(source);
  return (stripCode(source).match(STRING_RE) ?? []).join('\n');
}

/** Attributes whose static value is shown to people. */
const SHOWN_ATTRS =
  /\s(aria-label|title|placeholder|alt|label|hint|message|heading|description|subtitle|confirmLabel|emptyTitle|emptyText|emptyMessage|detail)\s*=\s*"([^"]*)"/g;

/** The words a person reads in a template: text between tags and shown attributes. */
export function templateProse(html) {
  let s = stripHtmlComments(html);
  s = s.replace(/\{\{[\s\S]*?\}\}/g, ' ');
  // Control flow headers: @if (...) {, @for (...), @let x = ...;, @case (...)
  s = s.replace(/@(if|else if|for|switch|case|defer|let)\b[^{;\n]*[{;]?/g, ' ');
  const shown = [];
  s = s.replace(/<[^>]*>/g, (tag) => {
    for (const m of tag.matchAll(SHOWN_ATTRS)) shown.push(m[2]);
    return ' ';
  });
  return `${s}\n${shown.join('\n')}`;
}

/** Drop what is code, not words: paths, dotted names, snake and kebab ids, placeholders. */
function scrub(text) {
  return text
    .replace(/\$\{[^}]*\}/g, ' ')
    .replace(/[\w.-]*\/[\w/{}:.?=&-]*/g, ' ')
    .replace(/\b\w+[._-]\w[\w.-]*/g, ' ');
}

/** Prose in a .ts file: inline templates as HTML, literals with a space, capitalised labels. */
export function tsProse(source) {
  const code = stripCode(source)
    .replace(/styles\s*:\s*`(?:\\.|[^`\\])*`/g, ' ')
    .replace(/styles\s*:\s*\[[\s\S]*?\]\s*,/g, ' ');
  const out = [];
  for (const lit of code.match(STRING_RE) ?? []) {
    const body = lit.slice(1, -1);
    if (lit[0] === '`' && /<[a-z][\w-]*[\s>]/i.test(body)) out.push(templateProse(body));
    else if (/\s/.test(body.trim()) && /[a-z]{3}/i.test(body)) out.push(body);
    // A capitalised single word is a label ('Shadow'); lowercase ones are keys.
    else if (/^[A-Z][a-z]+$/.test(body)) out.push(body);
  }
  return out.join('\n');
}

/**
 * Every text people read in one file: the words between tags, the shown
 * attributes, and the text marked for Greek (`t('...')`, `'...' | t`).
 */
function prose(file, source) {
  const own = file.endsWith('.html') ? templateProse(source) : tsProse(source);
  return `${own}\n${markedTexts(source).join('\n')}`;
}

const allowedIn = (file) => ALLOW[file.split(sep).join('/')] ?? [];

/** System words and a wrong "live" in one text, as `rule: "word" (say "...")`. */
function wordsIn(source, allowed = []) {
  // "Also called a tick." names the old word on purpose, so people can find it.
  const text = source.replace(/\bAlso called [^.]*\./g, ' ');
  const found = [];
  const words = scrub(text);
  for (const rule of WORD_RULES) {
    if (allowed.includes(rule.id)) continue;
    const m = rule.re.exec(words);
    if (m) found.push(`${rule.id}: "${m[0]}" (say "${rule.say}")`);
  }
  const live = allowed.includes('live') ? null : wrongLive(text);
  if (live) found.push(`live: "${live}" ("live" only means real money at a broker)`);
  return found;
}

export function wordProblems(file, source) {
  return wordsIn(prose(file, source), allowedIn(file));
}

/** An id typed into a text: pf_default, tk_..., or a run of hex with a digit and a letter. */
const TYPED_ID =
  /(?<![\w.])(?:sub|pf|tk|tok|usr|rec|job)_(?!id\b)\w+|\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{8,}\b/;
/** A field that holds an id, printed as it is. */
const ID_FIELD = /\.(?:id|\w+_id)\b(?!\s*(?:\?(?!\?)|[!=]==?))/;

/** The first internal id a template prints, or null. */
function printedId(html) {
  // Closed until asked for, and labelled for support: the one place for an id.
  const open = stripHtmlComments(html).replace(/<details\b[\s\S]*?<\/details>/g, ' ');
  for (const [, expr] of open.matchAll(/\{\{([\s\S]*?)\}\}/g)) {
    // "Halt #7": halts are numbered 1, 2, 3 and people quote the number.
    if (expr.includes('#{id}')) continue;
    let shown = expr.replace(/'(?:[^'\\]|\\.)*'/g, "''");
    // `name(x.id)` and `names()[x.id]` print a name, `a === x.id` prints neither.
    for (let before = ''; before !== shown;) {
      before = shown;
      shown = shown
        .replace(/[\w.]+\([^()]*\)|\[[^[\]]*\]/g, 'x')
        .replace(/[!=]==?\s*[\w.]+/g, ' ? ');
    }
    if (ID_FIELD.test(shown)) return expr.trim().replace(/\s+/g, ' ').slice(0, 60);
  }
  return null;
}

/** Counts that stay plural: limits and shares of a total, never one thing. */
const COUNTED =
  /(?<!\b(?:of|least|most|first|[Ll]ast|latest|[Ee]very|[Aa]ll|only|than|to|these) )\{(?:n|count|total)\} (?:[a-z-]+ ){0,1}?(?!of |(?:is|was|has|does|needs|this|its|as|bps|pts|chars|less|earnings|robustness|news|series)\b)([a-z]{2,}s)\b/;

const singular = (word) =>
  /ies$/.test(word)
    ? word.replace(/ies$/, 'y')
    : /(ch|sh|x|ss)es$/.test(word)
      ? word.replace(/es$/, '')
      : word.replace(/s$/, '');

/** Counted plurals whose file has no text for one of them. */
function pluralProblems(texts) {
  const found = [];
  for (const text of texts) {
    const lazy = /\w\(s\)/.exec(text);
    if (lazy) {
      found.push(`plural: "${text.slice(0, 60)}" (write one text for 1 and one for many)`);
      continue;
    }
    const m = COUNTED.exec(text);
    if (!m || ALWAYS_MANY.has(text)) continue;
    const one = new RegExp(
      `(?:\\b1|\\b[Oo]ne|\\b[Aa]n?|\\{\\w+\\}) (?:[\\w-]+ )?${singular(m[1])}\\b`,
      'i',
    );
    if (!texts.some((t) => one.test(t)))
      found.push(`plural: "${text.slice(0, 60)}" (no text here for 1 ${singular(m[1])})`);
  }
  return found;
}

/** A text of two words or more that capitalises each of them, names aside. */
function titleCase(text) {
  return text.split(/[.:;?!]\s+/).some((part) => {
    const own = part
      .split(/\s+/)
      .map((w) => w.replace(/[.,?!]$/, ''))
      .filter((w) => /^[A-Za-z][a-z]+$/.test(w) && !NAMES.has(w) && !SMALL.has(w));
    return own.length > 1 && own.every((w) => /^[A-Z]/.test(w));
  });
}

/** Everything wrong with the words of one source file, as `rule: "..."`. */
export function copyProblems(file, source) {
  const isHtml = file.endsWith('.html');
  const allowed = allowedIn(file);
  const marked = markedTexts(source);
  const text = prose(file, source);
  const found = wordsIn(text, allowed);

  const typed = TYPED_ID.exec(text);
  const printed = printedId(
    isHtml ? source : (source.match(/template\s*:\s*`(?:\\.|[^`\\])*`/g) ?? []).join('\n'),
  );
  if (!allowed.includes('id')) {
    if (typed) found.push(`id: "${typed[0]}" (say its name)`);
    if (printed) found.push(`id: "{{ ${printed} }}" (print its name)`);
  }
  const dash = /[^\n]{0,30}(?:—|&mdash;)/.exec(text);
  if (dash) found.push(`dash: "${dash[0].trim()}" (use a comma, a colon or two sentences)`);
  found.push(...newcomerProblems(file, source));
  found.push(...pluralProblems(marked));
  for (const t of marked) if (titleCase(t)) found.push(`case: "${t.slice(0, 60)}" (sentence case)`);
  return found;
}

/** The names and descriptions a phone shows for the installed app. */
export function manifestProblems(json) {
  const texts = [];
  const read = (node) => {
    if (Array.isArray(node)) node.forEach(read);
    else if (node && typeof node === 'object')
      for (const [key, value] of Object.entries(node))
        if (typeof value === 'string' && /^(name|short_name|description|label)$/.test(key))
          texts.push(value);
        else read(value);
  };
  read(JSON.parse(json));
  const text = texts.join('\n');
  return [...wordsIn(text), ...(/—/.test(text) ? ['dash: in the app manifest'] : [])];
}

/** The catalogue's English: the marked text again, plus what the server sends. */
export function catalogueProblems(json) {
  const found = [];
  for (const key of Object.keys(JSON.parse(json))) {
    for (const p of wordsIn(key))
      found.push(p.replace(/^(\w[\w-]*): /, `$1: in "${key.slice(0, 50)}": `));
    if (/—/.test(key)) found.push(`dash: "${key.slice(0, 60)}"`);
    if (TYPED_ID.test(key)) found.push(`id: "${key.slice(0, 60)}"`);
  }
  return found;
}

function main(args) {
  const scopes = args.length ? args.map((a) => a.split(/[\\/]/).join(sep)) : null;
  const files = walk(ROOT).filter((f) => !scopes || scopes.some((s) => f.startsWith(s)));
  const problems = [];
  for (const file of files) {
    const source = readFileSync(file, 'utf8');
    const text = visibleText(source, file.endsWith('.html'));
    const allowed = allowedIn(file);
    for (const rule of RULES) {
      if (allowed.includes(rule.id)) continue;
      const m = rule.re.exec(text);
      if (m) problems.push(`${relative('.', file)}: ${rule.id}: "${m[0]}"`);
    }
    for (const p of copyProblems(file, source)) problems.push(`${relative('.', file)}: ${p}`);
  }
  if (!scopes) {
    for (const p of manifestProblems(readFileSync(MANIFEST, 'utf8')))
      problems.push(`${MANIFEST}: ${p}`);
    for (const p of copyProblems(PAGE, readFileSync(PAGE, 'utf8'))) problems.push(`${PAGE}: ${p}`);
    for (const p of catalogueProblems(readFileSync(CATALOGUE, 'utf8')))
      problems.push(`${CATALOGUE}: ${p}`);
  }
  if (problems.length) {
    console.error('Copy must follow docs/design/vocabulary.md and the copy rules (docs/ui.md):');
    for (const p of problems) console.error(`  ${p}`);
    process.exit(1);
  }
  console.log('Copy check passed: trader words, "live" for real money only, no ids, plain style.');
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main(process.argv.slice(2));
}
