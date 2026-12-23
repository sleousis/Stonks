import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { provideFakeChart } from '../../../../testing/fake-chart';
import { ConfirmService } from '../../../core/confirm/confirm.service';
import { activeFormat, browserFormat } from '../../../core/format/format';
import { signal } from '@angular/core';

import { ANNOUNCER, MODEL_PORT, type ModelChoice, STATUS_PORT } from '../contracts';
import { ChatSession } from './chat-session';
import { newMessage } from './chat-state';
import { COPY } from './copy';
import { Transcript, messageLink, stepMessage } from './transcript';
import { fakeSession, fakeStatus } from './testing';

const AT = Date.UTC(2026, 11, 5, 13, 2);

function choice(id: string, label: string, state: ModelChoice['state']): ModelChoice {
  return {
    id,
    label,
    hint: '',
    state,
    stateText: '',
    estimateS: null,
    supportsThinking: false,
    supportsVision: false,
    research: true,
    thinkingFirstAnswerS: null,
  };
}

function modelPort(models: ModelChoice[], locked = false) {
  return {
    models: signal(models),
    defaultId: signal('gemma'),
    lockToDefault: signal(locked),
  };
}

function setup(model?: ReturnType<typeof modelPort>) {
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
      ...(model ? [{ provide: MODEL_PORT, useValue: model }] : []),
    ],
  });
  const f = TestBed.createComponent(Transcript);
  f.detectChanges();
  return { f, el: f.nativeElement as HTMLElement, session, said, confirm };
}

function setupWithImages() {
  const photo = { id: 'att_1', kind: 'image' as const, name: 'chart.png', sizeBytes: 2048 };
  const session = fakeSession({
    messages: [
      newMessage({
        key: 'c:1',
        role: 'user',
        id: 1,
        text: 'What is this?',
        attachmentIds: [photo.id],
        attachmentRefs: [photo],
      }),
      newMessage({ key: 'c:3', role: 'user', id: 3, text: 'And now?' }),
    ],
  });
  TestBed.configureTestingModule({
    providers: [
      provideRouter([]),
      provideFakeChart(),
      { provide: ChatSession, useValue: session },
      { provide: STATUS_PORT, useValue: fakeStatus() },
      { provide: ANNOUNCER, useValue: { announce: () => undefined } },
    ],
  });
  const f = TestBed.createComponent(Transcript);
  f.detectChanges();
  return { f, el: f.nativeElement as HTMLElement, session, photo };
}

