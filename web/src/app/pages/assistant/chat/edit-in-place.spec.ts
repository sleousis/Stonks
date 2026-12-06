import { TestBed } from '@angular/core/testing';

import { ANNOUNCER } from '../contracts';
import { newMessage } from './chat-state';
import { EditInPlace } from './edit-in-place';
import { UserMessage } from './user-message';

const msg = newMessage({
  key: 'c:1',
  role: 'user',
  id: 7,
  text: 'Buy AAPL?',
  createdAt: Date.UTC(2026, 11, 5, 13),
});

describe('edit in place', () => {
  it('CHAT-QUEUE-5: clicking a sent message opens it for editing', () => {
    const f = TestBed.createComponent(UserMessage);
    f.componentRef.setInput('message', msg);
    f.detectChanges();
    const spy = vi.fn();
    f.componentInstance.startEdit.subscribe(spy);
    (f.nativeElement.querySelector('.bubble') as HTMLElement).click();
    expect(spy).toHaveBeenCalled();
    f.componentRef.setInput('editing', true);
    f.detectChanges();
    expect(f.nativeElement.querySelector('app-edit-in-place')).toBeTruthy();
  });

  it('CHAT-QUEUE-5: the edit box starts with the original text and Send edit submits the new text', async () => {
    const f = TestBed.createComponent(EditInPlace);
    f.componentRef.setInput('initial', 'Buy AAPL?');
    f.detectChanges();
    await Promise.resolve();
    f.detectChanges();
    const box = f.nativeElement.querySelector('textarea') as HTMLTextAreaElement;
    expect(box.value).toBe('Buy AAPL?');
    const spy = vi.fn();
    f.componentInstance.sendEdit.subscribe(spy);
    box.value = 'Buy MSFT?';
    box.dispatchEvent(new Event('input'));
    f.componentInstance.send();
    expect(spy).toHaveBeenCalledWith('Buy MSFT?');
  });

  it('CHAT-QUEUE-7: Escape during an edit cancels it and the original message is shown again', async () => {
    const f = TestBed.createComponent(UserMessage);
    f.componentRef.setInput('message', msg);
    f.componentRef.setInput('editing', true);
    f.detectChanges();
    const cancel = vi.fn(() => {
      f.componentRef.setInput('editing', false);
      f.detectChanges();
    });
    f.componentInstance.cancelEdit.subscribe(cancel);
    const box = f.nativeElement.querySelector('textarea') as HTMLTextAreaElement;
    box.value = 'changed';
    box.dispatchEvent(new Event('input'));
    const esc = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true });
    box.dispatchEvent(esc);
    expect(cancel).toHaveBeenCalled();
    expect(esc.defaultPrevented).toBe(true);
    expect(f.nativeElement.querySelector('.bubble')?.textContent).toContain('Buy AAPL?');
  });

  it('CHAT-MSG-8: a message over 12 lines collapses with Show more', () => {
    TestBed.configureTestingModule({
      providers: [{ provide: ANNOUNCER, useValue: { announce: vi.fn() } }],
    });
    const f = TestBed.createComponent(UserMessage);
    f.componentRef.setInput('message', {
      ...msg,
      text: Array.from({ length: 14 }, (_, i) => `line ${i}`).join('\n'),
    });
    f.detectChanges();
    const el = f.nativeElement as HTMLElement;
    expect(el.querySelector('.bubble')?.classList.contains('clamped')).toBe(true);
    const more = Array.from(el.querySelectorAll('button')).find(
      (b) => b.textContent?.trim() === 'Show more',
    )!;
    more.click();
    f.detectChanges();
    expect(el.querySelector('.bubble')?.classList.contains('clamped')).toBe(false);
  });
});
