import assert from 'node:assert/strict';
import test from 'node:test';

import {
  BUDGET,
  gzippedSize,
  inShell,
  prefetchUrls,
  shellOnlyPrefetch,
  startupScripts,
} from './sw-prefetch.mjs';

const out = (imports = []) => ({ imports, inputs: {} });
const stat = (path) => ({ path: `dist/${path}`, kind: 'import-statement' });
const dyn = (path) => ({ path: `dist/${path}`, kind: 'dynamic-import' });

function stats() {
  return {
    outputs: {
      'dist/main-AAA.js': out([stat('chunk-CORE.js'), dyn('chunk-PAGE.js')]),
      'dist/polyfills-BBB.js': out(),
      'dist/chunk-CORE.js': out([stat('chunk-DEEP.js')]),
      'dist/chunk-DEEP.js': out(),
      'dist/chunk-PAGE.js': out([stat('chunk-CORE.js'), stat('chunk-PAGEDEP.js')]),
      'dist/chunk-PAGEDEP.js': out(),
      'dist/worker-CCC.js': out(),
      'dist/styles-DDD.css': out(),
    },
  };
}

test('finds main, polyfills and what they import statically', () => {
  const scripts = startupScripts(stats());
  assert.deepEqual([...scripts].sort(), [
    'chunk-CORE.js',
    'chunk-DEEP.js',
    'main-AAA.js',
    'polyfills-BBB.js',
  ]);
});

test('fails when the stats have no main', () => {
  assert.throws(() => startupScripts({ outputs: {} }), /no main entry point/);
});

test('keeps the shell files and nothing a page loads later', () => {
  const scripts = startupScripts(stats());
  for (const url of ['/index.html', '/favicon.svg', '/manifest.webmanifest', '/styles-DDD.css']) {
    assert.ok(inShell(url, scripts), url);
  }
  for (const url of ['/chunk-PAGE.js', '/chunk-PAGEDEP.js', '/worker-CCC.js', '/page-EEE.css']) {
    assert.ok(!inShell(url, scripts), url);
  }
});

test('moves page chunks from the prefetch group into the lazy group', () => {
  const ngsw = {
    assetGroups: [
      {
        name: 'app-shell',
        installMode: 'prefetch',
        urls: [
          '/chunk-CORE.js',
          '/chunk-DEEP.js',
          '/chunk-PAGE.js',
          '/chunk-PAGEDEP.js',
          '/favicon.svg',
          '/index.html',
          '/main-AAA.js',
          '/manifest.webmanifest',
          '/polyfills-BBB.js',
          '/styles-DDD.css',
        ],
      },
      { name: 'static', installMode: 'lazy', urls: ['/icons/a.png', '/chunk-PAGE.js'] },
    ],
    hashTable: { '/chunk-PAGE.js': 'abc' },
  };
  const { ngsw: next, moved } = shellOnlyPrefetch(ngsw, startupScripts(stats()));
  assert.deepEqual(moved, ['/chunk-PAGE.js', '/chunk-PAGEDEP.js']);
  assert.deepEqual(prefetchUrls(next), [
    '/chunk-CORE.js',
    '/chunk-DEEP.js',
    '/favicon.svg',
    '/index.html',
    '/main-AAA.js',
    '/manifest.webmanifest',
    '/polyfills-BBB.js',
    '/styles-DDD.css',
  ]);
  assert.deepEqual(next.assetGroups[1].urls, [
    '/icons/a.png',
    '/chunk-PAGE.js',
    '/chunk-PAGEDEP.js',
  ]);
  assert.equal(next.hashTable['/chunk-PAGE.js'], 'abc');
});

test('needs a lazy group to move chunks into', () => {
  const ngsw = { assetGroups: [{ installMode: 'prefetch', urls: ['/chunk-PAGE.js'] }] };
  assert.throws(() => shellOnlyPrefetch(ngsw, new Set()), /no lazy asset group/);
});

test('measures the install download gzipped against a 300 kB budget', () => {
  assert.equal(BUDGET, 300 * 1024);
  const small = gzippedSize(['/a.js'], () => Buffer.from('x'.repeat(10000)));
  assert.ok(small < 200, `${small}`);
});
