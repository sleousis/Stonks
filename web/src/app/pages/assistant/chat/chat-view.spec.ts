import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideFakeChart } from '../../../../testing/fake-chart';
import { SessionService } from '../../../core/auth/session.service';
import { ConfirmService } from '../../../core/confirm/confirm.service';
import { ANNOUNCER, ATTACHMENTS_PORT, STATUS_PORT } from '../contracts';
import { ChatSession } from './chat-session';
import { ChatView, recallScroll, rememberScroll } from './chat-view';
import { ReadingAnchor } from './reading-anchor';
import { newMessage } from './chat-state';
import { COPY } from './copy';
import { order } from './testing';
import { fakeAttachments, fakeSession, fakeStatus } from './testing';

@Component({
  imports: [ChatView],
  template: `<stk-chat-view [conversationId]="id()" draftKey="cnv_1"
    ><p stkEmptyState>Ask anything</p></stk-chat-view
  >`,
})
class Host {
  readonly id = signal<string | null>('cnv_1');
}

// Component provider overrides are compiled once per run, so the fake is read through a factory.
let current: ReturnType<typeof fakeSession>;

let said: string[] = [];

function setup() {
  said = [];
  localStorage.removeItem('stonks.assistant.seen');
  const session = fakeSession();
  current = session;
  TestBed.configureTestingModule({
    providers: [
      provideRouter([]),
      provideFakeChart(),
      { provide: ATTACHMENTS_PORT, useValue: fakeAttachments() },
      { provide: STATUS_PORT, useValue: fakeStatus() },
      { provide: ANNOUNCER, useValue: { announce: (t: string) => said.push(t) } },
      { provide: ConfirmService, useValue: { confirm: vi.fn(async () => true) } },
      { provide: SessionService, useValue: { me: signal({ user_id: 'u1' }) } },
    ],
  });
  TestBed.overrideComponent(ChatView, {
    set: { providers: [{ provide: ChatSession, useFactory: () => current }] },
  });
  const f = TestBed.createComponent(Host);
  f.detectChanges();
  return { f, el: f.nativeElement as HTMLElement, session, said };
}

