import { TestBed } from '@angular/core/testing';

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

  it('CHAT-QUEUE-2: a queued message can be removed, and the removal is announced', async () => {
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
    expect(said).toContain(COPY['C-A11Y-20']);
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
});
