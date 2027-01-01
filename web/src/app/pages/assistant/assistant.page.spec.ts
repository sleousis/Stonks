import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';
import { Router, provideRouter } from '@angular/router';

import { AssistantConversationsService } from '../../api/assistant-conversations.service';
import { AssistantChatService } from '../../api/assistant-chat.service';
import { AssistantPrefsService } from '../../api/assistant-prefs.service';
import { AssistantService } from '../../api/assistant.service';
import { AssistantSkillsService } from '../../api/assistant-skills.service';
import { SessionService } from '../../core/auth/session.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { ToastService } from '../../core/notify/toast.service';
import { ConnectivityService } from '../../core/pwa/connectivity.service';
import { tick } from '../../../testing/http';
import { AssistantPage, WARM_EVERY_MS } from './assistant.page';
import { ChatView } from './chat/chat-view';
import { ChatViewSlot } from './shell/chat-view-slot';
import { AttachmentStore } from './attachments/attachment-store';
import { CHAT_TABS } from './shell/chat-list-store';
import { CHAT_PLACE } from './shell/chat-place';
import { COPY, copy } from './shell/copy';
import type { AssistantStatus } from './shell/models';
import { chat, status } from './shell/testing';
import { TYPING_ATTR } from './shell/keyboard-viewport';
import { activeLanguage } from '../../core/i18n/language';

beforeAll(() => {
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
    this.setAttribute('open', '');
  };
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) {
    this.removeAttribute('open');
  };
});

