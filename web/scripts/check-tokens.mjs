// Fails when a page draws with its own numbers instead of the design tokens
// in src/styles/_tokens.scss (REQ-UX-DS-1), or when text can be smaller than
// 12 px (REQ-UX-DS-5, DESIGN.md The Twelve Pixel Floor Rule), or when a number
// other than the headline figure is set in the condensed face. Reads the
// styles in .scss files and in components, the SVG in templates and the
// canvas options in .ts files. Also when a button takes a variant of `.btn`
// without `.btn` itself: the browser then draws its own grey box. Run by `npm run lint`.
//
//   node scripts/check-tokens.mjs                   every file
//   node scripts/check-tokens.mjs src/app/pages/lab only files under these paths
//
// What passes besides a token:
// - a ring or a line in box-shadow: no blur, in a token's colour. That is a
//   border, not elevation (DESIGN.md Shadow Vocabulary).
// - a size in em from 0.85 up. Smaller ones need max(var(--text-2xs), ...).
// - black in a mask, where it means "show this part".
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative, sep } from 'node:path';
import { pathToFileURL } from 'node:url';

const ROOTS = ['src/app', 'src/styles'];
const TOKENS = 'src/styles/_tokens.scss';
const SKIP_DIRS = new Set(['generated']);
/** The smallest text, in px. */
const FLOOR = 12;
/** The smallest relative size that needs no floor of its own. */
const EM_FLOOR = 0.85;

/** Files that may draw with raw values, with the reason. Keep this short. */
export const ALLOW = {
  // The values every other file reads. Its type scale is checked on its own.
  [TOKENS]: ['hex', 'shadow', 'condensed'],
  // The headline figure and the places that hold it (DESIGN.md The One Condensed Face Rule).
  'src/styles/_base.scss': ['condensed'],
  'src/app/shared/ui/flap-figure.ts': ['condensed'],
  'src/app/shared/ui/stat-tile.ts': ['condensed'],
  'src/app/shared/ui/states.ts': ['condensed'],
  // Used only when the page has no stylesheet: unit tests and a detached canvas.
  'src/app/shared/chart/chart-theme.ts': ['hex'],
  'src/app/pages/landing/order-flow/motion.ts': ['hex'],
  // A phone camera needs pure black on pure white, in both themes.
  'src/app/pages/login/qr-code.ts': ['hex'],
  // Black and white inside an SVG mask cut the notches of the mark.
  'src/app/shared/ui/brand-mark.ts': ['hex'],
};

const SAY = {
  hex: 'use a colour token, such as var(--ink)',
  'font-size': 'use a size token, such as var(--text-sm)',
  floor: `text must stay at ${FLOOR} px or more: use var(--text-2xs), or max(var(--text-2xs), ...)`,
  condensed: 'the condensed face is for the headline figure: use var(--font-mono) for a number',
  'z-index': 'use a layer token, such as var(--z-menu)',
  button: 'write the base class too, such as class="btn btn-link"',
  shadow: 'use var(--shadow-overlay), or a ring with no blur in a token colour',
};

const blank = (text) => text.replace(/[^\n]/g, ' ');

