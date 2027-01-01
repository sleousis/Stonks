import { Injectable, InjectionToken, inject } from '@angular/core';

/** The browser's Cache Storage, or null where there is none (tests replace it). */
export const CACHE_STORAGE = new InjectionToken<CacheStorage | null>('CACHE_STORAGE', {
  providedIn: 'root',
  factory: () => (typeof caches === 'undefined' ? null : caches),
});

/** The service worker's kept API answers (`dataGroups` in ngsw-config.json), not the app itself. */
const KEPT_ANSWERS = /^ngsw:.*:data:/;
/** Signing out never waits longer than this for the browser. */
const CLEAR_WAIT_MS = 2_000;

/** The chats the service worker keeps for reading offline. They belong to one person. */
@Injectable({ providedIn: 'root' })
export class PrivateCachesService {
  private readonly storage = inject(CACHE_STORAGE);

  /**
   * Forget every kept answer. The entries go and the caches stay, because the
   * running worker holds on to them. Never throws.
   */
  async clear(): Promise<void> {
    const storage = this.storage;
    if (!storage) return;
    const emptied = storage
      .keys()
      .then((names) =>
        Promise.all(
          names.filter((name) => KEPT_ANSWERS.test(name)).map((name) => empty(storage, name)),
        ),
      )
      .catch(() => undefined);
    await Promise.race([emptied, new Promise((done) => setTimeout(done, CLEAR_WAIT_MS))]);
  }
}

async function empty(storage: CacheStorage, name: string): Promise<void> {
  const cache = await storage.open(name);
  await Promise.all((await cache.keys()).map((kept) => cache.delete(kept)));
}
