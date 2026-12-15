import { TestBed } from '@angular/core/testing';

import { AssistantChatService } from '../../../api/assistant-chat.service';
import { ASSISTANT_STREAM } from '../../../api/assistant-stream';
import type { WhileAwayView } from '../../../api/generated/types.gen';
import { ATTACHMENTS_PORT, SESSION_PORT } from '../contracts';
import { CHAT_FRAME_SCHEDULER, ChatSession, SEEN_DEBOUNCE_MS } from './chat-session';
import { COPY } from './copy';
import { ReturnLines, returnLine, returnLines } from './return-lines';
import { FakeStream, ev, fakeAttachments, resetSeq } from './testing';

const AT = '2026-12-10T14:05:00Z';

function away(items: WhileAwayView['items'], afterMessageId: number | null = 1): WhileAwayView {
  return { sinceSeq: 4, seenAt: '2026-12-10T14:00:00Z', afterMessageId, items };
}

describe('return lines (CHAT-FAIL-25)', () => {
  it('says one line for each thing that happened while you were away', () => {
    const lines = returnLines(
      away([
        { kind: 'answer_finished', at: AT },
        { kind: 'answer_failed', at: AT },
        { kind: 'draft_expired', at: AT, label: 'AAPL.US' },
        { kind: 'draft_approved', at: AT, label: 'AAPL.US' },
        { kind: 'draft_rejected', at: AT, label: 'MSFT.US' },
        { kind: 'lab_finished', at: AT, label: 'Momentum' },
        { kind: 'lab_failed', at: AT, label: 'Momentum' },
        { kind: 'halt_opened', at: AT, label: 'global' },
        { kind: 'halt_opened', at: AT, label: 'user' },
        { kind: 'halt_opened', at: AT, label: 'Paper book' },
      ]),
      'UTC',
    );
    expect(lines).toEqual([
      COPY['C-BACK-1']('14:05'),
      COPY['C-BACK-answer-failed']('14:05'),
      COPY['C-BACK-draft-expired']('AAPL.US', '14:05'),
      COPY['C-BACK-draft-approved']('AAPL.US', '14:05'),
      COPY['C-BACK-draft-rejected']('MSFT.US', '14:05'),
      COPY['C-BACK-lab-finished']('Momentum', '14:05'),
      COPY['C-BACK-lab-failed']('Momentum', '14:05'),
      COPY['C-BACK-halt-all']('14:05'),
      COPY['C-BACK-halt-you']('14:05'),
      COPY['C-BACK-halt-book']('Paper book', '14:05'),
    ]);
    expect(lines[2]).toBe('The suggested order for AAPL.US expired at 14:05.');
  });

  it('shows the time in your zone', () => {
    expect(returnLine({ kind: 'answer_finished', at: AT }, 'Europe/Athens')).toBe(
      COPY['C-BACK-1']('16:05'),
    );
  });

  it('shows nothing when nothing happened', () => {
    expect(returnLines(null, 'UTC')).toEqual([]);
    const f = TestBed.createComponent(ReturnLines);
    f.componentRef.setInput('away', null);
    f.detectChanges();
    expect(f.nativeElement.querySelector('[data-return-lines]')).toBeNull();
  });

  it('renders the lines under a "While you were away" rule', () => {
    const f = TestBed.createComponent(ReturnLines);
    f.componentRef.setInput('away', away([{ kind: 'answer_failed', at: AT }]));
    f.componentRef.setInput('timeZone', 'UTC');
    f.detectChanges();
    const el = f.nativeElement as HTMLElement;
    expect(el.querySelector('[data-return-lines]')?.getAttribute('aria-label')).toBe(
      'While you were away',
    );
    expect(el.querySelectorAll('li')).toHaveLength(1);
    expect(el.textContent).toContain(COPY['C-BACK-answer-failed']('14:05'));
  });
});

