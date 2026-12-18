import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';

import { ConnectivityService } from '../../../core/pwa/connectivity.service';

import { ANNOUNCER } from '../contracts';
import { COPY } from './copy';
import { MessageActions } from './message-actions';

function mount(online = true) {
  const said: string[] = [];
  TestBed.configureTestingModule({
    providers: [
      { provide: ANNOUNCER, useValue: { announce: (t: string) => said.push(t) } },
      { provide: ConnectivityService, useValue: { online: signal(online) } },
    ],
  });
  const f = TestBed.createComponent(MessageActions);
  f.componentRef.setInput('markdown', '**Bold** and `code`');
  f.detectChanges();
  return { f, el: f.nativeElement as HTMLElement, said };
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

  it('CHAT-MSG-2: a blocked clipboard says so instead of failing silently', async () => {
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: undefined });
    const { f, said } = mount();
    await f.componentInstance.copy(false);
    expect(said[0]).toContain('Cannot copy');
  });

  it('CHAT-PHONE-17: offline the answer is read-only; Copy works, feedback and More actions wait', () => {
    const { f, el } = mount(false);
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
