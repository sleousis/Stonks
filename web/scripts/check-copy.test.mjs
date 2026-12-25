// Spec for the copy check (UX-49). Run by `npm run lint` with `node --test`.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  FIRST_SESSION,
  NEWCOMER_WORDS,
  copyProblems,
  isFirstSession,
  manifestProblems,
  newcomerProblems,
  templateProse,
  tsProse,
  wordProblems,
} from './check-copy.mjs';

test('flags the old tick-confirm string', () => {
  const src = "const m = 'A real tick needs a reason.';";
  assert.match(wordProblems('src/app/x.ts', src).join(), /tick/);
});

test('flags a capitalised nav label but not a lowercase status key', () => {
  assert.match(wordProblems('src/app/x.ts', "{ label: 'Shadow' }").join(), /shadow/);
  assert.deepEqual(wordProblems('src/app/x.ts', "if (s.status === 'shadow') {}"), []);
});

test('ignores routes, API paths, snake ids and styles', () => {
  const src = [
    "router.navigate(['/shadow']);",
    "const url = 'GET /api/ticks failed for you';",
    "const k = 'shadow_pnl and more';",
    'styles: `.x { box-shadow: var(--shadow-1); }`,',
  ].join('\n');
  assert.deepEqual(wordProblems('src/app/x.ts', src), []);
});

test('reads template text and shown attributes, not bindings or control flow', () => {
  const html = `
    @if (s.status === 'shadow') { <span [status]="'shadow'">{{ s.shadow }}</span> }
    <app-status-pill status="active" />
    <input placeholder="Search runs" class="shadow" />`;
  assert.deepEqual(wordProblems('src/app/x.html', html), []);
  assert.match(templateProse('<p>Promotion checklist</p>'), /Promotion/);
  assert.match(templateProse('<button aria-label="Run a tick"></button>'), /tick/);
});

test('checks inline templates in components', () => {
  const src = 'template: `<h2>Shadow strategies</h2>`,';
  assert.match(tsProse(src), /Shadow strategies/);
});

test('lets Retire through: it is the vocabulary word for a strategy (vocabulary.md)', () => {
  assert.deepEqual(wordProblems('src/app/x.ts', "const label = 'Retire this strategy';"), []);
  assert.match(wordProblems('src/app/x.html', '<p>Promote it now</p>').join(), /Approve/);
});

test('honours the allowlist', () => {
  const src = "const d = 'Also called a tick.';";
  assert.deepEqual(wordProblems('src/app/core/help/glossary.ts', src), []);
});

test('flags model book, kill switch, incubating and go live (vocabulary.md)', () => {
  assert.match(
    wordProblems('src/app/x.html', '<p>The model book bought it</p>').join(),
    /Test book/,
  );
  assert.match(
    wordProblems('src/app/x.ts', "const m = 'Turn off the kill switch';").join(),
    /Stop trading/,
  );
  assert.match(
    wordProblems('src/app/x.ts', "const m = 'An incubating strategy';").join(),
    /On trial/,
  );
  assert.match(wordProblems('src/app/x.html', '<button>Go live</button>').join(), /Approve/);
  assert.match(
    wordProblems('src/app/x.html', '<p>3 paper trading strategies</p>').join(),
    /on trial/,
  );
  // "Going live" is the checklist page: the one path to real money.
  assert.deepEqual(wordProblems('src/app/x.html', '<p>Going live checklist</p>'), []);
});

test('reads the marked text of a template, not only the words between tags', () => {
  assert.match(
    wordProblems('src/app/x.html', "<p>{{ 'Run a tick now' | t }}</p>").join(),
    /Trading run/,
  );
  assert.match(
    wordProblems('src/app/x.ts', "template: `<p>{{ 'Promote it' | t }}</p>`,").join(),
    /Approve/,
  );
});