describe('ChatSession return lines (CHAT-FAIL-25)', () => {
  let api: Record<string, ReturnType<typeof vi.fn>>;
  let session: ChatSession;
  let stream: FakeStream;
  let visibility: DocumentVisibilityState;

  function detail(partial: Record<string, unknown> = {}) {
    return {
      id: 'cnv_1',
      title: 'Chat',
      createdAt: '2026-12-05T10:00:00Z',
      updatedAt: '2026-12-05T10:00:00Z',
      lastSeq: 9,
      messages: [],
      queue: { conversationId: 'cnv_1', items: [] },
      ...partial,
    };
  }

  function show(state: DocumentVisibilityState) {
    visibility = state;
    document.dispatchEvent(new Event('visibilitychange'));
  }

  beforeEach(() => {
    resetSeq();
    visibility = 'visible';
    vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => visibility);
    api = {
      detail: vi.fn(async () => detail()),
      away: vi.fn(async () => null),
      markSeen: vi.fn(async () => undefined),
      send: vi.fn(async (_id: string, body: { clientMessageId: string }) => ({
        message: {
          id: 2,
          role: 'user',
          content: 'x',
          createdAt: '2026-12-05T10:00:00Z',
          clientMessageId: body.clientMessageId,
        },
        turn: { id: 'trn_1', kind: 'message', status: 'running' },
      })),
    };
    TestBed.configureTestingModule({
      providers: [
        ChatSession,
        { provide: AssistantChatService, useValue: api },
        { provide: ASSISTANT_STREAM, useValue: (stream = new FakeStream()) },
        { provide: SESSION_PORT, useValue: { reauthenticate: vi.fn(async () => true) } },
        { provide: ATTACHMENTS_PORT, useValue: fakeAttachments() },
        { provide: CHAT_FRAME_SCHEDULER, useValue: (cb: () => void) => (cb(), () => undefined) },
      ],
    });
    session = TestBed.inject(ChatSession);
  });

  afterEach(() => {
    session.dispose();
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it('a reopened chat shows what happened, then is marked seen up to its last event', async () => {
    const lines = away([{ kind: 'answer_finished', at: AT }]);
    api['detail'].mockResolvedValue(detail({ whileAway: lines }));
    await session.open('cnv_1', 'cnv_1');
    expect(session.away()).toEqual(lines);
    await vi.waitFor(() => expect(api['markSeen']).toHaveBeenCalledWith('cnv_1', 9));
  });

  it('a chat with nothing new shows no lines', async () => {
    api['detail'].mockResolvedValue(detail({ whileAway: { ...away([]), items: [] } }));
    await session.open('cnv_1', 'cnv_1');
    expect(session.away()).toBeNull();
  });

  it('hiding the tab marks the moment you left, and showing it reads what happened meanwhile', async () => {
    vi.useFakeTimers();
    await session.open('cnv_1', 'cnv_1');
    await vi.advanceTimersByTimeAsync(SEEN_DEBOUNCE_MS * 2);
    api['markSeen'].mockClear();
    show('hidden');
    await vi.advanceTimersByTimeAsync(0);
    expect(api['markSeen']).toHaveBeenCalledTimes(1); // the moment you left
    const lines = away([{ kind: 'halt_opened', at: AT, label: 'global' }]);
    api['away'].mockResolvedValue(lines);
    show('visible');
    await vi.advanceTimersByTimeAsync(0);
    expect(session.away()).toEqual(lines);
    expect(api['markSeen']).toHaveBeenCalledTimes(2);
    // read first, then marked seen
    expect(api['away'].mock.invocationCallOrder[0]).toBeLessThan(
      api['markSeen'].mock.invocationCallOrder[1],
    );
  });

  it('a hidden tab never marks the chat seen as events arrive', async () => {
    vi.useFakeTimers();
    await session.open('cnv_1', 'cnv_1');
    await vi.advanceTimersByTimeAsync(SEEN_DEBOUNCE_MS * 2);
    show('hidden');
    await vi.advanceTimersByTimeAsync(0);
    const calls = api['markSeen'].mock.calls.length;
    session['_state'].update((s) => ({ ...s, lastSeq: s.lastSeq + 5 }));
    TestBed.tick();
    await vi.advanceTimersByTimeAsync(SEEN_DEBOUNCE_MS * 3);
    expect(api['markSeen'].mock.calls.length).toBe(calls);
  });

  it('sending a message clears the lines', async () => {
    api['detail'].mockResolvedValue(
      detail({ whileAway: away([{ kind: 'answer_failed', at: AT }]) }),
    );
    await session.open('cnv_1', 'cnv_1');
    expect(session.away()).not.toBeNull();
    await session.send({ text: 'next', attachmentIds: [], contextRefs: [] }, 'cm-1');
    expect(session.away()).toBeNull();
  });

  it('CHAT-FAIL-29: a title that arrives on the stream reaches the chat list at once', async () => {
    await session.open('cnv_1', 'cnv_1');
    stream.emit(
      ev({
        type: 'CUSTOM',
        name: 'stonks.conversation',
        value: { title: 'Cash overview' },
        seq: 10,
      }),
    );
    session.flush();
    expect(session.title()).toBe('Cash overview');
  });
});
