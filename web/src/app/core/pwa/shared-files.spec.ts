import { SHARE_KEEP_MS, takeSharedItems } from './shared-files';

function store(index: object | null, files: Record<string, string> = {}) {
  const kept = new Map<string, Response>();
  if (index) kept.set('/share-target/s1', new Response(JSON.stringify(index)));
  for (const [i, body] of Object.entries(files)) {
    kept.set(`/share-target/s1/${i}`, new Response(body));
  }
  const drop = vi.fn(async () => true);
  const caches = {
    open: async () => ({ match: async (k: string) => kept.get(k) }),
    delete: drop,
  } as unknown as CacheStorage;
  return { caches, drop };
}

describe('CHAT-PHONE-12: takeSharedItems', () => {
  it('gives the text and the files once and clears the cache', async () => {
    const { caches, drop } = store(
      { at: 1000, text: 'Look', left: 1, files: [{ name: 'a.png', type: 'image/png' }] },
      { 0: 'png' },
    );
    const got = await takeSharedItems('s1', 2000, caches);
    expect(got).toMatchObject({ text: 'Look', title: '', left: 1 });
    expect(got!.files[0].name).toBe('a.png');
    expect(drop).toHaveBeenCalledWith('stonks-share');
  });

  it('gives nothing for an unknown or an old share, and still clears it', async () => {
    const gone = store(null);
    expect(await takeSharedItems('s1', 0, gone.caches)).toBeNull();
    const old = store({ at: 0, text: 'x' });
    expect(await takeSharedItems('s1', SHARE_KEEP_MS + 1, old.caches)).toBeNull();
    expect(old.drop).toHaveBeenCalled();
  });

  it('works without a cache store', async () => {
    expect(await takeSharedItems('s1', 0, undefined)).toBeNull();
  });
});
