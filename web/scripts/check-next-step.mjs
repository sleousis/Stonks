// Fails when a sentence in the console says that something went wrong and not
// what to do next (REQ-UX-COPY-11): "Could not save the setting." Say the
// step in the sentence ("Try again.", "Sign in again.", "Ask an admin"), or
// put a Try again button right beside it.
//
// What a failed request says is made in one place, core/http/next-step.ts,
// and has its own tests. This reads the sentences written in the pages: the
// texts in t('...'), msg('...') and '...' | t that end in a full stop.
// Short titles have none, since the message under them says the step. Part of
// `npm run lint`.
import { readFileSync, readdirSync } from 'node:fs';
import { join, sep } from 'node:path';
import { pathToFileURL } from 'node:url';

const ROOT = 'src/app';
const LITERAL = String.raw`'((?:[^'\\\n]|\\.)*)'|"((?:[^"\\\n]|\\.)*)"`;
const MARKED = [
  new RegExp(String.raw`(?<![\w.$])(?:t|msg)\(\s*(?:${LITERAL})`, 'g'),
  new RegExp(String.raw`(?:${LITERAL})\s*\|\s*t\b(?!\w)`, 'g'),
];

/** The sentence says that something did not work. */
const FAILED =
  /^(?:could not|cannot|can't|couldn't)\b|\bcould not be (?:read|made|loaded|saved|sent|measured)\b|\bwas not (?:placed|saved|sent|connected)\b|^the [a-z ]+ failed[.:]/i;
/** It says what to do: an instruction at the start of a sentence or of a part of one. */
const STEP =
  /(?:^|[.;:,]\s+|\b(?:then|or|and|to|first|instead)\s+)(?:add|allow|ask|change|check|choose|click|close|connect|copy|create|enter|finish|fix|free|give|go|look|make|open|pick|preview|read|reload|remove|retry|run|save|say|see|select|send|set|sign|start|switch|tell|try|turn|type|use|wait|write)\b/i;
/** A button beside the sentence that does the step. */
const BUTTON = /'(?:Try again|Retry|Reload the page)'|\(retry\)/;
const BUTTON_LINES = 9;

/** Sentences that need no step, each with the reason. Keep this short. */
export const ALLOW = {
  'Could not run the approval check first ({error}). The server still applies it when you approve it.':
    'nothing to do: the server checks again',
  'The checks could not be read. The server runs them again when you resume.':
    'nothing to do: the server checks again',
  'Could not load {names}. It tries again within a minute.': 'nothing to do: it retries',
  'Could not read whether a portfolio trades real money. The restart still waits for trading runs and approved tickets.':
    'a note on what the restart does',
  'The last update had tickers that failed.': 'the link under it opens them',
  'Your session ended before you finished. What you typed was not saved or sent, and it comes back after you sign in.':
    'shown on the sign-in form',
  'Stonks stops reading from {name}. The linked accounts could not be read, and every portfolio linked to {name} is archived. Your account at {name} is not touched. You may be asked for a fresh code.':
    'what a disconnect does, in the question before it',
  'The check failed.': 'Check sits in the same panel, with what to fix above it',
  'The answer failed.': 'Retry sits beside it (ending-line.ts)',
  'Cannot suggest orders now.': 'a line in the list of what the assistant may do',
  'Breadth could not be measured.': 'shown in an error state, which has Try again',
};
/** Files whose sentences get their button elsewhere. */
export const ALLOW_FILES = {
  'src/app/core/help/glossary.ts': 'explains words',
  'src/app/core/help/research-glossary.ts': 'explains words',
  'src/app/pages/assistant/chat/copy.ts': 'the chat puts the button beside each (ending-line.ts)',
  'src/app/pages/assistant/shell/copy.ts': 'the chat list puts Retry beside each (chat-list.ts)',
};

/** `{ line, text }` of each sentence in one file that stops at the failure. */
export function deadEnds(source) {
  const lines = source.split('\n');
  const found = new Map();
  for (const re of MARKED) {
    for (const m of source.matchAll(re)) {
      const text = (m[1] ?? m[2] ?? '').replace(/\\(.)/g, '$1');
      if (!/^[A-Z{].*\.$/.test(text) || !FAILED.test(text) || STEP.test(text) || ALLOW[text]) {
        continue;
      }
      const line = source.slice(0, m.index).split('\n').length;
      const near = lines.slice(Math.max(0, line - 4), line + BUTTON_LINES).join('\n');
      if (!BUTTON.test(near)) found.set(`${line} ${text}`, { line, text });
    }
  }
  return [...found.values()];
}

function main() {
  const files = readdirSync(ROOT, { recursive: true, encoding: 'utf8' })
    .filter((f) => /\.(ts|html)$/.test(f) && !/\.(spec|gen)\.ts$/.test(f))
    .map((f) => join(ROOT, f))
    .filter((f) => !f.includes(`${sep}generated${sep}`) && !ALLOW_FILES[f.split(sep).join('/')]);
  const found = files.flatMap((f) =>
    deadEnds(readFileSync(f, 'utf8')).map((p) => `${f}:${p.line}: ${p.text}`),
  );
  if (found.length) {
    console.error(
      `${found.join('\n')}\n\nSay what the person can do next (docs/design/vocabulary.md, Failure messages).`,
    );
    process.exit(1);
  }
  console.log(`Next steps: ${files.length} files, every failure sentence says what to do.`);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main();
