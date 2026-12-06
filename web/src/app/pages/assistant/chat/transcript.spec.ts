import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideFakeChart } from '../../../../testing/fake-chart';
import { ConfirmService } from '../../../core/confirm/confirm.service';
import { ANNOUNCER, STATUS_PORT } from '../contracts';
import { ChatSession } from './chat-session';
import { newMessage } from './chat-state';
import { COPY } from './copy';
import { Transcript, stepMessage } from './transcript';
import { fakeSession, fakeStatus } from './testing';

const AT = Date.UTC(2026, 11, 5, 13, 2);

function setup() {
  const session = fakeSession({
    messages: [
      newMessage({ key: 'c:1', role: 'user', id: 1, text: 'How is AAPL?', createdAt: AT }),
      newMessage({
        key: 'm:2',
        role: 'assistant',
        id: 2,
        createdAt: AT,
        parts: [{ kind: 'text', messageId: 2, text: 'AAPL is **up**.', streaming: false }],
      }),
    ],
  });
  const said: string[] = [];
  const confirm = vi.fn(async () => true);
  TestBed.configureTestingModule({
    providers: [
      provideRouter([]),
      provideFakeChart(),
      { provide: ChatSession, useValue: session },
      { provide: STATUS_PORT, useValue: fakeStatus() },
      { provide: ANNOUNCER, useValue: { announce: (t: string) => said.push(t) } },
      { provide: ConfirmService, useValue: { confirm } },
    ],
  });
  const f = TestBed.createComponent(Transcript);
  f.detectChanges();
  return { f, el: f.nativeElement as HTMLElement, session, said, confirm };
}

describe('Transcript', () => {
  it('CHAT-A11Y-1: the transcript is a role=log region with aria-live off', () => {
    const { el } = setup();
    const log = el.querySelector('[role="log"]')!;
    expect(log.getAttribute('aria-live')).toBe('off');
    expect(
      el.querySelectorAll('[aria-live="polite"], [aria-live="assertive"], [role="status"]').length,
    ).toBe(0);
  });

  it('CHAT-A11Y-13: every message starts with a hidden heading', () => {
    const { el } = setup();
    const heads = Array.from(el.querySelectorAll('h3.visually-hidden')).map((h) =>
      h.textContent?.trim(),
    );
    expect(heads).toEqual(['You said, 14:02', 'Assistant said, 14:02']);
  });

  it('CHAT-STATE-5: older pages load from the top, with an inline error and Retry', async () => {
    const { f, el, session } = setup();
    session.hasMore.set(true);
    f.detectChanges();
    (
      Array.from(el.querySelectorAll('button')).find(
        (b) => b.textContent?.trim() === 'Load earlier messages',
      ) as HTMLButtonElement
    ).click();
    expect(session.loadOlder).toHaveBeenCalledTimes(1);
    session.olderError.set('Cannot load earlier messages.');
    f.detectChanges();
    expect(el.querySelector('.older .err')?.textContent).toContain('Cannot load');
    (
      Array.from(el.querySelectorAll('.older button')).find(
        (b) => b.textContent?.trim() === 'Retry',
      ) as HTMLButtonElement
    ).click();
    expect(session.loadOlder).toHaveBeenCalledTimes(2);
  });

  it('CHAT-QUEUE-15: editing while a turn runs is refused with the reason announced', () => {
    const { f, session, said } = setup();
    session.state.update((s) => ({
      ...s,
      run: { runId: 'r', kind: 'message', startedAt: 0, userMessageId: 1, answerKey: 'r:r' },
    }));
    f.componentInstance.editLast();
    expect(f.componentInstance.editingId()).toBeNull();
    expect(said).toContain(COPY['C-EDIT-3']);
  });

  it('CHAT-QUEUE-6: an edit with pending orders asks before withdrawing them, then sends a branch', async () => {
    const { f, session, confirm } = setup();
    session.branchImpact.mockResolvedValue({
      pendingOrders: [{ draftId: 'drf_1' }],
      approvedOrders: [],
      writes: [],
    });
    const user = session.messages()[0];
    await f.componentInstance.submitEdit(user, 'How is MSFT?');
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({ confirmLabel: COPY['C-ORD-11-confirm'] }),
    );
    expect(session.send).toHaveBeenCalledWith(
      expect.objectContaining({ text: 'How is MSFT?', editOf: 1, withdrawDraftIds: ['drf_1'] }),
    );
  });

  it('CHAT-A11Y-23: switching versions announces "Version i of n"', async () => {
    const { f, session, said } = setup();
    session.state.update((s) => ({
      ...s,
      versions: {
        5: { messageId: 5, index: 1, count: 2, siblingIds: [5, 6], changedData: [false, false] },
      },
    }));
    await f.componentInstance.switchVersion(5);
    expect(session.switchVersion).toHaveBeenCalledWith(5);
    expect(said).toContain(COPY['C-A11Y-12'](1, 2));
  });

  it('CHAT-KEY-10: Alt+Up and Alt+Down step between messages', () => {
    expect(stepMessage(-1, 3, 'ArrowUp')).toBe(2);
    expect(stepMessage(2, 3, 'ArrowUp')).toBe(1);
    expect(stepMessage(0, 3, 'ArrowUp')).toBe(0);
    expect(stepMessage(1, 3, 'ArrowDown')).toBe(2);
    expect(stepMessage(-1, 3, 'ArrowDown')).toBeNull();
  });
});
