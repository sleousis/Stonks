// Spec for the Greek catalogue check (REQ-QUAL-I18N-9). Run by `npm run lint`.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  looseTexts,
  markedTexts,
  needsWords,
  problems,
  shownErrorTexts,
  unmarkedInCode,
  unmarkedTexts,
} from './check-i18n.mjs';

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

// REQ-QUAL-I18N-11: English in code that no page could ever show in Greek.
test('finds a sentence in code that is not marked, and an English end in a template', () => {
  const src = [
    "const a = 'Quiet hours are now off.';",
    "const b = msg('Quiet hours are saved.');",
    "const c = 'The strategy needs a test.';",
    'const d = `Could not open {name} right now.`;',
    "const css = 'display: grid; gap: 4px';",
    "throw new Error('No provider for this thing.');",
    '// check-i18n: not shown',
    "const e = 'A line only a developer reads.';",
  ].join('\n');
  const found = looseTexts(src, false, { 'The strategy needs a test.': 'x' });
  assert.deepEqual(
    found.map((f) => f.text),
    ['Quiet hours are now off.', 'Could not open {name} right now.'],
  );
  const html = `<p>{{ n }}{{ total ? ' needed' : '' }}</p><b>{{ 'Three more days' | t }}</b>`;
  assert.deepEqual(
    looseTexts(html, true, {}).map((f) => f.text),
    ['needed'],
  );
});

test('wants Greek for the error sentences people can meet', () => {
  const src = `export const CODES = {
  book_changed: {
    meaning: 'The portfolio changed while you looked.',
    action: 'Load it again, then try once more.',
  },
  plain: {
    meaning: 'A plain bad request.',
    generic: true,
  },
};`;
  assert.deepEqual(shownErrorTexts(src), [
    'The portfolio changed while you looked.',
    'Load it again, then try once more.',
  ]);
});

test('finds English built in TypeScript (REQ-QUAL-I18N-6)', () => {
  const src = [
    "this.toasts.success('Saved the list.');",
    "const cols = [{ key: 'qty', label: 'Quantity' }, { key: 'x', label: msg('Price') }];",
    "this.error.set(bad ? 'Pick a date first.' : null);",
    "function words(n) { return n ? `Every ${n} of the days` : t('Never'); }",
    'const line = `Quiet from ${a} until ${b} every day.`;',
  ].join('\n');
  assert.deepEqual(
    unmarkedInCode(src).map((u) => [u.line, u.text]),
    [
      [1, 'Saved the list.'],
      [2, 'Quantity'],
      [3, 'Pick a date first.'],
      [4, 'Every … of the days'],
      [5, 'Quiet from … until … every day.'],
    ],
  );
});

test('leaves codes, addresses, logs and explained English alone', () => {
  const src = [
    "const a = { label: 'AAPL.US', group: 'main', error: code };",
    'const url = `/api/account/exports/${id}/download`;',
    "console.warn('Could not read the store', err);",
    "throw new Error('No such column here');",
    '// i18n-ok: the audit log keeps English.',
    "send({ reason: 'cancelled in the console' });",
    "const kind: 'not yet' | 'done' = next();",
  ].join('\n');
  assert.deepEqual(unmarkedInCode(src), []);
  assert.deepEqual(unmarkedInCode("const a = { label: 'Two words' };", 'x.fixtures.ts'), []);
});

test('names the language and file of a third catalogue', () => {
  const found = problems(new Map([['Today', 'a.ts']]), {}, 'Deutsch', 'i18n/de.json');
  assert.deepEqual(found, ['a.ts: no Deutsch text for "Today"']);
});
