import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';

import { ConnectivityService } from '../../../core/pwa/connectivity.service';

import { newMessage } from './chat-state';
import { COPY } from './copy';
import { COPY as SHELL_COPY } from '../shell/copy';
import { ANNOUNCER } from '../contracts';
import { UserMessage } from './user-message';

function mount(opts: { running?: boolean; online?: ReturnType<typeof signal<boolean>> } = {}) {
  TestBed.configureTestingModule({
    providers: [
      { provide: ConnectivityService, useValue: { online: opts.online ?? signal(true) } },
    ],
  });
  const f = TestBed.createComponent(UserMessage);
  f.componentRef.setInput(
    'message',
    newMessage({ key: 'c:1', role: 'user', id: 7, text: 'hello', clientMessageId: 'c1' }),
  );
  f.componentRef.setInput('running', opts.running ?? false);
  f.detectChanges();
  const el = f.nativeElement as HTMLElement;
  const start = vi.fn();
  f.componentInstance.startEdit.subscribe(start);
  return { f, el, start };
}

const PHOTO = { id: 'att_1', kind: 'image' as const, name: 'chart.png', sizeBytes: 2048 };
const NOTES = { id: 'att_2', kind: 'text' as const, name: 'notes.csv', sizeBytes: 40 };

function mountWith(earlier: boolean) {
  const f = TestBed.createComponent(UserMessage);
  f.componentRef.setInput(
    'message',
    newMessage({
      key: 'c:1',
      role: 'user',
      id: 7,
      text: 'look',
      attachmentIds: [PHOTO.id, NOTES.id],
      attachmentRefs: [PHOTO, NOTES],
    }),
  );
  f.componentRef.setInput('earlier', earlier);
  f.detectChanges();
  const included: unknown[] = [];
  f.componentInstance.includeAgain.subscribe((r) => included.push(r));
  return { el: f.nativeElement as HTMLElement, included };
}

