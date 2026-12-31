// What the service worker downloads on install (performance plan row 7).
// Run after `ng build` by `npm run build`, while the build stats still exist.
//
// ngsw-config.json can only match files by name, and the build names every
// lazy chunk `chunk-<hash>.js`, so the config alone puts every page of the
// console into the install download. This keeps in the prefetch group only
// what the shell needs to start: index.html, the favicon, the manifest, the
// styles, and main.js with the chunks it loads statically (found in the
// build stats), so the console still starts offline. Every other file in a
// prefetch group moves to the first lazy group: the service worker caches a
// page's chunks when someone opens that page, and a deploy refetches only
// those.
//
// It fails the build when the prefetch is over its budget, gzipped.
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { gzipSync } from 'node:zlib';

const DIST = 'dist';
const STATS = join(DIST, 'browser-stats.json');
const NGSW = join(DIST, 'ngsw.json');
/** Just above what the console needs today, so a page that slips into the
 * first download fails the build. Raise it only for something the shell needs. */
export const BUDGET = 230 * 1024;
/** Shell files kept by name. */
const SHELL = new Set(['/index.html', '/favicon.svg', '/manifest.webmanifest']);

const base = (path) => path.split('/').pop();

/**
 * The scripts the shell loads before any page: the entry points (main and
 * polyfills) and every chunk they import statically. `stats` is esbuild's
 * metafile, as the Angular build writes it.
 */
export function startupScripts(stats) {
  const statics = new Map();
  const entries = [];
  for (const [file, out] of Object.entries(stats.outputs ?? {})) {
    if (!file.endsWith('.js')) continue;
    const name = base(file);
    statics.set(
      name,
      (out.imports ?? []).filter((i) => i.kind === 'import-statement').map((i) => base(i.path)),
    );
    if (/^(main|polyfills)-/.test(name)) entries.push(name);
  }
  if (!entries.some((n) => n.startsWith('main-'))) {
    throw new Error('the build stats have no main entry point');
  }
  const found = new Set();
  const walk = (name) => {
    if (found.has(name)) return;
    found.add(name);
    for (const dep of statics.get(name) ?? []) walk(dep);
  };
  for (const name of entries) walk(name);
  return found;
}

/** Whether a URL in ngsw.json belongs in the install download. */
export function inShell(url, scripts) {
  if (SHELL.has(url)) return true;
  const name = url.slice(1);
  if (url.endsWith('.css')) return name.startsWith('styles');
  return scripts.has(name);
}

/**
 * ngsw.json with every file the shell does not need moved from the prefetch
 * groups into the first lazy group. Hashes stay as they are.
 */
export function shellOnlyPrefetch(ngsw, scripts) {
  const groups = ngsw.assetGroups ?? [];
  const lazy = groups.find((g) => g.installMode === 'lazy');
  if (!lazy) throw new Error('ngsw.json has no lazy asset group to move chunks into');
  const moved = [];
  for (const group of groups) {
    if (group.installMode !== 'prefetch') continue;
    const keep = [];
    for (const url of group.urls) (inShell(url, scripts) ? keep : moved).push(url);
    group.urls = keep;
  }
  for (const url of moved) if (!lazy.urls.includes(url)) lazy.urls.push(url);
  return { ngsw, moved };
}

/** The URLs of the prefetch groups. */
export function prefetchUrls(ngsw) {
  return (ngsw.assetGroups ?? [])
    .filter((g) => g.installMode === 'prefetch')
    .flatMap((g) => g.urls);
}

/** Bytes of these URLs gzipped, read from the build output. */
export function gzippedSize(urls, read = (url) => readFileSync(join(DIST, url.slice(1)))) {
  return urls.reduce((sum, url) => sum + gzipSync(read(url), { level: 9 }).length, 0);
}

function main() {
  const ngsw = JSON.parse(readFileSync(NGSW, 'utf8'));
  const before = prefetchUrls(ngsw);
  const beforeSize = gzippedSize(before);
  const scripts = startupScripts(JSON.parse(readFileSync(STATS, 'utf8')));
  const { moved } = shellOnlyPrefetch(ngsw, scripts);
  const after = prefetchUrls(ngsw);
  const size = gzippedSize(after);
  writeFileSync(NGSW, JSON.stringify(ngsw, null, 2));
  const kb = (n) => `${(n / 1024).toFixed(1)} kB`;
  console.log(
    `sw-prefetch: ${after.length} files, ${kb(size)} gzipped on install ` +
      `(was ${before.length} files, ${kb(beforeSize)}), ${moved.length} moved to lazy`,
  );
  if (size > BUDGET) {
    console.error(
      `sw-prefetch: the install download is ${kb(size)}, over its ${kb(BUDGET)} budget`,
    );
    process.exit(1);
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main();
