/** A Cache Storage in memory: the addresses kept under each cache name. */
export function fakeCacheStorage(kept: Record<string, string[]>) {
  const entries = new Map(Object.entries(kept).map(([name, urls]) => [name, new Set(urls)]));
  const storage = {
    keys: async () => [...entries.keys()],
    open: async (name: string) => ({
      keys: async () => [...(entries.get(name) ?? [])],
      delete: async (url: string) => entries.get(name)?.delete(url) ?? false,
    }),
  } as unknown as CacheStorage;
  const left = () => Object.fromEntries([...entries].map(([name, urls]) => [name, [...urls]]));
  return { storage, left };
}
