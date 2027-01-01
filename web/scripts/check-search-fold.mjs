// Fails when a search or filter compares text its own way (REQ-QUAL-I18N-10).
// Lower-casing alone misses "μερισμα" for "Μέρισμα", so every search box goes
// through `fold` or `foldedMatch` in src/app/core/i18n/fold.ts. It looks for:
//
// - text lower- or upper-cased and then searched for a value
//   (`name.toLowerCase().includes(q)`), and
// - a search value lower- or upper-cased by itself (`query.trim().toLowerCase()`), and
// - accents stripped anywhere but in fold.ts (`normalize('NFD')`).
//
// Run by `npm run lint`.
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative, sep } from 'node:path';
import { pathToFileURL } from 'node:url';

const ROOT = 'src/app';
const HOME = 'src/app/core/i18n/fold.ts';

const CASED = String.raw`\s*\.to(?:Locale)?(?:Lower|Upper)Case\([^)]*\)`;
const RULES = [
  // A quoted argument is a fixed word, not something typed.
  new RegExp(String.raw`${CASED}\s*\.(?:includes|indexOf)\(\s*[^\s'"\x60)]`, 'g'),
  new RegExp(
    String.raw`\b(?:q|query|search|needle|find|typed|terms?)(?:\(\))?(?:\s*\.trim\(\))?${CASED}`,
    'g',
  ),
  /\.normalize\(\s*['"]NFK?D['"]/g,
];

/** The lines of one source file that search text without folding it. */
export function unfolded(source) {
  const lines = new Set();
  for (const rule of RULES) {
    for (const m of source.matchAll(rule)) {
      const at = m.index + m[0].search(/\S/);
      lines.add(source.slice(0, at).split('\n').length);
    }
  }
  return [...lines].sort((a, b) => a - b);
}

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) {
      if (name !== 'generated') walk(path, out);
    } else if (/\.(ts|html)$/.test(name) && !name.endsWith('.spec.ts')) {
      out.push(path);
    }
  }
  return out;
}

function main() {
  const found = [];
  for (const file of walk(ROOT)) {
    const where = relative('.', file).split(sep).join('/');
    if (where === HOME) continue;
    for (const line of unfolded(readFileSync(file, 'utf8'))) found.push(`${where}:${line}`);
  }
  if (found.length) {
    console.error(found.join('\n'));
    console.error(
      `\n${found.length} search(es) miss accents. Use fold or foldedMatch from ${HOME} (REQ-QUAL-I18N-10).`,
    );
    process.exit(1);
  }
  console.log('check-search-fold: every search folds case and accents.');
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) main();
