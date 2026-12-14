import assert from 'node:assert/strict';
import { test } from 'node:test';

import { unguarded } from './check-guarded-sections.mjs';

test('names the bare sections of a page with two or more', () => {
  assert.deepEqual(
    unguarded('<section *appSection></section>\n<section class="x"></section>'),
    [2],
  );
  assert.deepEqual(
    unguarded('<section\n  class="a"\n  *appSection\n></section><section *appSection></section>'),
    [],
  );
});

test('leaves one section, inner sections and comments alone', () => {
  assert.deepEqual(unguarded('<section></section>'), []);
  assert.deepEqual(
    unguarded('<section *appSection><section></section></section><section *appSection></section>'),
    [],
  );
  assert.deepEqual(unguarded('<!-- <section></section> --><section></section>'), []);
});
