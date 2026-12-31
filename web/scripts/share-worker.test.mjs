// CHAT-PHONE-12: the console's service worker takes a share with files before
// Angular's worker sees it, and leaves every other request alone.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const SOURCE = readFileSync('public/stonks-worker.js', 'utf8');
const ORIGIN = 'https://stonks.test';

function worker() {
  const listeners = [];
  const store = new Map();
  let deleted = 0;
  const scope = {
    URL,
    Response: class extends Response {
      static redirect(url, status) {
        return new Response(null, { status, headers: { location: url } });
      }
    },
    crypto: globalThis.crypto,
    location: { origin: ORIGIN },
    caches: {
      delete: async () => {
        deleted += 1;
        store.clear();
        return true;
      },
      open: async () => ({ put: async (k, v) => void store.set(k, v) }),
    },
    addEventListener: (type, fn) => listeners.push([type, fn]),
    importScripts: (url) => listeners.push(['import', url]),
  };
  scope.self = scope;
  vm.runInNewContext(SOURCE, scope);
  return { listeners, store, scope, deleted: () => deleted };
}

async function send(w, method, path, form) {
  let answer = null;
  let stopped = false;
  w.listeners[0][1]({
    request: { method, url: ORIGIN + path, formData: async () => form },
    respondWith: (p) => (answer = p),
    stopImmediatePropagation: () => (stopped = true),
  });
  return { response: await answer, stopped };
}

test('listens before it loads the Angular worker', () => {
  const w = worker();
  assert.deepEqual(
    w.listeners.map(([type]) => type),
    ['fetch', 'import'],
  );
  assert.equal(w.listeners[1][1], './ngsw-worker.js');
});

test('keeps a shared screenshot and opens the assistant with its id', async () => {
  const w = worker();
  const form = new FormData();
  form.set('share_text', 'Look');
  form.append('share_files', new File(['png'], 'shot.png', { type: 'image/png' }));
  const { response, stopped } = await send(w, 'POST', '/share-target', form);
  assert.equal(stopped, true);
  assert.equal(response.status, 303);
  const id = new URL(response.headers.get('location'), ORIGIN).searchParams.get('share_id');
  const index = await w.store.get(`/share-target/${id}`).json();
  assert.equal(index.text, 'Look');
  assert.deepEqual(index.files, [{ name: 'shot.png', type: 'image/png' }]);
  assert.equal(await w.store.get(`/share-target/${id}/0`).text(), 'png');
  assert.equal(w.deleted(), 1, 'only the newest share is kept');
});

test('takes at most ten files and counts the rest', async () => {
  const w = worker();
  const form = new FormData();
  for (let i = 0; i < 12; i += 1) form.append('share_files', new File(['x'], `${i}.png`));
  const { response } = await send(w, 'POST', '/share-target', form);
  const id = new URL(response.headers.get('location'), ORIGIN).searchParams.get('share_id');
  const index = await w.store.get(`/share-target/${id}`).json();
  assert.equal(index.files.length, 10);
  assert.equal(index.left, 2);
});

test('a share it cannot read still opens the assistant', async () => {
  const w = worker();
  const { response } = await send(w, 'POST', '/share-target', null);
  assert.equal(response.headers.get('location'), '/assistant?share_id=failed');
});

test('leaves every other request to the Angular worker', async () => {
  const w = worker();
  for (const [method, path] of [
    ['GET', '/share-target'],
    ['POST', '/api/orders'],
    ['GET', '/'],
  ]) {
    const { response, stopped } = await send(w, method, path, null);
    assert.equal(response, null);
    assert.equal(stopped, false);
  }
});