describe('stk-chat-view', () => {
  it('CHAT-QUEUE-10: a branched chat links back to the message it was copied from', () => {
    const { f, el, session } = setup();
    session.source.set({ conversationId: 'cnv_src', messageId: 42 });
    f.detectChanges();
    const line = el.querySelector('.branched')!;
    expect(line.textContent).toContain('Copied from another chat.');
    const link = line.querySelector('a') as HTMLAnchorElement;
    expect(link.getAttribute('href')).toBe('/assistant/cnv_src?m=42');
  });

  it('CHAT-QUEUE-10: a chat that was not branched shows no source line', () => {
    const { el } = setup();
    expect(el.querySelector('.branched')).toBeNull();
  });

  it('CHAT-A11Y-4: opening a chat puts focus in the composer', async () => {
    const { el, f } = setup();
    await f.whenStable();
    expect(document.activeElement).toBe(el.querySelector('app-composer textarea'));
  });

  it('spec 9.8: on a touch screen opening a chat leaves the keyboard closed and the bottom nav in place', async () => {
    const real = window.matchMedia;
    window.matchMedia = ((q: string) =>
      ({
        matches: q.includes('coarse'),
        media: q,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      }) as unknown as MediaQueryList) as typeof window.matchMedia;
    try {
      (document.activeElement as HTMLElement | null)?.blur();
      const { el, f } = setup();
      await f.whenStable();
      expect(document.activeElement).not.toBe(el.querySelector('app-composer textarea'));
    } finally {
      window.matchMedia = real;
    }
  });

  it('CHAT-CONV-19: opens the chat and shows the empty state slot; the check-figures line moved to the empty chat (F16)', async () => {
    const { el, session } = setup();
    expect(session.open).toHaveBeenCalledWith('cnv_1', 'cnv_1', null);
    expect(el.textContent).toContain('Ask anything');
    expect(el.textContent).not.toContain(COPY['C-NOTICE-2']);
    expect(el.querySelector('app-composer textarea')).toBeTruthy();
  });

  it('CHAT-QUEUE-16: Escape in the transcript stops the running turn', () => {
    const { f, el, session } = setup();
    session.state.update((s) => ({
      ...s,
      run: { runId: 'r', kind: 'message', startedAt: 0, userMessageId: 1, answerKey: 'r:r' },
    }));
    f.detectChanges();
    el.querySelector('app-transcript')!.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }),
    );
    expect(session.stop).toHaveBeenCalledWith('elsewhere');
  });

  it('CHAT-CONV-21: a chat with an answer that finished while away opens at the start of that answer', async () => {
    const seen: string[] = [];
    const real = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = function (this: Element) {
      seen.push(this.getAttribute('data-key') ?? '');
    };
    try {
      const { f, session } = setup();
      localStorage.setItem('stonks.assistant.seen', JSON.stringify({ cnv_1: 2 }));
      session.state.update((s) => ({
        ...s,
        messages: [
          newMessage({ key: 'c:1', role: 'user', id: 1, text: 'hi' }),
          newMessage({ key: 'm:2', role: 'assistant', id: 2, rowIds: [2], ending: 'answered' }),
          newMessage({ key: 'c:3', role: 'user', id: 3, text: 'and now?' }),
          newMessage({ key: 'm:7', role: 'assistant', id: 7, rowIds: [7], ending: 'answered' }),
        ],
      }));
      f.detectChanges();
      await f.whenStable();
      await new Promise((r) => setTimeout(r));
      expect(seen).toEqual(['m:7']);
      // Seen now: the next open keeps its place.
      expect(JSON.parse(localStorage.getItem('stonks.assistant.seen')!)).toEqual({ cnv_1: 7 });
    } finally {
      Element.prototype.scrollIntoView = real;
      localStorage.clear();
    }
  });

  it('CHAT-CONV-18: text selected in an answer offers "Ask about this", which quotes it into the composer', async () => {
    const { f, el, session } = setup();
    session.state.update((s) => ({
      ...s,
      messages: [
        newMessage({ key: 'c:1', role: 'user', id: 1, text: 'how risky?' }),
        newMessage({
          key: 'm:2',
          role: 'assistant',
          id: 2,
          rowIds: [2],
          ending: 'answered',
          parts: [{ kind: 'text', messageId: 2, text: 'Drawdown was 8%.', streaming: false }],
        }),
      ],
    }));
    f.detectChanges();
    await f.whenStable();
    const answer = el.querySelector('article[data-role="assistant"]')!;
    const sel = window.getSelection()!;
    const range = document.createRange();
    range.selectNodeContents(answer.querySelector('p') ?? answer);
    sel.removeAllRanges();
    sel.addRange(range);
    document.dispatchEvent(new Event('selectionchange'));
    f.detectChanges();
    const ask = el.querySelector<HTMLButtonElement>('button.ask-about');
    expect(ask?.textContent?.trim()).toBe('Ask about this');
    ask!.click();
    expect(session.quote).toHaveBeenCalledWith(expect.stringContaining('Drawdown was 8%.'));
    f.detectChanges();
    expect(el.querySelector('button.ask-about')).toBeNull();
    // Your own message offers nothing.
    range.selectNodeContents(el.querySelector('article[data-role="user"]')!);
    sel.removeAllRanges();
    sel.addRange(range);
    document.dispatchEvent(new Event('selectionchange'));
    f.detectChanges();
    expect(el.querySelector('button.ask-about')).toBeNull();
    sel.removeAllRanges();
  });

  it('CHAT-CONV-21: scroll positions are kept per chat', () => {
    rememberScroll('cnv_a', 420);
    expect(recallScroll('cnv_a')).toBe(420);
    expect(recallScroll('cnv_b')).toBeNull();
  });

  it('CHAT-PERF-10: scrolling notes the reading place at once, then at most every 150 ms', async () => {
    const { el, f } = setup();
    await f.whenStable();
    const note = vi.spyOn(ReadingAnchor.prototype, 'note').mockImplementation(() => undefined);
    const scroller = el.querySelector<HTMLElement>('.scroller')!;
    vi.useFakeTimers();
    try {
      for (let i = 0; i < 20; i++) scroller.dispatchEvent(new Event('scroll'));
      expect(note).toHaveBeenCalledTimes(1);
      vi.advanceTimersByTime(150);
      expect(note).toHaveBeenCalledTimes(2); // the place where it came to rest
      vi.advanceTimersByTime(1000);
      expect(note).toHaveBeenCalledTimes(2);
      scroller.dispatchEvent(new Event('scroll'));
      expect(note).toHaveBeenCalledTimes(3);
    } finally {
      vi.useRealTimers();
      note.mockRestore();
    }
  });

  it('CHAT-PHONE-15: a resize (rotation, split screen, keyboard) keeps the reading position, or the end while following', async () => {
    const callbacks: ResizeObserverCallback[] = [];
    const real = globalThis.ResizeObserver;
    globalThis.ResizeObserver = class {
      constructor(cb: ResizeObserverCallback) {
        callbacks.push(cb);
      }
      observe = vi.fn();
      unobserve = vi.fn();
      disconnect = vi.fn();
    } as unknown as typeof ResizeObserver;
    const note = vi.spyOn(ReadingAnchor.prototype, 'note');
    const restore = vi.spyOn(ReadingAnchor.prototype, 'restore');
    try {
      const { el, f } = setup();
      await f.whenStable();
      const scroller = el.querySelector<HTMLElement>('.scroller')!;
      const size = (w: number, h: number) =>
        [
          { target: scroller, contentRect: { width: w, height: h } },
        ] as unknown as ResizeObserverEntry[];
      const fire = (w: number, h: number) =>
        callbacks.forEach((cb) => cb(size(w, h), {} as ResizeObserver));
      expect(callbacks.length).toBeGreaterThan(0);
      fire(360, 500); // the first measure only records the size
      expect(restore).not.toHaveBeenCalled();
      scroller.dispatchEvent(new Event('scroll'));
      expect(note).toHaveBeenCalled();
      // The reader is above the end: the place is kept.
      const view = f.debugElement.children[0].componentInstance as ChatView;
      (
        view as unknown as { follow: { following: { set(v: boolean): void } } }
      ).follow.following.set(false);
      fire(640, 300);
      expect(restore).toHaveBeenCalledTimes(1);
      // Same size again (a scroll-only change): nothing moves.
      fire(640, 300);
      expect(restore).toHaveBeenCalledTimes(1);
    } finally {
      globalThis.ResizeObserver = real;
      note.mockRestore();
      restore.mockRestore();
    }
  });

  it('CHAT-FAIL: a load error shows inline with Retry, never a blank page', () => {
    const { f, el, session } = setup();
    session.loadError.set('Cannot open this chat.');
    f.detectChanges();
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('Cannot open this chat.');
    (el.querySelector('[role="alert"] button') as HTMLButtonElement).click();
    expect(session.open).toHaveBeenCalledTimes(2);
  });

  const run = { runId: 'r', kind: 'message', startedAt: 0, userMessageId: 1, answerKey: 'r:r' };

  it('CHAT-QUEUE-16: Escape with focus on the page body (after an edit closed) still stops the turn', () => {
    const { f, session } = setup();
    session.state.update((s) => ({ ...s, run }));
    f.detectChanges();
    (document.activeElement as HTMLElement | null)?.blur();
    document.body.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }),
    );
    expect(session.stop).toHaveBeenCalledWith('elsewhere');
  });

  it('CHAT-QUEUE-16: Escape inside an open dialog is left to the dialog', () => {
    const { f, session } = setup();
    session.state.update((s) => ({ ...s, run }));
    f.detectChanges();
    const dlg = document.createElement('div');
    dlg.setAttribute('role', 'dialog');
    const b = document.createElement('button');
    dlg.appendChild(b);
    document.body.appendChild(dlg);
    b.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }),
    );
    dlg.remove();
    expect(session.stop).not.toHaveBeenCalled();
  });

  it('CHAT-A11Y-4: after a Stop from outside the composer focus lands on the Retry of the stopped answer', async () => {
    const { f, el, session } = setup();
    const ending = (key: string, id: number) =>
      newMessage({
        key,
        role: 'assistant',
        id,
        runId: key,
        ending: 'stopped',
        parts: [{ kind: 'text', messageId: id, text: 'part', streaming: false }],
      });
    session.state.update((s) => ({
      ...s,
      messages: [
        ending('r:old', 2),
        newMessage({ key: 'c:2', role: 'user', id: 3, text: 'again' }),
        ending('r:r', 4),
      ],
      run,
    }));
    f.detectChanges();
    session.lastStopKey.set('r:r');
    session.lastStopFrom.set('elsewhere');
    session.state.update((s) => ({ ...s, run: null }));
    f.detectChanges();
    await new Promise((r) => setTimeout(r, 0));
    const focused = document.activeElement as HTMLElement;
    expect(focused.closest('[data-key]')?.getAttribute('data-key')).toBe('r:r');
    void el;
  });

  it('CHAT-A11Y-6: a draft made during the turn is announced when the turn ends with text in the composer', async () => {
    const { f, el, session, said } = setup();
    const box = el.querySelector('app-composer textarea') as HTMLTextAreaElement;
    box.value = 'typing';
    box.dispatchEvent(new Event('input'));
    session.state.update((s) => ({ ...s, run }));
    f.detectChanges();
    session.state.update((s) => ({ ...s, orders: { drf_1: order() } }));
    f.detectChanges();
    session.state.update((s) => ({ ...s, run: null }));
    f.detectChanges();
    await new Promise((r) => setTimeout(r, 0));
    expect(said).toContain(COPY['C-A11Y-4']);
  });

  it('CHAT-A11Y-6: with an empty composer and nothing typed, focus moves to the new draft card and nothing is announced', async () => {
    const { f, el, session, said } = setup();
    // An earlier spec's draft may be restored into the box: empty it before the turn.
    const box = el.querySelector('app-composer textarea') as HTMLTextAreaElement;
    box.value = '';
    box.dispatchEvent(new Event('input'));
    const tool = {
      id: 'call_o',
      name: 'suggest_order',
      args: '{}',
      result: null,
      meta: null,
      startedAt: 0,
      endedAt: 1,
      widgets: [],
      orderIds: ['drf_1'],
    };
    session.state.update((s) => ({
      ...s,
      messages: [
        newMessage({ key: 'c:1', role: 'user', id: 1, text: 'draft it' }),
        newMessage({
          key: 'r:r',
          role: 'assistant',
          runId: 'r',
          streaming: true,
          parts: [{ kind: 'tools', ids: ['call_o'] }],
        }),
      ],
      run,
    }));
    f.detectChanges();
    session.state.update((s) => ({ ...s, tools: { call_o: tool }, orders: { drf_1: order() } }));
    f.detectChanges();
    session.state.update((s) => ({
      ...s,
      run: null,
      messages: s.messages.map((m) => (m.key === 'r:r' ? { ...m, id: 2, streaming: false } : m)),
    }));
    f.detectChanges();
    await new Promise((r) => setTimeout(r, 0));
    const focused = document.activeElement as HTMLElement;
    expect(focused.tagName).toBe('ARTICLE');
    expect(focused.closest('app-suggested-order-card')).toBeTruthy();
    expect(focused.getAttribute('aria-label')).toBe('PAPER buy 10 AAPL.US');
    expect(said).not.toContain(COPY['C-A11Y-4']);
  });

  it('F3, F10: the live line sits at the tail of the running answer and there is one Stop', () => {
    const { f, el, session } = setup();
    session.state.update((s) => ({
      ...s,
      messages: [
        newMessage({ key: 'c:1', role: 'user', id: 1, text: 'hi' }),
        newMessage({ key: 'r:r', role: 'assistant', runId: 'r', streaming: true }),
      ],
      run,
      status: { phase: 'thinking', startedAt: 0 },
    }));
    f.detectChanges();
    expect(el.querySelector('.dock app-status-line')).toBeNull();
    const line = el.querySelector('[role="log"] app-status-line')!;
    expect(line.closest('[data-key]')?.getAttribute('data-key')).toBe('r:r');
    // Stop lives only in the composer: nothing else on the page offers it.
    const stops = Array.from(el.querySelectorAll('button')).filter(
      (b) =>
        !b.closest('app-composer') &&
        /^stop/i.test((b.getAttribute('aria-label') ?? b.textContent ?? '').trim()),
    );
    expect(stops).toHaveLength(0);
    expect(el.querySelector('app-composer button.send')).toBeTruthy();
  });

  it('spec 4.7: the plan card sits in the dock while a turn with a plan runs', () => {
    const { f, el, session } = setup();
    session.state.update((s) => ({
      ...s,
      run,
      plan: {
        runId: 'r',
        items: [
          { id: 'a', text: 'Read prices', status: 'active' },
          { id: 'b', text: 'Compare', status: 'pending' },
        ],
      },
    }));
    f.detectChanges();
    expect(el.querySelector('.dock app-plan-card')!.textContent).toContain(COPY['C-PLAN-1'](0, 2));
  });
});