describe('Transcript', () => {
  beforeEach(() =>
    activeFormat.set({ locale: 'en-GB', timeZone: 'Europe/Berlin', dateStyle: 'iso' }),
  );
  afterEach(() => activeFormat.set(browserFormat()));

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

  it('CHAT-QUEUE-13: regenerate asks before withdrawing the open drafts the server lists, then sends their ids', async () => {
    const { f, session, confirm } = setup();
    session.branchImpact.mockResolvedValue({
      pendingOrders: [{ draftId: 'drf_1' }, { draftId: 'drf_2' }],
      approvedOrders: [],
      writes: [],
    });
    const answer = session.messages()[1];
    await (
      f.componentInstance as unknown as { action: (m: unknown, a: string) => Promise<void> }
    ).action(answer, 'regenerate');
    expect(session.branchImpact).toHaveBeenCalledWith(2);
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({ confirmLabel: COPY['C-ORD-11-confirm'] }),
    );
    expect(session.regenerate).toHaveBeenCalledWith(answer, ['drf_1', 'drf_2'], undefined);
  });

  it('CHAT-QUEUE-13: keeping the drafted order does not regenerate', async () => {
    const { f, session, confirm } = setup();
    confirm.mockResolvedValueOnce(false);
    session.branchImpact.mockResolvedValue({
      pendingOrders: [{ draftId: 'drf_1' }],
      approvedOrders: [],
      writes: [],
    });
    await (
      f.componentInstance as unknown as { action: (m: unknown, a: string) => Promise<void> }
    ).action(session.messages()[1], 'regenerate');
    expect(session.regenerate).not.toHaveBeenCalled();
  });

  it('CHAT-QUEUE-10: Branch in new chat opens the copy', async () => {
    const { f, session } = setup();
    const router = TestBed.inject(Router);
    const go = vi.spyOn(router, 'navigate').mockResolvedValue(true);
    await (
      f.componentInstance as unknown as { action: (m: unknown, a: string) => Promise<void> }
    ).action(session.messages()[1], 'branch');
    expect(session.branchToNew).toHaveBeenCalledWith(2);
    expect(go).toHaveBeenCalledWith(['/assistant', 'cnv_2']);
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

  it('CHAT-KEY-10: Alt+Up from outside focuses the last message, then the one before', () => {
    const { el } = setup();
    document.body.appendChild(el);
    const up = () =>
      el.dispatchEvent(
        new KeyboardEvent('keydown', {
          key: 'ArrowUp',
          altKey: true,
          bubbles: true,
          cancelable: true,
        }),
      );
    up();
    expect(document.activeElement?.getAttribute('data-role')).toBe('assistant');
    up();
    expect(document.activeElement?.getAttribute('data-role')).toBe('user');
    el.remove();
  });

  it('CHAT-KEY-10: Enter on a focused answer opens its actions, starting at Copy', () => {
    const { el } = setup();
    document.body.appendChild(el);
    const answer = el.querySelector<HTMLElement>('article.msg[data-role="assistant"]')!;
    answer.focus();
    const e = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true });
    answer.dispatchEvent(e);
    expect(e.defaultPrevented).toBe(true);
    expect(document.activeElement?.textContent?.trim()).toBe('Copy');
    expect(document.activeElement?.closest('[role="group"]')?.getAttribute('aria-label')).toBe(
      'Answer actions',
    );
    el.remove();
  });

  it('CHAT-KEY-10: Enter on a focused question goes to its Edit action', () => {
    const { el } = setup();
    document.body.appendChild(el);
    const question = el.querySelector<HTMLElement>('article.msg[data-role="user"]')!;
    question.focus();
    question.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }),
    );
    expect(document.activeElement?.getAttribute('aria-label')).toBe('Edit message');
    el.remove();
  });

  it('CHAT-KEY-10: Enter on a button inside a message is left to the button', () => {
    const { el } = setup();
    document.body.appendChild(el);
    const copy = [...el.querySelectorAll<HTMLButtonElement>('button')].find(
      (b) => b.textContent?.trim() === 'Copy',
    )!;
    copy.focus();
    const e = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true });
    copy.dispatchEvent(e);
    expect(e.defaultPrevented).toBe(false);
    expect(document.activeElement).toBe(copy);
    el.remove();
  });

  it('CHAT-KEY-10: Enter with a modifier on a focused message does nothing', () => {
    const { el } = setup();
    document.body.appendChild(el);
    const answer = el.querySelector<HTMLElement>('article.msg[data-role="assistant"]')!;
    answer.focus();
    const e = new KeyboardEvent('keydown', {
      key: 'Enter',
      ctrlKey: true,
      bubbles: true,
      cancelable: true,
    });
    answer.dispatchEvent(e);
    expect(e.defaultPrevented).toBe(false);
    expect(document.activeElement).toBe(answer);
    el.remove();
  });

  it('CHAT-MSG-5: an answer with earlier versions gets "< 1/2 >", found by any of its row ids', () => {
    const { f, el, session } = setup();
    session.state.update((s) => ({
      ...s,
      messages: s.messages.map((m) => (m.id === 2 ? { ...m, rowIds: [2] } : m)),
      versions: {
        2: { messageId: 2, index: 2, count: 2, siblingIds: [1, 2], changedData: [false, false] },
      },
    }));
    f.detectChanges();
    expect(
      el.querySelector('app-message-answer [data-version-of]')?.getAttribute('aria-label'),
    ).toBe('Version 2 of 2');
  });

  it('CHAT-CONV-17: follow-up chips sit under the newest finished answer and fill the composer', () => {
    const { f, el, session } = setup();
    const items = [
      { kind: 'check' as const, text: 'Show the data behind this.' },
      { kind: 'topic' as const, text: 'Explain this in simpler words.' },
    ];
    session.state.update((s) => ({
      ...s,
      messages: s.messages.map((m) =>
        m.id === 2 ? { ...m, ending: 'answered' as const, followUps: items } : m,
      ),
    }));
    f.detectChanges();
    const chips = el.querySelectorAll<HTMLButtonElement>('app-follow-up-chips .chip');
    expect(chips).toHaveLength(2);
    chips[0].click();
    expect(session.suggest).toHaveBeenCalledWith('Show the data behind this.');
    expect(session.send).not.toHaveBeenCalled();
    // Once you send again, the chips of the earlier answer go away.
    session.state.update((s) => ({
      ...s,
      messages: [
        ...s.messages,
        newMessage({ key: 'c:3', role: 'user', id: 3, text: 'next', createdAt: AT }),
      ],
    }));
    f.detectChanges();
    expect(el.querySelector('app-follow-up-chips')).toBeNull();
  });

  it('CHAT-A11Y-4: closing an edit hands focus back to the composer', () => {
    const { f } = setup();
    const back = vi.fn();
    f.componentInstance.focusComposer.subscribe(back);
    f.componentInstance.startEdit(f.componentInstance['messages']()[0]);
    f.componentInstance.cancelEdit();
    expect(back).toHaveBeenCalledTimes(1);
  });

  it('CHAT-CONV-19: Edit on an unsent message hands its text back once (through the session only)', () => {
    const { f, session } = setup();
    const m = newMessage({
      key: 'c:x',
      role: 'user',
      text: 'oops',
      clientMessageId: 'x',
      local: 'failed',
    });
    f.componentInstance['editFailed'](m);
    expect(session.editFailed).toHaveBeenCalledWith('x');
    expect('toComposer' in f.componentInstance).toBe(false);
  });

  it('CHAT-CONV-19: an edit that was not sent reopens in place with its text', () => {
    const { f, el, session } = setup();
    session.reopenEdit.set({ messageId: 1, text: 'How is MSFT?' });
    f.detectChanges();
    expect(f.componentInstance.editingId()).toBe(1);
    expect(el.querySelector('app-edit-in-place')).not.toBeNull();
    expect(session.reopenEdit()).toBeNull();
  });

  it('CHAT-A11Y-4: after a version switch focus returns to the same arrow on the new sibling', async () => {
    const { f, el, session } = setup();
    const v = { messageId: 1, index: 2, count: 2, siblingIds: [0, 1], changedData: [false, false] };
    session.state.update((s) => ({ ...s, versions: { 1: v } }));
    f.detectChanges();
    session.switchVersion.mockImplementation(async () => {
      session.state.update((s) => ({
        ...s,
        messages: s.messages.map((m) => (m.id === 1 ? { ...m, id: 0, key: 'c:0' } : m)),
        versions: { 0: { ...v, messageId: 0, index: 1 } },
      }));
      return true;
    });
    (el.querySelector('[data-step="prev"]') as HTMLButtonElement).click();
    await new Promise((r) => setTimeout(r, 0));
    f.detectChanges();
    await new Promise((r) => setTimeout(r, 0));
    // prev is now at the first version and disabled: focus goes to the other arrow
    expect(document.activeElement?.getAttribute('data-step')).toBe('next');
    expect(
      document.activeElement?.closest('[data-version-of]')?.getAttribute('data-version-of'),
    ).toBe('0');
  });
  it('CHAT-ATT-12: Include again puts an earlier image back in the composer and focuses it', () => {
    const { f, el, session, photo } = setupWithImages();
    const focus = vi.fn();
    f.componentInstance.focusComposer.subscribe(focus);
    expect(el.querySelectorAll('.unseen').length).toBe(1);
    (
      Array.from(el.querySelectorAll('button')).find(
        (b) => b.textContent?.trim() === 'Include again',
      ) as HTMLButtonElement
    ).click();
    expect(session.includeAgain).toHaveBeenCalledWith([photo]);
    expect(focus).toHaveBeenCalled();
  });

  it('CHAT-MSG-9: Answer again with lists only other installed models and sends the pick', async () => {
    const { f, el, session } = setup(
      modelPort([
        choice('gemma', 'Gemma 4 12B', 'loaded'),
        choice('qwen', 'Qwen3.5 9B', 'loadable'),
        choice('gone', 'Gone 1B', 'not_installed'),
      ]),
    );
    const answer = el.querySelector('article[data-role="assistant"]')!;
    const find = (text: string) =>
      Array.from(answer.querySelectorAll('button')).find((b) => b.textContent?.trim() === text);
    find('More')!.click();
    f.detectChanges();
    expect(find('Answer again with Gemma 4 12B')).toBeUndefined();
    expect(find('Answer again with Gone 1B')).toBeUndefined();
    find('Answer again with Qwen3.5 9B')!.click();
    await f.whenStable();
    expect(session.regenerate).toHaveBeenCalledWith(expect.objectContaining({ id: 2 }), [], 'qwen');
  });

  it('CHAT-MSG-9: an admin lock offers no other model', () => {
    const { f, el } = setup(modelPort([choice('qwen', 'Qwen3.5 9B', 'loadable')], true));
    const more = Array.from(el.querySelectorAll('button')).find(
      (b) => b.textContent?.trim() === 'More',
    )!;
    more.click();
    f.detectChanges();
    expect(el.textContent).not.toContain('Answer again with');
  });

  it('CHAT-MSG-15: a message link opens the chat at that message', () => {
    const link = messageLink('cnv_1', 2);
    const url = new URL(link);
    expect(url.pathname.endsWith('/assistant/cnv_1')).toBe(true);
    expect(url.searchParams.get('m')).toBe('2');
  });
});
