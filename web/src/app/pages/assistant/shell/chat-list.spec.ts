import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { signal } from '@angular/core';

import { AssistantConversationsService } from '../../../api/assistant-conversations.service';
import { ToastService } from '../../../core/notify/toast.service';
import { ConnectivityService } from '../../../core/pwa/connectivity.service';
import { tick } from '../../../../testing/http';
import { ChatList, splitHit } from './chat-list';
import { CHAT_TABS, ChatListStore } from './chat-list-store';
import { COPY } from './copy';
import { chat } from './testing';

async function settle(fixture: ComponentFixture<unknown>): Promise<void> {
  for (let i = 0; i < 4; i++) {
    await tick();
    fixture.detectChanges();
  }
}

const today = new Date().toISOString();

describe('ChatList', () => {
  let fixture: ComponentFixture<ChatList>;
  let el: HTMLElement;
  let api: Record<string, ReturnType<typeof vi.fn>>;

  function button(text: string): HTMLButtonElement {
    const b = [...el.querySelectorAll('button')].find((x) => x.textContent?.trim() === text);
    if (!b) throw new Error(`no button ${text}`);
    return b as HTMLButtonElement;
  }

  async function mount(online = signal(true)): Promise<void> {
    TestBed.configureTestingModule({
      imports: [ChatList],
      providers: [
        provideRouter([]),
        ChatListStore,
        { provide: ConnectivityService, useValue: { online } },
        { provide: CHAT_TABS, useValue: null },
        { provide: AssistantConversationsService, useValue: api },
        { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
      ],
    });
    fixture = TestBed.createComponent(ChatList);
    el = fixture.nativeElement;
    fixture.detectChanges();
    await TestBed.inject(ChatListStore).load();
    await settle(fixture);
  }

  beforeEach(() => {
    api = {
      page: vi.fn(async () => ({
        items: [
          chat('a', today, { title: 'Drawdown in Main', skillName: 'review', running: true }),
          chat('b', today, { title: '<b>AAPL</b> notes', pendingOrders: 1 }),
        ],
        nextCursor: null,
      })),
      update: vi.fn(async (id: string, patch: object) => ({ ...chat(id, today), ...patch })),
      delete: vi.fn(async () => undefined),
      restore: vi.fn(),
      search: vi.fn(async () => [
        {
          conversationId: 'z',
          messageId: 9,
          title: 'Older chat',
          snippet: 'the sharpe ratio',
          matchStart: 4,
          matchEnd: 10,
        },
      ]),
      export: vi.fn(),
    };
  });

  it('CHAT-LIST-1: the search box filters rows by title', async () => {
    await mount();
    const box = el.querySelector<HTMLInputElement>('input[type="search"]')!;
    expect(el.querySelector('label[for="chat-search"]')?.textContent).toContain('Search chats');
    box.value = 'drawdown';
    box.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    const titles = [...el.querySelectorAll('.open .title')].map((t) => t.textContent);
    expect(titles).toEqual(['Drawdown in Main']);
  });

  it('CHAT-LIST-13 and CHAT-LIST-6: no title match offers message search, and a hit shows the match highlighted', async () => {
    await mount();
    const box = el.querySelector<HTMLInputElement>('input[type="search"]')!;
    box.value = 'sharpe';
    box.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    // Nothing is claimed before the server has looked at every title.
    expect(el.textContent).not.toContain('No chat titles match');
    expect(el.textContent).toContain('Searching chats');
    await vi.waitFor(() => {
      fixture.detectChanges();
      expect(el.textContent).toContain('No chat titles match "sharpe".');
    });
    button(COPY['C-LIST-4-BUTTON']).click();
    await settle(fixture);
    expect(api['search']).toHaveBeenCalledWith('sharpe');
    expect(el.querySelector('.hit mark')?.textContent).toBe('sharpe');
    let opened: unknown;
    fixture.componentInstance.openHit.subscribe((h) => (opened = h));
    el.querySelector<HTMLButtonElement>('.hit')!.click();
    expect(opened).toMatchObject({ conversationId: 'z', messageId: 9 });
  });

  it('CHAT-LIST-7: a title search shows an archived chat under Archived, with Unarchive', async () => {
    await mount();
    api['page'].mockImplementation(async (_offset: number, filter?: { archived?: boolean }) => ({
      items: filter?.archived ? [chat('x', today, { title: 'Sharpe idea', archived: true })] : [],
      nextCursor: null,
    }));
    const box = el.querySelector<HTMLInputElement>('input[type="search"]')!;
    box.value = 'sharpe';
    box.dispatchEvent(new Event('input'));
    await vi.waitFor(() => {
      fixture.detectChanges();
      expect(el.querySelector('.open .title')?.textContent).toBe('Sharpe idea');
    });
    expect(el.querySelector('.group-title')?.textContent).toBe('Archived');
    expect(el.textContent).not.toContain('No chat titles match');
    el.querySelector<HTMLButtonElement>('button[aria-label="More for Sharpe idea"]')!.click();
    fixture.detectChanges();
    button('Unarchive').click();
    await settle(fixture);
    expect(api['update']).toHaveBeenCalledWith('x', { archived: false });
  });

  it('CHAT-PHONE-17: offline the list is read-only; rename, pin, archive and delete wait', async () => {
    await mount(signal(false));
    expect(el.textContent).toContain('Drawdown in Main');
    el.querySelector<HTMLButtonElement>('button[aria-label="More for Drawdown in Main"]')!.click();
    fixture.detectChanges();
    for (const name of ['Rename', 'Pin', 'Archive', 'Delete']) {
      expect(button(name).disabled).toBe(true);
    }
    expect(button('Export').disabled).toBe(false);
    expect(el.querySelector('.acts')?.textContent).toContain(COPY['C-OFF-READ']);
  });

  it('CHAT-LIST-2: Rename edits the title inline and saves it', async () => {
    await mount();
    el.querySelector<HTMLButtonElement>('button[aria-label="More for Drawdown in Main"]')!.click();
    fixture.detectChanges();
    button('Rename').click();
    fixture.detectChanges();
    const input = el.querySelector<HTMLInputElement>('#rename-a')!;
    input.value = 'Main drawdown';
    input.form!.dispatchEvent(new Event('submit'));
    await settle(fixture);
    expect(api['update']).toHaveBeenCalledWith('a', { title: 'Main drawdown' });
    expect(el.querySelector('#rename-a')).toBeNull();
  });

  it('CHAT-LIST-5: the pinned skill name shows on its row', async () => {
    await mount();
    expect(el.querySelector('.skill')?.textContent).toBe('review');
  });

  it('CHAT-LIST-8: rows mark a running answer and a suggested order waiting', async () => {
    await mount();
    const marks = [...el.querySelectorAll('.mark')].map((m) => m.textContent?.trim());
    expect(marks).toEqual([COPY['C-LIST-2-RUNNING'], COPY['C-LIST-2-ORDER']]);
  });

  it('CHAT-MSG-12: titles render as text only', async () => {
    await mount();
    expect(el.querySelector('.open b')).toBeNull();
    expect(el.textContent).toContain('<b>AAPL</b> notes');
  });

  it('CHAT-LIST-12: rows sit under their recency group', async () => {
    await mount();
    expect(el.querySelector('.group-title')?.textContent).toBe('Today');
  });

  it('CHAT-LIST-10: loading shows six skeleton rows; an error shows Retry and keeps the list', async () => {
    let release!: () => void;
    api['page'].mockImplementationOnce(
      () => new Promise((r) => (release = () => r({ items: [], nextCursor: null }))),
    );
    TestBed.configureTestingModule({
      imports: [ChatList],
      providers: [
        provideRouter([]),
        ChatListStore,
        { provide: CHAT_TABS, useValue: null },
        { provide: AssistantConversationsService, useValue: api },
        { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
      ],
    });
    fixture = TestBed.createComponent(ChatList);
    el = fixture.nativeElement;
    const store = TestBed.inject(ChatListStore);
    const first = store.load();
    fixture.detectChanges();
    expect(el.querySelectorAll('.skel')).toHaveLength(6);
    release();
    await first;
    await store.load();
    await settle(fixture);
    api['page'].mockRejectedValueOnce(new Error('down'));
    await store.load();
    await settle(fixture);
    expect(el.textContent).toContain(COPY['C-LIST-5']);
    expect(el.querySelectorAll('.open').length).toBe(2);
    button('Retry').click();
    await settle(fixture);
    expect(el.textContent).not.toContain(COPY['C-LIST-5']);
  });

  it('CHAT-LIST-10: more pages load on Show more chats', async () => {
    api['page'].mockResolvedValueOnce({ items: [chat('a', today)], nextCursor: '1' });
    api['page'].mockResolvedValueOnce({
      items: [chat('c', today, { title: 'Third' })],
      nextCursor: null,
    });
    await mount();
    button('Show more chats').click();
    await settle(fixture);
    expect(el.textContent).toContain('Third');
  });

  it('CHAT-STATE-2: an empty list says so with New chat', async () => {
    api['page'].mockResolvedValue({ items: [], nextCursor: null });
    await mount();
    expect(el.textContent).toContain(COPY['C-LIST-3']);
    let started = false;
    fixture.componentInstance.newChat.subscribe(() => (started = true));
    el.querySelector<HTMLButtonElement>('.empty button')!.click();
    expect(started).toBe(true);
  });

  it('CHAT-GENUI-22: deleting a chat with a suggested order waiting asks C-DEL-1', async () => {
    await mount();
    el.querySelector<HTMLButtonElement>('button[aria-label="More for <b>AAPL</b> notes"]')!.click();
    fixture.detectChanges();
    button('Delete').click();
    await settle(fixture);
    expect(el.textContent).toContain(COPY['C-DEL-1']);
    button(COPY['C-DEL-1-DISCARD']).click();
    await settle(fixture);
    expect(api['delete']).toHaveBeenCalledWith('b', true);
  });

  it('CHAT-A11Y-2: every icon button has a name', async () => {
    await mount();
    for (const b of el.querySelectorAll('button')) {
      expect((b.getAttribute('aria-label') ?? b.textContent ?? '').trim()).not.toBe('');
    }
  });
});

describe('splitHit', () => {
  it('cuts the snippet around the match, clamped to its length', () => {
    expect(
      splitHit({
        conversationId: 'c',
        messageId: 1,
        title: '',
        snippet: 'abcdef',
        matchStart: 2,
        matchEnd: 99,
      }),
    ).toEqual(['ab', 'cdef', '']);
  });
});
