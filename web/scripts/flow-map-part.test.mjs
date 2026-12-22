// Spec for the map's own part of the build (REQ-FLOW-SPEED-5). Run by `npm run lint`.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { BUDGET, deferInServiceWorker, gzippedSize, mapPart } from './flow-map-part.mjs';

const MAP = 'src/app/pages/studio/flow/map/flow-map.ts';

/** A small build: main, the studio page that imports the map lazily, and the map. */
function stats({ mapIn = 'chunk-MAP.js', studioImportsMap = false } = {}) {
  const out = (inputs, imports = [], entryPoint) => ({
    inputs: Object.fromEntries(inputs.map((i) => [i, { bytesInOutput: 1 }])),
    imports,
    ...(entryPoint ? { entryPoint } : {}),
  });
  const outputs = {
    'dist/main-AAA.js': out(
      ['src/main.ts'],
      [{ path: 'dist/chunk-SHARED.js', kind: 'import-statement' }],
    ),
    'dist/chunk-SHARED.js': out(['src/app/shared/ui/sheet.ts']),
    'dist/chunk-STUDIO.js': out(
      ['src/app/pages/studio/draft.page.ts'],
      [
        { path: 'dist/chunk-SHARED.js', kind: 'import-statement' },
        {
          path: `dist/${mapIn}`,
          kind: studioImportsMap ? 'import-statement' : 'dynamic-import',
        },
      ],
      'src/app/pages/studio/draft.page.ts',
    ),
  };
  if (mapIn === 'main-AAA.js') {
    outputs['dist/main-AAA.js'].inputs[MAP] = { bytesInOutput: 1 };
  } else {
    outputs[`dist/${mapIn}`] = out([MAP, 'src/app/pages/studio/flow/map/layout.ts'], [], MAP);
  }
  return { outputs };
}

test('finds the map as a chunk of its own, loaded only when it opens', () => {
  const { chunks, problems } = mapPart(stats());
  assert.deepEqual(chunks, ['chunk-MAP.js']);
  assert.deepEqual(problems, []);
});

test('fails when the map is in the first download', () => {
  const { problems } = mapPart(stats({ mapIn: 'main-AAA.js' }));
  assert.match(problems.join('\n'), /main-AAA\.js holds map code and is in the first download/);
});

test('fails when a page loads the map before it opens', () => {
  const { problems } = mapPart(stats({ studioImportsMap: true }));
  assert.match(problems.join('\n'), /chunk-STUDIO\.js load it before the map opens/);
});

test('fails when no chunk holds the map', () => {
  const { problems } = mapPart({ outputs: { 'dist/main-AAA.js': { inputs: {}, imports: [] } } });
  assert.match(problems.join('\n'), /the map is missing/);
});

test('measures the map gzipped against a 150 kB budget', () => {
  assert.equal(BUDGET, 150 * 1024);
  const small = gzippedSize(['a.js'], () => Buffer.from('x'.repeat(10000)));
  assert.ok(small < 200, `${small}`);
});

test('moves the map out of the service worker prefetch into a lazy group', () => {
  const ngsw = {
    assetGroups: [
      { name: 'app-shell', installMode: 'prefetch', urls: ['/main-AAA.js', '/chunk-MAP.js'] },
      { name: 'static', installMode: 'lazy', urls: ['/favicon.svg'] },
    ],
    hashTable: { '/chunk-MAP.js': 'abc' },
  };
  const { ngsw: next, moved } = deferInServiceWorker(ngsw, ['chunk-MAP.js']);
  assert.equal(moved, 1);
  assert.deepEqual(next.assetGroups[0].urls, ['/main-AAA.js']);
  assert.deepEqual(next.assetGroups[1].urls, ['/favicon.svg', '/chunk-MAP.js']);
  assert.equal(next.hashTable['/chunk-MAP.js'], 'abc');
});
