import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideFakeChart } from '../../../../testing/fake-chart';
import { SessionService } from '../../../core/auth/session.service';
import { ConfirmService } from '../../../core/confirm/confirm.service';
import { ANNOUNCER, ATTACHMENTS_PORT, STATUS_PORT } from '../contracts';
import { ChatSession } from './chat-session';
import { ChatView, recallScroll, rememberScroll } from './chat-view';
import { COPY } from './copy';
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

function setup() {
  const session = fakeSession();
  current = session;
  TestBed.configureTestingModule({
    providers: [
      provideRouter([]),
      provideFakeChart(),
      { provide: ATTACHMENTS_PORT, useValue: fakeAttachments() },
      { provide: STATUS_PORT, useValue: fakeStatus() },
      { provide: ANNOUNCER, useValue: { announce: vi.fn() } },
      { provide: ConfirmService, useValue: { confirm: vi.fn(async () => true) } },
      { provide: SessionService, useValue: { me: signal({ user_id: 'u1' }) } },
    ],
  });
  TestBed.overrideComponent(ChatView, {
    set: { providers: [{ provide: ChatSession, useFactory: () => current }] },
  });
  const f = TestBed.createComponent(Host);
  f.detectChanges();
  return { f, el: f.nativeElement as HTMLElement, session };
}

describe('stk-chat-view', () => {
  it('CHAT-CONV-19: opens the chat, shows the empty state slot and the check-figures line', async () => {
    const { el, session } = setup();
    expect(session.open).toHaveBeenCalledWith('cnv_1', 'cnv_1', null);
    expect(el.textContent).toContain('Ask anything');
    expect(el.textContent).toContain(COPY['C-NOTICE-2']);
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

  it('CHAT-CONV-21: scroll positions are kept per chat', () => {
    rememberScroll('cnv_a', 420);
    expect(recallScroll('cnv_a')).toBe(420);
    expect(recallScroll('cnv_b')).toBeNull();
  });

  it('CHAT-FAIL: a load error shows inline with Retry, never a blank page', () => {
    const { f, el, session } = setup();
    session.loadError.set('Cannot open this chat.');
    f.detectChanges();
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('Cannot open this chat.');
    (el.querySelector('[role="alert"] button') as HTMLButtonElement).click();
    expect(session.open).toHaveBeenCalledTimes(2);
  });
});
