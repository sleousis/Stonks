import { TestBed } from '@angular/core/testing';

import { AssistantChatService } from '../../../api/assistant-chat.service';
import { ASSISTANT_STREAM } from '../../../api/assistant-stream';
import { ANNOUNCER, ATTACHMENTS_PORT, SESSION_PORT } from '../contracts';
import { CHAT_FRAME_SCHEDULER, ChatSession, DEAD_MS, QUIET_MS } from './chat-session';
import { answerText } from './chat-state';
import { COPY } from './copy';
import { FakeStream, ev, fakeAttachments, resetSeq } from './testing';

// The live watchdog and reattach (spec 4.6, acceptance 4.11.3 and 4.11.4).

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

const user = {
  id: 20,
  role: 'user',
  content: 'Compare',
  createdAt: '2026-12-08T21:03:43Z',
  clientMessageId: 'c1',
  turnId: 'trn_1',
};

function running(partial: Record<string, unknown> = {}) {
  return detail({
    lastSeq: 9,
    messages: [user],
    runningTurn: { id: 'trn_1', startedAt: '2026-12-08T21:03:43Z', kind: 'message', ...partial },
  });
}

function finished() {
  return detail({
    lastSeq: 12,
    messages: [
      user,
      {
        id: 21,
        role: 'assistant',
        content: 'Stored answer.',
        createdAt: '2026-12-08T21:03:45Z',
        turnId: 'trn_1',
      },
    ],
  });
}

