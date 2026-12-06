import { TestBed } from '@angular/core/testing';

import { AssistantConversationsService } from '../../../api/assistant-conversations.service';
import { ToastService } from '../../../core/notify/toast.service';
import { CHAT_TABS, ChatListStore } from './chat-list-store';
import { COPY } from './copy';
import { chat } from './testing';

/**
 * CHAT-LIST-3 with the real toast service: the Undo toast after a delete
 * stays 10 s, holds while it has focus or the pointer (WCAG 2.2.1), and
 * Undo restores the chat. The toast outlet renders it as a focusable
 * region with a real button, so it is reachable by keyboard.
 */
describe('Undo toast after delete', () => {
  let toasts: ToastService;
  let store: ChatListStore;
  let restore: ReturnType<typeof vi.fn>;

  beforeEach(async () => {
    vi.useFakeTimers();
    restore = vi.fn(async (id: string) => chat(id, '2026-12-06T08:00:00Z'));
    TestBed.configureTestingModule({
      providers: [
        ChatListStore,
        { provide: CHAT_TABS, useValue: null },
        {
          provide: AssistantConversationsService,
          useValue: {
            page: async () => ({ items: [chat('a', '2026-12-06T08:00:00Z')], nextCursor: null }),
            delete: async () => undefined,
            restore,
          },
        },
      ],
    });
    toasts = TestBed.inject(ToastService);
    store = TestBed.inject(ChatListStore);
    await store.load();
    await store.remove(store.chats()[0]);
  });

  afterEach(() => vi.useRealTimers());

  it('CHAT-LIST-3: shows C-LIST-6 with Undo for 10 s', () => {
    expect(toasts.toasts()[0]).toMatchObject({
      message: COPY['C-LIST-6'],
      action: { label: 'Undo' },
    });
    vi.advanceTimersByTime(9_900);
    expect(toasts.toasts()).toHaveLength(1);
    vi.advanceTimersByTime(200);
    expect(toasts.toasts()).toHaveLength(0);
  });

  it('CHAT-LIST-3: holds while focused or hovered', () => {
    const id = toasts.toasts()[0].id;
    toasts.pause(id, 'focus');
    vi.advanceTimersByTime(60_000);
    expect(toasts.toasts()).toHaveLength(1);
    toasts.pause(id, 'hover');
    toasts.resume(id, 'focus');
    vi.advanceTimersByTime(60_000);
    expect(toasts.toasts()).toHaveLength(1);
    toasts.resume(id, 'hover');
    vi.advanceTimersByTime(10_100);
    expect(toasts.toasts()).toHaveLength(0);
  });

  it('CHAT-LIST-3: Undo restores the chat into the list', async () => {
    await toasts.toasts()[0].action!.run!();
    expect(restore).toHaveBeenCalledWith('a');
    expect(store.chats().map((c) => c.id)).toEqual(['a']);
  });
});
