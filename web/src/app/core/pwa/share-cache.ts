/**
 * Where the service worker keeps what another app shared (CHAT-PHONE-12).
 * Apart from `shared-files.ts`, which reads it, because signing out clears it
 * from the first download on.
 */
export const SHARE_CACHE = 'stonks-share';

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
