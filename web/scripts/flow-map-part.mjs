// The Studio map as its own part of the build (REQ-FLOW-SPEED-5). Run after
// `ng build` by `npm run build`, before preload-routes.mjs removes the stats.
//
// The build names lazy chunks by hash only, so an Angular bundle budget
// cannot name the map. This finds the map by its source files in the build's
// stats instead and checks that:
//
// - its code sits in chunks of its own, which nothing loads statically, so it
//   adds nothing to the first download and comes only when a flow opens on
//   the map,
// - those chunks stay under the budget, gzipped.
//
// Then it moves those chunks out of the service worker's prefetch group into
// a lazy one in ngsw.json, so a visit that never opens the map never fetches
// it. Their hashes stay as they are.
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { gzipSync } from 'node:zlib';

const DIST = 'dist';
const STATS = join(DIST, 'browser-stats.json');
const NGSW = join(DIST, 'ngsw.json');
/** The map's own folder. Every file in it belongs to the part. */
export const MAP_DIR = 'src/app/pages/studio/flow/map/';
/** 150 kB gzipped at most (REQ-FLOW-SPEED-5). */
export const BUDGET = 150 * 1024;

const base = (path) => path.split('/').pop();

/**
 * The map's chunks and what is wrong with them. `stats` is esbuild's
 * metafile, as the Angular build writes it.
 */
export function mapPart(stats) {
  const outputs = Object.entries(stats.outputs ?? {}).filter(([file]) => file.endsWith('.js'));
  const statics = new Map();
  for (const [file, out] of outputs) {
    statics.set(
      base(file),
      (out.imports ?? []).filter((i) => i.kind === 'import-statement').map((i) => base(i.path)),
    );
  }
  const main = [...statics.keys()].find((n) => n.startsWith('main-'));
  const initial = new Set();
  const walk = (name) => {
    if (!name || initial.has(name)) return;
    initial.add(name);
    for (const dep of statics.get(name) ?? []) walk(dep);
  };
  walk(main);

  const chunks = outputs
    .filter(([, out]) => Object.keys(out.inputs ?? {}).some((i) => i.includes(MAP_DIR)))
    .map(([file]) => base(file));
  const problems = [];
  if (!chunks.length) problems.push(`no chunk holds ${MAP_DIR}: the map is missing from the build`);
  for (const name of chunks) {
    if (initial.has(name)) problems.push(`${name} holds map code and is in the first download`);
    const loaders = [...statics].filter(([, deps]) => deps.includes(name)).map(([n]) => n);
    const outside = loaders.filter((n) => !chunks.includes(n));
    if (outside.length) {
      problems.push(
        `${name} holds map code and ${outside.join(', ')} load it before the map opens`,
      );
    }
  }
  return { chunks, problems };
}

/** The bytes of the map's chunks, gzipped. */
export function gzippedSize(chunks, read = (name) => readFileSync(join(DIST, name))) {
  return chunks.reduce((sum, name) => sum + gzipSync(read(name), { level: 9 }).length, 0);
}

/**
 * ngsw.json with the map's chunks moved from every prefetch group into the
 * first lazy group, so the service worker fetches them only when asked.
 */
export function deferInServiceWorker(ngsw, chunks) {
  const urls = new Set(chunks.map((n) => `/${n}`));
  const groups = ngsw.assetGroups ?? [];
  const lazy = groups.find((g) => g.installMode === 'lazy');
  if (!lazy) throw new Error('ngsw.json has no lazy asset group to move the map into');
  let moved = 0;
  for (const group of groups) {
    if (group.installMode !== 'prefetch') continue;
    const keep = group.urls.filter((u) => !urls.has(u));
    moved += group.urls.length - keep.length;
    group.urls = keep;
  }
  for (const url of urls) if (!lazy.urls.includes(url)) lazy.urls.push(url);
  return { ngsw, moved };
}

function main() {
  const stats = JSON.parse(readFileSync(STATS, 'utf8'));
  const { chunks, problems } = mapPart(stats);
  const size = chunks.length ? gzippedSize(chunks) : 0;
  if (size > BUDGET) {
    problems.push(
      `the map is ${(size / 1024).toFixed(1)} kB gzipped, over its ${BUDGET / 1024} kB budget`,
    );
  }
  if (problems.length) {
    for (const p of problems) console.error(`flow-map-part: ${p}`);
    process.exit(1);
  }
  let note = '';
  try {
    const { ngsw, moved } = deferInServiceWorker(JSON.parse(readFileSync(NGSW, 'utf8')), chunks);
    writeFileSync(NGSW, JSON.stringify(ngsw, null, 2));
    note = `, ${moved} moved out of the service worker prefetch`;
  } catch (err) {
    if (err?.code !== 'ENOENT') throw err;
  }
  console.log(
    `flow-map-part: the map is ${chunks.join(', ')}, ${(size / 1024).toFixed(1)} kB gzipped${note}`,
  );
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main();
