import assert from 'node:assert/strict';
import { test } from 'node:test';

import { deadEnds } from './check-next-step.mjs';

const texts = (source) => deadEnds(source).map((p) => p.text);

test('names a failure sentence that stops there', () => {
  assert.deepEqual(deadEnds("x;\nthis.error.set(t('Could not save the list.'));"), [
    { line: 2, text: 'Could not save the list.' },
  ]);
  assert.deepEqual(texts("{{ 'The backup failed.' | t }}"), ['The backup failed.']);
});

test('takes a step in the sentence, or a button beside it', () => {
  assert.deepEqual(texts("t('Could not save the list. Try again.')"), []);
  assert.deepEqual(texts("t('Could not copy. Select the text and copy it instead.')"), []);
  assert.deepEqual(
    texts("<p>{{ 'Cannot load skills.' | t }}</p>\n<button>{{ 'Retry' | t }}</button>"),
    [],
  );
});

test('leaves titles and other sentences alone', () => {
  assert.deepEqual(texts("t('Could not load orders')"), []);
  assert.deepEqual(texts("t('Companies that failed stay in the list.')"), []);
});
