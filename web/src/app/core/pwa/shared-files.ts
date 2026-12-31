/**
 * What another app shared with the installed console (CHAT-PHONE-12). The
 * service worker (`public/stonks-worker.js`) keeps one share in a cache of
 * its own and opens the assistant with its id. The page takes it from here
 * once, which also clears it.
 */
export const SHARE_CACHE = 'stonks-share';
export const SHARE_PATH = '/share-target';
/** A share nobody opened is dropped after this long. */
export const SHARE_KEEP_MS = 15 * 60_000;

export interface SharedItems {
  title: string;
  text: string;
  url: string;
  files: File[];
  /** Files the worker had no room for. */
  left: number;
}

interface ShareIndex {
  at?: number;
  title?: string;
  text?: string;
  url?: string;
  left?: number;
  files?: { name?: string; type?: string }[];
}

/** The share with this id, or null when it is gone, too old or was never kept. */
export async function takeSharedItems(
  id: string,
  now = Date.now(),
  store: CacheStorage | undefined = globalThis.caches,
): Promise<SharedItems | null> {
  if (!store) return null;
  try {
    const cache = await store.open(SHARE_CACHE);
    const found = await cache.match(`${SHARE_PATH}/${id}`);
    if (!found) return null;
    const index = (await found.json()) as ShareIndex;
    if (now - (index.at ?? 0) > SHARE_KEEP_MS) return null;
    const files: File[] = [];
    for (const [i, meta] of (index.files ?? []).entries()) {
      const body = await cache.match(`${SHARE_PATH}/${id}/${i}`);
      if (!body) continue;
      files.push(new File([await body.blob()], meta.name || 'file', { type: meta.type ?? '' }));
    }
    return {
      title: index.title ?? '',
      text: index.text ?? '',
      url: index.url ?? '',
      files,
      left: index.left ?? 0,
    };
  } catch {
    return null;
  } finally {
    await clearSharedItems(store);
  }
}

/** Drop any share still waiting (after it was read, and when someone signs out). */
export async function clearSharedItems(
  store: CacheStorage | undefined = globalThis.caches,
): Promise<void> {
  try {
    await store?.delete(SHARE_CACHE);
  } catch {
    // Storage blocked: there is nothing kept either.
  }
}