test('"live" is for real money only (REQ-UX-MONEY-5)', () => {
  const live = (text) => wordProblems('src/app/x.ts', `const m = msg('${text}');`);
  for (const bad of [
    'Live prices',
    'The strategy is live',
    'Live engine',
    'The live data is never touched',
    'Go-live check',
    'Watch it trade live on paper',
  ])
    assert.match(live(bad).join(), /^live: /, bad);
  for (const good of [
    'Your live portfolio has not moved yet.',
    'Going live',
    'Close your live portfolio first',
    'No live order is affected.',
    '{name} live account',
    'Real money: {n} portfolios trade live.',
    'How long they live in our delivery list',
  ])
    assert.deepEqual(live(good), [], good);
});

test('"real money" on a paper or simulated thing is flagged', () => {
  const src = "const m = msg('Simulated broker on a live account.');";
  assert.match(wordProblems('src/app/x.ts', src).join(), /^live: /);
});

test('no internal id in text people read (REQ-UX-COPY-4)', () => {
  const ids = (file, src) => styleOf(copyProblems(file, src));
  assert.deepEqual(ids('src/app/x.ts', "const m = msg('Portfolio pf_default is stopped');"), [
    'id',
  ]);
  assert.deepEqual(ids('src/app/x.ts', "const m = msg('Run 3fa94c21b0 failed');"), ['id']);
  assert.deepEqual(ids('src/app/x.html', '<p>{{ r.portfolio_id }}</p>'), ['id']);
  assert.deepEqual(ids('src/app/x.html', '<p>{{ s.name || s.screen_id }}</p>'), ['id']);
  assert.deepEqual(ids('src/app/x.html', '<p>{{ t.id }}</p>'), ['id']);
  // A name looked up from an id, a comparison, a track key and a binding are fine.
  assert.deepEqual(ids('src/app/x.html', '<p>{{ portfolioName(r.portfolio_id) }}</p>'), []);
  assert.deepEqual(
    ids('src/app/x.html', "<p>{{ (open() === t.id ? 'Hide' : 'Show') | t }}</p>"),
    [],
  );
  assert.deepEqual(
    ids('src/app/x.html', '<a [id]="x.id">{{ a.portfolio_id ? one() : two() }}</a>'),
    [],
  );
  assert.deepEqual(ids('src/app/x.ts', "const m = msg('The defaced facade, 20261214');"), []);
});

test('an id behind a closed "Technical details" is not shown to people', () => {
  const html = '<details><summary>Technical details</summary><b>{{ e.client_id }}</b></details>';
  assert.deepEqual(copyProblems('src/app/x.html', html), []);
});

test('no em dash (REQ-UX-COPY-6)', () => {
  assert.deepEqual(styleOf(copyProblems('src/app/x.html', '<p>Wait — not yet</p>')), ['dash']);
  assert.deepEqual(styleOf(copyProblems('src/app/x.html', '<p>Wait &mdash; not yet</p>')), [
    'dash',
  ]);
  assert.deepEqual(styleOf(copyProblems('src/app/x.ts', "const m = msg('Wait — no');")), ['dash']);
  assert.deepEqual(copyProblems('src/app/x.ts', '// a note — for us\nconst a = 1;'), []);
});

test('plurals follow the number (REQ-UX-COPY-6)', () => {
  const p = (...texts) =>
    styleOf(
      copyProblems('src/app/x.ts', texts.map((s) => `msg(${JSON.stringify(s)});`).join('\n')),
    );
  assert.deepEqual(p('{n} order(s) still open'), ['plural']);
  assert.deepEqual(p('{n} orders wait'), ['plural']);
  assert.deepEqual(p('{n} open orders wait'), ['plural']);
  assert.deepEqual(p('{n} orders wait', '1 order waits'), []);
  assert.deepEqual(p('{n} orders wait', '{n} order waits'), []);
  assert.deepEqual(p('{n} strategies', 'One strategy'), []);
  assert.deepEqual(p('{n} matches', '1 match'), []);
  // A limit or a share of a total reads right with a plural.
  assert.deepEqual(p('At most {n} characters.', '{passed} of {total} checks pass.'), []);
  assert.deepEqual(p('{name} is stopped', '{n} is fine'), []);
});

