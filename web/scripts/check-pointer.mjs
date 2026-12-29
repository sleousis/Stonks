// Nothing in the console needs a drag or a hover (REQ-UX-A11Y-7,
// REQ-QUAL-A11Y-5, WCAG 2.5.7). Part of `npm run lint`.
//
// Every file that listens for a drag is listed below with the way to do the
// same thing with single presses. Every file that listens for the mouse
// arriving is listed with the press or the key that shows the same. A new one
// fails until it is listed, and a line left behind fails too.
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const ROOT = 'src';

/** Drag actions, and what does the same without one. */
export const DRAGS = {
  'src/app/shared/chart/lightweight-chart-engine.ts':
    'Pan and zoom: the Earlier, Later, Zoom in, Zoom out and Show all buttons (chart-view.ts). Values: the summary and the last values in the legend.',
  'src/app/pages/assistant/chat/composer.ts':
    'Drop a file: Add files in the attach menu, or paste.',
  'src/app/pages/assistant/chat/long-press.ts':
    'No drag: a finger that moves only cancels the long press. Its actions are the More button on every message (CHAT-PHONE-13).',
  'src/app/pages/connections/statement-import.page.ts':
    'Drop a CSV: the same box is a file field, so a press opens the file picker.',
  'src/app/pages/studio/flow/limit-line.ts':
    'Move a limit: the number field of the same condition just below, or the arrow keys on the line.',
  'src/app/pages/studio/flow/flow-drag.ts':
    'Carry a block to the map: a press on the same choice adds it, and its settings connect it.',
  'src/app/pages/studio/flow/map/flow-map.ts':
    'Connect: press the dot of a block (or C) and pick a place, which also takes a connection off. Pan: scroll, the arrow keys, Find.',
  'src/app/pages/studio/flow/map/map-overview.ts':
    'Look somewhere else: scroll the map, Find, or the arrow keys between blocks.',
  'src/app/pages/landing/order-flow/motion.ts':
    'No action: the picture leans toward the pointer as decoration.',
};

/** Reactions to the mouse arriving, and what shows the same without it. */
export const HOVERS = {
  'src/app/pages/assistant/chat/command-palette.ts':
    'Marks the row under the mouse: arrow keys, or tap the row.',
  'src/app/pages/assistant/chat/history-search.ts':
    'Marks the row under the mouse: arrow keys, or tap the row.',
  'src/app/pages/assistant/chat/mention-picker.ts':
    'Marks the row under the mouse: arrow keys, or tap the row.',
  'src/app/shared/ui/command-palette/command-palette.html':
    'Marks the row under the mouse: arrow keys, or tap the row.',
  'src/app/shared/ui/ticker-input/ticker-input.ts':
    'Marks the row under the mouse: arrow keys, or tap the row.',
  'src/app/pages/insights/together/alike-grid.ts':
    'Reads the pair under the mouse: arrow keys, or tap the cell.',
  'src/app/pages/landing/landing.page.html': 'Marks the row under the mouse as decoration.',
  'src/app/shared/ui/toast-outlet.ts': 'Holds the message: keyboard focus holds it too.',
  'src/app/shell/running-jobs.ts': 'Opens the list: a press or Enter opens it too.',
  'src/app/pages/studio/flow/map/flow-map.html':
    'Lights the connections of the block under the mouse: keyboard focus or a tap on the block lights them too.',
};

const DRAG =
  /\((?:dragstart|dragover|dragenter|drop|touchmove|pointermove|cdkDrag\w*)\)|['"](?:dragstart|touchmove|pointermove)['"]|\b(?:cdkDrag|cdkDropList)\b|draggable="true"|pressedMouseMove/;
const HOVER = /\(?(?:mouseenter|mouseover|mousemove|pointerenter|pointerover)\)?['"]?\s*[=:,)]/;

/** What is wrong: files missing from a list, and lines whose file no longer does it. */
export function unlisted(files, pattern, list, what) {
  const found = files.filter((f) => pattern.test(f.text)).map((f) => f.path);
  return [
    ...found.filter((p) => !(p in list)).map((p) => `${p}: ${what} with no alternative listed`),
    ...Object.keys(list)
      .filter((p) => !found.includes(p))
      .map((p) => `${p}: listed for ${what}, but does it no longer`),
  ];
}

/**
 * Lines of a stylesheet where a hover reveals something (`opacity: 1`,
 * `display`, `visibility: visible`) and no keyboard focus does the same.
 */
export function hoverOnly(text) {
  const out = [];
  const rule = /([^{};]*:hover[^{};]*)\{([^{}]*)/g;
  for (const m of text.matchAll(rule)) {
    const [, selector, body] = m;
    if (
      !/(?:^|[;\s])(?:opacity:\s*(?:1|0?\.[4-9])\b|visibility:\s*visible|display:\s*(?!none))/.test(
        body,
      )
    )
      continue;
    if (/:focus/.test(selector) || /:not\(:disabled\)/.test(selector)) continue;
    out.push(text.slice(0, m.index + m[0].indexOf(':hover')).split('\n').length);
  }
  return out;
}

function main() {
  const files = readdirSync(ROOT, { recursive: true, encoding: 'utf8' })
    .map((f) => join(ROOT, f).replaceAll('\\', '/'))
    .filter((f) => /\.(ts|html|scss)$/.test(f))
    .filter((f) => !/\.spec\.ts$|^src\/testing\/|\/generated\//.test(f))
    .map((path) => ({ path, text: readFileSync(path, 'utf8') }));
  const code = files.filter((f) => !f.path.endsWith('.scss'));
  const problems = [
    ...unlisted(code, DRAG, DRAGS, 'a drag'),
    ...unlisted(code, HOVER, HOVERS, 'a hover'),
    ...files.flatMap((f) => hoverOnly(f.text).map((n) => `${f.path}:${n}: shows only on hover`)),
  ];
  if (problems.length) {
    console.error(
      `${problems.join('\n')}\n\nGive each a way with a press and the keyboard, then list it in scripts/check-pointer.mjs.`,
    );
    process.exit(1);
  }
  console.log(
    `Drag and hover: ${Object.keys(DRAGS).length} drags and ${Object.keys(HOVERS).length} hovers, each with another way.`,
  );
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main();