describe('ChatSession live layer', () => {
  let api: Record<string, ReturnType<typeof vi.fn>>;
  let stream: FakeStream;
  let session: ChatSession;
  let said: string[];

  beforeEach(() => {
    resetSeq(100);
    api = {
      detail: vi.fn(async () => detail()),
      send: vi.fn(),
      stop: vi.fn(async () => undefined),
    };
    stream = new FakeStream();
    said = [];
    TestBed.configureTestingModule({
      providers: [
        ChatSession,
        { provide: AssistantChatService, useValue: api },
        { provide: ASSISTANT_STREAM, useValue: stream },
        { provide: SESSION_PORT, useValue: { reauthenticate: vi.fn(async () => true) } },
        { provide: ATTACHMENTS_PORT, useValue: fakeAttachments() },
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

  it('CHAT-STREAM: a reload mid-turn replays from startSeq and shows the true phase', async () => {
    // The turn's first row is stored already; the replay rebuilds it.
    const d = running({
      startSeq: 5,
      status: { phase: 'tool', startedAt: 1, label: 'Pulling prices for AAPL.US' },
      usage: { completionTokens: 300, estimated: true },
    });
    (d.messages as unknown[]).push({
      id: 21,
      role: 'assistant',
      content: 'Part',
      createdAt: '2026-12-08T21:03:44Z',
      turnId: 'trn_1',
    });
    api['detail'].mockResolvedValue(d);
    await session.open('cnv_1', 'cnv_1');
    expect(stream.current.lastSeq).toBe(4);
    expect(session.status()?.phase).toBe('tool');
    expect(session.usage()?.completionTokens).toBe(300);
    expect(session.messages().filter((m) => m.role === 'assistant')).toHaveLength(0);
    stream.emit(
      ev({
        type: 'REASONING_MESSAGE_CONTENT',
        messageId: 21,
        runId: 'trn_1',
        delta: 'why',
        seq: 6,
      }),
      ev({ type: 'TEXT_MESSAGE_CONTENT', messageId: 21, runId: 'trn_1', delta: 'Part', seq: 7 }),
    );
    session.flush();
    const answer = session.messages().find((m) => m.role === 'assistant')!;
    expect(answer.parts.map((p) => p.kind)).toEqual(['thinking', 'text']);
    expect(answerText(answer)).toBe('Part');
  });

  it('CHAT-STREAM: a server without startSeq keeps lastSeq and never guesses "Waiting for the model"', async () => {
    api['detail'].mockResolvedValue(running());
    await session.open('cnv_1', 'cnv_1');
    expect(stream.current.lastSeq).toBe(9);
    expect(session.isRunning()).toBe(true);
    expect(session.status()).toBeNull();
  });

  it('P49: a silent stream turns quiet at 20 s, reads the store, and shows the stored answer', async () => {
    vi.useFakeTimers();
    api['detail'].mockResolvedValue(running());
    await session.open('cnv_1', 'cnv_1');
    await vi.advanceTimersByTimeAsync(QUIET_MS - 100);
    expect(session.quiet()).toBe(false);
    api['detail'].mockResolvedValue(finished());
    await vi.advanceTimersByTimeAsync(200);
    expect(said).toContain(COPY['C-LIVE-3']);
    await vi.advanceTimersByTimeAsync(10);
    expect(session.isRunning()).toBe(false);
    expect(session.quiet()).toBe(false);
    expect(answerText(session.messages().find((m) => m.role === 'assistant')!)).toBe(
      'Stored answer.',
    );
  });

  it('P49: heartbeats keep the stream alive, so it never turns quiet', async () => {
    vi.useFakeTimers();
    api['detail'].mockResolvedValue(running());
    await session.open('cnv_1', 'cnv_1');
    for (let i = 0; i < 4; i++) {
      await vi.advanceTimersByTimeAsync(15_000);
      stream.emit(
        ev({ type: 'CUSTOM', name: 'stonks.heartbeat', value: { serverTime: Date.now() } }),
      );
    }
    expect(session.quiet()).toBe(false);
    expect(stream.opens).toHaveLength(1);
  });

  it('P49: still running at the quiet check: the phase comes from the store and the stream reopens', async () => {
    vi.useFakeTimers();
    api['detail'].mockResolvedValue(running());
    await session.open('cnv_1', 'cnv_1');
    api['detail'].mockResolvedValue(running({ status: { phase: 'writing', startedAt: 1 } }));
    await vi.advanceTimersByTimeAsync(QUIET_MS + 10);
    expect(session.isRunning()).toBe(true);
    expect(session.status()?.phase).toBe('writing');
    expect(stream.opens.length).toBeGreaterThan(1);
    expect(stream.opens[0].closed).toBe(true);
  });

  it('CHAT-STREAM: with no frame at all for 35 s the stream is dead: closed and opened again', async () => {
    vi.useFakeTimers();
    api['detail'].mockResolvedValue(running());
    await session.open('cnv_1', 'cnv_1');
    // The quiet check cannot reach the server either.
    api['detail'].mockImplementation(() => new Promise(() => undefined));
    await vi.advanceTimersByTimeAsync(DEAD_MS + 10);
    expect(stream.opens.length).toBeGreaterThan(1);
    expect(stream.opens[0].closed).toBe(true);
    expect(said).toContain(COPY['C-A11Y-13']);
  });

  it('CHAT-STREAM: a clean close reopens quietly, with no "Reconnecting"', async () => {
    vi.useFakeTimers();
    await session.open('cnv_1', 'cnv_1');
    stream.end('closed');
    expect(session.connection()).not.toBe('reconnecting');
    expect(said).not.toContain(COPY['C-A11Y-13']);
    await vi.advanceTimersByTimeAsync(600);
    expect(stream.opens).toHaveLength(2);
  });

  it('CHAT-STREAM: an open stream silent for 20 s is reopened by reconnectNow', async () => {
    vi.useFakeTimers();
    await session.open('cnv_1', 'cnv_1');
    await vi.advanceTimersByTimeAsync(0);
    expect(session.connection()).toBe('open');
    session.reconnectNow();
    expect(stream.opens).toHaveLength(1);
    stream.emit(ev({ type: 'CUSTOM', name: 'stonks.heartbeat', value: { serverTime: 0 } }));
    await vi.advanceTimersByTimeAsync(QUIET_MS + 1);
    session.reconnectNow();
    expect(stream.opens).toHaveLength(2);
  });

  it('CHAT-STREAM: deltas mark the stream fresh for the pulse and caret', async () => {
    api['detail'].mockResolvedValue(running());
    await session.open('cnv_1', 'cnv_1');
    expect(session.lastDeltaAt()).toBe(0);
    stream.emit(
      ev({ type: 'TEXT_MESSAGE_CONTENT', messageId: 21, runId: 'trn_1', delta: 'Hi', seq: 10 }),
    );
    session.flush();
    expect(session.lastDeltaAt()).toBeGreaterThan(0);
  });
});