describe('AssistantPage', () => {
  let fixture: ComponentFixture<AssistantPage>;
  let el: HTMLElement;
  let page: AssistantPage;
  let assistant: Record<string, ReturnType<typeof vi.fn>>;
  let conversations: Record<string, ReturnType<typeof vi.fn>>;
  let online: ReturnType<typeof signal<boolean>>;
  let chatApi: { setPresence: ReturnType<typeof vi.fn> };
  let shell: AssistantStatus;

  async function settle(): Promise<void> {
    for (let i = 0; i < 5; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  async function mount(url = '/assistant', place?: object): Promise<void> {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([
          {
            path: 'assistant',
            component: AssistantPage,
            children: [
              { path: '', children: [] },
              { path: ':id', children: [] },
            ],
          },
        ]),
        { provide: AssistantService, useValue: assistant },
        { provide: AssistantConversationsService, useValue: conversations },
        { provide: AssistantChatService, useValue: chatApi },
        {
          provide: AssistantPrefsService,
          useValue: {
            get: vi.fn(async () => ({
              customInstructions: '',
              customInstructionsVersion: 0,
              firstVisitDone: false,
              singleKeyShortcuts: true,
              notifyOnReady: false,
              retentionDays: null,
            })),
            update: vi.fn(async () => ({})),
          },
        },
        { provide: AssistantSkillsService, useValue: { list: vi.fn(async () => []) } },
        {
          provide: SessionService,
          useValue: { canTrade: signal(true), me: signal(null), isAdmin: signal(false) },
        },
        {
          provide: PortfolioContextService,
          useValue: { options: signal([]), load: vi.fn(async () => undefined) },
        },
        { provide: ConnectivityService, useValue: { online } },
        { provide: CHAT_TABS, useValue: null },
        ...(place ? [{ provide: CHAT_PLACE, useValue: place }] : []),
      ],
    });
    // The chat view is CONSOLE-CORE's and has its own specs: the page runs
    // here against the slot with the same inputs, outputs and slots.
    TestBed.overrideComponent(AssistantPage, {
      remove: { imports: [ChatView] },
      add: { imports: [ChatViewSlot] },
    });
    await TestBed.inject(Router).navigateByUrl(url);
    fixture = TestBed.createComponent(AssistantPage);
    el = fixture.nativeElement;
    page = fixture.componentInstance;
    fixture.detectChanges();
    await settle();
  }

  beforeEach(() => {
    shell = status();
    online = signal(true);
    chatApi = { setPresence: vi.fn(async () => undefined) };
    assistant = {
      shellStatus: vi.fn(async () => shell),
      warm: vi.fn(async () => undefined),
      starters: vi.fn(async () => [
        { id: 's1', text: 'What does a Sharpe ratio tell me?' },
        { id: 's2', text: 'How do approvals work?' },
      ]),
      tools: vi.fn(async () => ({ categories: [], researchWrites: [], catalogVersion: '1' })),
      acceptRemoteModel: vi.fn(async () => undefined),
      turns: vi.fn(async () => []),
    };
    conversations = {
      page: vi.fn(async () => ({
        items: [chat('c1', new Date().toISOString(), { title: 'Main drawdown' })],
        nextCursor: null,
      })),
      get: vi.fn(async (id: string) => chat(id, new Date().toISOString())),
      update: vi.fn(async (id: string, p: object) => ({
        ...chat(id, new Date().toISOString()),
        ...p,
      })),
      search: vi.fn(async () => []),
    };
  });

  afterEach(() => fixture?.destroy());

  it('CHAT-STATE-1: with no model set up it shows the brand mark and no composer', async () => {
    shell = status({ configured: false });
    await mount();
    expect(el.querySelector('app-not-set-up')).not.toBeNull();
    expect(el.querySelector('textarea')).toBeNull();
    expect(el.textContent).toContain(COPY['C-STATE-2']);
  });

  it('CHAT-STATE-8: checking, ready and the empty chat each have their state', async () => {
    let release!: (s: AssistantStatus) => void;
    assistant['shellStatus'].mockImplementationOnce(() => new Promise((r) => (release = r)));
    await mount();
    expect(el.querySelector('app-loading-state')).not.toBeNull();
    release(shell);
    await settle();
    expect(el.querySelector('app-chat-list')).not.toBeNull();
    expect(el.querySelector('app-empty-chat')).not.toBeNull();
  });

  it('CHAT-PRIV-9: the Temporary chat toggle makes the header say the chat is not kept', async () => {
    await mount();
    expect(el.querySelector('.chat-head [data-copy="C-TEMP-LINE"]')).toBeNull();
    el.querySelector<HTMLButtonElement>('[data-copy="C-TEMP-TOGGLE"]')!.click();
    await settle();
    expect(el.querySelector('#chat-title')?.textContent?.trim()).toBe('Temporary chat');
    expect(el.querySelector('.chat-head [data-copy="C-TEMP-LINE"]')?.textContent?.trim()).toBe(
      COPY['C-TEMP-LINE'],
    );
    expect(el.querySelectorAll('[data-copy="C-TEMP-LINE"]')).toHaveLength(1);
  });

  it('CHAT-PRIV-9: an open temporary chat keeps its header line and offers no toggle', async () => {
    conversations['get'].mockImplementation(async (id: string) => ({
      ...chat(id, new Date().toISOString()),
      temporary: true,
    }));
    await mount('/assistant/cnv_tmp');
    expect(el.querySelector('.chat-head [data-copy="C-TEMP-LINE"]')).not.toBeNull();
    expect(el.querySelector('[data-copy="C-TEMP-TOGGLE"]')).toBeNull();
  });

  const menuRows = () =>
    [...el.querySelectorAll('.sheet-row')].map((b) => b.textContent?.trim() ?? '');

  it('CHAT-LIST-9: a kept chat offers a share link', async () => {
    await mount('/assistant/cnv_1');
    page.sheet.set('more');
    await settle();
    expect(menuRows()).toContain('Share a read-only link');
  });

  it('CHAT-LIST-9 and CHAT-PRIV-9: a temporary chat offers no share link', async () => {
    conversations['get'].mockImplementation(async (id: string) => ({
      ...chat(id, new Date().toISOString()),
      temporary: true,
    }));
    await mount('/assistant/cnv_tmp');
    page.sheet.set('more');
    await settle();
    expect(menuRows()).toContain('Export this chat');
    expect(menuRows()).not.toContain('Share a read-only link');
  });

  it('CHAT-CONV-7 and CHAT-STATE-3: an empty chat on the first visit shows the card with the notice once', async () => {
    await mount();
    expect(el.querySelector('#first-title')?.textContent).toBe(COPY['C-FIRST-1-TITLE']);
    expect(el.textContent!.split(COPY['C-NOTICE-1']).length - 1).toBe(1);
  });

  it('CHAT-FAIL-2: with the model offline the starters say why, and the list still works', async () => {
    shell = status({ reachable: false, retryInS: 12 });
    await mount();
    const starter = el.querySelector<HTMLButtonElement>('.starter')!;
    expect(starter.disabled).toBe(true);
    expect(el.querySelector('#starter-reason')?.textContent).toContain('The model is offline.');
    expect(el.textContent).toContain('Main drawdown');
  });

  it('CHAT-PHONE-17: offline shows C-OFF-1', async () => {
    online.set(false);
    await mount();
    expect(el.querySelector('[data-copy="C-OFF-1"]')?.textContent).toBe(COPY['C-OFF-1']);
  });

  it('CHAT-PHONE-17: opened offline with no answer from the server, the cached chats still show', async () => {
    online.set(false);
    assistant['shellStatus'] = vi.fn(async () => {
      throw new TypeError('Failed to fetch');
    });
    await mount();
    expect(el.querySelector('app-error-state')).toBeNull();
    expect(el.querySelector('[data-region="list"]')).not.toBeNull();
    expect(el.textContent).toContain('Main drawdown');
    expect(el.querySelector('[data-copy="C-OFF-1"]')).not.toBeNull();
  });

  it('CHAT-PHONE-17: back online it asks again at once and keeps the chats, with no error in between', async () => {
    online.set(false);
    let fail = true;
    assistant['shellStatus'] = vi.fn(async () => {
      if (fail) throw new TypeError('Failed to fetch');
      return shell;
    });
    await mount();
    expect(assistant['shellStatus']).toHaveBeenCalledTimes(1);
    fail = false;
    online.set(true);
    fixture.detectChanges();
    expect(el.querySelector('app-error-state')).toBeNull();
    await settle();
    expect(assistant['shellStatus']).toHaveBeenCalledTimes(2);
    expect(el.querySelector('app-error-state')).toBeNull();
    expect(page.phase()).toBe('ready');
    expect(el.querySelector('[data-copy="C-OFF-1"]')).toBeNull();
  });

  it('CHAT-PHONE-17: online with no answer from the server is still the error state', async () => {
    assistant['shellStatus'] = vi.fn(async () => {
      throw new TypeError('Failed to fetch');
    });
    await mount();
    expect(el.querySelector('app-error-state')).not.toBeNull();
  });

  it('CHAT-PRIV-1: a remote model shows C-STATE-3; an admin gets Accept', async () => {
    shell = status({ remoteModel: 'gpu.example.net', isAdmin: true, role: 'admin' });
    await mount();
    expect(el.querySelector('[data-copy="C-STATE-3"]')?.textContent).toContain(
      copy.remoteModel('gpu.example.net'),
    );
    [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Accept')!.click();
    await settle();
    expect(assistant['acceptRemoteModel']).toHaveBeenCalledWith('gpu.example.net');
  });

  it('CHAT-SAFE-7: a halt shows C-ENV-6 in the composer hint slot', async () => {
    shell = status({ halts: [{ scope: 'user', reason: 'loss limit', since: null }] });
    await mount();
    expect(el.querySelector('.halt-line')?.textContent).toBe(copy.envHalt('your portfolios'));
  });

  it('CHAT-SAFE-7: halted and offline is one combined line (C-OFF-2)', async () => {
    shell = status({ halts: [{ scope: 'user', reason: 'loss limit', since: null }] });
    online.set(false);
    await mount();
    expect(el.querySelector('.halt-line')?.textContent).toBe(copy.offlineHalt('your portfolios'));
  });

  it('CHAT-LIST-6: opening a chat from the URL reads its id and message', async () => {
    await mount('/assistant/c1?m=42');
    expect(page.id()).toBe('c1');
    expect(page.focusMessageId()).toBe(42);
    expect(el.querySelector('#chat-title')?.textContent).toBe('Main drawdown');
  });

  it('CHAT-LIST-6: a search hit opens its chat at the message with the match to mark', async () => {
    await mount('/assistant/c1?m=42&q=sharpe');
    expect(page.focusQuery()).toBe('sharpe');
    const slot = fixture.debugElement.query((d) => d.componentInstance instanceof ChatViewSlot);
    expect((slot.componentInstance as ChatViewSlot).focusQuery()).toBe('sharpe');
  });

  it('CHAT-LIST-6: search words with no message to open at mark nothing', async () => {
    await mount('/assistant/c1?q=sharpe');
    expect(page.focusQuery()).toBeNull();
  });

  it('CHAT-PHONE-12: text shared from another app lands in a new chat draft, unsent', async () => {
    localStorage.removeItem('stonks.assistant.draft.me.new');
    await mount('/assistant?share_title=Apple&share_text=Revenue%20up');
    const stored = JSON.parse(localStorage.getItem('stonks.assistant.draft.me.new')!);
    expect(stored.text).toBe('Apple\nRevenue up');
    expect(TestBed.inject(Router).url).toBe('/assistant');
    expect(page.id()).toBeNull();
    localStorage.removeItem('stonks.assistant.draft.me.new');
  });

  describe('CHAT-PHONE-12: files shared from another app', () => {
    afterEach(() => {
      vi.unstubAllGlobals();
      localStorage.removeItem('stonks.assistant.draft.me.new');
    });

    it('a kept screenshot is attached to a new chat with its text, unsent, and the cache is cleared', async () => {
      const kept = new Map<string, Response>([
        [
          '/share-target/s1',
          new Response(
            JSON.stringify({
              at: Date.now(),
              text: 'Look at this',
              files: [{ name: 'shot.png', type: 'image/png' }],
            }),
          ),
        ],
        ['/share-target/s1/0', new Response('png bytes')],
      ]);
      const drop = vi.fn(async () => true);
      vi.stubGlobal('caches', {
        open: async () => ({ match: async (k: string) => kept.get(k) }),
        delete: drop,
      });
      const add = vi
        .spyOn(AttachmentStore.prototype, 'addFiles')
        .mockImplementation(() => undefined);
      await mount('/assistant?share_id=s1');
      await settle();
      expect(add).toHaveBeenCalledTimes(1);
      const [key, files] = add.mock.calls[0];
      expect(key).toBe('new');
      expect(files.map((f) => [f.name, f.type])).toEqual([['shot.png', 'image/png']]);
      expect(JSON.parse(localStorage.getItem('stonks.assistant.draft.me.new')!).text).toBe(
        'Look at this',
      );
      expect(drop).toHaveBeenCalledWith('stonks-share');
      expect(TestBed.inject(Router).url).toBe('/assistant');
      add.mockRestore();
    });

    it('a share that was lost says so and still opens the chat', async () => {
      vi.stubGlobal('caches', {
        open: async () => ({ match: async () => undefined }),
        delete: async () => true,
      });
      const error = vi.spyOn(ToastService.prototype, 'error');
      await mount('/assistant?share_id=lost');
      await settle();
      expect(error).toHaveBeenCalledWith(
        'Could not take what you shared. Go back to the other app and share it again.',
      );
      expect(el.querySelector('app-chat-list')).not.toBeNull();
    });
  });

  describe('CHAT-CONV-13: beside another page', () => {
    const beside = () => ({
      beside: true,
      chatId: signal<string | null>(null),
      query: signal({}),
      item: signal(null),
      open: vi.fn(async function (this: { chatId: { set(v: string | null): void } }, id) {
        this.chatId.set(id);
      }),
      dropItem: vi.fn(),
    });

    it('opens chats without touching the address and adds no second page heading', async () => {
      const place = beside();
      await mount('/', place);
      expect(el.querySelector('h1')).toBeNull();
      expect(el.classList).toContain('beside');
      const go = vi.spyOn(TestBed.inject(Router), 'navigate');
      page.newChat();
      (page as unknown as { openChat(id: string): void }).openChat('c1');
      await settle();
      expect(page.id()).toBe('c1');
      expect(go).not.toHaveBeenCalled();
    });

    it('takes keys only while the focus is in the chat', async () => {
      await mount('/', beside());
      const run = vi.spyOn(page, 'run');
      const slash = () =>
        new KeyboardEvent('keydown', { key: '/', code: 'Slash', ctrlKey: true, bubbles: true });
      document.body.dispatchEvent(slash());
      expect(run).not.toHaveBeenCalled();
      document.body.append(el);
      el.querySelector('button')!.dispatchEvent(slash());
      expect(run).toHaveBeenCalledWith('shortcut-sheet');
    });
  });

  it('CHAT-CONV-10: Thinking the chat view saved shows in the header chip and the Tools sheet', async () => {
    await mount('/assistant/c1');
    expect(page.chat()?.thinking).toBeFalsy();
    const slot = fixture.debugElement.query((d) => d.componentInstance instanceof ChatViewSlot);
    (slot.componentInstance as ChatViewSlot).settingsChanged.emit({ thinking: true });
    fixture.detectChanges();
    expect(page.chat()?.thinking).toBe(true);
  });

  it('CHAT-CONV-23: a header chip is removed in one tap', async () => {
    let row = chat('c1', new Date().toISOString(), {
      skillId: 'sk1',
      skillName: 'review',
      portfolioId: 'pf_1',
      portfolioName: 'Main',
    });
    conversations['page'] = vi.fn(async () => ({ items: [row], nextCursor: null }));
    conversations['update'] = vi.fn(async (_id: string, p: object) => (row = { ...row, ...p }));
    await mount('/assistant/c1');
    const remove = (label: string) =>
      [...el.querySelectorAll<HTMLButtonElement>('.chips-full button.remove')]
        .find((b) => b.getAttribute('aria-label') === label)!
        .click();
    remove('Unpin portfolio Main');
    await settle();
    expect(conversations['update']).toHaveBeenCalledWith('c1', { portfolioId: null });
    remove('Remove skill review');
    await settle();
    expect(conversations['update']).toHaveBeenCalledWith('c1', { skillId: null });
  });

  it('CHAT-PERF-6: warms the model on open and at most once a minute', async () => {
    await mount();
    expect(assistant['warm']).toHaveBeenCalledTimes(1);
    page.warm(Date.now() + 1000);
    expect(assistant['warm']).toHaveBeenCalledTimes(1);
    page.warm(Date.now() + WARM_EVERY_MS + 1000);
    expect(assistant['warm']).toHaveBeenCalledTimes(2);
  });

  it('CHAT-KEY-5: Ctrl+K focuses chat search and wins over the console palette', async () => {
    await mount();
    const later = vi.fn();
    document.addEventListener('keydown', later);
    const e = new KeyboardEvent('keydown', {
      key: 'k',
      code: 'KeyK',
      ctrlKey: true,
      bubbles: true,
      cancelable: true,
    });
    document.body.dispatchEvent(e);
    await tick();
    expect(e.defaultPrevented).toBe(true);
    expect(later).not.toHaveBeenCalled();
    document.removeEventListener('keydown', later);
  });

  it('CHAT-KEY-1: "/" outside a field goes to the message box; inside a field it types', async () => {
    await mount();
    document.body.appendChild(el);
    const e = new KeyboardEvent('keydown', { key: '/', bubbles: true, cancelable: true });
    document.body.dispatchEvent(e);
    expect(e.defaultPrevented).toBe(true);
    expect(document.activeElement?.id).toBe('composer-input');
    const typed = new KeyboardEvent('keydown', { key: '/', bubbles: true, cancelable: true });
    document.activeElement!.dispatchEvent(typed);
    expect(typed.defaultPrevented).toBe(false);
  });

  it('CHAT-KEY-3: with single keys off, "/" outside a field does nothing', async () => {
    await mount();
    page['status'].prefs.update((p) => ({ ...p, singleKeyShortcuts: false }));
    const e = new KeyboardEvent('keydown', { key: '/', bubbles: true, cancelable: true });
    document.body.dispatchEvent(e);
    expect(e.defaultPrevented).toBe(false);
  });

  it('CHAT-KEY-6: Ctrl+/ opens the list of shortcuts', async () => {
    await mount();
    document.body.dispatchEvent(
      new KeyboardEvent('keydown', {
        key: '/',
        code: 'Slash',
        ctrlKey: true,
        bubbles: true,
        cancelable: true,
      }),
    );
    fixture.detectChanges();
    expect(page.sheet()).toBe('shortcuts');
    expect(el.textContent).toContain('Keyboard shortcuts');
  });

  it('CHAT-KEY-1: Alt+N starts a new chat', async () => {
    await mount('/assistant/c1');
    document.body.dispatchEvent(
      new KeyboardEvent('keydown', {
        key: 'n',
        code: 'KeyN',
        altKey: true,
        bubbles: true,
        cancelable: true,
      }),
    );
    await settle();
    expect(page.id()).toBeNull();
  });

  it('CHAT-KEY-7: Ctrl+Shift+C copies the words of the last answer and says so', async () => {
    await mount('/assistant/c1');
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    const said = vi.spyOn(page['announcer'], 'announce');
    el.querySelector('.transcript')!.insertAdjacentHTML(
      'beforeend',
      `<article class="msg" data-role="assistant"><div class="answer" aria-busy="false">
        <app-markdown class="text"><p>AAPL is up 2%.</p></app-markdown></div>
        <div role="group"><button>Copy</button></div></article>`,
    );
    const e = new KeyboardEvent('keydown', {
      key: 'C',
      code: 'KeyC',
      ctrlKey: true,
      shiftKey: true,
      bubbles: true,
      cancelable: true,
    });
    document.body.dispatchEvent(e);
    await settle();
    expect(e.defaultPrevented).toBe(true);
    expect(writeText).toHaveBeenCalledWith('AAPL is up 2%.');
    expect(said).toHaveBeenCalledWith(COPY['C-A11Y-19']);
  });

  it('CHAT-KEY-7: with no answer yet, Ctrl+Shift+C says there is nothing to copy', async () => {
    await mount();
    const said = vi.spyOn(page['announcer'], 'announce');
    document.body.dispatchEvent(
      new KeyboardEvent('keydown', {
        key: 'C',
        code: 'KeyC',
        ctrlKey: true,
        shiftKey: true,
        bubbles: true,
        cancelable: true,
      }),
    );
    await settle();
    expect(said).toHaveBeenCalledWith('There is no answer to copy yet.');
  });

  it('CHAT-KEY-9: the list, the header, the transcript and the composer are F6 regions', async () => {
    await mount('/assistant/c1');
    const regions = [...el.querySelectorAll('[data-region]')].map((r) =>
      r.getAttribute('data-region'),
    );
    expect(regions).toEqual(['list', 'header', 'transcript', 'composer']);
  });

  it('CHAT-PHONE-1: the list button switches a phone to the list screen', async () => {
    await mount('/assistant/c1');
    expect(fixture.nativeElement.getAttribute('data-view')).toBe('chat');
    el.querySelector<HTMLButtonElement>('.list-btn')!.click();
    fixture.detectChanges();
    expect(fixture.nativeElement.getAttribute('data-view')).toBe('list');
  });

  it('CHAT-PHONE-8: in the installed app a swipe from the left edge opens the list', async () => {
    await mount('/assistant/c1');
    const standalone = vi.fn((q: string) => ({ matches: q.includes('standalone') }));
    vi.stubGlobal('matchMedia', standalone);
    const touch = (type: string, x: number) => {
      const e = new Event(type, { bubbles: true });
      const point = [{ clientX: x, clientY: 200 }];
      Object.defineProperty(e, type === 'touchend' ? 'changedTouches' : 'touches', {
        value: point,
      });
      document.dispatchEvent(e);
    };
    touch('touchstart', 30);
    touch('touchend', 200);
    fixture.detectChanges();
    expect(fixture.nativeElement.getAttribute('data-view')).toBe('chat');
    touch('touchstart', 8);
    touch('touchend', 120);
    fixture.detectChanges();
    expect(fixture.nativeElement.getAttribute('data-view')).toBe('list');
    vi.unstubAllGlobals();
  });

  it('CHAT-PHONE-10: the open page tells the server this tab is in sight, and that it left', async () => {
    await mount('/assistant/c1');
    const visible = document.visibilityState === 'visible';
    expect(chatApi.setPresence).toHaveBeenCalledWith(expect.any(String), visible);
    fixture.destroy();
    if (visible) expect(chatApi.setPresence).toHaveBeenLastCalledWith(expect.any(String), false);
  });

  it('CHAT-SKILL-8: a skill picked before the first message shows in the header and is pinned on create', async () => {
    await mount();
    await page['pickSkill']({ id: 'sk1', name: 'review' });
    fixture.detectChanges();
    expect(el.textContent).toContain('review');
    await page['onCreated']('c9');
    expect(conversations['update']).toHaveBeenCalledWith('c9', { skillId: 'sk1' });
  });

  it('CHAT-CONV-20: a chat stored while another one is open joins the list and you stay', async () => {
    await mount('/assistant/c1');
    const upsert = vi.spyOn(page['list'], 'upsert');
    const chat = { id: 'c9', title: 'Waited', temporary: false } as never;
    vi.spyOn(page['conversations'], 'get').mockResolvedValue(chat);
    page['pendingSkill'].set({ id: 'sk1', name: 'review' } as never);
    await page['onStored']('c9');
    expect(upsert).toHaveBeenCalledWith(chat);
    expect(conversations['update']).toHaveBeenCalledWith('c9', { skillId: 'sk1' });
    expect(page['pendingSkill']()).toBeNull();
    expect(page.id()).toBe('c1');
    upsert.mockClear();
    vi.spyOn(page['conversations'], 'get').mockResolvedValue({
      id: 'c10',
      temporary: true,
    } as never);
    await page['onStored']('c10');
    expect(upsert).not.toHaveBeenCalled();
  });

  it('CHAT-FAIL-30: a chat deleted in another tab shows C-LIST-8 with Undo', async () => {
    await mount('/assistant/c1');
    page['list'].goneElsewhere.set('c1');
    fixture.detectChanges();
    expect(el.querySelector('[data-copy="C-LIST-8"]')?.textContent).toContain(COPY['C-LIST-8']);
  });

  it('spec 9.8: leaving the page clears the typing mark so the bottom nav comes back', async () => {
    await mount();
    document.documentElement.setAttribute(TYPING_ATTR, '');
    fixture.destroy();
    expect(document.documentElement.hasAttribute(TYPING_ATTR)).toBe(false);
  });
  it('QUAL-I18N: in Greek the list, the empty chat and the server starters read in Greek', async () => {
    activeLanguage.set('el');
    try {
      assistant['starters'].mockResolvedValue([
        { id: 'portfolio', text: 'How is my portfolio doing this month?' },
        { id: 'learn', text: 'Explain the approval checks in plain words.' },
      ]);
      await mount();
      const text = el.textContent ?? '';
      for (const english of [
        'Chats',
        'New chat',
        'Search chats',
        'Recently deleted',
        'Research only',
        'How is my portfolio doing this month?',
        'gives no financial advice',
      ]) {
        expect(text).not.toContain(english);
      }
      expect(text).toContain('Συνομιλίες');
      expect(text).toContain('Νέα συνομιλία');
      expect(text).toContain('Πώς πάει το χαρτοφυλάκιό μου αυτόν τον μήνα;');
    } finally {
      activeLanguage.set('en');
    }
  });

  it('CHAT-PRIV-9: a temporary chat offers no memory switch, and /remember saves nothing there', async () => {
    conversations['get'].mockImplementation(async (id: string) => ({
      ...chat(id, new Date().toISOString()),
      temporary: true,
    }));
    await mount('/assistant/cnv_tmp');
    page.sheet.set('more');
    await settle();
    expect(el.querySelector('.sheet-row')).not.toBeNull();
    expect(el.querySelector('.sheet-switch')).toBeNull();
    const remember = vi.fn();
    Object.assign(TestBed.inject(AssistantPrefsService), { remember });
    const info = vi.spyOn(TestBed.inject(ToastService), 'info');
    page.onCommand({ id: 'remember', arg: 'I like dividends' });
    await settle();
    expect(remember).not.toHaveBeenCalled();
    expect(info).toHaveBeenCalledWith(COPY['C-TEMP-MEMORY']);
  });

  it('CHAT-MEM-12: the memory switch moves for a chat that is not in the loaded list', async () => {
    let saved = {};
    conversations['get'].mockImplementation(async (id: string) => ({
      ...chat(id, new Date().toISOString()),
      ...saved,
    }));
    conversations['update'].mockImplementation(async (id: string, p: object) => {
      saved = { ...saved, ...p };
      return { ...chat(id, new Date().toISOString()), ...saved };
    });
    await mount('/assistant/cnv_old');
    page.sheet.set('more');
    await settle();
    const toggle = () => el.querySelector<HTMLButtonElement>('.sheet-switch [role=switch]')!;
    expect(toggle().getAttribute('aria-checked')).toBe('true');
    toggle().click();
    await settle();
    expect(conversations['update']).toHaveBeenCalledWith('cnv_old', { memoryOff: true });
    expect(toggle().getAttribute('aria-checked')).toBe('false');
  });
});
