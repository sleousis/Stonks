/*
 * The console's service worker: Angular's own worker, plus one thing it
 * cannot do. A file shared from another app (a screenshot) arrives as a form
 * POST to /share-target, which only a service worker can take (CHAT-PHONE-12).
 * It puts the share in a cache of its own and opens the assistant, which reads
 * it, clears the cache and attaches it to a new chat's draft. Nothing is
 * uploaded or sent from here.
 *
 * The listener comes before importScripts, so it runs before Angular's.
 * Keep the names and limits in step with src/app/core/pwa/shared-files.ts.
 */
const SHARE_PATH = '/share-target';
const SHARE_CACHE = 'stonks-share';
const SHARE_MAX_FILES = 10;
const SHARE_MAX_BYTES = 200 * 1024 * 1024;
const SHARE_MAX_CHARS = 20000;

function shareText(form, name) {
  const value = form.get(name);
  return typeof value === 'string' ? value.slice(0, SHARE_MAX_CHARS) : '';
}

/** Keep one share, the newest, and return its id. */
async function keepShare(request) {
  const form = await request.formData();
  const files = [];
  let bytes = 0;
  let left = 0;
  for (const file of form.getAll('share_files')) {
    if (typeof file === 'string' || !file.size) continue;
    if (files.length >= SHARE_MAX_FILES || bytes + file.size > SHARE_MAX_BYTES) {
      left += 1;
      continue;
    }
    bytes += file.size;
    files.push(file);
  }
  const id = self.crypto.randomUUID();
  await caches.delete(SHARE_CACHE);
  const cache = await caches.open(SHARE_CACHE);
  for (const [i, file] of files.entries()) {
    await cache.put(`${SHARE_PATH}/${id}/${i}`, new Response(file));
  }
  // Written last: a share cut short has no index, so the page never reads half of it.
  const index = {
    at: Date.now(),
    title: shareText(form, 'share_title'),
    text: shareText(form, 'share_text'),
    url: shareText(form, 'share_url'),
    left,
    files: files.map((f) => ({ name: f.name, type: f.type })),
  };
  await cache.put(
    `${SHARE_PATH}/${id}`,
    new Response(JSON.stringify(index), { headers: { 'Content-Type': 'application/json' } }),
  );
  return id;
}

self.addEventListener('fetch', (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== 'POST') return;
  if (url.origin !== self.location.origin || url.pathname !== SHARE_PATH) return;
  event.stopImmediatePropagation();
  event.respondWith(
    keepShare(event.request).then(
      (id) => Response.redirect(`/assistant?share_id=${id}`, 303),
      // Storage full or a broken form: say so in the chat instead of a browser error page.
      () => Response.redirect('/assistant?share_id=failed', 303),
    ),
  );
});

importScripts('./ngsw-worker.js');
