// Fails when a page reads a portfolio's figures without following the
// portfolio picker (REQ-UX-SHELL-14). An api service method that adds
// `this.ctx.query()` reads the picked portfolio, so every `resource()` that
// calls one must name the picked portfolio in its params: a switch then
// clears its figures at once and reads them again, together with the rail
// and the mode stamp. Run by `npm run lint`.
//
//   node scripts/check-portfolio-scope.mjs
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative, sep } from 'node:path';
import { pathToFileURL } from 'node:url';

const API = 'src/app/api';
const ROOTS = ['src/app/pages', 'src/app/shared', 'src/app/shell'];

/** The index after the bracket that closes the one at `open`. Skips strings and comments. */
export function closing(source, open) {
  const pairs = { '(': ')', '{': '}', '[': ']' };
  const stack = [];
  for (let i = open; i < source.length; i++) {
    const c = source[i];
    if (c === "'" || c === '"' || c === '`') {
      for (i++; i < source.length && source[i] !== c; i++) if (source[i] === '\\') i++;
    } else if (c === '/' && source[i + 1] === '/') {
      i = source.indexOf('\n', i);
      if (i < 0) return source.length;
    } else if (c === '/' && source[i + 1] === '*') {
      i = source.indexOf('*/', i) + 1;
      if (i <= 0) return source.length;
    } else if (pairs[c]) {
      stack.push(pairs[c]);
    } else if (c === stack.at(-1)) {
      stack.pop();
      if (!stack.length) return i + 1;
    }
  }
  return source.length;
}

/** `{ ClassName: Set(method) }` of the methods in one file that read the picked portfolio. */
export function scopedMethods(source) {
  const out = {};
  for (const cls of source.matchAll(/export class (\w+)[^{]*\{/g)) {
    const start = cls.index + cls[0].length - 1;
    const body = source.slice(start, closing(source, start));
    const methods = new Set();
    for (const m of body.matchAll(/\n {2}(?:async )?(\w+)\(/g)) {
      const args = closing(body, m.index + m[0].length - 1);
      const brace = body.indexOf('{\n', args);
      if (brace < 0) continue;
      if (body.slice(brace, closing(body, brace)).includes('this.ctx.query()')) methods.add(m[1]);
    }
    if (methods.size) out[cls[1]] = methods;
  }
  return out;
}

/** Names the picked portfolio: `selectedId()`, `portfolioId()`, `ctx.query()` or a `portfolio:` param. */
const FOLLOWS = /\bselectedId\(|\bportfolioId\b|[cC]tx\.query\(|\bportfolio\s*:/;

/** Signals of the class that follow the picker, so a param may read them instead. */
function followers(source) {
  const names = [];
  for (const m of source.matchAll(/(\w+) = (?:computed|linkedSignal)(?:<[^(]*>)?\(/g)) {
    const open = m.index + m[0].length - 1;
    if (FOLLOWS.test(source.slice(open, closing(source, open)))) names.push(m[1]);
  }
  return names;
}

/** The `resource()` blocks of one file that read the picked portfolio but do not follow it. */
export function unscopedResources(source, scoped) {
  const found = [];
  const fields = [...source.matchAll(/(\w+) = inject\((\w+)\)/g)].filter((m) => scoped[m[2]]);
  if (!fields.length) return found;
  const via = followers(source);
  const follows = (block) =>
    FOLLOWS.test(block) || via.some((name) => new RegExp(`this\\.${name}\\(`).test(block));
  for (const r of source.matchAll(/(\w+)(?::[^=\n]+)? = resource(?:<[^(]*>)?\(/g)) {
    const open = r.index + r[0].length - 1;
    const block = source.slice(open, closing(source, open));
    for (const [, field, cls] of fields) {
      for (const call of block.matchAll(new RegExp(`this\\.${field}\\.(\\w+)\\(`, 'g'))) {
        if (!scoped[cls].has(call[1]) || follows(block)) continue;
        found.push({
          line: source.slice(0, r.index).split('\n').length,
          name: r[1],
          call: `${cls}.${call[1]}`,
        });
      }
    }
  }
  return found;
}

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) {
      if (name !== 'generated') walk(path, out);
    } else if (name.endsWith('.ts') && !/\.(spec|fixtures)\.ts$/.test(name)) out.push(path);
  }
  return out;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const scoped = Object.assign(
    {},
    ...walk(API).map((path) => scopedMethods(readFileSync(path, 'utf8'))),
  );
  let bad = 0;
  for (const path of ROOTS.flatMap((root) => walk(root))) {
    for (const hit of unscopedResources(readFileSync(path, 'utf8'), scoped)) {
      bad += 1;
      console.error(
        `${relative('.', path).split(sep).join('/')}:${hit.line} ${hit.name} calls ${hit.call}, ` +
          'which reads the picked portfolio: name PortfolioContextService.selectedId() in its params.',
      );
    }
  }
  if (bad) process.exit(1);
  console.log(`Portfolio scope: ${Object.keys(scoped).length} services, every read follows the picker.`);
}
