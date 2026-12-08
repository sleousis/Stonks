// Spec for the Greek catalogue check (REQ-QUAL-I18N-9). Run by `npm run lint`.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { markedTexts, needsWords, problems, unmarkedTexts } from './check-i18n.mjs';

test('finds unmarked template text and read attributes, with line numbers', () => {
  const src = [
    'const a = 1;',
    '@Component({',
    '  template: `',
    '    <h2>Market closed</h2>',
    '    <p>{{ \'Opens\' | t }} <span class="num">{{ at }}</span></p>',
    '    <button aria-label="Stop trading" [attr.title]="x">{{ label() }}</button>',
    '    <input placeholder="Search" />',
    '  `,',
    '})',
  ].join('\n');
  assert.deepEqual(unmarkedTexts(src, false), [
    { line: 4, text: 'Market closed' },
    { line: 6, text: 'aria-label="Stop trading"' },
    { line: 7, text: 'placeholder="Search"' },
  ]);
});

test('skips control flow, comments, code elements and quoted > in attributes', () => {
  const html = [
    '<!-- A note for people reading the code -->',
    '@if (open(); as o) {',
    '  <span [hidden]="n > 0">{{ o.name }}</span>',
    '} @else {',
    '  <kbd>Esc</kbd><svg><text>Chart</text></svg>',
    '}',
    '@let total = rows().length;',
    '@for (r of rows(); track r.id) { <i>{{ r.x }}</i> }',
  ].join('\n');
  assert.deepEqual(unmarkedTexts(html, true), []);
});

test('skips the allowed exact texts and files marked as spec stand-ins', () => {
  assert.deepEqual(unmarkedTexts('<input placeholder="date,ticker,action" />', true), []);
  assert.deepEqual(unmarkedTexts('<label>Website</label>', true), []);
  const standIn = ['// check-i18n: skip file', '@Component({ template: `<p>Chat</p>` })'].join(
    '\n',
  );
  assert.deepEqual(unmarkedTexts(standIn, false), []);
  assert.deepEqual(unmarkedTexts('<p>Chat</p>', true), [{ line: 1, text: 'Chat' }]);
});

test('Sharpe, CAGR and exchange codes are code words', () => {
  assert.equal(needsWords('Sharpe'), false);
  assert.equal(needsWords('US, LSE'), false);
});

test('tickers, code names, numbers and brand words need no Greek', () => {
  assert.equal(needsWords('AAPL.US'), false);
  assert.equal(needsWords('pf_default'), false);
  assert.equal(needsWords('5m 10s'), false);
  assert.equal(needsWords('Stonks'), false);
  assert.equal(needsWords('–'), false);
  assert.equal(needsWords('PAPER'), true);
  assert.equal(needsWords('Opens'), true);
});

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
