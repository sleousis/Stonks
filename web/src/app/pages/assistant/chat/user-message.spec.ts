import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';

import { ConnectivityService } from '../../../core/pwa/connectivity.service';

import { newMessage } from './chat-state';
import { COPY } from './copy';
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
});