test('sentence case, names aside (REQ-UX-COPY-6)', () => {
  const p = (s) => styleOf(copyProblems('src/app/x.ts', `msg(${JSON.stringify(s)});`));
  assert.deepEqual(p('Place Order'), ['case']);
  assert.deepEqual(p('Review Your Orders'), ['case']);
  assert.deepEqual(p('Review your orders'), []);
  assert.deepEqual(p('Open Settings'), []);
  assert.deepEqual(p('Add to Google Calendar'), []);
  assert.deepEqual(p('Alt+Up and Alt+Down'), []);
  assert.deepEqual(p('PAPER'), []);
});

test('the installed app and the page title are read too', () => {
  const manifest = JSON.stringify({ name: 'Stonks', description: 'Run ticks and tests.' });
  assert.match(manifestProblems(manifest).join(), /Trading run/);
  const shortcut = JSON.stringify({
    name: 'Stonks',
    shortcuts: [{ name: 'Shadow', url: '/shadow' }],
  });
  assert.match(manifestProblems(shortcut).join(), /On trial/);
  assert.deepEqual(manifestProblems(JSON.stringify({ name: 'Stonks', start_url: '/ticks' })), []);
});

function styleOf(problems) {
  return problems.map((p) => p.split(':')[0]);
}

// REQ-UX-COPY-12: the pages of a first session use no word a newcomer cannot
// read without a help tip beside it.
test('the newcomer list holds the words the row names', () => {
  const ids = NEWCOMER_WORDS.map((w) => w.id).sort();
  assert.deepEqual(ids, [
    'approve-mode',
    'auto-mode',
    'deflated-sharpe',
    'notify',
    'pbo',
    'shadow',
    'stage-gate',
    'survival-suite',
    'tick',
  ]);
});

test('names the first-session pages: landing, sign-up, Today, demo, strategies, follow, alerts', () => {
  for (const file of [
    'src/app/pages/landing/landing.page.html',
    'src/app/pages/signup/signup.page.html',
    'src/app/pages/home/signals-card.ts',
    'src/app/pages/demo/demo.page.ts',
    'src/app/pages/strategies/strategies.page.html',
    'src/app/pages/strategies/follow-panel.ts',
    'src/app/pages/notifications/alert-settings.page.ts',
  ]) {
    assert.ok(isFirstSession(file), file);
  }
  assert.ok(!isFirstSession('src/app/pages/lab/lab.page.ts'));
  assert.ok(FIRST_SESSION.length >= 7);
});

test('flags a bare newcomer word on a first-session page', () => {
  const file = 'src/app/pages/home/x.ts';
  const cases = {
    'survival-suite': "t('It passed the survival suite.')",
    'deflated-sharpe': "t('Deflated Sharpe 0.4')",
    pbo: "t('PBO is low')",
    'stage-gate': "t('Every stage gate passed')",
    notify: "t('Follow in notify')",
    'auto-mode': "t('Switch it to auto mode')",
    'approve-mode': "t('In approve mode each trade waits')",
  };
  for (const [id, src] of Object.entries(cases)) {
    assert.match(newcomerProblems(file, src).join(), new RegExp(`newcomer: ${id}`), id);
  }
});

test('a help tip beside the word explains it', () => {
  const html = `<p>{{ 'Deflated Sharpe' | t }} <app-help-tip term="deflated_sharpe" /></p>`;
  assert.deepEqual(newcomerProblems('src/app/pages/strategies/strategies.page.html', html), []);
  const label = `<p>{{ 'PBO' | t }} <app-help-tip term="PBO" /></p>`;
  assert.deepEqual(newcomerProblems('src/app/pages/strategies/strategies.page.html', label), []);
});

test('leaves other pages and plain verbs alone', () => {
  assert.deepEqual(newcomerProblems('src/app/pages/lab/x.ts', "t('PBO is low')"), []);
  assert.deepEqual(
    newcomerProblems('src/app/pages/home/x.ts', "t('Approve each trade'); t('Approve it')"),
    [],
  );
  assert.deepEqual(newcomerProblems('src/app/pages/home/x.ts', "t('Automatic')"), []);
});
