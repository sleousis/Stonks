// Spec for the chat markdown bundle check (CHAT-PERF-11). Run by `npm run lint`.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { chatBundleReport } from './check-chat-bundle.mjs';

const md = (bytes) => ({
  'node_modules/marked/lib/marked.esm.js': { bytesInOutput: bytes },
  'src/app/shared/markdown/markdown-view.ts': { bytesInOutput: 100 },
});

function stats(outputs) {
  return { outputs };
}

test('measures the markdown in lazy chat chunks and finds no problem', () => {
  const report = chatBundleReport(
    stats({
      'dist/browser/main-A.js': {
        entryPoint: 'src/main.ts',
        imports: [
          { path: 'dist/browser/chunk-core.js', kind: 'import-statement' },
          { path: 'dist/browser/assistant-B.js', kind: 'dynamic-import' },
          { path: 'dist/browser/today-C.js', kind: 'dynamic-import' },
        ],
        inputs: { 'src/main.ts': { bytesInOutput: 10 } },
      },
      'dist/browser/chunk-core.js': { imports: [], inputs: {} },
      'dist/browser/assistant-B.js': {
        entryPoint: 'src/app/pages/assistant/assistant.routes.ts',
        imports: [{ path: 'dist/browser/chunk-md.js', kind: 'import-statement' }],
        inputs: {},
      },
      'dist/browser/chunk-md.js': { imports: [], inputs: md(40_000) },
      'dist/browser/today-C.js': {
        entryPoint: 'src/app/pages/today/today.page.ts',
        imports: [{ path: 'dist/browser/chunk-core.js', kind: 'import-statement' }],
        inputs: {},
      },
    }),
  );
  assert.deepEqual(report.problems, []);
  assert.equal(report.total, 40_100);
  assert.deepEqual(report.chunks, [{ chunk: 'chunk-md.js', bytes: 40_100 }]);
});

test('fails when the markdown loads at start', () => {
  const report = chatBundleReport(
    stats({
      'dist/browser/main-A.js': {
        entryPoint: 'src/main.ts',
        imports: [{ path: 'dist/browser/chunk-md.js', kind: 'import-statement' }],
        inputs: {},
      },
      'dist/browser/chunk-md.js': { imports: [], inputs: md(10) },
    }),
  );
  assert.equal(report.problems.length, 1);
  assert.match(report.problems[0], /chunk-md\.js .* loads at start/);
});

test('fails when another page pulls the markdown chunk in', () => {
  const report = chatBundleReport(
    stats({
      'dist/browser/main-A.js': { entryPoint: 'src/main.ts', imports: [], inputs: {} },
      'dist/browser/today-C.js': {
        entryPoint: 'src/app/pages/today/today.page.ts',
        imports: [{ path: 'dist/browser/chunk-md.js', kind: 'import-statement' }],
        inputs: {},
      },
      'dist/browser/chunk-md.js': {
        imports: [],
        inputs: { 'node_modules/highlight.js/lib/core.js': { bytesInOutput: 5 } },
      },
    }),
  );
  assert.deepEqual(report.problems, [
    "chunk-md.js holds the chat's markdown and loads with src/app/pages/today/today.page.ts",
  ]);
});

test('a dynamic import of the chat from start is not a problem', () => {
  const report = chatBundleReport(
    stats({
      'dist/browser/main-A.js': {
        entryPoint: 'src/main.ts',
        imports: [{ path: 'dist/browser/chunk-md.js', kind: 'dynamic-import' }],
        inputs: {},
      },
      'dist/browser/chunk-md.js': { imports: [], inputs: md(10) },
    }),
  );
  assert.deepEqual(report.problems, []);
});

test("the journal's Notes view may load the markdown lazily, the journal page may not", () => {
  const outputs = (pageImport) =>
    stats({
      'dist/browser/main-A.js': { entryPoint: 'src/main.ts', imports: [], inputs: {} },
      'dist/browser/journal-J.js': {
        entryPoint: 'src/app/pages/journal/journal.page.ts',
        imports: [{ path: 'dist/browser/chunk-md.js', kind: pageImport }],
        inputs: {},
      },
      'dist/browser/notes-N.js': {
        entryPoint: 'src/app/pages/journal/journal-notes.ts',
        imports: [{ path: 'dist/browser/chunk-md.js', kind: 'import-statement' }],
        inputs: {},
      },
      'dist/browser/chunk-md.js': { imports: [], inputs: md(10) },
    });
  assert.deepEqual(chatBundleReport(outputs('dynamic-import')).problems, []);
  assert.deepEqual(chatBundleReport(outputs('import-statement')).problems, [
    "chunk-md.js holds the chat's markdown and loads with src/app/pages/journal/journal.page.ts",
  ]);
});
