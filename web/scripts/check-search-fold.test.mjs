import assert from 'node:assert/strict';
import { test } from 'node:test';

import { unfolded } from './check-search-fold.mjs';

test('finds a search that only lower-cases', () => {
  assert.deepEqual(unfolded('a;\nrows.filter((r) => r.name.toLowerCase().includes(q));'), [2]);
  assert.deepEqual(unfolded('text\n  .toUpperCase()\n  .includes(needle)'), [2]);
  assert.deepEqual(unfolded('const q = this.query().trim().toLowerCase();'), [1]);
  assert.deepEqual(unfolded("text.normalize('NFD')"), [1]);
});

test('leaves fixed words, tags and folded searches alone', () => {
  assert.deepEqual(unfolded("kind.toLowerCase().includes('tick')"), []);
  assert.deepEqual(unfolded('const key = status.toLowerCase();'), []);
  assert.deepEqual(unfolded('fold(name).includes(q)'), []);
  assert.deepEqual(unfolded('foldedMatch(this.query(), name)'), []);
});
