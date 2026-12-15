import assert from 'node:assert/strict';
import { test } from 'node:test';

import { hoverOnly, unlisted } from './check-pointer.mjs';

test('names a file that is not listed and a line left behind', () => {
  const files = [
    { path: 'a.ts', text: '(drop)="x()"' },
    { path: 'b.ts', text: 'nothing' },
  ];
  assert.deepEqual(unlisted(files, /\(drop\)/, { 'b.ts': 'why' }, 'a drag'), [
    'a.ts: a drag with no alternative listed',
    'b.ts: listed for a drag, but does it no longer',
  ]);
  assert.deepEqual(unlisted(files, /\(drop\)/, { 'a.ts': 'why' }, 'a drag'), []);
});

test('finds what only a hover shows', () => {
  assert.deepEqual(hoverOnly('.a {\n  opacity: 0;\n}\n.a:hover {\n  opacity: 1;\n}'), [4]);
  assert.deepEqual(hoverOnly('.a:hover .b {\n  display: block;\n}'), [1]);
  assert.deepEqual(hoverOnly('.a:hover,\n.a:focus-visible {\n  opacity: 1;\n}'), []);
  assert.deepEqual(hoverOnly('.a:hover {\n  color: red;\n}'), []);
});
