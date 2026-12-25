import { Component, type DebugElement, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { provideRouter } from '@angular/router';

import { provideFakeChart } from '../../../../testing/fake-chart';
import { SessionService } from '../../../core/auth/session.service';
import { ConfirmService } from '../../../core/confirm/confirm.service';
import { ANNOUNCER, ATTACHMENTS_PORT, STATUS_PORT } from '../contracts';
import { ChatSession } from './chat-session';
import { ChatView } from './chat-view';
import { newMessage } from './chat-state';
import { LiveClock } from './live-clock';
import { MessageAnswer } from './message-answer';
import { T0, fakeAttachments, fakeSession, fakeStatus } from './testing';
import { Transcript } from './transcript';
import { UserMessage } from './user-message';

/**
 * CHAT-PERF-17: the 1 s tick re-renders only what reads the clock (the
 * status line, a running tool row, the open thinking header), never the
 * transcript or a message component, finished or live.
 */
function running() {
  return fakeSession({
    run: { runId: 'run_2', kind: 'message', startedAt: T0, userMessageId: 3, answerKey: 'r:4' },
    status: { phase: 'tool', startedAt: T0, toolLabel: 'Reading your portfolio' },
    tools: {
      t1: {
        id: 't1',
        name: 'get_portfolio',
        args: '{}',
        result: null,
        meta: null,
        startedAt: T0,
        endedAt: null,
        widgets: [],
        orderIds: [],
      },
    },
    messages: [
      newMessage({ key: 'c:1', role: 'user', id: 1, text: 'How is AAPL?', createdAt: T0 }),
      newMessage({
        key: 'm:2',
        role: 'assistant',
        id: 2,
        createdAt: T0,
        parts: [{ kind: 'text', messageId: 2, text: 'AAPL is **up**.', streaming: false }],
      }),
      newMessage({ key: 'c:3', role: 'user', id: 3, text: 'And my book?', createdAt: T0 }),
      newMessage({
        key: 'r:4',
        role: 'assistant',
        id: null,
        streaming: true,
        createdAt: T0,
        parts: [
          {
            kind: 'thinking',
            segment: 0,
            text: 'Looking at the book',
            startedAt: T0,
            endedAt: null,
            durationMs: null,
          },
          { kind: 'tools', ids: ['t1'] },
        ],
      }),
    ],
  });
}

/** Count the calls a component's template makes to one of its signals. */
function countReads(instance: object, field: string): () => number {
  const target = instance as Record<string, unknown>;
  const original = target[field] as (...a: unknown[]) => unknown;
  let n = 0;
  const wrapped = Object.assign((...a: unknown[]) => {
    n++;
    return original(...a);
  }, original);
  Object.defineProperty(target, field, { value: wrapped, configurable: true, writable: true });
  return () => n;
}

@Component({
  imports: [ChatView],
  template: `<stk-chat-view [conversationId]="'cnv_1'" draftKey="cnv_1" />`,
})
class Host {}

let current: ReturnType<typeof running>;

/** Every message component in the fixture, each with a count of its template's reads. */
function watchMessages(f: { debugElement: DebugElement }) {
  return [
    ...f.debugElement
      .queryAll(By.directive(Transcript))
      .map((d) => countReads(d.componentInstance, 'messages')),
    ...f.debugElement
      .queryAll(By.directive(MessageAnswer))
      .map((d) => countReads(d.componentInstance, 'message')),
    ...f.debugElement
      .queryAll(By.directive(UserMessage))
      .map((d) => countReads(d.componentInstance, 'message')),
  ];
}

describe('Transcript on the 1 s tick (CHAT-PERF-17)', () => {
  it('CHAT-PERF-17: a tick moves the live figures and renders no message component again', async () => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        provideFakeChart(),
        { provide: ChatSession, useValue: running() },
        { provide: STATUS_PORT, useValue: fakeStatus() },
        { provide: ANNOUNCER, useValue: { announce: () => undefined } },
      ],
    });
    const clock = TestBed.inject(LiveClock);
    clock.second.set(T0 + 2_000);
    const f = TestBed.createComponent(Transcript);
    f.autoDetectChanges();
    await f.whenStable();
    const el = f.nativeElement as HTMLElement;

    const transcriptReads = countReads(f.componentInstance, 'messages');
    const answers = f.debugElement
      .queryAll(By.directive(MessageAnswer))
      .map((d) => countReads(d.componentInstance, 'message'));
    const users = f.debugElement
      .queryAll(By.directive(UserMessage))
      .map((d) => countReads(d.componentInstance, 'message'));
    expect(answers.length).toBe(2);
    expect(users.length).toBe(2);
    const timerText = () => el.querySelector('app-tool-row')?.textContent ?? '';
    const before = timerText();

    for (let s = 3; s <= 5; s++) {
      clock.second.set(T0 + s * 1_000);
      TestBed.tick();
      await f.whenStable();
    }

    // the clock readers moved ...
    expect(timerText()).not.toBe(before);
    expect(timerText()).toContain('5.0 s');
    // ... and nothing else rendered again
    expect(transcriptReads()).toBe(0);
    expect(answers.map((r) => r())).toEqual([0, 0]);
    expect(users.map((r) => r())).toEqual([0, 0]);
  });

  it('CHAT-PERF-17: in the whole chat, real ticks of the live clock re-render no message component', async () => {
    const start = Date.now();
    // server time moves with the wall clock, from T0
    current = Object.assign(running(), { now: () => T0 + Date.now() - start });
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        provideFakeChart(),
        { provide: ATTACHMENTS_PORT, useValue: fakeAttachments() },
        { provide: STATUS_PORT, useValue: fakeStatus() },
        { provide: ANNOUNCER, useValue: { announce: () => undefined } },
        { provide: ConfirmService, useValue: { confirm: vi.fn(async () => true) } },
        { provide: SessionService, useValue: { me: signal({ user_id: 'u1' }) } },
      ],
    });
    TestBed.overrideComponent(ChatView, {
      set: { providers: [{ provide: ChatSession, useFactory: () => current }] },
    });
    const f = TestBed.createComponent(Host);
    f.autoDetectChanges();
    await f.whenStable();
    const clock = TestBed.inject(LiveClock);
    expect(clock.live).toBe(true);
    const reads = watchMessages(f);
    expect(reads.length).toBe(5);
    const ticked = clock.second();
    const el = f.nativeElement as HTMLElement;
    const timerText = () => el.querySelector('app-tool-row')?.textContent ?? '';
    const before = timerText();

    await new Promise((r) => setTimeout(r, 2_300));
    await f.whenStable();

    expect(clock.second()).not.toBe(ticked);
    expect(timerText()).not.toBe(before);
    expect(reads.map((r) => r())).toEqual([0, 0, 0, 0, 0]);
  });
});