/** Comments as spaces, so offsets and line numbers stay true. */
function blankComments(source) {
  return source
    .replace(/<!--[\s\S]*?-->/g, blank)
    .replace(/\/\*[\s\S]*?\*\//g, blank)
    .replace(/(^|[^:'"`\\\w])(\/\/.*)$/gm, (_, before, comment) => before + blank(comment));
}

/** Split a value at its top-level commas. */
function layers(value) {
  const out = [''];
  let depth = 0;
  for (const ch of value) {
    if (ch === '(') depth++;
    if (ch === ')') depth--;
    if (ch === ',' && depth === 0) out.push('');
    else out[out.length - 1] += ch;
  }
  return out;
}

/** Drop every function call, so only the plain lengths of a layer are left. */
function withoutCalls(value) {
  let text = value;
  for (let before = ''; before !== text;) {
    before = text;
    text = text.replace(/[\w-]+\([^()]*\)/g, ' ');
  }
  return text;
}

/** One shadow layer that is a ring or a line: no blur, coloured by a token. */
function isLine(layer) {
  if (/^\s*(none|inherit|transparent)\s*$/.test(layer)) return true;
  const lengths = withoutCalls(layer).match(/(?<![\w-])-?[\d.]+(px|rem|em)?(?![\w%])/g) ?? [];
  const blur = parseFloat(lengths[2] ?? '0');
  return blur === 0 && /var\(--|\btransparent\b|\bcurrentcolor\b/i.test(layer);
}

const px = (number, unit) => (unit === 'rem' ? number * 16 : number);

function sizeRule(value) {
  if (/^\s*(inherit|initial|unset|0\s*$)/.test(value)) return null;
  const sizes = [...value.matchAll(/(?<![\w.-])([\d.]+)(px|rem|em|%)/g)].map((m) => [+m[1], m[2]]);
  const held = /max\(\s*var\(--text-/.test(value);
  if (!held) {
    if (sizes.some(([n, u]) => (u === 'px' || u === 'rem') && px(n, u) < FLOOR)) return 'floor';
    if (sizes.some(([n, u]) => (u === 'em' ? n : u === '%' ? n / 100 : 1) < EM_FLOOR))
      return 'floor';
  }
  return sizes.some(([, u]) => u === 'px' || u === 'rem') ? 'font-size' : null;
}

function shadowRule(value) {
  if (/^\s*var\(--shadow-[\w-]+\)\s*$/.test(value)) return null;
  return layers(value).every(isLine) ? null : 'shadow';
}

/** Every declaration of one property: `name: value` up to the `;` or `}`. */
function* declarations(text, name) {
  for (const m of text.matchAll(new RegExp(`(?<![\\w-])${name}\\s*:\\s*([^;{}]+)`, 'g')))
    yield { at: m.index, value: m[1].trim() };
}

export function styleProblems(file, source) {
  const allowed = ALLOW[file.split(sep).join('/')] ?? [];
  const text = blankComments(source);
  const found = [];
  const add = (rule, at, what) => {
    if (!rule || allowed.includes(rule)) return;
    const line = text.slice(0, at).split('\n').length;
    found.push({ rule, line, text: what.replace(/\s+/g, ' ').trim().slice(0, 80), at });
  };

  // Black is "show this part" in a mask.
  const colours = text.replace(/mask(-image)?\s*:[^;{}]+/g, (m) => m.replace(/#000\b/g, '    '));
  for (const m of colours.matchAll(/(?<![&/\w"']|href=["'])#[0-9a-f]{3,8}\b/gi))
    if ([4, 5, 7, 9].includes(m[0].length)) add('hex', m.index, m[0]);
  // Quoted: an SVG attribute or a literal that is nothing but a colour.
  for (const m of colours.matchAll(
    /(?<!href=)(["'`])(#(?:[0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8}))\1/gi,
  ))
    add('hex', m.index, m[2]);
  // CSS colour functions with their own numbers, in a declaration.
  for (const m of text.matchAll(/(?<![\w-])[\w-]+\s*:[^;{}`'"]*?\b((?:rgb|hsl)a?\(\s*\d[^)]*\))/g))
    add('hex', m.index, m[1]);

  for (const d of declarations(text, 'font-size'))
    add(sizeRule(d.value), d.at, `font-size: ${d.value}`);
  for (const d of declarations(text, 'font'))
    if (/\d(px|rem)\b/.test(d.value)) add(sizeRule(d.value), d.at, `font: ${d.value}`);
  for (const m of text.matchAll(/\bfont-?size\s*(?:=\s*["']|:\s*)([\d.]+)\s*(?=["',}\n])/gi))
    if (+m[1] < FLOOR) add('floor', m.index, m[0]);

  // A variant lives inside `.btn` in _controls.scss, so it does nothing alone.
  for (const m of text.matchAll(/<(?:button|a)\b[^<]*?\sclass="([^"]*)"/g)) {
    const names = m[1].split(/\s+/);
    if (names.some((n) => /^btn-/.test(n)) && !names.includes('btn')) add('button', m.index, m[1]);
  }

  for (const d of declarations(text, 'font-family'))
    if (d.value.includes('var(--font-figure)')) add('condensed', d.at, `font-family: ${d.value}`);

  for (const d of declarations(text, 'z-index'))
    if (/\d/.test(d.value) && !d.value.includes('var(--z-'))
      add('z-index', d.at, `z-index: ${d.value}`);

  for (const d of declarations(text, '(?:box|text)-shadow'))
    add(shadowRule(d.value), d.at, `shadow: ${d.value}`);
  for (const m of text.matchAll(/drop-shadow\(/g)) add('shadow', m.index, 'drop-shadow(...)');

  return found.sort((a, b) => a.at - b.at).map(({ rule, line, text }) => ({ rule, line, text }));
}

/** The type scale: no step, fluid ones included, starts under the floor. */
export function scaleProblems(source) {
  const found = [];
  for (const m of blankComments(source).matchAll(/(--text-[\w-]+)\s*:\s*([^;]+);/g)) {
    const small = [...m[2].matchAll(/(?<![\w.-])([\d.]+)(px|rem)/g)]
      .map((s) => px(+s[1], s[2]))
      .filter((n) => n < FLOOR);
    // Only a size on its own or the low end of a clamp is a size people see.
    const lowest = /^clamp\(/.test(m[2]) ? px(...lowEnd(m[2])) : (small[0] ?? FLOOR);
    if (lowest < FLOOR) found.push(`${m[1]}: ${m[2]} is under ${FLOOR} px`);
  }
  return found;
}

function lowEnd(value) {
  const m = /clamp\(\s*([\d.]+)(px|rem)/.exec(value);
  return m ? [+m[1], m[2]] : [FLOOR, 'px'];
}

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) {
      if (!SKIP_DIRS.has(name)) walk(path, out);
    } else if (/\.(scss|html|ts)$/.test(name) && !/\.(spec|gen)\.ts$/.test(name)) {
      out.push(path);
    }
  }
  return out;
}

function main(args) {
  const scopes = args.length ? args.map((a) => a.split(/[\\/]/).join(sep)) : null;
  const files = ROOTS.flatMap((root) => walk(root)).filter(
    (f) => !scopes || scopes.some((s) => f.startsWith(s)),
  );
  const problems = scaleProblems(readFileSync(TOKENS, 'utf8')).map((p) => `${TOKENS}: ${p}`);
  for (const file of files)
    for (const p of styleProblems(file, readFileSync(file, 'utf8')))
      problems.push(`${relative('.', file)}:${p.line}: "${p.text}" (${SAY[p.rule]})`);
  if (problems.length) {
    console.error('Pages read design tokens only (REQ-UX-DS-1, REQ-UX-DS-5, DESIGN.md):');
    for (const p of problems) console.error(`  ${p}`);
    process.exit(1);
  }
  console.log(
    `Token check passed: ${files.length} files, no raw values, no text under ${FLOOR} px.`,
  );
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main(process.argv.slice(2));
}
