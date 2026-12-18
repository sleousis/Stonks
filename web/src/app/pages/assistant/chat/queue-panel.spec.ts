import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { QueueItem, QueueSnapshot } from '../../../api/assistant-events';
import { ANNOUNCER } from '../contracts';
import { ChatSession } from './chat-session';
import { COPY } from './copy';
import { QueuePanel, queueRowNote } from './queue-panel';
import { fakeSession } from './testing';

function item(id: string, text: string, state: QueueItem['state'] = 'queued'): QueueItem {
  return {
    id,
    clientMessageId: `c_${id}`,
    text,
    attachmentIds: [],
    contextRefs: [],
    state,
    createdAt: 0,
  };
}

function mount(queue: QueueSnapshot) {
  const session = fakeSession();
  const said: string[] = [];
  TestBed.configureTestingModule({
    providers: [
      provideRouter([]),
      { provide: ChatSession, useValue: session },
      { provide: ANNOUNCER, useValue: { announce: (t: string) => said.push(t) } },
    ],
  });
  const f = TestBed.createComponent(QueuePanel);
  f.componentRef.setInput('queue', queue);
  f.detectChanges();
  return { f, el: f.nativeElement as HTMLElement, session, said };
}

describe('QueuePanel', () => {
  it('CHAT-QUEUE-1: queued messages are visible in order with the Escape hint', () => {
    const { el } = mount({
      conversationId: 'cnv_1',
      items: [item('q1', 'first'), item('q2', 'second')],
      hold: null,
    });
    const rows = el.querySelectorAll('li');
    expect(rows.length).toBe(2);
    expect(rows[0].textContent).toContain('first');
    expect(rows[1].textContent).toContain('second');
    expect(el.textContent).toContain(COPY['C-QUEUE-2']);
    expect(el.querySelector('section')?.getAttribute('aria-label')).toBe('Queued messages');
  });

  it('CHAT-QUEUE-2: a queued message can be edited before it starts', async () => {
    const { f, el, session } = mount({
      conversationId: 'cnv_1',
      items: [item('q1', 'first')],
      hold: null,
    });
    (
      Array.from(el.querySelectorAll('button')).find(
        (b) => b.textContent?.trim() === 'Edit',
      ) as HTMLButtonElement
    ).click();
    f.detectChanges();
    const box = el.querySelector('textarea') as HTMLTextAreaElement;
    expect(box.value).toBe('first');
    box.value = 'first, edited';
    box.dispatchEvent(new Event('input'));
    box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
    await Promise.resolve();
    expect(session.editQueueItem).toHaveBeenCalledWith('q1', 'first, edited');
  });

  it('CHAT-QUEUE-2: a queued message can be removed; the session announces it once', async () => {
    const { el, session, said } = mount({
      conversationId: 'cnv_1',
      items: [item('q1', 'first')],
      hold: null,
    });
    (
      Array.from(el.querySelectorAll('button')).find(
        (b) => b.textContent?.trim() === 'Remove',
      ) as HTMLButtonElement
    ).click();
    await Promise.resolve();
    await Promise.resolve();
    expect(session.removeQueueItem).toHaveBeenCalledWith('q1');
    expect(said).not.toContain(COPY['C-A11Y-20']);
  });

  it('CHAT-QUEUE-1: a held queue says why and offers Send now; the limit is said plainly', () => {
    const items = Array.from({ length: 10 }, (_, i) =>
      item(`q${i}`, `m${i}`, i === 0 ? 'held' : 'queued'),
    );
    const { el, session } = mount({ conversationId: 'cnv_1', items, hold: 'stopped' });
    expect(el.textContent).toContain(COPY['C-QUEUE-4-stopped']);
    expect(el.textContent).toContain(COPY['C-QUEUE-6']);
    (el.querySelector('.send-now') as HTMLButtonElement).click();
    expect(session.releaseQueue).toHaveBeenCalled();
    expect(queueRowNote(item('x', 'y', 'waiting_other_chat'), null)).toBe(COPY['C-QUEUE-3']);
  });

  it('CHAT-QUEUE-14: a row waiting for your other chat links to that chat', () => {
    const waiting = {
      ...item('q1', 'meanwhile', 'waiting_other_chat'),
      otherConversation: { id: 'cnv_9', title: 'Earnings week' },
    };
    const { el } = mount({ conversationId: 'cnv_1', items: [waiting], hold: null });
    const row = el.querySelector('li')!;
    expect(row.textContent).toContain(COPY['C-QUEUE-3']);
    const link = row.querySelector('a.other') as HTMLAnchorElement;
    expect(link.textContent?.trim()).toBe('Earnings week');
    expect(link.getAttribute('href')).toBe('/assistant/cnv_9');
  });

  const tick = () => new Promise((r) => setTimeout(r, 0));

  it('CHAT-QUEUE-5: Up opens the last queued row with focus in it, cursor at the end, held on the server', async () => {
    const { f, session } = mount({
      conversationId: 'cnv_1',
      items: [item('q1', 'first'), item('q2', 'second')],
      hold: null,
    });
    f.componentInstance.editLast();
    f.detectChanges();
    await tick();
    const box = document.activeElement as HTMLTextAreaElement;
    expect(box.tagName).toBe('TEXTAREA');
    expect(box.value).toBe('second');
    expect(box.selectionStart).toBe('second'.length);
    expect(session.holdQueueItem).toHaveBeenCalledWith('q2');
  });

  it('CHAT-QUEUE-2: Cancel releases the hold and hands focus back to the composer', async () => {
    const { f, el, session } = mount({
      conversationId: 'cnv_1',
      items: [item('q1', 'first')],
      hold: null,
    });
    const back = vi.fn();
    f.componentInstance.focusComposer.subscribe(back);
    f.componentInstance.startEdit(item('q1', 'first'));
    f.detectChanges();
    const box = el.querySelector('textarea') as HTMLTextAreaElement;
    box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }));
    f.detectChanges();
    expect(session.releaseQueueItem).toHaveBeenCalledWith('q1');
    expect(back).toHaveBeenCalled();
  });

  it('CHAT-QUEUE-2: a row that starts while it is being edited hands the edited text back, said plainly', async () => {
    const { f, el, session } = mount({
      conversationId: 'cnv_1',
      items: [item('q1', 'first')],
      hold: null,
    });
    f.componentInstance.startEdit(item('q1', 'first'));
    f.detectChanges();
    const box = el.querySelector('textarea') as HTMLTextAreaElement;
    box.value = 'first, better';
    box.dispatchEvent(new Event('input'));
    f.componentRef.setInput('queue', { conversationId: 'cnv_1', items: [], hold: null });
    f.detectChanges();
    expect(f.componentInstance.editingId()).toBeNull();
    expect(session.handBack).toHaveBeenCalledWith(
      'first, better',
      COPY['C-QUEUE-started-while-editing'],
    );
  });

  it('CHAT-QUEUE-2: an edit opened before the server confirms the row stays open with its text', () => {
    // ACHAT-E2E-30: Edit right after queueing closed when the server row
    // replaced the local one, so the person lost the field mid typing.
    const local = { ...item('local:c_q1', 'first'), clientMessageId: 'c_q1' };
    const { f, el, session } = mount({ conversationId: 'cnv_1', items: [local], hold: null });
    f.componentInstance.startEdit(local);
    f.detectChanges();
    const box = el.querySelector('textarea') as HTMLTextAreaElement;
    box.value = 'first, better';
    box.dispatchEvent(new Event('input'));
    f.componentRef.setInput('queue', {
      conversationId: 'cnv_1',
      items: [item('q1', 'first')],
      hold: null,
    });
    f.detectChanges();
    expect(f.componentInstance.editingId()).toBe('q1');
    expect((el.querySelector('textarea') as HTMLTextAreaElement).value).toBe('first, better');
    expect(session.handBack).not.toHaveBeenCalled();
    expect(session.holdQueueItem).toHaveBeenCalledWith('q1');
  });

  it('CHAT-A11Y-4: after Remove focus moves to the next row, else the composer', async () => {
    const { f, el } = mount({
      conversationId: 'cnv_1',
      items: [item('q1', 'first'), item('q2', 'second')],
      hold: null,
    });
    const back = vi.fn();
    f.componentInstance.focusComposer.subscribe(back);
    (el.querySelector('button[aria-label="Remove queued message 1"]') as HTMLButtonElement).click();
    f.componentRef.setInput('queue', {
      conversationId: 'cnv_1',
      items: [item('q2', 'second')],
      hold: null,
    });
    f.detectChanges();
    await tick();
    expect(document.activeElement?.getAttribute('aria-label')).toBe('Edit queued message 1');
    (el.querySelector('button[aria-label="Remove queued message 1"]') as HTMLButtonElement).click();
    f.componentRef.setInput('queue', { conversationId: 'cnv_1', items: [], hold: null });
    f.detectChanges();
    await tick();
    expect(back).toHaveBeenCalled();
  });

  it('CHAT-PHONE-6: on a touch keyboard Enter in a queued row is a newline', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true }));
    const { f, el, session } = mount({
      conversationId: 'cnv_1',
      items: [item('q1', 'first')],
      hold: null,
    });
    f.componentInstance.startEdit(item('q1', 'first'));
    f.detectChanges();
    const box = el.querySelector('textarea') as HTMLTextAreaElement;
    const e = new KeyboardEvent('keydown', { key: 'Enter', cancelable: true });
    box.dispatchEvent(e);
    expect(e.defaultPrevented).toBe(false);
    expect(session.editQueueItem).not.toHaveBeenCalled();
    vi.unstubAllGlobals();
  });

  it('CHAT-QUEUE-1: a long queued message wraps to three lines and opens in full', () => {
    const long = 'word '.repeat(200);
    const { f, el } = mount({ conversationId: 'cnv_1', items: [item('q1', long)], hold: null });
    const text = el.querySelector('.text') as HTMLElement;
    expect(getComputedStyle(text).whiteSpace).not.toBe('nowrap');
    expect(text.classList).toContain('clamped');
    const more = el.querySelector('button.more') as HTMLButtonElement;
    expect(more.getAttribute('aria-expanded')).toBe('false');
    more.click();
    f.detectChanges();
    expect(text.classList).not.toContain('clamped');
  });

  it('CHAT-QUEUE-2: a row held for editing elsewhere says it waits', () => {
    expect(queueRowNote(item('x', 'y', 'waiting_edit'), null)).toBe(COPY['C-QUEUE-editing']);
  });
});
