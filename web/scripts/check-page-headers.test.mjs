import assert from 'node:assert/strict';
import { test } from 'node:test';

import { headerProblems, primaries } from './check-page-headers.mjs';

const button = '<button class="btn btn-primary">{{ "Go" | t }}</button>';
const page = (attrs, actions = '') =>
  `<app-page-header title="X" ${attrs}>${actions}</app-page-header>`;

test('wants a header with a standfirst', () => {
  assert.deepEqual(headerProblems('<h1>X</h1>'), ['no <app-page-header>']);
  assert.deepEqual(headerProblems(page('')), ['line 1: no standfirst']);
  assert.deepEqual(headerProblems(page('[description]="standfirst()"', button)), []);
  assert.deepEqual(headerProblems('<app-page-header title="X" description="Y" />'), []);
  assert.deepEqual(headerProblems('<app-public-sheet heading="X"></app-public-sheet>'), []);
});

test('allows one primary action in each state of the header', () => {
  assert.deepEqual(headerProblems(page('description="Y"', button + button)), [
    'line 1: 2 primary actions at once',
  ]);
  const either = `@if (canEdit()) { ${button} } @else { ${button} }`;
  assert.equal(primaries(either), 1);
  assert.equal(primaries(`${either} ${button}`), 2);
  assert.equal(primaries(`@if (a()) { ${button} } @if (b()) { ${button} }`), 2);
  assert.equal(primaries('<a class="btn">Open</a>'), 0);
});
