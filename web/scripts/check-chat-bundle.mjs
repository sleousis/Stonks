// The chat's markdown bundle (CHAT-PERF-11). Run after `ng build` by
// `npm run build`, before preload-routes.mjs removes the stats file.
//
// The production build writes its esbuild stats (statsJson in angular.json).
// This reads them, measures the bytes marked, remend, DOMPurify, highlight.js
// and src/app/shared/markdown add to the output, and fails the build when any
// of them lands in the initial bundle or in a chunk another page loads. They
// must load lazily, with the chat page or the journal's deferred Notes view
// (saved chat answers, CHAT-MSG-10) only.
import { appendFileSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const STATS = join('dist', 'browser-stats.json');

/** The inputs that make up the chat's markdown: libraries and our own seam. */
export const MARKDOWN_INPUTS = [
  /(^|\/)node_modules\/marked\//,
  /(^|\/)node_modules\/remend\//,
  /(^|\/)node_modules\/dompurify\//,
  /(^|\/)node_modules\/highlight\.js\//,
  /(^|\/)src\/app\/shared\/markdown\//,
];

/**
 * Lazy entries that may load the markdown: the chat page, and the journal's
 * Notes view, which shows saved chat answers and loads with `@defer`.
 */
const CHAT_ENTRY = /(^|\/)src\/app\/pages\/(assistant\/|journal\/journal-notes\.ts$)/;

const isMarkdown = (input) => MARKDOWN_INPUTS.some((re) => re.test(input.replace(/\\/g, '/')));

/**
 * The markdown report of one build's stats: bytes per output chunk that holds
 * markdown, and the problems (a markdown chunk loaded at start or by a page
 * other than the chat).
 */
export function chatBundleReport(stats) {
  const outputs = Object.entries(stats.outputs ?? {}).filter(([f]) => f.endsWith('.js'));
  const name = (file) => file.split('/').pop();
  const imports = new Map();
  const entries = [];
  const chunks = [];
  for (const [file, out] of outputs) {
    imports.set(
      name(file),
      (out.imports ?? []).filter((i) => i.kind === 'import-statement').map((i) => name(i.path)),
    );
    if (out.entryPoint) entries.push([out.entryPoint.replace(/\\/g, '/'), name(file)]);
    let bytes = 0;
    for (const [input, info] of Object.entries(out.inputs ?? {})) {
      if (isMarkdown(input)) bytes += info.bytesInOutput ?? 0;
    }
    if (bytes > 0) chunks.push({ chunk: name(file), bytes });
  }
  const walk = (start, seen = new Set()) => {
    if (!start || seen.has(start)) return seen;
    seen.add(start);
    for (const dep of imports.get(start) ?? []) walk(dep, seen);
    return seen;
  };
  const main = [...imports.keys()].find((n) => n.startsWith('main-'));
  const initial = walk(main);
  const problems = [];
  if (!main) problems.push('no main chunk in the stats');
  for (const { chunk } of chunks) {
    if (initial.has(chunk)) problems.push(`${chunk} holds the chat's markdown and loads at start`);
  }
  const markdownChunks = new Set(chunks.map((c) => c.chunk));
  for (const [entry, chunk] of entries) {
    if (CHAT_ENTRY.test(entry) || initial.has(chunk)) continue;
    for (const needed of walk(chunk)) {
      if (markdownChunks.has(needed)) {
        problems.push(`${needed} holds the chat's markdown and loads with ${entry}`);
      }
    }
  }
  const total = chunks.reduce((n, c) => n + c.bytes, 0);
  return { total, chunks, problems: [...new Set(problems)] };
}

function main() {
  let stats;
  try {
    stats = JSON.parse(readFileSync(STATS, 'utf8'));
  } catch {
    console.error(`check-chat-bundle: ${STATS} is missing (the production build writes it).`);
    process.exit(1);
  }
  const report = chatBundleReport(stats);
  const kb = (n) => `${(n / 1024).toFixed(1)} kB`;
  const line = `check-chat-bundle: the chat's markdown is ${kb(report.total)} in ${report.chunks.length} lazy chunk(s)`;
  console.log(line);
  for (const c of report.chunks) console.log(`  ${c.chunk}: ${kb(c.bytes)}`);
  if (process.env.GITHUB_STEP_SUMMARY) {
    appendFileSync(process.env.GITHUB_STEP_SUMMARY, `${line}\n`);
  }
  if (report.problems.length) {
    for (const p of report.problems) console.error(`check-chat-bundle: ${p}`);
    process.exit(1);
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main();
