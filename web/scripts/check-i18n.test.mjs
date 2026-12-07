// Spec for the Greek catalogue check (REQ-QUAL-I18N-9). Run by `npm run lint`.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { markedTexts, problems } from './check-i18n.mjs';

test('finds t(), msg() and the t pipe, with escaped quotes', () => {
  const src = [
    "const a = t('Today');",
    "const b = msg('Orders');",
    "const c = t(\n  'Next trading run {at}.', { at });",
    `template: \`<h2>{{ 'All pages' | t }}</h2> <p>{{ 'Don\\'t stop' | t }}</p>\``,
    `<span [attr.aria-label]="'Theme' | t"></span>`,
  ].join('\n');
  assert.deepEqual(markedTexts(src).sort(), [
    'All pages',
    "Don't stop",
    'Next trading run {at}.',
    'Orders',
    'Theme',
    'Today',
  ]);
});

test('ignores other calls and dynamic text', () => {
  const src = "x.t('no'); format('x'); t(label); {{ item.label | t }}";
  assert.deepEqual(markedTexts(src), []);
});

test('fails a marked text with no Greek and an empty Greek text', () => {
  const marked = new Map([
    ['Today', 'a.ts'],
    ['Orders', 'b.ts'],
  ]);
  const found = problems(marked, { Today: 'Σήμερα', Cash: ' ' });
  assert.equal(found.length, 2);
  assert.match(found[0], /b\.ts: no Greek text for "Orders"/);
  assert.match(found[1], /empty Greek text for "Cash"/);
});

test('fails Greek that names other values than the English', () => {
  const found = problems(new Map(), { '{n}d ago': 'πριν από {days} ημ.' });
  assert.match(found.join(), /names other values/);
});
