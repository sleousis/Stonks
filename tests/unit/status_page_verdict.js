// Runs the status page's verdict logic (deploy/status/web/status.js) on
// canned Gatus statuses, with no browser. Used by test_status_page_config.py.
// Usage: node status_page_verdict.js <status.js> <parts.json> <cases.json>
// Prints one JSON object per case: { id, down, unknown }.
'use strict';
const fs = require('fs');
const vm = require('vm');

const [scriptPath, partsPath, casesPath] = process.argv.slice(2);
const start = /if \(document\.readyState === 'loading'\)[\s\S]*?else start\(\);/;
let src = fs.readFileSync(scriptPath, 'utf8');
if (!start.test(src)) throw new Error('status.js start block not found');
src = src.replace(start, 'globalThis.__status = { S: S, computeVerdict: computeVerdict, unknownNow: unknownNow };');
const sandbox = {
  document: {
    addEventListener() {},
    getElementById() { return null; },
    documentElement: { getAttribute() { return null; }, classList: { contains() { return false; } } },
  },
  window: {},
  location: { pathname: '/' },
  Intl: Intl,
  Date: Date,
  Promise: Promise,
  setTimeout: setTimeout,
  clearTimeout: clearTimeout,
};
sandbox.globalThis = sandbox;
vm.runInNewContext(src, sandbox);
const { S, computeVerdict, unknownNow } = sandbox.__status;
S.spec = JSON.parse(fs.readFileSync(partsPath, 'utf8'));
const now = new Date().toISOString();
const out = {};
for (const [name, checks] of Object.entries(JSON.parse(fs.readFileSync(casesPath, 'utf8')))) {
  S.statuses = checks.map(([check, group, ok]) => ({
    name: check, group: group, key: check, results: [{ timestamp: now, success: ok }],
  }));
  S.cur = computeVerdict();
  const unknown = S.spec.parts
    .filter((p) => unknownNow({ spec: p }))
    .map((p) => p.name);
  out[name] = { id: S.cur.id, down: (S.cur.down || []).map((d) => d.name), unknown: unknown };
}
process.stdout.write(JSON.stringify(out));
