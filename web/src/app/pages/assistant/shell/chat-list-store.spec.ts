import { TestBed } from '@angular/core/testing';

import { AssistantConversationsService } from '../../../api/assistant-conversations.service';
import { ConfirmService } from '../../../core/confirm/confirm.service';
import { PrivateCachesService } from '../../../core/pwa/private-caches.service';
import { ToastService } from '../../../core/notify/toast.service';
import { CHAT_TABS, ChatListStore, TITLE_WAIT_MS } from './chat-list-store';
import { COPY } from './copy';
import { chat } from './testing';

async function flush(): Promise<void> {
  for (let i = 0; i < 6; i++) await Promise.resolve();
}

describe('ChatListStore', () => {
  let kept: { clear: ReturnType<typeof vi.fn> };
  let api: Record<string, ReturnType<typeof vi.fn>>;
  let toasts: { success: ReturnType<typeof vi.fn>; error: ReturnType<typeof vi.fn> };
  let confirm: { confirm: ReturnType<typeof vi.fn> };
  let store: ChatListStore;
  let tabs: EventTarget & { postMessage: ReturnType<typeof vi.fn> };

  beforeEach(() => {
    api = {
      page: vi.fn(async (offset: number) => ({
        items:
          offset === 0
            ? [chat('a', '2026-12-06T08:00:00Z'), chat('b', '2026-12-05T08:00:00Z')]
            : [chat('c', '2026-11-01T08:00:00Z')],
        nextCursor: offset === 0 ? '2' : null,
      })),
      update: vi.fn(async (id: string, patch: object) => ({
        ...chat(id, '2026-12-06T08:00:00Z'),
        ...patch,
      })),
      delete: vi.fn(async () => undefined),
      restore: vi.fn(async (id: string) => chat(id, '2026-12-06T08:00:00Z')),
      purge: vi.fn(async () => undefined),
      search: vi.fn(async () => [
        {
          conversationId: 'b',
          messageId: 4,
          title: 'B',
          snippet: 'x sharpe y',
          matchStart: 2,
          matchEnd: 8,
        },
      ]),
    };
    toasts = { success: vi.fn(() => 1), error: vi.fn() };
    confirm = { confirm: vi.fn(async () => true) };
    kept = { clear: vi.fn(async () => undefined) };
    tabs = Object.assign(new EventTarget(), { postMessage: vi.fn() });
    TestBed.configureTestingModule({
      providers: [
        ChatListStore,
        { provide: AssistantConversationsService, useValue: api },
        { provide: ToastService, useValue: toasts },
        { provide: ConfirmService, useValue: confirm },
        { provide: CHAT_TABS, useValue: tabs },
        { provide: PrivateCachesService, useValue: kept },
      ],
    });
    store = TestBed.inject(ChatListStore);
  });

  it('CHAT-LIST-10: loads in pages, showing loading first and then more on demand', async () => {
    const done = store.load();
    expect(store.state()).toBe('loading');
    await done;
    expect(store.state()).toBe('ready');
    expect(store.chats().map((c) => c.id)).toEqual(['a', 'b']);
    expect(store.hasMore()).toBe(true);
    await store.loadMore();
    expect(store.chats().map((c) => c.id)).toEqual(['a', 'b', 'c']);
    expect(store.hasMore()).toBe(false);
  });

  it('CHAT-LIST-10: a failed load keeps what was shown and says so with Retry', async () => {
    await store.load();
    api['page'].mockRejectedValueOnce(new Error('down'));
    await store.load();
    expect(store.state()).toBe('error');
    expect(store.chats().map((c) => c.id)).toEqual(['a', 'b']);
  });

  it('CHAT-LIST-2: rename updates the row', async () => {
    await store.load();
    await store.rename('a', '  Drawdown review  ');
    expect(api['update']).toHaveBeenCalledWith('a', { title: 'Drawdown review' });
    expect(store.chats().find((c) => c.id === 'a')?.title).toBe('Drawdown review');
  });

  it('CHAT-LIST-2: an empty or overlong name is not sent', async () => {
    await store.load();
    expect(await store.rename('a', '   ')).toBe(false);
    expect(await store.rename('a', 'x'.repeat(81))).toBe(false);
    expect(api['update']).not.toHaveBeenCalled();
  });

  it('CHAT-LIST-7: pin and archive', async () => {
    await store.load();
    await store.setPinned('a', true);
    expect(store.chats().find((c) => c.id === 'a')?.pinned).toBe(true);
    await store.setArchived('b', true);
    expect(store.chats().find((c) => c.id === 'b')?.archived).toBe(true);
  });

  /** A server that reads its archive when asked and answers later, like the real one. */
  function slowArchive(): { saved: Set<string>; save: () => void; answer: () => void } {
    const saved = new Set<string>();
    const saves: (() => void)[] = [];
    const answers: (() => void)[] = [];
    api['update'].mockImplementation(
      (id: string, patch: object) =>
        new Promise((done) =>
          saves.push(() => {
            saved.add(id);
            done({ ...chat(id, '2026-12-06T08:00:00Z'), ...patch });
          }),
        ),
    );
    api['page'].mockImplementation((_offset: number, filter?: { archived?: boolean }) => {
      if (!filter?.archived) {
        return Promise.resolve({ items: [chat('b', '2026-12-05T08:00:00Z')], nextCursor: null });
      }
      const items = [...saved].map((id) => chat(id, '2026-12-06T08:00:00Z', { archived: true }));
      return new Promise((done) => answers.push(() => done({ items, nextCursor: null })));
    });
    return {
      saved,
      save: () => saves.splice(0).forEach((run) => run()),
      answer: () => answers.splice(0).forEach((run) => run()),
    };
  }

  it('CHAT-LIST: Archived opened before the archive is saved still shows the chat', async () => {
    const server = slowArchive();
    await store.load();
    const archiving = store.setArchived('b', true);
    const loading = store.loadArchived();
    await flush();
    server.save();
    await archiving;
    await flush();
    server.answer();
    await loading;
    expect(store.archivedState()).toBe('ready');
    expect(store.archivedRows().map((c) => c.id)).toEqual(['b']);
  });

  it('CHAT-LIST: a chat archived while Archived loads is not lost', async () => {
    const server = slowArchive();
    await store.load();
    const loading = store.loadArchived();
    await flush();
    const archiving = store.setArchived('b', true);
    server.save();
    await archiving;
    server.answer();
    await flush();
    server.answer();
    await loading;
    expect(store.archivedRows().map((c) => c.id)).toEqual(['b']);
  });

  it('CHAT-LIST-3: delete removes the row and shows Undo for 10 s; Undo restores it', async () => {
    await store.load();
    await store.remove(store.chats()[0]);
    expect(store.chats().map((c) => c.id)).toEqual(['b']);
    const [message, , action] = toasts.success.mock.calls[0];
    expect(message).toBe(COPY['C-LIST-6']);
    expect(action.label).toBe('Undo');
    await action.run();
    await flush();
    expect(api['restore']).toHaveBeenCalledWith('a');
    expect(
      store
        .chats()
        .map((c) => c.id)
        .sort(),
    ).toEqual(['a', 'b']);
  });

  it('CHAT-PRIV-3: deleting a chat with a shared review copy says the copy is kept (C-DEL-2)', async () => {
    await store.load();
    await store.remove({ ...store.chats()[0], sharedCase: true });
    expect(toasts.success.mock.calls[0][0]).toBe(`${COPY['C-LIST-6']} ${COPY['C-DEL-2']}`);
  });

  it('CHAT-GENUI-22: a chat with a pending suggested order asks first, and the answer is sent', async () => {
    await store.load();
    const target = { ...store.chats()[0], pendingOrders: 1 };
    const pending = store.remove(target);
    expect(store.askDelete()?.chat.id).toBe('a');
    store.answerDelete('keep');
    await pending;
    expect(api['delete']).toHaveBeenCalledWith('a', false);
  });

  it('CHAT-GENUI-22: Cancel on the question deletes nothing', async () => {
    await store.load();
    const pending = store.remove({ ...store.chats()[0], pendingOrders: 1 });
    store.answerDelete('cancel');
    await pending;
    expect(api['delete']).not.toHaveBeenCalled();
    expect(store.chats()).toHaveLength(2);
  });

  it('CHAT-LIST-3: a failed delete puts the row back', async () => {
    await store.load();
    api['delete'].mockRejectedValueOnce(new Error('x'));
    await store.remove(store.chats()[0]);
    expect(store.chats().map((c) => c.id)).toEqual(['a', 'b']);
  });

  it('CHAT-LIST-3: Recently deleted opened before the delete is saved still shows the chat', async () => {
    const gone = new Set<string>();
    const saves: (() => void)[] = [];
    const save = () => saves.splice(0).forEach((run) => run());
    api['delete'].mockImplementation(
      (id: string) =>
        new Promise<void>((done) =>
          saves.push(() => {
            gone.add(id);
            done();
          }),
        ),
    );
    await store.load();
    // The server answers with what it has when it is asked.
    api['page'].mockImplementation(async () => ({
      items: [...gone].map((id) => chat(id, '2026-12-06T08:00:00Z')),
      nextCursor: null,
    }));
    const removing = store.remove(store.chats()[0]);
    const loading = store.loadDeleted();
    await flush();
    save();
    await removing;
    await loading;
    expect(store.deleted().map((c) => c.id)).toEqual(['a']);

    // With the list open, the next one deleted joins it.
    const next = store.remove(store.chats()[0]);
    save();
    await next;
    expect(store.deleted().map((c) => c.id)).toEqual(['b', 'a']);
  });

  it('CHAT-LIST-3: Recently deleted lists deleted chats and Restore brings one back', async () => {
    api['page'].mockResolvedValueOnce({
      items: [chat('z', '2026-12-01T08:00:00Z', { deletedAt: '2026-12-08T08:00:00Z' })],
      nextCursor: null,
    });
    await store.loadDeleted();
    expect(store.deleted().map((c) => c.id)).toEqual(['z']);
    await store.restore('z');
    expect(store.deleted()).toEqual([]);
    expect(store.chats().some((c) => c.id === 'z')).toBe(true);
  });

  it('CHAT-LIST-14: Delete forever now asks once, then purges at once', async () => {
    api['page'].mockResolvedValueOnce({
      items: [
        chat('y', '2026-12-01T08:00:00Z', { deletedAt: '2026-12-08T08:00:00Z' }),
        chat('z', '2026-12-01T08:00:00Z', { deletedAt: '2026-12-08T08:00:00Z' }),
      ],
      nextCursor: null,
    });
    await store.loadDeleted();
    confirm.confirm.mockResolvedValueOnce(false);
    expect(await store.purgeNow(store.deleted()[0])).toBe(false);
    expect(api['purge']).not.toHaveBeenCalled();
    expect(store.deleted().map((c) => c.id)).toEqual(['y', 'z']);

    confirm.confirm.mockResolvedValueOnce(true);
    expect(await store.purgeNow(store.deleted()[0])).toBe(true);
    expect(confirm.confirm).toHaveBeenCalledTimes(2);
    expect(confirm.confirm.mock.calls[1][0]).toMatchObject({
      confirmLabel: COPY['C-LIST-14'],
      tone: 'danger',
    });
    expect(api['purge']).toHaveBeenCalledWith('y');
    expect(store.deleted().map((c) => c.id)).toEqual(['z']);
    // No copy kept for reading offline outlives it.
    expect(kept.clear).toHaveBeenCalledTimes(1);

    confirm.confirm.mockResolvedValueOnce(true);
    api['purge'].mockRejectedValueOnce(new Error('x'));
    expect(await store.purgeNow(store.deleted()[0])).toBe(false);
    expect(store.deleted().map((c) => c.id)).toEqual(['z']);
    expect(toasts.error).toHaveBeenCalled();
  });

  it('CHAT-LIST-6 and CHAT-LIST-13: message search returns hits', async () => {
    await store.searchMessages('sharpe');
    expect(store.hits()?.[0].conversationId).toBe('b');
  });

  describe('titles beyond the loaded pages', () => {
    const old = chat('old', '2026-01-05T08:00:00Z', { title: 'Old drawdown' });
    const filed = chat('filed', '2026-01-04T08:00:00Z', {
      title: 'Filed drawdown',
      archived: true,
    });
    interface Filter {
      q?: string;
      archived?: boolean;
    }

    beforeEach(() => {
      vi.useFakeTimers();
      api['page'].mockImplementation(async (_offset: number, filter: Filter = {}) => ({
        items: !filter.q
          ? [chat('a', '2026-12-06T08:00:00Z')]
          : filter.q !== 'drawdown'
            ? []
            : [filter.archived ? filed : old],
        nextCursor: null,
      }));
    });
    afterEach(() => vi.useRealTimers());

    it('CHAT-LIST-7 and CHAT-LIST-13: a title search asks the server too, archived chats included', async () => {
      await store.load();
      store.findTitles(' drawdown ');
      expect(store.findingTitles()).toBe(true);
      await vi.advanceTimersByTimeAsync(TITLE_WAIT_MS);
      expect(store.findingTitles()).toBe(false);
      expect(api['page']).toHaveBeenCalledWith(0, { q: 'drawdown' });
      expect(api['page']).toHaveBeenCalledWith(0, { q: 'drawdown', archived: true });
      expect(store.chats().map((c) => c.id)).toEqual(['a', 'old', 'filed']);
      // An archived chat found this way is not counted as one of the list's.
      expect(store.count()).toBe(2);
      // A refresh of the list during the search finds them again.
      await store.load();
      await vi.advanceTimersByTimeAsync(TITLE_WAIT_MS);
      expect(store.chats().map((c) => c.id)).toEqual(['a', 'old', 'filed']);
    });

    it('CHAT-LIST-13: fast typing asks once, for the last words', async () => {
      await store.load();
      api['page'].mockClear();
      store.findTitles('dr');
      store.findTitles('drawdown');
      await vi.advanceTimersByTimeAsync(TITLE_WAIT_MS);
      expect(api['page'].mock.calls.map((c) => c[1].q)).toEqual(['drawdown', 'drawdown']);
      store.findTitles('');
      expect(store.findingTitles()).toBe(false);
    });

    it('CHAT-LIST-13: a failed title search leaves the loaded chats to search', async () => {
      await store.load();
      api['page'].mockRejectedValue(new Error('offline'));
      store.findTitles('drawdown');
      await vi.advanceTimersByTimeAsync(TITLE_WAIT_MS);
      expect(store.findingTitles()).toBe(false);
      expect(store.state()).toBe('ready');
      expect(store.chats().map((c) => c.id)).toEqual(['a']);
    });
  });

  it('CHAT-LIST-6: a slow answer never replaces a newer search', async () => {
    let first!: (hits: unknown[]) => void;
    api['search'].mockReturnValueOnce(new Promise((done) => (first = done)));
    const slow = store.searchMessages('old words');
    await store.searchMessages('sharpe');
    first([]);
    await slow;
    expect(store.hits()).toHaveLength(1);
    // Typing again drops an answer still on its way.
    api['search'].mockReturnValueOnce(new Promise((done) => (first = done)));
    const late = store.searchMessages('late');
    store.clearSearch();
    first([]);
    await late;
    expect(store.hits()).toBeNull();
    expect(store.searching()).toBe(false);
  });

  it('CHAT-LIST-8: marks follow a refresh', async () => {
    await store.load();
    api['page'].mockResolvedValueOnce({
      items: [chat('a', '2026-12-06T08:00:00Z', { running: true, pendingOrders: 1 })],
      nextCursor: null,
    });
    await store.load();
    expect(store.chats()[0]).toMatchObject({ running: true, pendingOrders: 1 });
  });

  it('CHAT-FAIL-30: a delete tells other tabs; a chat deleted in another tab is marked gone', async () => {
    await store.load();
    await store.remove(store.chats()[0]);
    expect(tabs.postMessage).toHaveBeenCalledWith({ kind: 'deleted', id: 'a' });
    tabs.dispatchEvent(new MessageEvent('message', { data: { kind: 'deleted', id: 'b' } }));
    expect(store.goneElsewhere()).toBe('b');
    expect(store.chats()).toEqual([]);
    await store.restore('b');
    expect(store.goneElsewhere()).toBeNull();
  });

  describe('several changes at once', () => {
    /** An answer the test gives when it wants to. */
    function later<T>() {
      let give!: (v: T) => void;
      let fail!: (e: unknown) => void;
      const promise = new Promise<T>((resolve, reject) => ((give = resolve), (fail = reject)));
      return { promise, give, fail };
    }

    it('CHAT-LIST-2: a failed rename undoes only its own title', async () => {
      await store.load();
      const rename = later<ReturnType<typeof chat>>();
      api['update'].mockReturnValueOnce(rename.promise);
      const renaming = store.rename('b', 'New name');
      await store.remove(store.find('a')!);
      store.touch('b', { pinned: true });
      const title = chat('b', '2026-12-05T08:00:00Z').title;
      rename.fail(new Error('x'));
      expect(await renaming).toBe(false);
      expect(store.chats().map((c) => c.id)).toEqual(['b']);
      expect(store.find('b')).toMatchObject({ title, pinned: true });
    });

    it('CHAT-LIST-2: a failed rename keeps a title that came after it', async () => {
      await store.load();
      const rename = later<ReturnType<typeof chat>>();
      api['update'].mockReturnValueOnce(rename.promise);
      const renaming = store.rename('b', 'New name');
      store.touch('b', { title: 'Named by the server' });
      rename.fail(new Error('x'));
      await renaming;
      expect(store.find('b')?.title).toBe('Named by the server');
    });

    it('CHAT-LIST-3: a failed delete puts back only its own row, where it was', async () => {
      await store.load();
      const del = later<undefined>();
      api['delete'].mockReturnValueOnce(del.promise);
      const removing = store.remove(store.find('b')!);
      await flush();
      store.upsert(chat('new', '2026-12-07T08:00:00Z'));
      store.touch('a', { title: 'Later title' });
      del.fail(new Error('x'));
      expect(await removing).toBe(false);
      expect(store.chats().map((c) => c.id)).toEqual(['new', 'a', 'b']);
      expect(store.find('a')?.title).toBe('Later title');
    });

    it('CHAT-LIST-8: an older read of the list never replaces a newer one', async () => {
      const first = later<{ items: ReturnType<typeof chat>[]; nextCursor: null }>();
      api['page'].mockReturnValueOnce(first.promise);
      const slow = store.load();
      await store.load();
      first.give({ items: [chat('old', '2026-12-01T08:00:00Z')], nextCursor: null });
      await slow;
      expect(store.chats().map((c) => c.id)).toEqual(['a', 'b']);
      expect(store.hasMore()).toBe(true);
    });

    it('CHAT-LIST-8: an older read that fails says nothing over a newer one', async () => {
      const first = later<never>();
      api['page'].mockReturnValueOnce(first.promise);
      const slow = store.load();
      await store.load();
      first.fail(new Error('x'));
      await slow;
      expect(store.state()).toBe('ready');
      expect(store.error()).toBeNull();
    });
  });
});
