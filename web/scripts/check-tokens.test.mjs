// Spec for the design token check (REQ-UX-DS-1, REQ-UX-DS-5). Run by `npm run lint`.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

import { scaleProblems, styleProblems } from './check-tokens.mjs';

const ids = (css, file = 'src/app/x.scss') => styleProblems(file, css).map((p) => p.rule);

test('flags a raw hex colour, also as the fallback of a token', () => {
  assert.deepEqual(ids('.a { color: #3fd29a; }'), ['hex']);
  assert.deepEqual(ids('.a { border: 1px solid var(--rule, #ddd); }'), ['hex']);
  assert.deepEqual(ids('<rect fill="#fff" />', 'src/app/x.html'), ['hex']);
});

test('flags a raw rgb colour but lets channels read from a token through', () => {
  assert.deepEqual(ids('.a { background: rgb(255 255 255 / 12%); }'), ['hex']);
  assert.deepEqual(ids('.a { background: rgb(from var(--ink) r g b / 12%); }'), []);
});

test('black in a mask is see-through, not a colour', () => {
  assert.deepEqual(ids('.a { mask-image: linear-gradient(to left, transparent, #000 24px); }'), []);
});

test('an issue number, an entity or an anchor is not a colour', () => {
  assert.deepEqual(ids('// see #112\n<a href="#add">&#8212;</a>', 'src/app/x.html'), []);
  assert.deepEqual(ids("const k = 1; // #abc123\nurl('/#face')", 'src/app/x.ts'), []);
});

test('flags a font size that is not a token', () => {
  assert.deepEqual(ids('.a { font-size: 16px; }'), ['font-size']);
  assert.deepEqual(ids('.a { font-size: 0.8125rem; }'), ['font-size']);
  assert.deepEqual(ids('.a { font: 600 14px/1.2 sans-serif; }'), ['font-size']);
  assert.deepEqual(ids('.a { font-size: clamp(1rem, 4vw, 2rem); }'), ['font-size']);
  assert.deepEqual(ids('.a { font-size: var(--text-sm); font: inherit; }'), []);
  assert.deepEqual(ids('.a { font: 600 var(--text-sm) / 1.2 var(--font-sans); }'), []);
});

test('flags a button variant without its base class', () => {
  const page = 'src/app/x.html';
  assert.deepEqual(ids('<button type="button" class="btn-link ask">Go</button>', page), ['button']);
  assert.deepEqual(ids('<button type="button" class="btn btn-link">Go</button>', page), []);
  assert.deepEqual(ids('<a class="ask" href="/x">Go</a>', page), []);
});

test('flags text under 11 px, in styles, SVG and canvas options', () => {
  assert.deepEqual(ids('.a { font-size: 10.5px; }'), ['floor']);
  assert.deepEqual(ids('.a { font-size: 0.6rem; }'), ['floor']);
  assert.deepEqual(ids('<text font-size="9">', 'src/app/x.html'), ['floor']);
  assert.deepEqual(ids('const o = { fontSize: 10 };', 'src/app/x.ts'), ['floor']);
  assert.deepEqual(ids('const o = { fontSize: 11 };', 'src/app/x.ts'), []);
});

test('a relative size that can shrink below the floor is held up by it', () => {
  assert.deepEqual(ids('.a { font-size: 0.6em; }'), ['floor']);
  assert.deepEqual(ids('.a { font-size: 70%; }'), ['floor']);
  assert.deepEqual(ids('.a { font-size: max(var(--text-2xs), 0.6em); }'), []);
  assert.deepEqual(ids('.a { font-size: 0.92em; }'), []);
});

test('flags the condensed face anywhere but the headline figure', () => {
  const css = '.a { font-family: var(--font-figure); }';
  assert.deepEqual(ids(css), ['condensed']);
  assert.deepEqual(ids(css, 'src/app/shared/ui/flap-figure.ts'), []);
  assert.deepEqual(ids('.a { font-family: var(--font-mono); }'), []);
});

test('bold text stays bold in Greek, which the local fallback faces draw', () => {
  const styles = readFileSync(new URL('../src/styles.scss', import.meta.url), 'utf8');
  for (const [family, bold] of [
    ['Archivo Fallback', 'Arial Bold'],
    ['Martian Mono Fallback', 'Consolas Bold'],
    ['Martian Mono Fallback Menlo', 'Menlo Bold'],
  ]) {
    const faces = [...styles.matchAll(/@font-face\s*\{([^}]*)\}/g)]
      .map((m) => m[1])
      .filter((f) => f.includes(`font-family: '${family}';`));
    // One regular file over the whole range would draw 600 and up as regular.
    const heavy = faces.filter((f) => /font-weight: [\d ]*(6|7)00;/.test(f));
    assert.equal(heavy.length, 1, family);
    assert.match(heavy[0], new RegExp(`local\\('${bold}'\\)`));
    assert.match(heavy[0], /font-weight: 600 700;/);
  }
});

test('flags a raw z-index', () => {
  assert.deepEqual(ids('.a { z-index: 2; }'), ['z-index']);
  assert.deepEqual(ids('.a { z-index: var(--z-menu); }'), []);
  assert.deepEqual(ids('.a { z-index: auto; }'), []);
});

test('flags a raw shadow, never a ring or a line drawn in a token', () => {
  assert.deepEqual(ids('.a { box-shadow: 0 4px 12px var(--ink); }'), ['shadow']);
  assert.deepEqual(ids('.a { box-shadow:\n 0 1px 2px var(--ink),\n 0 0 0 2px var(--bg); }'), [
    'shadow',
  ]);
  assert.deepEqual(ids('.a { filter: drop-shadow(0 1px 2px var(--ink)); }'), ['shadow']);
  assert.deepEqual(
    ids('.a { box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--rule) 45%, var(--ink)); }'),
    [],
  );
  assert.deepEqual(ids('.a { box-shadow: var(--shadow-overlay); }'), []);
  assert.deepEqual(ids('.a { box-shadow: 0 0 0 2px var(--bg), 0 0 0 4px var(--accent); }'), []);
});

test('reads styles inside a component and names the line', () => {
  const src = 'const a = 1;\nstyles: `\n  .a {\n    z-index: 3;\n  }\n`,';
  assert.deepEqual(styleProblems('src/app/x.ts', src), [
    { rule: 'z-index', line: 4, text: 'z-index: 3' },
  ]);
});

test('comments are not checked', () => {
  assert.deepEqual(ids('/* z-index: 3 */\n// font-size: 9px;\n.a { color: var(--ink); }'), []);
});

test('the type scale itself stays at 11 px or more', () => {
  assert.deepEqual(scaleProblems('--text-2xs: 0.6875rem;\n--text-sm: var(--text-xs);'), []);
  assert.match(scaleProblems('--text-tiny: 0.625rem;').join(), /--text-tiny/);
  assert.match(scaleProblems('--text-fluid: clamp(10px, 4vw, 2rem);').join(), /--text-fluid/);
});
