// Every page opens with one header (REQ-UX-PAGE-1, DESIGN.md Layout): one H1,
// one standfirst and at most one primary action. This reads the page of each
// route (`loadComponent`), and fails when it has no <app-page-header>, when a
// header has no `description`, or when one state of it shows two primary
// buttons. Part of `npm run lint`. The standfirst is built from data where the
// page has some, which a reader checks, not this script.
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { dirname, join, sep } from 'node:path';
import { pathToFileURL } from 'node:url';

const ROOT = 'src/app';

/** Pages without the header, each with the reason. Keep this short. */
export const ALLOW = {
  'src/app/pages/assistant/assistant.page.ts': 'the chat fills the screen; its H1 is its own',
  'src/app/pages/landing/landing.page.ts': 'the public front page has its own opening',
  'src/app/pages/login/login.page.ts': 'the sign-in card: one H1, one lead, one button a step',
};

/** Views inside a page that has the header: a second one would be a second H1. */
export const VIEWS = {
  'src/app/pages/orders/orders.page.ts': [
    'src/app/pages/orders/fills.page.ts',
    'src/app/pages/orders/manual-ticket.page.ts',
    'src/app/pages/orders/orders-list.page.ts',
    'src/app/pages/orders/rebalance.page.ts',
    'src/app/pages/orders/tick-detail.page.ts',
    'src/app/pages/orders/ticks.page.ts',
    'src/app/pages/tickets/tickets.page.ts',
  ],
};
const IS_VIEW = new Set(Object.values(VIEWS).flat());
/** The card of the pages before sign-in (signup/public-sheet.ts) has the one H1 itself. */
const PUBLIC_CARD = /<app-public-sheet\b/;

const HEADER = /<app-page-header\b((?:[^>"]|"[^"]*")*)>/g;
const PRIMARY = /class="[^"]*\bbtn-primary\b[^"]*"/g;

/** The most primary buttons one state of a header shows: branches of one @if do not add up. */
export function primaries(html) {
  let total = 0;
  let i = 0;
  let text = '';
  let branches = null;
  const flush = () => {
    total += (text.match(PRIMARY) ?? []).length;
    text = '';
  };
  const closeBranches = () => {
    if (branches) total += Math.max(...branches);
    branches = null;
  };
  while (i < html.length) {
    const block = /^@(if|else if|else|for|switch|case|default|defer)\b[^{]*\{/.exec(html.slice(i));
    if (!block) {
      if (html[i].trim()) closeBranches();
      text += html[i];
      i += 1;
      continue;
    }
    flush();
    let depth = 1;
    let end = i + block[0].length;
    for (; end < html.length && depth; end += 1) {
      if (html.startsWith('{{', end) || html.startsWith('}}', end)) end += 1;
      else if (html[end] === '{') depth += 1;
      else if (html[end] === '}') depth -= 1;
    }
    const inner = primaries(html.slice(i + block[0].length, end - 1));
    if (!['else if', 'else', 'case', 'default'].includes(block[1])) closeBranches();
    branches = [...(branches ?? []), inner];
    i = end;
  }
  flush();
  closeBranches();
  return total;
}

/** What is wrong with the headers of one page template. */
export function headerProblems(source) {
  const html = source.replace(/<!--[\s\S]*?-->/g, ' ');
  const found = [];
  let headers = 0;
  for (const m of html.matchAll(HEADER)) {
    headers += 1;
    const line = source.slice(0, source.indexOf(m[0])).split('\n').length;
    if (!/(?:^|\s)\[?description\]?=/.test(m[1])) found.push(`line ${line}: no standfirst`);
    if (m[1].trimEnd().endsWith('/')) continue;
    const start = m.index + m[0].length;
    const count = primaries(html.slice(start, html.indexOf('</app-page-header>', start)));
    if (count > 1) found.push(`line ${line}: ${count} primary actions at once`);
  }
  if (!headers && !PUBLIC_CARD.test(html)) found.push('no <app-page-header>');
  return found;
}

/** The component file behind each `loadComponent` of the routes. */
function routedPages() {
  const pages = new Set();
  const routes = readdirSync(ROOT, { recursive: true, encoding: 'utf8' }).filter((f) =>
    f.endsWith('.routes.ts'),
  );
  for (const f of routes) {
    const file = join(ROOT, f);
    for (const m of readFileSync(file, 'utf8').matchAll(/import\('(\.[^']+)'\)/g)) {
      if (!m[1].endsWith('.routes')) pages.add(join(dirname(file), `${m[1]}.ts`));
    }
  }
  return [...pages].sort();
}

function template(file) {
  const source = readFileSync(file, 'utf8');
  const url = /templateUrl:\s*'([^']+)'/.exec(source);
  if (url) return readFileSync(join(dirname(file), url[1]), 'utf8');
  return /\btemplate:\s*`((?:\\.|[^`\\])*)`/.exec(source)?.[1] ?? '';
}

function main() {
  const pages = routedPages().filter((f) => existsSync(f));
  const found = pages.flatMap((f) => {
    const name = f.split(sep).join('/');
    if (ALLOW[name]) return [];
    const html = template(f);
    if (IS_VIEW.has(name)) {
      return html.includes('<app-page-header') ? [`${f}: a view with a second header`] : [];
    }
    return headerProblems(html).map((p) => `${f}: ${p}`);
  });
  if (found.length) {
    console.error(
      `${found.join('\n')}\n\nGive each page one header with a standfirst and one primary action at most (DESIGN.md, Layout).`,
    );
    process.exit(1);
  }
  console.log(`Page headers: ${pages.length} pages, each with one header.`);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main();
