import { TestBed } from '@angular/core/testing';

import { AssistantChatService } from '../../../api/assistant-chat.service';
import { ASSISTANT_STREAM } from '../../../api/assistant-stream';
import { ATTACHMENTS_PORT, SESSION_PORT } from '../contracts';
import { CHAT_FRAME_SCHEDULER, ChatSession } from './chat-session';
import { ORDER_POLL_MS, orderStatusEvents, watchedDraftIds } from './order-status-watch';
import { FakeStream, fakeAttachments, order, resetSeq } from './testing';

describe('order status watch (CHAT-GENUI-19)', () => {
  it('watches only cards that can still change', () => {
    const orders = {
      a: order({ draftId: 'a', status: 'pending' }),
      b: order({ draftId: 'b', status: 'approved' }),
      c: order({ draftId: 'c', status: 'submitted' }),
      d: order({ draftId: 'd', status: 'filled' }),
      e: order({ draftId: 'e', status: 'expired' }),
    };
    expect(watchedDraftIds(orders)).toEqual(['a', 'b', 'c']);
  });

  it('turns changed statuses into order_status events that never move the stream', () => {
    const orders = { a: order({ draftId: 'a' }), b: order({ draftId: 'b' }) };
    const events = orderStatusEvents(
      orders,
      [
        { draftId: 'a', status: 'pending' },
        { draftId: 'b', status: 'filled' },
        { draftId: 'zzz', status: 'filled' },
      ],
      1000,
    );
    expect(events).toEqual([
      {
        type: 'CUSTOM',
        name: 'stonks.order_status',
        seq: 0,
        timestamp: 1000,
        value: { draftId: 'b', status: 'filled', at: 1000 },
      },
    ]);
  });

  describe('in an open chat', () => {
    let api: Record<string, ReturnType<typeof vi.fn>>;
    let session: ChatSession;

    beforeEach(() => {
      resetSeq();
      vi.useFakeTimers();
      api = {
        detail: vi.fn(async () => ({
          id: 'cnv_1',
          title: 'Chat',
          createdAt: '2026-12-05T10:00:00Z',
          updatedAt: '2026-12-05T10:00:00Z',
          lastSeq: 3,
          messages: [
            {
              id: 2,
              role: 'assistant',
              content: '',
              createdAt: '2026-12-05T10:00:00Z',
              turnId: 'trn_1',
              meta: { suggestedOrders: [order({ status: 'pending' })] },
            },
          ],
          queue: { conversationId: 'cnv_1', items: [] },
        })),
        suggestedStatuses: vi.fn(async () => [{ draftId: 'drf_1', status: 'approved' }]),
      };
      TestBed.configureTestingModule({
        providers: [
          ChatSession,
          { provide: AssistantChatService, useValue: api },
          { provide: ASSISTANT_STREAM, useValue: new FakeStream() },
          { provide: SESSION_PORT, useValue: { reauthenticate: vi.fn(async () => true) } },
          { provide: ATTACHMENTS_PORT, useValue: fakeAttachments() },
          { provide: CHAT_FRAME_SCHEDULER, useValue: (cb: () => void) => (cb(), () => undefined) },
        ],
      });
      session = TestBed.inject(ChatSession);
    });

    afterEach(() => {
      session.dispose();
      vi.useRealTimers();
    });

    it('a decision made on another device shows on the card within 5 s', async () => {
      await session.open('cnv_1', 'cnv_1');
      TestBed.tick();
      expect(session.state().orders['drf_1'].status).toBe('pending');
      expect(ORDER_POLL_MS).toBeLessThanOrEqual(5000);
      await vi.advanceTimersByTimeAsync(ORDER_POLL_MS);
      expect(api['suggestedStatuses']).toHaveBeenCalledWith('cnv_1');
      expect(session.state().orders['drf_1'].status).toBe('approved');
    });

    it('stops reading once every card is settled', async () => {
      api['suggestedStatuses'].mockResolvedValue([{ draftId: 'drf_1', status: 'filled' }]);
      await session.open('cnv_1', 'cnv_1');
      TestBed.tick();
      await vi.advanceTimersByTimeAsync(ORDER_POLL_MS);
      expect(session.state().orders['drf_1'].status).toBe('filled');
      TestBed.tick();
      const calls = api['suggestedStatuses'].mock.calls.length;
      await vi.advanceTimersByTimeAsync(ORDER_POLL_MS * 3);
      expect(api['suggestedStatuses'].mock.calls.length).toBe(calls);
    });
  });
});
