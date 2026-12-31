// Spec for the Brotli copies of the build. Run by `npm run lint`.
import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { brotliDecompressSync } from 'node:zlib';

import { MIN_BYTES, PACKED, packFolder } from './pack-brotli.mjs';

function folder(files) {
  const dir = mkdtempSync(join(tmpdir(), 'pack-brotli-'));
  for (const [name, body] of Object.entries(files)) {
    mkdirSync(join(dir, name, '..'), { recursive: true });
    writeFileSync(join(dir, name), body);
  }
  return dir;
}

test('packs each text file next to itself, in folders too, and nothing else', () => {
  const text = 'export const big = 1;\n'.repeat(400);
  const dir = folder({
    'main-AAAAAAAA.js': text,
    'media/note.txt': text,
    'tiny.js': '1',
    'fonts/a.woff2': text,
  });
  try {
    const total = packFolder(dir);
    assert.deepEqual(
      readdirSync(dir, { recursive: true })
        .filter((f) => f.endsWith('.br'))
        .map((f) => f.replaceAll('\\', '/'))
        .sort(),
      ['main-AAAAAAAA.js.br', 'media/note.txt.br'],
    );
    assert.equal(total.files, 2);
    const packed = readFileSync(join(dir, 'main-AAAAAAAA.js.br'));
    assert.equal(brotliDecompressSync(packed).toString(), text);
    // A second run drops an old copy whose file is gone.
    rmSync(join(dir, 'main-AAAAAAAA.js'));
    packFolder(dir);
    assert.ok(!readdirSync(dir).includes('main-AAAAAAAA.js.br'));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('packs the same files the server looks for (api/static.py)', () => {
  const server = readFileSync('../src/stonks/api/static.py', 'utf8');
  const list = /COMPRESSIBLE = frozenset\(\{([^}]*)\}\)/.exec(server)[1];
  assert.deepEqual([...PACKED].sort(), [...list.matchAll(/"([^"]+)"/g)].map((m) => m[1]).sort());
  assert.equal(Number(/MIN_GZIP_BYTES = (\d+)/.exec(server)[1]), MIN_BYTES);
});
