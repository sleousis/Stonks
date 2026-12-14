// A page with two or more sections guards each one with *appSection, so an
// error in one never blanks the others (REQ-UX-RESIL-3,
// src/app/shared/ui/guarded-section.ts). Part of `npm run lint`.
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const ROOT = 'src/app/pages';
/** Public and static: it reads nothing that can break a section. */
const SKIP = /[\\/]landing[\\/]/;
const TAG = /<(\/?)section\b((?:[^>"]|"[^"]*")*)>/g;

/** The lines of outer sections without a guard, when the page has two or more. */
export function unguarded(source) {
  const text = source.replace(/<!--[\s\S]*?-->/g, (c) => c.replace(/[^\n]/g, ' '));
  let depth = 0;
  let outer = 0;
  const bare = [];
  for (const m of text.matchAll(TAG)) {
    if (m[1]) {
      depth -= 1;
      continue;
    }
    if (depth === 0) {
      outer += 1;
      if (!/\*appSection\b/.test(m[2])) bare.push(text.slice(0, m.index).split('\n').length);
    }
    depth += 1;
  }
  return outer > 1 ? bare : [];
}

function main() {
  const files = readdirSync(ROOT, { recursive: true, encoding: 'utf8' })
    .filter((f) => f.endsWith('.html') || f.endsWith('.page.ts'))
    .map((f) => join(ROOT, f))
    .filter((f) => !SKIP.test(f));
  const found = files.flatMap((f) =>
    unguarded(readFileSync(f, 'utf8')).map((line) => `${f}:${line}`),
  );
  if (found.length) {
    console.error(`${found.join('\n')}\n\nAdd *appSection to each of these sections.`);
    process.exit(1);
  }
  console.log(`Guarded sections: ${files.length} page templates, each section on its own.`);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main();
