import { TestBed } from '@angular/core/testing';

import { AssistantChatService } from '../../../api/assistant-chat.service';
import type { QueueItem } from '../../../api/assistant-events';
import { ASSISTANT_STREAM } from '../../../api/assistant-stream';
import { ApiError } from '../../../core/http/api-error';
import { ToastService } from '../../../core/notify/toast.service';
import { ANNOUNCER, ATTACHMENTS_PORT, SESSION_PORT } from '../contracts';
import { CHAT_FRAME_SCHEDULER, ChatSession, HIDDEN_REST_MS, OFFLINE_HOLD_MS } from './chat-session';
import { answerText } from './chat-state';
import { COPY } from './copy';
import { endingView } from './ending-line';
import { statusLine } from './status-line';
import { FakeStream, T0, answerScript, ev, fakeAttachments, resetSeq } from './testing';

function detail(partial: Record<string, unknown> = {}) {
  return {
    id: 'cnv_1',
    title: 'Chat',
    createdAt: '2026-12-05T10:00:00Z',
    updatedAt: '2026-12-05T10:00:00Z',
    lastSeq: 0,
    messages: [],
    queue: { conversationId: 'cnv_1', items: [] },
    ...partial,
  };
}

describe('ChatSession', () => {
  let api: Record<string, ReturnType<typeof vi.fn>>;
  let stream: FakeStream;
  let reauth: ReturnType<typeof vi.fn>;
  let attachments: ReturnType<typeof fakeAttachments>;
  let session: ChatSession;
  let said: string[];

  beforeEach(() => {
    resetSeq();
    api = {
      detail: vi.fn(async () => detail()),
      send: vi.fn(async (_id: string, body: { clientMessageId: string }) => ({
        message: {
          id: 1,
          role: 'user',
          content: 'x',
          createdAt: '2026-12-05T10:00:00Z',
          clientMessageId: body.clientMessageId,
        },
        turn: { id: 'trn_1', kind: 'message', status: 'running' },
      })),
      create: vi.fn(async () => ({ id: 'cnv_new' })),
      stop: vi.fn(async () => undefined),
      returnQueue: vi.fn(async () => []),
      removeQueueItem: vi.fn(async () => undefined),
      updateQueueItem: vi.fn(async () => undefined),
      holdQueueItem: vi.fn(async () => undefined),
      releaseQueueItem: vi.fn(async () => undefined),
      updateSettings: vi.fn(async () => ({})),
    };
    stream = new FakeStream();
    reauth = vi.fn(async () => true);
    attachments = fakeAttachments();
    said = [];
    TestBed.configureTestingModule({
      providers: [
        ChatSession,
        { provide: AssistantChatService, useValue: api },
        { provide: ASSISTANT_STREAM, useValue: stream },
        { provide: SESSION_PORT, useValue: { reauthenticate: reauth } },
        { provide: ATTACHMENTS_PORT, useValue: attachments },
        { provide: CHAT_FRAME_SCHEDULER, useValue: (cb: () => void) => (cb(), () => undefined) },
      ],
    });
    vi.spyOn(TestBed.inject(ANNOUNCER), 'announce').mockImplementation((t) => void said.push(t));
    session = TestBed.inject(ChatSession);
  });

  afterEach(() => {
    session.dispose();
    vi.useRealTimers();
  });

  it('CHAT-FAIL-4, CHAT-STREAM-4, CHAT-CONV-3: a chat opened mid-turn shows the turn running (status, Stop) and later text lands in its answer', async () => {
    // The page opens the chat after RUN_STARTED was already sent (a new chat
    // gets its id on first send): the detail names the running turn.
    api['detail'].mockResolvedValue(
      detail({
        lastSeq: 5,
        runningTurn: { id: 'trn_9', startedAt: '2026-12-05T10:00:00Z', kind: 'message' },
        messages: [
          {
            id: 39,
            role: 'user',
            content: 'Hi',
            createdAt: '2026-12-05T10:00:00Z',
            clientMessageId: 'c1',
            turnId: 'trn_9',
          },
        ],
      }),
    );
    await session.open('cnv_1', 'cnv_1');
    expect(session.isRunning()).toBe(true);
    // No guessed phase (F2): the line says the answer is starting until the server says more.
    expect(statusNow(Date.now())?.text).toBe(COPY['C-STAT-start']);
    stream.emit(
      ev({ type: 'TEXT_MESSAGE_START', messageId: 40, runId: 'trn_9', role: 'assistant', seq: 6 }),
      ev({ type: 'TEXT_MESSAGE_CONTENT', messageId: 40, runId: 'trn_9', delta: 'Hello', seq: 7 }),
    );
    session.flush();
    const answer = session.state().messages.find((m) => m.role === 'assistant');
    expect(answer && answerText(answer)).toBe('Hello');
  });

  it('opens the stream after the detail at its lastSeq', async () => {
    api['detail'].mockResolvedValue(detail({ lastSeq: 17 }));
    await session.open('cnv_1', 'cnv_1');
    expect(stream.current.lastSeq).toBe(17);
  });

  it('CHAT-TOOL-9: Undo runs once, and the row and the change list then say Undone', async () => {
    const change = { summary: 'Created price alert for AAPL.US', link: '/alerts', undo: true };
    api['detail'].mockResolvedValue(
      detail({
        messages: [
          { id: 1, role: 'user', content: 'alert me', createdAt: '2026-12-05T10:00:00Z' },
          {
            id: 2,
            role: 'assistant',
            content: 'Alert set.',
            createdAt: '2026-12-05T10:00:01Z',
            turnId: 'trn_1',
            toolCalls: [{ id: 'w1', name: 'create_price_alert', arguments: { ticker: 'AAPL.US' } }],
            meta: {
              tools: [
                {
                  toolCallId: 'w1',
                  tool: 'create_price_alert',
                  label: 'Create a price alert',
                  badge: 'changes',
                  status: 'done',
                  change,
                },
              ],
              outcome: {
                runId: 'trn_1',
                changes: [{ ...change, toolCallId: 'w1' }],
                suggestedOrders: 0,
                ordersPlaced: 0,
              },
            },
          },
        ],
      }),
    );
    await session.open('cnv_1', 'cnv_1');
    expect(session.state().tools['w1'].meta?.change?.undo).toBe(true);
    api['undoToolCall'] = vi.fn(async () => ({ toolCallId: 'w1', undone: true, summary: '' }));
    expect(await session.undoChange('w1')).toBeNull();
    expect(api['undoToolCall']).toHaveBeenCalledWith('cnv_1', 'w1');
    const s = session.state();
    expect(s.tools['w1'].meta?.change).toMatchObject({ undo: false, undone: true });
    const outcome = s.messages.find((m) => m.outcome)?.outcome;
    expect(outcome?.changes[0]).toMatchObject({ undo: false, undone: true });
  });

  it('CHAT-TOOL-9: a failed Undo says why and leaves Undo there', async () => {
    await session.open('cnv_1', 'cnv_1');
    api['undoToolCall'] = vi.fn(async () => {
      throw new ApiError(409, 'Conflict', 'Could not undo: the alert is gone', [], 'undo_failed');
    });
    expect(await session.undoChange('w1')).toContain('the alert is gone');
    api['undoToolCall'] = vi.fn(async () => {
      throw new ApiError(500, 'Error', 'boom', [], null);
    });
    expect(await session.undoChange('w1')).toBe('Cannot undo right now. Try again.');
  });

  it('CHAT-CONV-19: the bubble shows within 100 ms of send, before the server answers', async () => {
    await session.open('cnv_1', 'cnv_1');
    let release!: () => void;
    api['send'].mockImplementation(
      () =>
        new Promise((r) => (release = () => r({ message: { id: 1, createdAt: '' }, turn: null }))),
    );
    const t = performance.now();
    void session.send({ text: 'How is AAPL?', attachmentIds: [], contextRefs: [] });
    await Promise.resolve();
    expect(performance.now() - t).toBeLessThan(100);
    expect(session.messages().map((m) => m.text)).toEqual(['How is AAPL?']);
    expect(session.messages()[0].local).toBe('sending');
    // The post goes after any earlier send has its answer (CHAT-QUEUE-1).
    await vi.waitFor(() => expect(api['send']).toHaveBeenCalled());
    release();
  });

  /** The status line's input as stk-chat-view builds it from the session. */
  function statusNow(now: number) {
    const s = session.state();
    const answer = s.run ? s.messages.find((m) => m.key === s.run!.answerKey) : null;
    return statusLine({
      status: s.status,
      running: s.run !== null,
      sending: s.messages.some((m) => m.local === 'sending'),
      hasWork: !!answer?.parts.some((p) => p.kind !== 'text' || p.text.length > 0),
      connection: session.connection(),
      maxSteps: 8,
      runStartedAt: s.run?.startedAt ?? null,
      now,
      stopping: session.stopping(),
      stopError: session.stopError(),
      modelLoadingSince: null,
    });
  }

  it('CHAT-STREAM-4: a waiting indicator with Stop shows within 1 s of send, before any stream event', async () => {
    // Incident 2026-12-08: "Test" sent from a phone, answer stored after 21 s,
    // and the console showed nothing at all while it waited.
    await session.open('cnv_1', 'cnv_1');
    const t = performance.now();
    const sending = session.send({ text: 'Test', attachmentIds: [], contextRefs: [] });
    await Promise.resolve();
    expect(statusNow(Date.now())?.text.length).toBeGreaterThan(0);
    await sending;
    const v = statusNow(Date.now())!;
    expect(performance.now() - t).toBeLessThan(1000);
    expect(stream.current.handlers).toBeDefined();
    expect(session.isRunning()).toBe(true);
    expect(v.text).toBe(COPY['C-STAT-start']);
    // Still shown while no event comes for a long while (a slow model load)
    expect(statusNow(Date.now() + 20_000)?.text.length).toBeGreaterThan(0);
  });

  it('CHAT-STREAM-4: the reply renders when the turn stream ends, without a reload', async () => {
    await session.open('cnv_1', 'cnv_1');
    await session.send({ text: 'Test', attachmentIds: [], contextRefs: [] });
    stream.emit(...answerScript('trn_1', 1, 2, ['Hello ', 'there.']));
    session.flush();
    stream.end(null);
    const answer = session.messages().find((m) => m.role === 'assistant')!;
    expect(answerText(answer)).toBe('Hello there.');
    expect(answer.ending).toBe('answered');
    expect(session.isRunning()).toBe(false);
  });

  it('CHAT-STREAM-4: a stream that ends mid-turn with no events still shows the stored reply, without a reload', async () => {
    // The stream closed while the turn ran and none of its events reached the
    // page (a proxy that buffers, a phone that slept): the stored reply must
    // still show, from the detail, without waiting for a manual reload.
    await session.open('cnv_1', 'cnv_1');
    await session.send({ text: 'Test', attachmentIds: [], contextRefs: [] });
    expect(session.isRunning()).toBe(true);
    api['detail'].mockResolvedValue(
      detail({
        lastSeq: 9,
        messages: [
          {
            id: 1,
            role: 'user',
            content: 'Test',
            createdAt: '2026-12-08T11:06:54Z',
            turnId: 'trn_1',
          },
          {
            id: 2,
            role: 'assistant',
            content: 'Test received.',
            createdAt: '2026-12-08T11:07:15Z',
            turnId: 'trn_1',
          },
        ],
      }),
    );
    stream.end(null);
    await vi.waitFor(() => expect(session.isRunning()).toBe(false), { timeout: 900 });
    const answer = session.messages().find((m) => m.role === 'assistant')!;
    expect(answerText(answer)).toBe('Test received.');
  });

  it('CHAT-STREAM-4: a turn stored as failed shows its error, not an empty chat', async () => {
    // Owner incident 2026-12-08: message 13 stored with status failed and
    // meta.error "Something went wrong while answering.", and the console
    // showed nothing.
    await session.open('cnv_1', 'cnv_1');
    await session.send({ text: 'Test', attachmentIds: [], contextRefs: [] });
    api['detail'].mockResolvedValue(
      detail({
        lastSeq: 9,
        messages: [
          {
            id: 12,
            role: 'user',
            content: 'Test',
            createdAt: '2026-12-08T11:06:54Z',
            turnId: 'trn_1',
          },
          {
            id: 13,
            role: 'assistant',
            content: '',
            status: 'failed',
            createdAt: '2026-12-08T11:07:15Z',
            turnId: 'trn_1',
            meta: { error: { code: 'internal', message: 'Something went wrong while answering.' } },
          },
        ],
      }),
    );
    stream.end(null);
    await vi.waitFor(() => expect(session.isRunning()).toBe(false), { timeout: 900 });
    const answer = session.messages().find((m) => m.role === 'assistant')!;
    expect(answer.error?.message).toBe('Something went wrong while answering.');
    const view = endingView(answer.ending, answer.error, answer.outcome, 8, false)!;
    expect(view.failure).toBe(true);
    expect(view.text).toBe('Something went wrong while answering.');
    expect(view.action).toBe('retry');
  });

  function storedReply(partial: Record<string, unknown> = {}) {
    return detail({
      id: 'cnv_new',
      title: 'Test chat',
      lastSeq: 9,
      messages: [
        {
          id: 20,
          role: 'user',
          content: 'TEST',
          createdAt: '2026-12-08T21:03:43Z',
          turnId: 'trn_1',
        },
        {
          id: 21,
          role: 'assistant',
          content: 'Test received.',
          createdAt: '2026-12-08T21:03:45Z',
          turnId: 'trn_1',
        },
      ],
      ...partial,
    });
  }

  it('CHAT-STREAM-4, P49: a new chat whose stream never delivers still shows the stored reply and title', async () => {
    // Incident 2026-12-08 21:03: New chat, "TEST", reply stored at 21:03:45,
    // and the console kept "Still waiting for the first word" with the list
    // still on "New chat". The stream stayed open and silent.
    vi.useFakeTimers();
    await session.open(null, 'new');
    await session.send({ text: 'TEST', attachmentIds: [], contextRefs: [] });
    expect(stream.current.conversationId).toBe('cnv_new');
    expect(session.isRunning()).toBe(true);
    api['detail'].mockResolvedValue(storedReply());
    await vi.advanceTimersByTimeAsync(4_900);
    expect(api['detail']).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(200);
    expect(api['detail']).toHaveBeenCalledTimes(1);
    expect(api['detail'].mock.calls[0][0]).toBe('cnv_new');
    expect(session.isRunning()).toBe(false);
    const answer = session.messages().find((m) => m.role === 'assistant')!;
    expect(answerText(answer)).toBe('Test received.');
    expect(session.title()).toBe('Test chat');
    // Nothing runs any more: no more reads.
    await vi.advanceTimersByTimeAsync(120_000);
    expect(api['detail']).toHaveBeenCalledTimes(1);
  });

  it('P49: while the turn still runs and the stream is silent, the stored chat is read again with backoff', async () => {
    vi.useFakeTimers();
    await session.open(null, 'new');
    await session.send({ text: 'TEST', attachmentIds: [], contextRefs: [] });
    api['detail'].mockResolvedValue(
      detail({
        id: 'cnv_new',
        lastSeq: 1,
        runningTurn: { id: 'trn_1', startedAt: '2026-12-08T21:03:43Z', kind: 'message' },
      }),
    );
    await vi.advanceTimersByTimeAsync(5_000);
    expect(api['detail']).toHaveBeenCalledTimes(1);
    expect(session.isRunning()).toBe(true);
    await vi.advanceTimersByTimeAsync(9_900);
    expect(api['detail']).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(100);
    expect(api['detail']).toHaveBeenCalledTimes(2);
    api['detail'].mockResolvedValue(storedReply());
    await vi.advanceTimersByTimeAsync(20_000);
    expect(api['detail']).toHaveBeenCalledTimes(3);
    expect(session.isRunning()).toBe(false);
    expect(answerText(session.messages().find((m) => m.role === 'assistant')!)).toBe(
      'Test received.',
    );
  });

  it('P49: a stream that keeps delivering events is not read again from the store', async () => {
    vi.useFakeTimers();
    await session.open('cnv_1', 'cnv_1');
    api['detail'].mockClear();
    await session.send({ text: 'Test', attachmentIds: [], contextRefs: [] });
    const script = answerScript('trn_1', 1, 2, ['a', 'b', 'c', 'd', 'e', 'f']);
    for (const e of script.slice(0, -1)) {
      await vi.advanceTimersByTimeAsync(3_000);
      stream.emit(e);
      session.flush();
    }
    expect(api['detail']).not.toHaveBeenCalled();
  });

  it('CHAT-CONV-19: a failed send marks the bubble Not sent and keeps text and chips for Retry with the same id', async () => {
    await session.open('cnv_1', 'cnv_1');
    api['send'].mockRejectedValueOnce(new ApiError(500, 'Error', 'Boom'));
    await session.send({ text: 'Keep me', attachmentIds: ['att_1'], contextRefs: [] }, 'cm-fixed');
    const bubble = session.messages()[0];
    expect(bubble.local).toBe('failed');
    expect(bubble.text).toBe('Keep me');
    expect(bubble.attachmentIds).toEqual(['att_1']);
    await session.retrySend('cm-fixed');
    expect(api['send'].mock.calls[1][1].clientMessageId).toBe('cm-fixed');
    expect(session.messages()[0].local).toBeNull();
  });

  it('CHAT-CONV-19: Edit on a failed bubble returns its text to the composer', async () => {
    await session.open('cnv_1', 'cnv_1');
    api['send'].mockRejectedValueOnce(new ApiError(500, 'Error', 'Boom'));
    await session.send({ text: 'Fix me', attachmentIds: [], contextRefs: [] }, 'cm-x');
    session.editFailed('cm-x');
    expect(session.returned()?.text).toBe('Fix me');
    expect(session.messages()).toHaveLength(0);
  });

  it('CHAT-CONV-20: a new chat is created only on its first send', async () => {
    await session.open(null, 'new');
    expect(api['create']).not.toHaveBeenCalled();
    await session.send({ text: 'Hi', attachmentIds: [], contextRefs: [] });
    expect(api['create']).toHaveBeenCalledTimes(1);
    expect(session.created()).toBe('cnv_new');
    expect(api['send'].mock.calls[0][0]).toBe('cnv_new');
  });

  it('spec 5.5: a new chat is created in the mode its pill shows (Ask before changes)', async () => {
    // ACHAT-E2E-11 found a new chat created with no mode: the pill read Ask
    // before changes while the server ran changes without asking.
    await session.open(null, 'new');
    expect(session.mode()).toBe('ask');
    await session.send({ text: 'Hi', attachmentIds: [], contextRefs: [] });
    expect(api['create'].mock.calls[0][0]).toMatchObject({ mode: 'ask' });
  });

  it('CHAT-SAFE-6: a new chat takes the mode the composer shows (a viewer: research)', async () => {
    await session.open(null, 'new');
    session.newChatMode('research');
    await session.send({ text: 'Hi', attachmentIds: [], contextRefs: [] });
    expect(api['create'].mock.calls[0][0]).toMatchObject({ mode: 'research' });
  });

  it('CHAT-PRIV-9: a chat made with the Temporary chat toggle on is created temporary', async () => {
    await session.open(null, 'new');
    session.newChatTemporary(true);
    await session.send({ text: 'Hi', attachmentIds: [], contextRefs: [] });
    expect(api['create'].mock.calls[0][0]).toMatchObject({ temporary: true });
  });

  it('CHAT-PRIV-9: a normal new chat asks for no temporary chat', async () => {
    await session.open(null, 'new');
    await session.send({ text: 'Hi', attachmentIds: [], contextRefs: [] });
    expect(api['create'].mock.calls[0][0]).not.toHaveProperty('temporary');
  });

  it('CHAT-QUEUE-1: queued sends reach the server one at a time, in the order typed', async () => {
    // ACHAT-E2E-31 saw Alpha, Charlie, Bravo: two posts in flight at once
    // reached the server out of order.
    await session.open('cnv_1', 'cnv_1');
    stream.emit(
      ev({
        type: 'RUN_STARTED',
        threadId: 'cnv_1',
        runId: 'trn_1',
        input: { userMessageId: 1, kind: 'message' },
      }),
    );
    let finishFirst!: (v: unknown) => void;
    api['send'].mockImplementationOnce(() => new Promise((r) => (finishFirst = r)));
    const first = session.send({ text: 'Bravo', attachmentIds: [], contextRefs: [] }, 'cm-b');
    const second = session.send({ text: 'Charlie', attachmentIds: [], contextRefs: [] }, 'cm-c');
    await new Promise((r) => setTimeout(r, 0));
    expect(api['send']).toHaveBeenCalledTimes(1);
    expect(session.queue().items.map((q) => q.text)).toEqual(['Bravo', 'Charlie']);
    finishFirst({ message: { id: 9, createdAt: '' }, turn: null });
    await Promise.all([first, second]);
    expect(api['send']).toHaveBeenCalledTimes(2);
    expect(api['send'].mock.calls[1][1]).toMatchObject({ text: 'Charlie' });
  });

  it('CHAT-QUEUE-2: a row the server confirms keeps its place before rows still being sent', async () => {
    // ACHAT-E2E-30 on CI: the confirmed row moved to the end, so "Remove
    // queued message 2" removed the first message and the second one ran.
    await session.open('cnv_1', 'cnv_1');
    stream.emit(
      ev({
        type: 'RUN_STARTED',
        threadId: 'cnv_1',
        runId: 'trn_1',
        input: { userMessageId: 1, kind: 'message' },
      }),
    );
    const answers: ((v: unknown) => void)[] = [];
    api['send'].mockImplementation(() => new Promise((r) => answers.push(r)));
    const row = (id: string, clientMessageId: string, text: string) => ({
      message: null,
      queueItem: {
        id,
        clientMessageId,
        text,
        attachmentIds: [],
        contextRefs: [],
        state: 'queued',
        createdAt: T0,
      },
    });
    const one = session.send({ text: 'one', attachmentIds: [], contextRefs: [] }, 'cm-1');
    const two = session.send({ text: 'two', attachmentIds: [], contextRefs: [] }, 'cm-2');
    await vi.waitFor(() => expect(answers).toHaveLength(1));
    answers[0](row('q1', 'cm-1', 'one'));
    await one;
    expect(session.queue().items.map((q) => q.id)).toEqual(['q1', 'local:cm-2']);
    await vi.waitFor(() => expect(answers).toHaveLength(2));
    answers[1](row('q2', 'cm-2', 'two'));
    await two;
    expect(session.queue().items.map((q) => q.id)).toEqual(['q1', 'q2']);
  });

  it('CHAT-QUEUE-2: an edit saved before the server has the row reaches the server', async () => {
    // ACHAT-E2E-30 on CI: Save came while the row was still local, so the
    // edit stayed in the page and the server ran the old text.
    await session.open('cnv_1', 'cnv_1');
    stream.emit(
      ev({
        type: 'RUN_STARTED',
        threadId: 'cnv_1',
        runId: 'trn_1',
        input: { userMessageId: 1, kind: 'message' },
      }),
    );
    let answer!: (v: unknown) => void;
    api['send'].mockImplementationOnce(() => new Promise((r) => (answer = r)));
    const sent = session.send({ text: 'first', attachmentIds: [], contextRefs: [] }, 'cm-q');
    await new Promise((r) => setTimeout(r, 0));
    await session.editQueueItem('local:cm-q', 'first, better');
    expect(api['updateQueueItem']).not.toHaveBeenCalled();
    answer({
      message: { id: 9, createdAt: '' },
      queueItem: {
        id: 'q1',
        clientMessageId: 'cm-q',
        text: 'first',
        attachmentIds: [],
        contextRefs: [],
        state: 'queued',
        createdAt: T0,
      },
    });
    await sent;
    await vi.waitFor(() =>
      expect(api['updateQueueItem']).toHaveBeenCalledWith('cnv_1', 'q1', 'first, better'),
    );
    expect(session.queue().items.map((q) => q.text)).toEqual(['first, better']);
  });

  it.each([
    ['Save', 'updateQueueItem', (s: ChatSession) => s.editQueueItem('q1', 'better')],
    ['Cancel', 'releaseQueueItem', (s: ChatSession) => s.releaseQueueItem('q1')],
  ] as const)(
    'CHAT-QUEUE-2: %s waits for the edit hold, so a late hold cannot lock the row',
    async (_name, call, finish) => {
      // ACHAT-E2E-30 on CI: the hold landed after the save and kept the saved
      // row waiting for the whole five minute lease.
      await session.open('cnv_1', 'cnv_1');
      let held!: () => void;
      api['holdQueueItem'].mockImplementationOnce(() => new Promise<void>((r) => (held = r)));
      const hold = session.holdQueueItem('q1');
      const done = finish(session);
      await new Promise((r) => setTimeout(r, 0));
      expect(api[call]).not.toHaveBeenCalled();
      held();
      await Promise.all([hold, done]);
      expect(api[call]).toHaveBeenCalledTimes(1);
    },
  );

  it.each([
    [
      'an edit',
      'updateQueueItem',
      (s: ChatSession) => s.editQueueItem('local:cm-q', 'better'),
      ['cnv_1', 'q1', 'better'],
      ['better'],
    ],
    [
      'a removal',
      'removeQueueItem',
      (s: ChatSession) => s.removeQueueItem('local:cm-q'),
      ['cnv_1', 'q1'],
      [],
    ],
  ] as const)(
    'CHAT-QUEUE-2: %s pressed just after the server took the row still reaches it',
    async (_name, call, press, args, left) => {
      // ACHAT-E2E-30 on CI: the press still carried the local id, so the edit
      // was dropped without a word.
      await session.open('cnv_1', 'cnv_1');
      stream.emit(
        ev({
          type: 'RUN_STARTED',
          threadId: 'cnv_1',
          runId: 'trn_1',
          input: { userMessageId: 1, kind: 'message' },
        }),
      );
      api['send'].mockResolvedValueOnce({
        message: { id: 9, createdAt: '' },
        queueItem: {
          id: 'q1',
          clientMessageId: 'cm-q',
          text: 'first',
          attachmentIds: [],
          contextRefs: [],
          state: 'queued',
          createdAt: T0,
        },
      });
      await session.send({ text: 'first', attachmentIds: [], contextRefs: [] }, 'cm-q');
      expect(session.queue().items.map((q) => q.id)).toEqual(['q1']);
      await press(session);
      expect(api[call]).toHaveBeenCalledWith(...args);
      expect(session.queue().items.map((q) => q.text)).toEqual(left);
    },
  );

  it('CHAT-QUEUE-2: a hold that fails does not block the save', async () => {
    await session.open('cnv_1', 'cnv_1');
    api['holdQueueItem'].mockRejectedValueOnce(new Error('gone'));
    const hold = session.holdQueueItem('q1');
    await Promise.all([hold, session.editQueueItem('q1', 'better')]);
    expect(api['updateQueueItem']).toHaveBeenCalledWith('cnv_1', 'q1', 'better');
  });

  it('CHAT-QUEUE-2: a row removed before the server has it is removed there too', async () => {
    // ACHAT-E2E-30 on CI: Remove came while the row was still local, so the
    // server kept it and ran it after the edited row.
    await session.open('cnv_1', 'cnv_1');
    stream.emit(
      ev({
        type: 'RUN_STARTED',
        threadId: 'cnv_1',
        runId: 'trn_1',
        input: { userMessageId: 1, kind: 'message' },
      }),
    );
    let answer!: (v: unknown) => void;
    api['send'].mockImplementationOnce(() => new Promise((r) => (answer = r)));
    const sent = session.send({ text: 'second', attachmentIds: [], contextRefs: [] }, 'cm-r');
    await new Promise((r) => setTimeout(r, 0));
    await session.removeQueueItem('local:cm-r');
    expect(api['removeQueueItem']).not.toHaveBeenCalled();
    expect(session.queue().items).toEqual([]);
    answer({
      message: { id: 9, createdAt: '' },
      queueItem: {
        id: 'q2',
        clientMessageId: 'cm-r',
        text: 'second',
        attachmentIds: [],
        contextRefs: [],
        state: 'queued',
        createdAt: T0,
      },
    });
    await sent;
    await vi.waitFor(() => expect(api['removeQueueItem']).toHaveBeenCalledWith('cnv_1', 'q2'));
    expect(session.queue().items).toEqual([]);
  });

  describe('CHAT-QUEUE-1: rows keep their typed order while sends are in flight', () => {
    // ACHAT-E2E-30 on CI: "Remove queued message 2" removed row 1, because an
    // answered send moved its row behind the one still on its way.
    const row = (n: number): QueueItem => ({
      id: `q${n}`,
      clientMessageId: `cm-${n}`,
      text: `row ${n}`,
      attachmentIds: [],
      contextRefs: [],
      state: 'queued',
      createdAt: T0,
    });
    const texts = () => session.queue().items.map((q) => q.text);
    const answers: ((v: unknown) => void)[] = [];

    beforeEach(async () => {
      answers.length = 0;
      await session.open('cnv_1', 'cnv_1');
      stream.emit(
        ev({
          type: 'RUN_STARTED',
          threadId: 'cnv_1',
          runId: 'trn_1',
          input: { userMessageId: 1, kind: 'message' },
        }),
      );
      session.flush();
      api['send'].mockImplementation(() => new Promise((r) => answers.push(r)));
      for (const n of [1, 2])
        void session.send({ text: `row ${n}`, attachmentIds: [], contextRefs: [] }, `cm-${n}`);
      await vi.waitFor(() => expect(answers.length).toBe(1));
      expect(texts()).toEqual(['row 1', 'row 2']);
    });

    it('an answered send keeps its place', async () => {
      answers[0]({ message: null, queueItem: row(1) });
      await vi.waitFor(() => expect(session.queue().items[0].id).toBe('q1'));
      expect(texts()).toEqual(['row 1', 'row 2']);
    });

    it('a server snapshot keeps the row still being sent, once', async () => {
      const snapshot = (items: QueueItem[]) => {
        stream.emit(
          ev({
            type: 'CUSTOM',
            name: 'stonks.queue',
            value: { conversationId: 'cnv_1', items, hold: null },
          }),
        );
        session.flush();
      };
      snapshot([row(1)]);
      expect(texts()).toEqual(['row 1', 'row 2']);
      snapshot([row(1), row(2)]);
      expect(session.queue().items.map((q) => q.id)).toEqual(['q1', 'q2']);
    });
  });

  it('CHAT-QUEUE-1: a send while a turn runs joins the queue at once', async () => {
    await session.open('cnv_1', 'cnv_1');
    stream.emit(
      ev({
        type: 'RUN_STARTED',
        threadId: 'cnv_1',
        runId: 'trn_1',
        input: { userMessageId: 1, kind: 'message' },
      }),
    );
    expect(session.isRunning()).toBe(true);
    api['send'].mockResolvedValueOnce({
      message: { id: 9, createdAt: '' },
      queueItem: {
        id: 'q1',
        clientMessageId: 'cm-q',
        text: 'Next',
        attachmentIds: [],
        contextRefs: [],
        state: 'queued',
        createdAt: T0,
      },
    });
    const p = session.send({ text: 'Next', attachmentIds: [], contextRefs: [] }, 'cm-q');
    expect(session.queue().items.map((q) => q.text)).toEqual(['Next']);
    await p;
    expect(session.queue().items.map((q) => q.id)).toEqual(['q1']);
    expect(said).toContain(COPY['C-A11Y-9']);
  });

  it('CHAT-QUEUE-3, CHAT-QUEUE-11: Escape on a queued send still in flight hands it back once, through the server', async () => {
    await session.open('cnv_1', 'cnv_1');
    stream.emit(
      ev({
        type: 'RUN_STARTED',
        threadId: 'cnv_1',
        runId: 'trn_1',
        input: { userMessageId: 1, kind: 'message' },
      }),
    );
    const row = {
      id: 'q1',
      clientMessageId: 'cm-q',
      text: 'Next',
      attachmentIds: [],
      contextRefs: [],
      state: 'queued' as const,
      createdAt: T0,
    };
    let answer!: (v: unknown) => void;
    api['send'].mockReturnValueOnce(new Promise((r) => (answer = r)));
    const sending = session.send({ text: 'Next', attachmentIds: [], contextRefs: [] }, 'cm-q');
    expect(session.queue().items.map((q) => q.text)).toEqual(['Next']);
    api['returnQueue'].mockResolvedValue([row]);
    const returning = session.returnQueue();
    // Hidden at once, so a second Escape stops the turn instead.
    expect(session.queue().items).toEqual([]);
    answer({ message: null, queueItem: row });
    await sending;
    await returning;
    expect(api['returnQueue']).toHaveBeenCalledTimes(1);
    expect(session.returned()?.text).toBe('Next');
    expect(session.queue().items).toEqual([]);
    // A second return finds nothing: the text never comes back twice.
    expect(await session.returnQueue()).toBe(false);
    expect(session.returned()?.text).toBe('Next');
  });

  it('CHAT-QUEUE-3: returning the queue gives every row back in order and announces it', async () => {
    await session.open('cnv_1', 'cnv_1');
    stream.emit(
      ev({
        type: 'CUSTOM',
        name: 'stonks.queue',
        value: {
          conversationId: 'cnv_1',
          hold: null,
          items: [
            {
              id: 'q1',
              clientMessageId: 'a',
              text: 'first',
              attachmentIds: ['x'],
              contextRefs: [],
              state: 'queued',
              createdAt: T0,
            },
            {
              id: 'q2',
              clientMessageId: 'b',
              text: 'second',
              attachmentIds: [],
              contextRefs: [],
              state: 'queued',
              createdAt: T0,
            },
          ],
        },
      }),
    );
    api['returnQueue'].mockResolvedValue(session.queue().items);
    expect(await session.returnQueue()).toBe(true);
    expect(session.returned()).toEqual({ text: 'first\n\nsecond', attachmentIds: ['x'] });
    expect(attachments.restored).toEqual([['x']]);
    expect(session.queue().items).toEqual([]);
    expect(said).toContain(COPY['C-A11Y-6']);
  });

  it('CHAT-FAIL-5: stop calls the server stop route once, even when pressed twice', async () => {
    await session.open('cnv_1', 'cnv_1');
    stream.emit(
      ev({
        type: 'RUN_STARTED',
        threadId: 'cnv_1',
        runId: 'trn_1',
        input: { userMessageId: 1, kind: 'message' },
      }),
    );
    await Promise.all([session.stop(), session.stop()]);
    expect(api['stop']).toHaveBeenCalledTimes(1);
    expect(api['stop']).toHaveBeenCalledWith('trn_1');
  });

  it('CHAT-FAIL-4: a dropped stream reconnects with backoff from lastSeq, and never stops the turn', async () => {
    vi.useFakeTimers();
    await session.open('cnv_1', 'cnv_1');
    stream.emit(...answerScript('trn_1', 1, 2, ['Hal']).slice(0, 4));
    const seq = session.state().lastSeq;
    // The turn still runs on the server: the live text stays as it is.
    api['detail'].mockResolvedValue(
      detail({ lastSeq: 1, runningTurn: { id: 'trn_1', startedAt: '', kind: 'message' } }),
    );
    stream.end('network');
    expect(session.connection()).toBe('reconnecting');
    expect(said).toContain(COPY['C-A11Y-13']);
    await vi.advanceTimersByTimeAsync(999);
    expect(stream.opens).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(stream.opens).toHaveLength(2);
    expect(stream.current.lastSeq).toBe(seq);
    expect(api['stop']).not.toHaveBeenCalled();
    expect(answerText(session.messages().find((m) => m.role === 'assistant')!)).toBe('Hal');
    expect(session.isRunning()).toBe(true);
  });

  it('CHAT-FAIL-26: after an expired session the stream signs in again, reattaches and the result shows', async () => {
    await session.open('cnv_1', 'cnv_1');
    const script = answerScript('trn_1', 1, 2, ['Part one, ', 'part two.']);
    stream.emit(...script.slice(0, 4));
    stream.end('unauthorized');
    await Promise.resolve();
    await Promise.resolve();
    expect(reauth).toHaveBeenCalled();
    expect(stream.opens).toHaveLength(2);
    stream.emit(...script); // the server replays from Last-Event-ID; duplicates are dropped
    const answer = session.messages().find((m) => m.role === 'assistant')!;
    expect(answerText(answer)).toBe('Part one, part two.');
    expect(answer.ending).toBe('answered');
  });

  it('CHAT-FAIL-13: a 401 on send keeps the message and sends it after sign-in', async () => {
    await session.open('cnv_1', 'cnv_1');
    api['send'].mockRejectedValueOnce(new ApiError(401, 'Unauthorized', 'Sign in'));
    await session.send({ text: 'Still here', attachmentIds: [], contextRefs: [] }, 'cm-a');
    expect(reauth).toHaveBeenCalled();
    expect(api['send']).toHaveBeenCalledTimes(2);
    expect(api['send'].mock.calls[1][1].clientMessageId).toBe('cm-a');
    expect(session.messages()[0].local).toBeNull();
  });

  it('CHAT-FAIL-27: a send while uploads run is held, then sent with the attachments when they finish', async () => {
    vi.useFakeTimers();
    await session.open('cnv_1', 'cnv_1');
    attachments.pending.set(1);
    await session.send({ text: 'See file', attachmentIds: [], contextRefs: [] }, 'cm-u');
    expect(session.messages()[0].local).toBe('held_uploads');
    expect(api['send']).not.toHaveBeenCalled();
    attachments.chipsSig.set([
      {
        id: 'a1',
        attachmentId: 'att_1',
        kind: 'text',
        name: 'a.txt',
        sizeBytes: 3,
        state: 'ready',
        seenByModel: true,
      },
    ]);
    attachments.pending.set(0);
    await vi.advanceTimersByTimeAsync(250);
    expect(api['send']).toHaveBeenCalledTimes(1);
    expect(api['send'].mock.calls[0][1].attachmentIds).toEqual(['att_1']);
  });

  it('CHAT-FAIL-27: Cancel on a held message returns it to the composer', async () => {
    await session.open('cnv_1', 'cnv_1');
    attachments.pending.set(1);
    await session.send({ text: 'Wait', attachmentIds: [], contextRefs: [] }, 'cm-c');
    session.cancelHeld('cm-c');
    expect(session.messages()).toHaveLength(0);
    expect(session.returned()?.text).toBe('Wait');
  });

  it('CHAT-CONV-24: offline holds the message and sends it once with its id when back within 5 minutes', async () => {
    await session.open('cnv_1', 'cnv_1');
    const online = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
    await session.send({ text: 'Later', attachmentIds: [], contextRefs: [] }, 'cm-o');
    expect(session.messages()[0].local).toBe('held_offline');
    expect(said).toContain(COPY['C-A11Y-15']);
    online.mockReturnValue(true);
    await session.flushOffline();
    expect(api['send']).toHaveBeenCalledTimes(1);
    expect(api['send'].mock.calls[0][1].clientMessageId).toBe('cm-o');
    online.mockRestore();
  });

  it('CHAT-CONV-24: a message held offline for 5 minutes goes back to the composer', async () => {
    vi.useFakeTimers();
    await session.open('cnv_1', 'cnv_1');
    const online = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
    await session.send({ text: 'Gave up', attachmentIds: [], contextRefs: [] }, 'cm-g');
    await vi.advanceTimersByTimeAsync(OFFLINE_HOLD_MS);
    expect(session.messages()).toHaveLength(0);
    expect(session.returned()?.text).toBe('Gave up');
    expect(said).toContain(COPY['C-STAT-12']);
    online.mockRestore();
  });

  it('never stalls: a REST call that hangs fails after its time bound', async () => {
    vi.useFakeTimers();
    api['detail'].mockImplementation(() => new Promise(() => undefined));
    const p = session.open('cnv_1', 'cnv_1');
    await vi.advanceTimersByTimeAsync(15_000);
    await p;
    expect(session.loadError()).toContain('did not answer in time');
    expect(session.loading()).toBe(false);
  });

  it('CHAT-STATE-5: a failed older page shows an inline error that Retry clears', async () => {
    api['detail'].mockResolvedValueOnce(
      detail({
        hasMore: true,
        messages: [{ id: 50, role: 'user', content: 'x', createdAt: '2026-12-05T10:00:00Z' }],
      }),
    );
    await session.open('cnv_1', 'cnv_1');
    expect(session.hasMore()).toBe(true);
    api['detail'].mockRejectedValueOnce(
      new ApiError(500, 'Error', 'Cannot load older messages. Try again.'),
    );
    await session.loadOlder();
    expect(session.olderError()).toBe('Cannot load older messages. Try again.');
    api['detail'].mockResolvedValueOnce(
      detail({
        hasMore: false,
        messages: [{ id: 49, role: 'user', content: 'older', createdAt: '2026-12-05T09:00:00Z' }],
      }),
    );
    await session.loadOlder();
    expect(session.olderError()).toBeNull();
    expect(session.messages().map((m) => m.id)).toEqual([49, 50]);
    expect(api['detail'].mock.calls[2][1]).toEqual({ before_id: 50, limit: 40 });
  });

  function running(runId = 'trn_1') {
    stream.emit(
      ev({
        type: 'RUN_STARTED',
        threadId: 'cnv_1',
        runId,
        input: { userMessageId: 1, kind: 'message' },
      }),
    );
  }

  function queueRows(...ids: string[]) {
    stream.emit(
      ev({
        type: 'CUSTOM',
        name: 'stonks.queue',
        value: {
          conversationId: 'cnv_1',
          hold: null,
          items: ids.map((id) => ({
            id,
            clientMessageId: `c-${id}`,
            text: `text ${id}`,
            attachmentIds: [],
            contextRefs: [],
            state: 'queued' as const,
            createdAt: T0,
          })),
        },
      }),
    );
  }

  it('CHAT-QUEUE-3: queue Escape hands back only the rows the server confirms', async () => {
    await session.open('cnv_1', 'cnv_1');
    queueRows('q1', 'q2');
    api['returnQueue'].mockResolvedValue([session.queue().items[1]]);
    await session.returnQueue();
    expect(session.returned()?.text).toBe('text q2');
  });

  it('CHAT-QUEUE-11: an empty return reply means the rows already started: nothing comes back', async () => {
    await session.open('cnv_1', 'cnv_1');
    queueRows('q1');
    api['returnQueue'].mockResolvedValue([]);
    await session.returnQueue();
    expect(session.returned()).toBeNull();
  });

  it('CHAT-QUEUE-3: when the return call fails the rows stay queued and it is said so', async () => {
    await session.open('cnv_1', 'cnv_1');
    queueRows('q1');
    api['returnQueue'].mockRejectedValue(new ApiError(0, 'Timeout', 'late'));
    await session.returnQueue();
    expect(session.returned()).toBeNull();
    expect(session.queue().items.map((q) => q.id)).toEqual(['q1']);
    expect(said).toContain(COPY['C-QUEUE-return-failed']);
  });

  it('CHAT-QUEUE-4: Stop shows Stopping at once and until the turn ends', async () => {
    await session.open('cnv_1', 'cnv_1');
    running();
    const p = session.stop();
    expect(session.stopping()).toBe(true);
    await p;
    expect(session.stopping()).toBe(true);
    expect(said).toContain(COPY['C-STOP-stopping']);
    stream.emit(
      ev({
        type: 'RUN_FINISHED',
        threadId: 'cnv_1',
        runId: 'trn_1',
        outcome: 'success',
        result: { ending: 'stopped', assistantMessageId: 2 },
      }),
    );
    expect(session.stopping()).toBe(false);
  });

  it('CHAT-CONV-3: a failed Stop says so and lets you press Stop again', async () => {
    await session.open('cnv_1', 'cnv_1');
    running();
    api['stop'].mockRejectedValueOnce(new ApiError(500, 'Error', 'Boom'));
    await session.stop();
    expect(session.stopping()).toBe(false);
    expect(session.stopError()).toBe(COPY['C-STOP-failed']);
    expect(said).toContain(COPY['C-STOP-failed']);
    await session.stop();
    expect(api['stop']).toHaveBeenCalledTimes(2);
    expect(session.stopError()).toBeNull();
  });

  it('CHAT-CONV-19: a failed edit restores the branch and reopens the edit with the text kept', async () => {
    api['detail'].mockResolvedValue(
      detail({
        messages: [
          { id: 1, role: 'user', content: 'old', createdAt: '2026-12-05T10:00:00Z' },
          { id: 2, role: 'assistant', content: 'answer', createdAt: '2026-12-05T10:00:01Z' },
        ],
      }),
    );
    await session.open('cnv_1', 'cnv_1');
    api['send'].mockRejectedValueOnce(new ApiError(500, 'Error', 'Boom'));
    await session.send({ text: 'new', attachmentIds: [], contextRefs: [], editOf: 1 });
    expect(session.messages().map((m) => m.text || m.id)).toEqual(['old', 2]);
    expect(session.reopenEdit()).toEqual({ messageId: 1, text: 'new' });
    expect(session.failed()).toEqual({});
  });

  it('CHAT-QUEUE-1: a queued send that bounces comes back with its reason', async () => {
    await session.open('cnv_1', 'cnv_1');
    running();
    api['send'].mockRejectedValueOnce(
      new ApiError(409, 'Conflict', 'Only 10 queued messages per chat.'),
    );
    await session.send({ text: 'eleventh', attachmentIds: [], contextRefs: [] });
    expect(session.returned()?.text).toBe('eleventh');
    expect(said).toContain(COPY['C-QUEUE-bounced']('Only 10 queued messages per chat.'));
    expect(said.filter((t) => t === COPY['C-A11Y-9'])).toHaveLength(1);
  });

  it('CHAT-QUEUE-2: opening a queued row for editing holds it on the server; cancel lets it go', async () => {
    await session.open('cnv_1', 'cnv_1');
    queueRows('q1');
    await session.holdQueueItem('q1');
    expect(api['holdQueueItem']).toHaveBeenCalledWith('cnv_1', 'q1');
    await session.releaseQueueItem('q1');
    expect(api['releaseQueueItem']).toHaveBeenCalledWith('cnv_1', 'q1');
  });

  it('CHAT-CONV-10: the Thinking switch is saved on the chat and undone when the save fails', async () => {
    await session.open('cnv_1', 'cnv_1');
    await session.setThinking(true);
    expect(api['updateSettings']).toHaveBeenCalledWith('cnv_1', { thinking: true });
    expect(session.state().conversation.thinking).toBe(true);
    api['updateSettings'].mockRejectedValueOnce(new ApiError(500, 'Error', 'Boom'));
    await session.setThinking(false);
    expect(session.state().conversation.thinking).toBe(true);
  });

  it('reads the server, not a kept copy, whenever it corrects the open chat', async () => {
    await session.open('cnv_1', 'cnv_1');
    expect(api['detail'].mock.lastCall?.[2]).toBeUndefined();
    await session.refetch();
    expect(api['detail'].mock.lastCall?.[2]).toEqual({ fresh: true });
  });

  describe('a tab out of sight (CHAT-STREAM-17)', () => {
    let visible: 'visible' | 'hidden';

    function show(state: typeof visible): void {
      visible = state;
      document.dispatchEvent(new Event('visibilitychange'));
    }

    beforeEach(async () => {
      vi.useFakeTimers();
      visible = 'visible';
      vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => visible);
      api['detail'].mockResolvedValue(detail({ lastSeq: 17 }));
      await session.open('cnv_1', 'cnv_1');
      await vi.advanceTimersByTimeAsync(0);
    });
    afterEach(() => vi.restoreAllMocks());

    it('lets its stream go when nothing runs, and takes up where it left', async () => {
      show('hidden');
      await vi.advanceTimersByTimeAsync(HIDDEN_REST_MS - 1);
      expect(stream.current.closed).toBe(false);
      await vi.advanceTimersByTimeAsync(1);
      expect(stream.current.closed).toBe(true);
      await vi.advanceTimersByTimeAsync(60_000);
      expect(stream.opens).toHaveLength(1);
      show('visible');
      expect(stream.opens).toHaveLength(2);
      expect(stream.current).toMatchObject({ lastSeq: 17, closed: false });
    });

    it('stays connected through a short look away', async () => {
      show('hidden');
      await vi.advanceTimersByTimeAsync(HIDDEN_REST_MS / 2);
      show('visible');
      await vi.advanceTimersByTimeAsync(HIDDEN_REST_MS * 2);
      expect(stream.opens).toHaveLength(1);
      expect(stream.current.closed).toBe(false);
    });

    it('keeps the stream while an answer is on its way, and rests after it', async () => {
      stream.emit(
        ev({
          type: 'RUN_STARTED',
          threadId: 'cnv_1',
          runId: 'trn_2',
          seq: 18,
          input: { kind: 'resume', userMessageId: 1, parentRunId: 'trn_1' },
        }),
      );
      session.flush();
      TestBed.tick();
      show('hidden');
      await vi.advanceTimersByTimeAsync(HIDDEN_REST_MS * 1.5);
      expect(stream.opens.at(-1)!.closed).toBe(false);
      stream.emit(
        ev({
          type: 'RUN_FINISHED',
          threadId: 'cnv_1',
          runId: 'trn_2',
          seq: 19,
          outcome: 'success',
          result: { ending: 'answered', assistantMessageId: 2 },
        }),
      );
      session.flush();
      TestBed.tick();
      await vi.advanceTimersByTimeAsync(HIDDEN_REST_MS);
      expect(session.isRunning()).toBe(false);
      expect(stream.current.closed).toBe(true);
    });
  });

  describe('a card whose answer could not be sent', () => {
    const waiting = {
      id: 'int_1',
      reason: 'confirm',
      toolCallId: 'tc_1',
      expiresAt: '2026-12-05T10:10:00Z',
      payload: { title: 'Create a price alert' },
    };
    const paused = () =>
      detail({
        lastSeq: 9,
        pendingInterrupt: waiting,
        messages: [
          { id: 1, role: 'user', content: 'alert me', createdAt: '2026-12-05T10:00:00Z' },
          {
            id: 2,
            role: 'assistant',
            content: '',
            createdAt: '2026-12-05T10:00:01Z',
            turnId: 'trn_1',
          },
        ],
      });
    const card = () => session.interrupts().map((i) => i.id);

    beforeEach(async () => {
      api['detail'].mockResolvedValue(paused());
      await session.open('cnv_1', 'cnv_1');
      expect(card()).toEqual(['int_1']);
    });

    it('comes back, also while the server cannot be read, and the reason shows', async () => {
      api['resume'] = vi.fn(async () => {
        throw new ApiError(503, 'Unavailable', 'Stonks is busy. Try again.', [], null);
      });
      api['detail'].mockRejectedValue(new ApiError(0, 'Error', 'No connection', [], null));
      expect(await session.resume('trn_1', 'int_1', 'confirm')).toBe(false);
      expect(card()).toEqual(['int_1']);
      expect(
        TestBed.inject(ToastService)
          .toasts()
          .map((t) => t.message),
      ).toEqual(['Stonks is busy. Try again.']);
    });

    it('stays away once the turn went on: the answer had arrived', async () => {
      api['resume'] = vi.fn(async () => {
        stream.emit(
          ev({
            type: 'RUN_STARTED',
            threadId: 'cnv_1',
            runId: 'trn_2',
            seq: 10,
            input: { kind: 'resume', userMessageId: 1, parentRunId: 'trn_1' },
          }),
        );
        session.flush();
        throw new ApiError(504, 'Timeout', 'No answer in time', [], null);
      });
      await session.resume('trn_1', 'int_1', 'confirm');
      expect(card()).toEqual([]);
      expect(session.isRunning()).toBe(true);
    });

    it('goes when the server says someone answered it already', async () => {
      api['resume'] = vi.fn(async () => {
        throw new ApiError(409, 'Conflict', 'Already answered', [], null);
      });
      api['detail'].mockResolvedValue(detail({ lastSeq: 12 }));
      await session.resume('trn_1', 'int_1', 'confirm');
      await vi.waitFor(() => expect(card()).toEqual([]));
    });
  });
});
