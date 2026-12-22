import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { ConnectivityService } from '../../../core/pwa/connectivity.service';

import { ANNOUNCER } from '../contracts';
import { COPY } from './copy';
import { MessageActions } from './message-actions';
import { ReadAloud } from './read-aloud';

function mount(inputs: Record<string, unknown> = {}, reader?: Partial<ReadAloud>, online = true) {
  const said: string[] = [];
  TestBed.configureTestingModule({
    providers: [
      { provide: ANNOUNCER, useValue: { announce: (t: string) => said.push(t) } },
      ...(reader ? [{ provide: ReadAloud, useValue: reader }] : []),
      { provide: ConnectivityService, useValue: { online: signal(online) } },
    ],
  });
  const f = TestBed.createComponent(MessageActions);
  f.componentRef.setInput('markdown', '**Bold** and `code`');
  for (const [k, v] of Object.entries(inputs)) f.componentRef.setInput(k, v);
  f.detectChanges();
  return { f, el: f.nativeElement as HTMLElement, said };
}

function fakeReader(available = true) {
  const speaking = signal<string | null>(null);
  return {
    speaking,
    available,
    speak: vi.fn((key: string) => {
      speaking.set(key);
      return true;
    }),
    stop: vi.fn(() => speaking.set(null)),
  };
}

function button(el: HTMLElement, text: string): HTMLButtonElement {
  return Array.from(el.querySelectorAll('button')).find(
    (b) => b.textContent?.trim() === text,
  ) as HTMLButtonElement;
}