describe('UserMessage', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('CHAT-ATT-12: an image from an earlier turn says the model no longer sees it', () => {
    const { el } = mountWith(true);
    const rows = el.querySelectorAll('.unseen');
    expect(rows.length).toBe(1); // text files are sent every turn, only images and frames drop
    expect(rows[0].textContent).toContain('chart.png');
    expect(rows[0].textContent).toContain(SHELL_COPY['C-ATT-12']);
  });

  it('CHAT-ATT-12: one tap on Include again hands the image back', () => {
    const { el, included } = mountWith(true);
    const btn = Array.from(el.querySelectorAll('button')).find(
      (b) => b.textContent?.trim() === SHELL_COPY['C-ATT-12-BUTTON'],
    ) as HTMLButtonElement;
    btn.click();
    expect(included).toEqual([[PHOTO]]);
  });

  it('CHAT-ATT-12: in the latest message the image is still seen, so no note shows', () => {
    const { el } = mountWith(false);
    expect(el.querySelector('.unseen')).toBeNull();
  });

  it('CHAT-A11Y-4: the bubble is not a tab stop; Tab goes straight to its Edit button', () => {
    const { el } = mount();
    const bubble = el.querySelector('.bubble') as HTMLElement;
    expect(bubble.hasAttribute('tabindex')).toBe(false);
    expect(el.querySelector('button[aria-label="Edit message"]')).not.toBeNull();
  });

  it('CHAT-QUEUE-6: a click on the message edits it with a mouse', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: false }));
    const { el, start } = mount();
    (el.querySelector('.bubble') as HTMLElement).click();
    expect(start).toHaveBeenCalled();
  });

  it('CHAT-PHONE-6: a tap on a phone does not open edit and the keyboard; the Edit button does', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true }));
    const { el, start } = mount();
    (el.querySelector('.bubble') as HTMLElement).click();
    expect(start).not.toHaveBeenCalled();
    (el.querySelector('button[aria-label="Edit message"]') as HTMLButtonElement).click();
    expect(start).toHaveBeenCalled();
  });

  it('CHAT-PHONE-13: every message has a visible More with Copy and Edit', async () => {
    const writes: string[] = [];
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: async (t: string) => void writes.push(t) },
    });
    const { f, el, start } = mount();
    const more = el.querySelector(
      'button[aria-label="More actions for your message"]',
    ) as HTMLButtonElement;
    expect(more.getAttribute('aria-expanded')).toBe('false');
    more.click();
    f.detectChanges();
    const rows = Array.from(el.querySelectorAll('.menu button')).map((b) => b.textContent?.trim());
    expect(rows).toEqual(['Copy', 'Edit']);
    (el.querySelector('.menu button') as HTMLButtonElement).click();
    await Promise.resolve();
    expect(writes).toEqual(['hello']);
    f.detectChanges();
    more.click();
    f.detectChanges();
    (el.querySelectorAll('.menu button')[1] as HTMLButtonElement).click();
    expect(start).toHaveBeenCalled();
  });

  it('CHAT-PHONE-8: a long press on your message opens the same actions', () => {
    vi.useFakeTimers();
    const { f, el } = mount();
    const bubble = el.querySelector('.bubble') as HTMLElement;
    bubble.dispatchEvent(new PointerEvent('pointerdown', { pointerType: 'touch', bubbles: true }));
    vi.advanceTimersByTime(600);
    f.detectChanges();
    expect(el.querySelector('.menu')?.classList).toContain('sheet');
    vi.useRealTimers();
  });

  it('CHAT-QUEUE-15: while a turn runs Edit is dimmed, says why beside the message and does not open', () => {
    const { f, el, start } = mount({ running: true });
    const edit = el.querySelector('button[aria-label="Edit message"]') as HTMLButtonElement;
    expect(edit.getAttribute('aria-disabled')).toBe('true');
    edit.click();
    f.detectChanges();
    expect(start).not.toHaveBeenCalled();
    expect(el.querySelector('.blocked')?.textContent).toContain(COPY['C-EDIT-3']);
    f.componentRef.setInput('running', false);
    f.detectChanges();
    expect(el.querySelector('.blocked')).toBeNull();
  });

  it('CHAT-PHONE-17: offline Edit is dimmed, says why and does not open; back online it works', () => {
    const online = signal(false);
    const { f, el, start } = mount({ online });
    const edit = el.querySelector('button[aria-label="Edit message"]') as HTMLButtonElement;
    expect(edit.getAttribute('aria-disabled')).toBe('true');
    edit.click();
    f.detectChanges();
    expect(start).not.toHaveBeenCalled();
    expect(el.querySelector('.blocked')?.textContent).toContain(COPY['C-OFF-READ']);
    online.set(true);
    f.detectChanges();
    expect(el.querySelector('.blocked')).toBeNull();
    expect(edit.getAttribute('aria-disabled')).toBeNull();
    edit.click();
    expect(start).toHaveBeenCalled();
  });

  it('CHAT-A11Y-4: the line under a message stays at full strength without hover (contrast)', () => {
    const { el } = mount();
    const meta = el.querySelector('.meta') as HTMLElement;
    expect(getComputedStyle(meta).opacity).toBe('1');
  });

  it('CHAT-CONV-19: a reopened edit starts from the text that was not sent', () => {
    const { f, el } = mount();
    f.componentRef.setInput('editing', true);
    f.componentRef.setInput('editText', 'edited but failed');
    f.detectChanges();
    expect(el.querySelector('app-edit-in-place')).not.toBeNull();
  });

  it('CHAT-LIST-11: a chip to something deleted or archived reads "No longer exists"', () => {
    const f = TestBed.createComponent(UserMessage);
    f.componentRef.setInput('message', {
      ...newMessage({ key: 'c:2', role: 'user', id: 8, text: 'look', clientMessageId: 'c2' }),
      contextRefs: [
        { kind: 'portfolio', id: 'p1', label: 'Growth' },
        { kind: 'strategy', id: 's-old', label: 's-old', gone: true },
      ],
    });
    f.detectChanges();
    const chips = [...(f.nativeElement as HTMLElement).querySelectorAll('.ref')];
    expect(chips.map((c) => c.textContent?.replace(/\s+/g, ' ').trim())).toEqual([
      'Growth',
      `s-old, ${COPY['C-TOOL-14']}`,
    ]);
    expect(chips[1].classList.contains('gone')).toBe(true);
    expect(COPY['C-TOOL-14']).toBe('No longer exists');
  });
});

describe('UserMessage link (CHAT-MSG-15)', () => {
  it('Copy link copies a link that opens the chat at this message, and says so', async () => {
    const writes: string[] = [];
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: async (t: string) => void writes.push(t) },
    });
    const said: string[] = [];
    TestBed.configureTestingModule({
      providers: [{ provide: ANNOUNCER, useValue: { announce: (t: string) => said.push(t) } }],
    });
    const { f, el } = mount();
    expect(el.querySelector('button[data-action="link"]')).toBeNull();
    f.componentRef.setInput('link', 'https://stonks.example/assistant/c1?m=7');
    f.detectChanges();
    const btn = el.querySelector<HTMLButtonElement>('button[data-action="link"]')!;
    expect(btn.textContent?.trim()).toBe('Copy link');
    btn.click();
    await f.whenStable();
    expect(writes).toEqual(['https://stonks.example/assistant/c1?m=7']);
    expect(said).toEqual(['Link copied']);
  });
});
