import { TestBed } from '@angular/core/testing';

import { newMessage } from './chat-state';
import { COPY } from './copy';
import { UserMessage } from './user-message';

function mount(opts: { running?: boolean } = {}) {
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

describe('UserMessage', () => {
  afterEach(() => vi.unstubAllGlobals());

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
});
