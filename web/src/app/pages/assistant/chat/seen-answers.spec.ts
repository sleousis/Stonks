import { lastFinishedAnswer, markSeen, unreadAnswer } from './seen-answers';
import type { ChatMessage } from './chat-state';

function answer(id: number, over: Partial<ChatMessage> = {}): ChatMessage {
  return {
    key: `m:${id}`,
    id,
    role: 'assistant',
    createdAt: 0,
    parentId: null,
    text: '',
    clientMessageId: null,
    attachmentIds: [],
    attachmentRefs: [],
    contextRefs: [],
    local: null,
    runId: null,
    streaming: false,
    parts: [],
    ending: 'answered',
    error: null,
    textEndedAt: null,
    grounding: null,
    outcome: null,
    notices: [],
    feedback: null,
    info: null,
    rowIds: [id],
    summary: null,
    ...over,
  };
}

function user(id: number): ChatMessage {
  return { ...answer(id), key: `c:${id}`, role: 'user', ending: null };
}

describe('seen answers (CHAT-CONV-21)', () => {
  beforeEach(() => localStorage.clear());

  it('the newest finished answer is the last one that is not streaming', () => {
    expect(lastFinishedAnswer([user(1), answer(2), user(3), answer(4)])?.key).toBe('m:4');
    expect(
      lastFinishedAnswer([user(1), answer(2), user(3), answer(4, { streaming: true })])?.key,
    ).toBe('m:2');
    expect(lastFinishedAnswer([user(1)])).toBeNull();
  });

  it('a chat opened for the first time on this device has nothing unread', () => {
    expect(unreadAnswer('cnv_a', [user(1), answer(2)])).toBeNull();
  });

  it('an answer that finished after you last saw the chat is unread', () => {
    markSeen('cnv_a', [user(1), answer(2)]);
    expect(unreadAnswer('cnv_a', [user(1), answer(2)])).toBeNull();
    const later = [user(1), answer(2), user(3), answer(7)];
    expect(unreadAnswer('cnv_a', later)?.key).toBe('m:7');
    markSeen('cnv_a', later);
    expect(unreadAnswer('cnv_a', later)).toBeNull();
  });

  it('a merged answer counts its newest row', () => {
    markSeen('cnv_a', [user(1), answer(2)]);
    expect(unreadAnswer('cnv_a', [user(1), answer(2, { rowIds: [2, 5] })])?.key).toBe('m:2');
  });

  it('chats are kept apart', () => {
    markSeen('cnv_a', [answer(9)]);
    markSeen('cnv_b', [answer(1)]);
    expect(unreadAnswer('cnv_b', [answer(3)])?.key).toBe('m:3');
    expect(unreadAnswer('cnv_a', [answer(9)])).toBeNull();
  });
});