describe('MessageActions', () => {
  let writes: string[];
  beforeEach(() => {
    writes = [];
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: async (t: string) => void writes.push(t) },
    });
  });

  it('CHAT-MSG-2: every answer has Copy; Copied shows and is announced', async () => {
    const { f, el, said } = mount();
    await f.componentInstance.copy(false);
    f.detectChanges();
    expect(writes[0]).toBe('Bold and code');
    expect(button(el, 'Copied')).toBeTruthy();
    expect(said).toContain(COPY['C-A11Y-19']);
  });

  it('CHAT-MSG-3: Copy offers Markdown and plain text', async () => {
    const { f, el } = mount();
    expect(button(el, 'Copy as Markdown')).toBeTruthy();
    await f.componentInstance.copy(true);
    expect(writes[0]).toBe('**Bold** and `code`');
  });

  it('CHAT-A11Y-21: actions are real buttons reachable by keyboard, never hover-only', () => {
    const { el } = mount();
    const buttons = Array.from(el.querySelectorAll('button'));
    expect(buttons.length).toBeGreaterThanOrEqual(5);
    for (const b of buttons) expect(b.getAttribute('tabindex')).not.toBe('-1');
    expect(el.querySelector('[role="group"]')?.getAttribute('aria-label')).toBe('Answer actions');
  });

  it('CHAT-PHONE-4: every hover action has a tap equivalent; feedback asks what was wrong', () => {
    const { f, el } = mount();
    const spy = vi.fn();
    f.componentInstance.feedback.subscribe(spy);
    (el.querySelector('[aria-label="Bad answer"]') as HTMLButtonElement).click();
    f.detectChanges();
    expect(spy).toHaveBeenCalledWith({ rating: 'down' });
    expect(el.textContent).toContain(COPY['C-FB-1']);
  });

  it('CHAT-PHONE-13: More is a visible button with Answer again and Copy to a new chat', () => {
    const { f, el } = mount();
    const spy = vi.fn();
    f.componentInstance.act.subscribe(spy);
    const more = button(el, 'More');
    expect(more.getAttribute('aria-expanded')).toBe('false');
    more.click();
    f.detectChanges();
    button(el, 'Copy to a new chat').click();
    expect(spy).toHaveBeenCalledWith('branch');
    more.click();
    f.detectChanges();
    button(el, 'Answer again').click();
    expect(spy).toHaveBeenCalledWith('regenerate');
  });

  it('CHAT-PHONE-8: a long press opens the actions as a sheet: copy, answer again, branch, feedback', async () => {
    const { f, el } = mount();
    const acts = vi.fn();
    const fb = vi.fn();
    f.componentInstance.act.subscribe(acts);
    f.componentInstance.feedback.subscribe(fb);
    f.componentInstance.openSheet();
    f.detectChanges();
    const sheet = el.querySelector('.menu') as HTMLElement;
    expect(sheet.classList).toContain('sheet');
    const rows = Array.from(sheet.querySelectorAll('button')).map((b) => b.textContent?.trim());
    expect(rows).toEqual([
      'Copy',
      'Answer again',
      'Copy to a new chat',
      'Good answer',
      'Bad answer',
    ]);
    (sheet.querySelector('button') as HTMLButtonElement).click();
    await Promise.resolve();
    expect(writes[0]).toBe('Bold and code');
    f.componentInstance.openSheet();
    f.detectChanges();
    button(el.querySelector('.menu') as HTMLElement, 'Bad answer').click();
    f.detectChanges();
    expect(fb).toHaveBeenCalledWith({ rating: 'down' });
    expect(el.querySelector('.menu')).toBeNull();
  });

  it('CHAT-PHONE-8: Escape closes the sheet and gives focus back to More', () => {
    const { f, el } = mount();
    document.body.appendChild(el);
    f.componentInstance.openSheet();
    f.detectChanges();
    const menu = el.querySelector('.menu') as HTMLElement;
    menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    f.detectChanges();
    expect(el.querySelector('.menu')).toBeNull();
    expect(document.activeElement).toBe(button(el, 'More'));
    el.remove();
  });

  it('CHAT-MSG-2: a blocked clipboard says so instead of failing silently', async () => {
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: undefined });
    const { f, said } = mount();
    await f.componentInstance.copy(false);
    expect(said[0]).toContain('Cannot copy');
  });

  it('CHAT-MSG-14: Copy says Copied for 2 s, then Copy again', async () => {
    vi.useFakeTimers();
    try {
      const { f, el, said } = mount();
      button(el, 'Copy').click();
      await vi.advanceTimersByTimeAsync(0);
      f.detectChanges();
      expect(button(el, 'Copied')).toBeTruthy();
      expect(said).toContain(COPY['C-A11Y-19']);
      await vi.advanceTimersByTimeAsync(1999);
      f.detectChanges();
      expect(button(el, 'Copied')).toBeTruthy();
      await vi.advanceTimersByTimeAsync(1);
      f.detectChanges();
      expect(button(el, 'Copied')).toBeUndefined();
      expect(button(el, 'Copy')).toBeTruthy();
    } finally {
      vi.useRealTimers();
    }
  });

  it('CHAT-MSG-9: More offers Answer again with each other installed model', () => {
    const { f, el } = mount({
      otherModels: [
        { id: 'qwen', label: 'Qwen3.5 9B' },
        { id: 'mistral', label: 'Mistral 7B' },
      ],
    });
    const spy = vi.fn();
    f.componentInstance.regenerateWith.subscribe(spy);
    button(el, 'More').click();
    f.detectChanges();
    button(el, 'Answer again with Qwen3.5 9B').click();
    expect(spy).toHaveBeenCalledWith('qwen');
    expect(f.componentInstance.more()).toBe(false);
  });

  it('CHAT-MSG-9: no other model while Answer again is off', () => {
    const { f, el } = mount({ otherModels: [{ id: 'qwen', label: 'Qwen' }], canRegenerate: false });
    button(el, 'More').click();
    f.detectChanges();
    expect(button(el, 'Answer again with Qwen')).toBeUndefined();
  });

  it('CHAT-MSG-11: Read aloud speaks the answer and a visible Stop reading stops it', () => {
    const reader = fakeReader();
    const { f, el } = mount({ readKey: 'm-7', lang: 'el' }, reader);
    button(el, 'More').click();
    f.detectChanges();
    button(el, 'Read aloud').click();
    f.detectChanges();
    expect(reader.speak).toHaveBeenCalledWith('m-7', '**Bold** and `code`', 'el');
    const stop = button(el, 'Stop reading');
    expect(stop).toBeTruthy();
    stop.click();
    f.detectChanges();
    expect(reader.stop).toHaveBeenCalled();
    expect(button(el, 'Stop reading')).toBeUndefined();
  });

  it('CHAT-MSG-11: no Read aloud where the browser cannot speak', () => {
    const { f, el } = mount({ readKey: 'm-7' }, fakeReader(false));
    button(el, 'More').click();
    f.detectChanges();
    expect(button(el, 'Read aloud')).toBeUndefined();
  });

  it('CHAT-MSG-15: Copy link copies a link that opens the chat at this answer', async () => {
    const { f, el, said } = mount({ link: 'https://stonks.example/assistant/c1?m=7' });
    button(el, 'More').click();
    f.detectChanges();
    button(el, 'Copy link').click();
    await f.whenStable();
    expect(writes).toEqual(['https://stonks.example/assistant/c1?m=7']);
    expect(said).toContain('Link copied');
  });

  it('CHAT-MSG-10: Save to journal shows only when you may write the journal', () => {
    const { f, el } = mount();
    button(el, 'More').click();
    f.detectChanges();
    expect(button(el, 'Save to journal')).toBeUndefined();
  });

  it('CHAT-MSG-10: Save to journal opens the form under the answer', () => {
    const { f, el } = mount({ journalId: 42, markdown: 'AAPL.US looks strong.' });
    button(el, 'More').click();
    f.detectChanges();
    button(el, 'Save to journal').click();
    f.detectChanges();
    expect(el.querySelector('app-save-to-journal')).toBeTruthy();
    const ticker = el.querySelector<HTMLInputElement>('app-save-to-journal input.input');
    expect(ticker?.value).toBe('AAPL.US');
    button(el, 'Cancel').click();
    f.detectChanges();
    expect(el.querySelector('app-save-to-journal')).toBeNull();
  });

  it('CHAT-PHONE-17: offline the answer is read-only; Copy works, feedback and More actions wait', () => {
    const { f, el } = mount({}, undefined, false);
    expect(button(el, 'Copy').disabled).toBe(false);
    expect(button(el, 'Copy as Markdown').disabled).toBe(false);
    expect((el.querySelector('[aria-label="Good answer"]') as HTMLButtonElement).disabled).toBe(
      true,
    );
    expect((el.querySelector('[aria-label="Bad answer"]') as HTMLButtonElement).disabled).toBe(
      true,
    );
    button(el, 'More').click();
    f.detectChanges();
    expect(button(el, 'Answer again').disabled).toBe(true);
    expect(button(el, 'Copy to a new chat').disabled).toBe(true);
    expect(el.textContent).toContain(COPY['C-OFF-READ']);
  });
});
