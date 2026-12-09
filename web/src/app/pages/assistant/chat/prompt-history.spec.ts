import { HistoryWalker, PromptHistory, mergeHistory, searchHistory } from './prompt-history';
import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';
import { SessionService } from '../../../core/auth/session.service';
import { AssistantKeysService } from '../../../api/assistant-keys.service';

const e = (text: string, sentAt: number, conversationId: string | null = 'c1') => ({
  text,
  sentAt,
  conversationId,
});

describe('prompt history (spec 5.7)', () => {
  beforeEach(() => localStorage.clear());

  it('merges newest first and shows consecutive duplicates once', () => {
    const out = mergeHistory([
      [e('a', 1), e('b', 3)],
      [e('b', 2), e('c', 4)],
    ]);
    expect(out.map((x) => x.text)).toEqual(['c', 'b', 'a']);
    expect(mergeHistory([[e('x', 1), e('x', 2), e('y', 3), e('x', 4)]]).map((x) => x.text)).toEqual(
      ['x', 'y', 'x'],
    );
  });

  it('keeps at most 200', () => {
    const many = Array.from({ length: 250 }, (_, i) => e(`p${i}`, i));
    expect(mergeHistory([many]).length).toBe(200);
  });

  it('walks up and down, and Down past the newest gives the draft back', () => {
    const w = new HistoryWalker([e('newest', 3), e('older', 2), e('oldest', 1)], 'my draft');
    expect(w.browsing).toBe(false);
    expect(w.prev()).toBe('newest');
    expect(w.prev()).toBe('older');
    expect(w.prev()).toBe('oldest');
    expect(w.prev()).toBeNull();
    expect(w.next()).toBe('older');
    expect(w.next()).toBe('newest');
    expect(w.next()).toBe('my draft');
    expect(w.browsing).toBe(false);
  });

  it('searches every word, in this chat or all chats', () => {
    const list = [e('Show AAPL prices', 2, 'c1'), e('aapl dividends', 1, 'c2')];
    expect(searchHistory(list, 'aapl', 'all', 'c1').length).toBe(2);
    expect(searchHistory(list, 'aapl', 'chat', 'c1').length).toBe(1);
    expect(searchHistory(list, 'aapl price', 'all', null).map((x) => x.text)).toEqual([
      'Show AAPL prices',
    ]);
  });

  it('records per person, merges the server list and keeps 10 cleared drafts', async () => {
    const promptHistory = vi.fn(async () => [
      { text: 'from phone', conversationId: 'c9', sentAt: '2026-12-08T10:00:00Z' },
    ]);
    TestBed.configureTestingModule({
      providers: [
        { provide: SessionService, useValue: { me: signal({ user_id: 'u7' }) } },
        { provide: AssistantKeysService, useValue: { promptHistory } },
      ],
    });
    const h = TestBed.inject(PromptHistory);
    h.record('hello', 'c1', Date.parse('2026-12-08T11:00:00Z'));
    expect(localStorage.getItem('stonks.assistant.history.u7')).toContain('hello');
    await h.refresh(Date.parse('2026-12-08T11:00:00Z'));
    expect(h.entries().map((x) => x.text)).toEqual(['hello', 'from phone']);
    for (let i = 0; i < 12; i++) h.pushCleared({ text: `d${i}`, contextRefs: [] });
    expect(h.popCleared()?.text).toBe('d11');
    let n = 1;
    while (h.popCleared()) n++;
    expect(n).toBe(10);
  });
});
