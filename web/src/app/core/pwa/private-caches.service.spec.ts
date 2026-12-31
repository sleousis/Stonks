import { TestBed } from '@angular/core/testing';

import { fakeCacheStorage } from '../../../testing/cache-storage';
import { CACHE_STORAGE, PrivateCachesService } from './private-caches.service';

describe('PrivateCachesService', () => {
  function setup(storage: CacheStorage | null) {
    TestBed.configureTestingModule({ providers: [{ provide: CACHE_STORAGE, useValue: storage }] });
    return TestBed.inject(PrivateCachesService);
  }

  it('empties the kept answers and leaves the app itself', async () => {
    const { storage, left } = fakeCacheStorage({
      'ngsw:/:1:data:assistant-chats:cache': ['/api/assistant/conversations'],
      'ngsw:/:db:1:data:assistant-chats:age': ['/api/assistant/conversations'],
      'ngsw:/:abc:assets:app-shell:cache': ['/index.html'],
    });
    await setup(storage).clear();
    expect(left()).toEqual({
      'ngsw:/:1:data:assistant-chats:cache': [],
      'ngsw:/:db:1:data:assistant-chats:age': [],
      'ngsw:/:abc:assets:app-shell:cache': ['/index.html'],
    });
  });

  it('never throws and never waits for long', async () => {
    await expect(setup(null).clear()).resolves.toBeUndefined();
    TestBed.resetTestingModule();
    const broken = { keys: () => Promise.reject(new Error('no storage')) };
    await expect(setup(broken as unknown as CacheStorage).clear()).resolves.toBeUndefined();
    TestBed.resetTestingModule();
    vi.useFakeTimers();
    const silent = { keys: () => new Promise(() => undefined) };
    const done = setup(silent as unknown as CacheStorage).clear();
    await vi.advanceTimersByTimeAsync(2_000);
    await expect(done).resolves.toBeUndefined();
    vi.useRealTimers();
  });
});
