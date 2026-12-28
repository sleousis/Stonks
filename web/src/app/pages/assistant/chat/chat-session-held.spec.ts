import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import type { MockInstance } from 'vitest';

import { AssistantChatService } from '../../../api/assistant-chat.service';
import { AssistantKeysService } from '../../../api/assistant-keys.service';
import { ASSISTANT_STREAM } from '../../../api/assistant-stream';
import { SessionService } from '../../../core/auth/session.service';
import { ApiError } from '../../../core/http/api-error';
import { ToastService } from '../../../core/notify/toast.service';
import { ANNOUNCER, ATTACHMENTS_PORT, MODEL_PORT, SESSION_PORT } from '../contracts';
import { CHAT_FRAME_SCHEDULER, ChatSession, OFFLINE_HOLD_MS } from './chat-session';
import { DraftStore } from './draft-store';
import { FakeStream, T0, aSwitch, fakeAttachments, fakeModels, resetSeq } from './testing';

/**
 * One session serves every chat, so a message that waits (for the model, for
 * its files, for the network) must go to the chat it was written in, whichever
 * chat is open when the wait ends.
 */
describe('ChatSession: a message that waits goes to its own chat', () => {
  let api: Record<string, ReturnType<typeof vi.fn>>;
  let stream: FakeStream;
  let models: ReturnType<typeof fakeModels>;
  /** One tray per composer, as the real store keeps them. */
  let trays: Map<string, ReturnType<typeof fakeAttachments>>;
  let me: ReturnType<typeof signal<{ user_id: string } | null>>;
  let session: ChatSession;
  let drafts: DraftStore;
  let onLine: MockInstance<() => boolean>;

  function detail(id: string, partial: Record<string, unknown> = {}) {
    return {
      id,
      title: id,
      createdAt: '2026-12-05T10:00:00Z',
      updatedAt: '2026-12-05T10:00:00Z',
      lastSeq: 0,
      model: 'qwen',
      messages: [],
      queue: { conversationId: id, items: [] },
      ...partial,
    };
  }

  const row = (id: number, text = `m${id}`) => ({
    id,
    role: 'user',
    content: text,
    createdAt: '2026-12-05T10:00:00Z',
  });

  function tray(key: string): ReturnType<typeof fakeAttachments> {
    if (!trays.has(key)) trays.set(key, fakeAttachments());
    return trays.get(key)!;
  }

  const readyChip = (id: string) => ({
    id,
    attachmentId: id,
    kind: 'text' as const,
    name: `${id}.txt`,
    sizeBytes: 3,
    state: 'ready' as const,
    seenByModel: true,
  });

  const out = (text: string, attachmentIds: string[] = []) => ({
    text,
    attachmentIds,
    contextRefs: [],
  });

  /** The page loaded again: a new session, with what the browser kept. */
  function reload(): void {
    session.dispose();
    session = TestBed.runInInjectionContext(() => new ChatSession());
  }

  function switchModel(status: 'loading' | 'ready' | 'failed'): void {
    models.current.set(
      aSwitch({
        status,
        ...(status === 'loading' ? {} : { finishedAt: T0 }),
        ...(status === 'failed' ? { errorCode: 'low_memory', error: 'x' } : {}),
      }),
    );
    TestBed.tick();
  }

  const sentTo = () =>
    api['send'].mock.calls.map((c) => [c[0], (c[1] as { text: string }).text] as const);

  beforeEach(() => {
    resetSeq();
    localStorage.clear();
    sessionStorage.clear();
    trays = new Map();
    me = signal<{ user_id: string } | null>({ user_id: 'u1' });
    api = {
      detail: vi.fn(async (id: string) => detail(id)),
      send: vi.fn(async (_id: string, body: { clientMessageId: string }) => ({
        message: { ...row(1), clientMessageId: body.clientMessageId },
        turn: { id: 'trn_1', kind: 'message', status: 'running' },
      })),
      create: vi.fn(async () => ({ id: 'cnv_new' })),
      stop: vi.fn(async () => undefined),
      updateSettings: vi.fn(async () => ({})),
    };
    stream = new FakeStream();
    models = fakeModels();
    TestBed.configureTestingModule({
      providers: [
        ChatSession,
        { provide: AssistantChatService, useValue: api },
        { provide: AssistantKeysService, useValue: { setMode: vi.fn(async () => undefined) } },
        { provide: ASSISTANT_STREAM, useValue: stream },
        { provide: SESSION_PORT, useValue: { reauthenticate: vi.fn(async () => true) } },
        { provide: SessionService, useValue: { me } },
        {
          provide: ATTACHMENTS_PORT,
          useValue: {
            chips: (key: string) => tray(key).chipsSig,
            pendingCount: (key: string) => tray(key).pending,
            takeReady: (key: string) => tray(key).takeReady(key),
            restore: (key: string, ids: string[]) => tray(key).restore(key, ids),
          },
        },
        { provide: MODEL_PORT, useValue: models },
        { provide: CHAT_FRAME_SCHEDULER, useValue: (cb: () => void) => (cb(), () => undefined) },
      ],
    });
    vi.spyOn(TestBed.inject(ANNOUNCER), 'announce').mockImplementation(() => undefined);
    onLine = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(true);
    drafts = TestBed.inject(DraftStore);
    session = TestBed.inject(ChatSession);
  });

  afterEach(() => {
    session.dispose();
    onLine.mockRestore();
    vi.useRealTimers();
  });

  it('CHAT-MODEL-8: held for the model, it goes to its chat and leaves the open one alone', async () => {
    await session.open('cnv_a', 'cnv_a');
    switchModel('loading');
    await session.send(out('for A'));
    await session.open('cnv_b', 'cnv_b');
    switchModel('ready');
    await vi.waitFor(() => expect(api['send']).toHaveBeenCalledTimes(1));
    expect(sentTo()).toEqual([['cnv_a', 'for A']]);
    await Promise.resolve();
    expect(session.messages()).toHaveLength(0);
    expect(session.isRunning()).toBe(false);
  });

  it('CHAT-MODEL-8: a failed model puts it back in its own box, never in the open one', async () => {
    await session.open('cnv_a', 'cnv_a');
    drafts.saveNow('cnv_a', { text: 'more', attachmentIds: [] });
    switchModel('loading');
    await session.send(out('for A', ['att_1']));
    await session.open('cnv_b', 'cnv_b');
    switchModel('failed');
    expect(api['send']).not.toHaveBeenCalled();
    expect(session.returned()).toBeNull();
    expect(drafts.load('cnv_a')).toEqual({ text: 'for A\n\nmore', attachmentIds: ['att_1'] });
    expect(drafts.load('cnv_b').text).toBe('');
    // Nothing on screen would say so otherwise.
    expect(TestBed.inject(ToastService).toasts()[0].message).toContain('Not sent');
  });

  it('CHAT-CONV-20: held in a new chat, it makes that chat as it was set and does not move you', async () => {
    await session.open(null, 'new');
    session.newChatMode('research');
    session.newChatTemporary(true);
    await session.setThinking(true);
    await session.setModel('qwen');
    switchModel('loading');
    await session.send(out('in a new chat'));
    // The other chat has its own settings, which the composer hands on.
    session.newChatTemporary(false);
    await session.open('cnv_b', 'cnv_b');
    session.newChatMode('auto');
    switchModel('ready');
    await vi.waitFor(() => expect(api['send']).toHaveBeenCalledTimes(1));
    expect(sentTo()).toEqual([['cnv_new', 'in a new chat']]);
    expect(api['create']).toHaveBeenCalledTimes(1);
    expect(api['create'].mock.calls[0][0]).toEqual({
      thinking: true,
      model: 'qwen',
      mode: 'research',
      temporary: true,
    });
    expect(session.created()).toBeNull();
    expect(session.stored()).toBe('cnv_new');
    expect(session.state().conversationId).toBe('cnv_b');
    expect(stream.current.conversationId).toBe('cnv_b');
  });

  it('CHAT-CONV-20: two messages held in one new chat make one chat', async () => {
    await session.open(null, 'new');
    await session.setModel('qwen');
    switchModel('loading');
    await session.send(out('one'));
    await session.open('cnv_b', 'cnv_b');
    await session.open(null, 'new');
    expect(session.messages().map((m) => m.text)).toEqual(['one']);
    await session.send(out('two'));
    await session.open('cnv_b', 'cnv_b');
    switchModel('ready');
    await vi.waitFor(() => expect(api['send']).toHaveBeenCalledTimes(2));
    expect(api['create']).toHaveBeenCalledTimes(1);
    expect(sentTo()).toEqual([
      ['cnv_new', 'one'],
      ['cnv_new', 'two'],
    ]);
  });

  it('CHAT-PRIV-9: a temporary chat you leave while its first message queues up stays temporary', async () => {
    await session.open('cnv_a', 'cnv_a');
    let answer!: (v: unknown) => void;
    api['send'].mockImplementationOnce(() => new Promise((resolve) => (answer = resolve)));
    const slow = session.send(out('for A'));
    await vi.waitFor(() => expect(api['send']).toHaveBeenCalledTimes(1));
    await session.open(null, 'new');
    session.newChatTemporary(true);
    const next = session.send(out('keep this out of the list'));
    // The page takes the switch back as it opens the other chat.
    session.newChatTemporary(false);
    await session.open('cnv_b', 'cnv_b');
    answer({ message: row(1), turn: { id: 'trn_a', kind: 'message', status: 'running' } });
    await Promise.all([slow, next]);
    expect(api['create'].mock.calls[0][0]).toMatchObject({ temporary: true });
    expect(sentTo()[1]).toEqual(['cnv_new', 'keep this out of the list']);
  });

  it('CHAT-CONV-20: back in that new chat, it is set as you left it', async () => {
    await session.open(null, 'new');
    await session.setThinking(true);
    await session.setMode('research');
    await session.setModel('qwen');
    switchModel('loading');
    await session.send(out('one'));
    await session.open('cnv_b', 'cnv_b');
    await session.open(null, 'new');
    expect(session.state().conversation.thinking).toBe(true);
    expect(session.mode()).toBe('research');
    expect(session.messages().map((m) => [m.text, m.local])).toEqual([['one', 'held_model']]);
  });

  it('CHAT-FAIL-27: held for its files, it goes with its own files, not those of the open chat', async () => {
    vi.useFakeTimers();
    await session.open('cnv_a', 'cnv_a');
    tray('cnv_a').pending.set(1);
    await session.send(out('see file'));
    await session.open('cnv_b', 'cnv_b');
    tray('cnv_b').chipsSig.set([readyChip('att_b')]);
    await vi.advanceTimersByTimeAsync(400);
    expect(api['send']).not.toHaveBeenCalled();
    tray('cnv_a').chipsSig.set([readyChip('att_a')]);
    tray('cnv_a').pending.set(0);
    await vi.advanceTimersByTimeAsync(400);
    expect(sentTo()).toEqual([['cnv_a', 'see file']]);
    expect(api['send'].mock.calls[0][1].attachmentIds).toEqual(['att_a']);
    expect(tray('cnv_b').chipsSig()).toHaveLength(1);
  });

  it('CHAT-CONV-24: held offline, it goes to its chat when the network is back', async () => {
    await session.open('cnv_a', 'cnv_a');
    onLine.mockReturnValue(false);
    await session.send(out('later'));
    await session.open('cnv_b', 'cnv_b');
    onLine.mockReturnValue(true);
    await session.flushOffline();
    expect(sentTo()).toEqual([['cnv_a', 'later']]);
    expect(session.messages()).toHaveLength(0);
  });

  it('shows the held message again when its chat is opened, with a working Cancel', async () => {
    await session.open('cnv_a', 'cnv_a');
    switchModel('loading');
    await session.send(out('for A'), 'cm-a');
    await session.open('cnv_b', 'cnv_b');
    expect(session.messages()).toHaveLength(0);
    api['detail'].mockResolvedValueOnce(detail('cnv_a', { messages: [row(7, 'before')] }));
    await session.open('cnv_a', 'cnv_a');
    expect(session.messages().map((m) => [m.text, m.local])).toEqual([
      ['before', null],
      ['for A', 'held_model'],
    ]);
    session.cancelHeld('cm-a');
    expect(session.returned()?.text).toBe('for A');
    switchModel('ready');
    await Promise.resolve();
    expect(api['send']).not.toHaveBeenCalled();
  });

  it('CHAT-CONV-19: a send refused after you left its chat waits in that chat as unsent text', async () => {
    await session.open('cnv_a', 'cnv_a');
    let refuse!: (e: unknown) => void;
    api['send'].mockImplementationOnce(() => new Promise((_, reject) => (refuse = reject)));
    const sending = session.send(out('do not lose me'));
    await vi.waitFor(() => expect(api['send']).toHaveBeenCalled());
    await session.open('cnv_b', 'cnv_b');
    refuse(new ApiError(500, 'Error', 'Boom'));
    await sending;
    expect(drafts.load('cnv_a').text).toBe('do not lose me');
    expect(session.returned()).toBeNull();
    expect(session.messages()).toHaveLength(0);
  });

  it('CHAT-STREAM-4: an answer to a send of the last chat never starts a turn in the open one', async () => {
    await session.open('cnv_a', 'cnv_a');
    let answer!: (v: unknown) => void;
    api['send'].mockImplementationOnce(() => new Promise((resolve) => (answer = resolve)));
    const sending = session.send(out('for A'));
    await vi.waitFor(() => expect(api['send']).toHaveBeenCalled());
    await session.open('cnv_b', 'cnv_b');
    answer({ message: row(1), turn: { id: 'trn_a', kind: 'message', status: 'running' } });
    await sending;
    expect(session.isRunning()).toBe(false);
  });

  describe('after the page was loaded again (CHAT-CONV-24)', () => {
    async function holdOfflineAndReload(): Promise<void> {
      await session.open('cnv_a', 'cnv_a');
      onLine.mockReturnValue(false);
      await session.send(out('later', ['att_1']), 'cm-o');
      reload();
    }

    it('still offline, the message waits in its chat and is sent once', async () => {
      await holdOfflineAndReload();
      await session.open('cnv_b', 'cnv_b');
      expect(session.messages()).toHaveLength(0);
      await session.open('cnv_a', 'cnv_a');
      expect(session.messages().map((m) => [m.text, m.local])).toEqual([['later', 'held_offline']]);
      onLine.mockReturnValue(true);
      await session.flushOffline();
      await session.flushOffline();
      expect(sentTo()).toEqual([['cnv_a', 'later']]);
      expect(api['send'].mock.calls[0][1]).toMatchObject({
        clientMessageId: 'cm-o',
        attachmentIds: ['att_1'],
      });
      reload();
      await session.open('cnv_a', 'cnv_a');
      expect(session.messages()).toHaveLength(0);
    });

    it('CHAT-CONV-20: loaded again between two messages of a new chat, both go to that one chat', async () => {
      await session.open(null, 'new');
      onLine.mockReturnValue(false);
      await session.send(out('one'));
      await session.send(out('two'));
      onLine.mockReturnValue(true);
      api['send'].mockImplementationOnce(() => new Promise(() => undefined));
      void session.flushOffline();
      await vi.waitFor(() => expect(api['send']).toHaveBeenCalledTimes(1));
      reload();
      await session.open('cnv_b', 'cnv_b');
      await vi.waitFor(() => expect(api['send']).toHaveBeenCalledTimes(2));
      expect(api['create']).toHaveBeenCalledTimes(1);
      expect(sentTo()).toEqual([
        ['cnv_new', 'one'],
        ['cnv_new', 'two'],
      ]);
    });

    it('online already, it goes at once', async () => {
      await holdOfflineAndReload();
      onLine.mockReturnValue(true);
      await session.open('cnv_b', 'cnv_b');
      await vi.waitFor(() => expect(api['send']).toHaveBeenCalledTimes(1));
      expect(sentTo()).toEqual([['cnv_a', 'later']]);
    });

    it('after 5 minutes it is unsent text in its chat again', async () => {
      vi.useFakeTimers();
      await holdOfflineAndReload();
      await vi.advanceTimersByTimeAsync(OFFLINE_HOLD_MS + 1);
      onLine.mockReturnValue(true);
      await session.open('cnv_b', 'cnv_b');
      await vi.advanceTimersByTimeAsync(10);
      expect(api['send']).not.toHaveBeenCalled();
      expect(session.returned()).toBeNull();
      expect(drafts.load('cnv_a')).toEqual({ text: 'later', attachmentIds: ['att_1'] });
    });

    it('a message that waited for the model is unsent text again, not lost', async () => {
      await session.open('cnv_a', 'cnv_a');
      switchModel('loading');
      await session.send(out('for A'));
      reload();
      await session.open('cnv_a', 'cnv_a');
      expect(session.returned()?.text).toBe('for A');
      expect(api['send']).not.toHaveBeenCalled();
    });

    it('started without a network, it waits until Stonks says who is there', async () => {
      await holdOfflineAndReload();
      me.set(null);
      await session.open('cnv_a', 'cnv_a');
      TestBed.tick();
      expect(session.messages()).toHaveLength(0);
      onLine.mockReturnValue(true);
      me.set({ user_id: 'u1' });
      TestBed.tick();
      await vi.waitFor(() => expect(api['send']).toHaveBeenCalledTimes(1));
      expect(sentTo()).toEqual([['cnv_a', 'later']]);
    });

    it('another person in the same tab never gets it', async () => {
      await holdOfflineAndReload();
      me.set({ user_id: 'u2' });
      onLine.mockReturnValue(true);
      await session.open('cnv_a', 'cnv_a');
      await new Promise((r) => setTimeout(r));
      expect(api['send']).not.toHaveBeenCalled();
      expect(session.messages()).toHaveLength(0);
      expect(session.returned()).toBeNull();
    });
  });

  describe('answers that come after you opened another chat', () => {
    it('CHAT-STATE-5: an older page of the last chat is dropped, and the open chat can load its own', async () => {
      api['detail'].mockImplementation(async (id: string) =>
        detail(id, { hasMore: true, messages: [row(id === 'cnv_a' ? 50 : 90)] }),
      );
      await session.open('cnv_a', 'cnv_a');
      let late!: (v: unknown) => void;
      api['detail'].mockImplementationOnce(() => new Promise((resolve) => (late = resolve)));
      const older = session.loadOlder();
      await session.open('cnv_b', 'cnv_b');
      expect(session.loadingOlder()).toBe(false);
      late(detail('cnv_a', { hasMore: false, messages: [row(49)] }));
      await older;
      expect(session.messages().map((m) => m.id)).toEqual([90]);
      expect(session.hasMore()).toBe(true);
      expect(session.olderError()).toBeNull();
    });

    it('a chat that fails to load says so only while it is open', async () => {
      let refuse!: (e: unknown) => void;
      api['detail'].mockImplementationOnce(() => new Promise((_, reject) => (refuse = reject)));
      const first = session.open('cnv_a', 'cnv_a');
      let answer!: (v: unknown) => void;
      api['detail'].mockImplementationOnce(() => new Promise((resolve) => (answer = resolve)));
      const second = session.open('cnv_b', 'cnv_b');
      refuse(new ApiError(500, 'Error', 'Boom'));
      await first;
      expect(session.loadError()).toBeNull();
      expect(session.loading()).toBe(true);
      answer(detail('cnv_b'));
      await second;
      expect(session.loading()).toBe(false);
    });

    it('the same chat opened twice keeps one stream', async () => {
      let first!: (v: unknown) => void;
      api['detail'].mockImplementationOnce(() => new Promise((resolve) => (first = resolve)));
      const a = session.open('cnv_a', 'cnv_a');
      await session.open('cnv_b', 'cnv_b');
      await session.open('cnv_a', 'cnv_a');
      first(detail('cnv_a'));
      await a;
      expect(stream.opens.filter((o) => !o.closed)).toHaveLength(1);
    });

    it('CHAT-CONV-20: a chat made earlier is opened again from the list, not taken for the new one', async () => {
      await session.open(null, 'new');
      await session.send(out('Hi'));
      expect(session.created()).toBe('cnv_new');
      await session.open(null, 'new');
      expect(session.created()).toBeNull();
    });
  });
});
