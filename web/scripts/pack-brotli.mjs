// A Brotli copy (`main-<hash>.js.br`) next to every text file of the build.
// Run last by `npm run build`, after every script that writes into dist/.
//
// `stonks serve` sends the copy to a browser that takes Brotli
// (src/stonks/api/static.py), so nobody waits for the slow top level while a
// page loads. A small file stays as it is, and so does one Brotli does not
// make smaller.
import { readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { extname, join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { brotliCompressSync, constants } from 'node:zlib';

const DIST = 'dist';
/** The same as COMPRESSIBLE and MIN_GZIP_BYTES in src/stonks/api/static.py. */
export const PACKED = new Set([
  '.js',
  '.css',
  '.html',
  '.json',
  '.svg',
  '.webmanifest',
  '.txt',
  '.map',
]);
export const MIN_BYTES = 1024;

/** The bytes at Brotli's top level. */
export function brotli(bytes) {
  return brotliCompressSync(bytes, {
    params: {
      [constants.BROTLI_PARAM_QUALITY]: constants.BROTLI_MAX_QUALITY,
      [constants.BROTLI_PARAM_MODE]: constants.BROTLI_MODE_TEXT,
      [constants.BROTLI_PARAM_SIZE_HINT]: bytes.length,
    },
  });
}

/** Packs every text file under `dir`; copies of an earlier run go first. */
export function packFolder(dir) {
  const files = readdirSync(dir, { recursive: true, withFileTypes: true })
    .filter((f) => f.isFile())
    .map((f) => join(f.parentPath, f.name));
  for (const old of files.filter((f) => f.endsWith('.br'))) rmSync(old);
  const total = { files: 0, raw: 0, packed: 0 };
  for (const file of files) {
    if (!PACKED.has(extname(file))) continue;
    const raw = readFileSync(file);
    if (raw.length < MIN_BYTES) continue;
    const packed = brotli(raw);
    if (packed.length >= raw.length) continue;
    writeFileSync(`${file}.br`, packed);
    total.files++;
    total.raw += raw.length;
    total.packed += packed.length;
  }
  return total;
}

function main() {
  const { files, raw, packed } = packFolder(DIST);
  const kb = (n) => `${(n / 1000).toFixed(0)} kB`;
  console.log(`pack-brotli: ${files} files, ${kb(raw)} packed to ${kb(packed)}`);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main();
