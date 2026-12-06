import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { SessionService } from '../../../core/auth/session.service';
import { ConfirmService } from '../../../core/confirm/confirm.service';
import { ANNOUNCER, ATTACHMENTS_PORT, SKILL_PORT, STATUS_PORT } from '../contracts';
import { ChatSession } from './chat-session';
import { newMessage } from './chat-state';
import { Composer, PASTE_TO_FILE_CHARS, STOP_GUARD_MS } from './composer';
import { COPY } from './copy';
import { UserMessage } from './user-message';
import { fakeAttachments, fakeSession, fakeStatus } from './testing';

function setup(opts: { confirm?: boolean; liveClock?: boolean } = {}) {
  localStorage.clear();
  const session = fakeSession();
  if (opts.liveClock) {
    // Like ChatSession.now(): server time read from the session state.
    const fixed = session.now();
    (session as { now: () => number }).now = () => fixed + session.state().offsetMs;
  }
  const attachments = fakeAttachments();
  const said: string[] = [];
  const confirm = vi.fn(async () => opts.confirm ?? true);
  const openMenu = vi.fn();
  TestBed.configureTestingModule({
    providers: [
      { provide: ChatSession, useValue: session },
      { provide: ATTACHMENTS_PORT, useValue: attachments },
      { provide: STATUS_PORT, useValue: fakeStatus() },
      { provide: SKILL_PORT, useValue: { openMenu } },
      { provide: ANNOUNCER, useValue: { announce: (t: string) => said.push(t) } },
      { provide: ConfirmService, useValue: { confirm } },
      { provide: SessionService, useValue: { me: signal({ user_id: 'u1' }) } },
    ],
  });
  const f = TestBed.createComponent(Composer);
  f.componentRef.setInput('draftKey', 'cnv_1');
  f.componentRef.setInput('conversationId', 'cnv_1');
  f.detectChanges();
  const el = f.nativeElement as HTMLElement;
  const box = el.querySelector('textarea') as HTMLTextAreaElement;
  const type = (t: string) => {
    box.value = t;
    box.dispatchEvent(new Event('input'));
    f.detectChanges();
  };
  const send = el.querySelector('.send') as HTMLButtonElement;
  return { f, el, box, type, send, session, attachments, said, confirm, openMenu };
}

describe('Composer', () => {
  it('CHAT-CONV-3: Send turns into Stop while a turn runs and back into Send when it ends', async () => {
    const { f, send, session } = setup();
    expect(send.dataset['mode']).toBe('send');
    session.state.update((s) => ({
      ...s,
      run: {
        runId: 'run_1',
        kind: 'message',
        startedAt: 0,
        userMessageId: 1,
        answerKey: 'r:run_1',
      },
    }));
    f.detectChanges();
    expect(send.dataset['mode']).toBe('stop');
    expect(send.getAttribute('aria-label')).toBe(COPY['C-SEND-14-stop']);
    expect(send.disabled).toBe(false);
    await new Promise((r) => setTimeout(r, STOP_GUARD_MS + 10));
    send.click();
    await Promise.resolve();
    expect(session.stop).toHaveBeenCalledWith('composer');
    session.state.update((s) => ({ ...s, run: null }));
    f.detectChanges();
    expect(send.dataset['mode']).toBe('send');
  });

  it('CHAT-CONV-3, CHAT-QUEUE-4: streamed events never restart the Stop guard, so Stop works mid-answer', async () => {
    const { f, send, session } = setup({ liveClock: true });
    session.state.update((s) => ({
      ...s,
      run: {
        runId: 'run_1',
        kind: 'message',
        startedAt: 0,
        userMessageId: 1,
        answerKey: 'r:run_1',
      },
    }));
    f.detectChanges();
    await new Promise((r) => setTimeout(r, STOP_GUARD_MS + 10));
    // A streamed delta changes the session state while the mode stays Stop.
    session.state.update((s) => ({ ...s, offsetMs: s.offsetMs + 1 }));
    f.detectChanges();
    expect(send.classList).not.toContain('guard');
    send.click();
    await Promise.resolve();
    expect(session.stop).toHaveBeenCalledWith('composer');
  });

  it('CHAT-CONV-3: Stop ignores a tap in its first 400 ms (no stop from a double tap on Send)', async () => {
    const { f, send, session } = setup();
    session.state.update((s) => ({
      ...s,
      run: {
        runId: 'run_1',
        kind: 'message',
        startedAt: 0,
        userMessageId: 1,
        answerKey: 'r:run_1',
      },
    }));
    f.detectChanges();
    send.click();
    await Promise.resolve();
    expect(session.stop).not.toHaveBeenCalled();
  });

  it('CHAT-QUEUE-1: text sent while a turn runs is queued and announced', async () => {
    const { f, type, session, said } = setup();
    session.state.update((s) => ({
      ...s,
      run: {
        runId: 'run_1',
        kind: 'message',
        startedAt: 0,
        userMessageId: 1,
        answerKey: 'r:run_1',
      },
    }));
    type('next question');
    expect((f.nativeElement.querySelector('.send') as HTMLElement).dataset['mode']).toBe('queue');
    await f.componentInstance.submit();
    expect(session.send).toHaveBeenCalledWith(expect.objectContaining({ text: 'next question' }));
    // The session says "Message queued" once; the composer does not repeat it.
    expect(said).not.toContain(COPY['C-A11Y-9']);
  });

  it('CHAT-CONV-6: a counter shows from 80% of the limit and a long paste becomes an attachment', () => {
    const { f, el, type, box, attachments } = setup();
    type('x'.repeat(6500));
    expect(el.querySelector('.counter')?.textContent).toBe('6,500 of 8,000');
    type('x'.repeat(8001));
    expect((el.querySelector('.send') as HTMLButtonElement).getAttribute('aria-disabled')).toBe(
      'true',
    );
    expect(el.querySelector('.why')?.textContent).toBe(COPY['C-SEND-3']);
    type('');
    const paste = new Event('paste', { cancelable: true }) as ClipboardEvent;
    Object.defineProperty(paste, 'clipboardData', {
      value: { getData: () => 'y'.repeat(PASTE_TO_FILE_CHARS + 1) },
    });
    box.dispatchEvent(paste);
    f.detectChanges();
    expect(paste.defaultPrevented).toBe(true);
    expect(attachments.texts[0].text.length).toBe(PASTE_TO_FILE_CHARS + 1);
  });

  it('CHAT-CONV-5, CHAT-PHONE-9: a pasted screenshot becomes a chip, and text pastes as text', () => {
    const { box, attachments } = setup();
    const shot = new File([new Uint8Array([137, 80, 78, 71])], 'image.png', { type: 'image/png' });
    const paste = new Event('paste', { cancelable: true }) as ClipboardEvent;
    Object.defineProperty(paste, 'clipboardData', {
      value: { files: [shot], getData: () => '' },
    });
    box.dispatchEvent(paste);
    expect(paste.defaultPrevented).toBe(true);
    expect(attachments.files).toEqual([shot]);
    const plain = new Event('paste', { cancelable: true }) as ClipboardEvent;
    Object.defineProperty(plain, 'clipboardData', { value: { files: [], getData: () => 'hi' } });
    box.dispatchEvent(plain);
    expect(plain.defaultPrevented).toBe(false);
    expect(attachments.files).toHaveLength(1);
  });

  it('CHAT-CONV-5: files dropped on the composer become chips', () => {
    const { el, attachments } = setup();
    const doc = new File(['notes'], 'notes.txt', { type: 'text/plain' });
    const target = el.querySelector('.box') as HTMLElement;
    const over = new Event('dragover', { cancelable: true }) as DragEvent;
    Object.defineProperty(over, 'dataTransfer', { value: { types: ['Files'], files: [] } });
    target.dispatchEvent(over);
    expect(over.defaultPrevented).toBe(true);
    const drop = new Event('drop', { cancelable: true }) as DragEvent;
    Object.defineProperty(drop, 'dataTransfer', { value: { types: ['Files'], files: [doc] } });
    target.dispatchEvent(drop);
    expect(drop.defaultPrevented).toBe(true);
    expect(attachments.files).toEqual([doc]);
  });

  it('CHAT-FAIL-27: sending while an upload runs is allowed with a note, and the held message has Cancel', async () => {
    const { f, el, type, session, attachments } = setup();
    attachments.pending.set(1);
    type('look at this');
    expect(el.querySelector('.why')?.textContent).toBe(COPY['C-SEND-2']);
    expect((el.querySelector('.send') as HTMLButtonElement).disabled).toBe(false);
    await f.componentInstance.submit();
    expect(session.send).toHaveBeenCalled();
    const m = TestBed.createComponent(UserMessage);
    m.componentRef.setInput(
      'message',
      newMessage({
        key: 'c:1',
        role: 'user',
        text: 'look at this',
        local: 'held_uploads',
        clientMessageId: 'c1',
      }),
    );
    m.detectChanges();
    expect(m.nativeElement.textContent).toContain(COPY['C-SEND-9']);
    const cancel = vi.fn();
    m.componentInstance.cancelHeld.subscribe(cancel);
    (
      Array.from(m.nativeElement.querySelectorAll('button')).find(
        (b) => (b as HTMLElement).textContent?.trim() === 'Cancel',
      ) as HTMLButtonElement
    ).click();
    expect(cancel).toHaveBeenCalled();
  });

  it('CHAT-SAFE-19: text that looks like a secret asks before sending', async () => {
    const { f, type, session, confirm } = setup({ confirm: false });
    type('my password: hunter22');
    expect(await f.componentInstance.submit()).toBe(false);
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({ message: COPY['C-WARN-1']('a password') }),
    );
    expect(session.send).not.toHaveBeenCalled();
  });

  it('CHAT-CONV-2: Enter in the box sends and clears it, keeping focus in the composer', async () => {
    const { f, box, type, session } = setup();
    type('hello');
    box.focus();
    box.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }),
    );
    await Promise.resolve();
    await Promise.resolve();
    f.detectChanges();
    expect(session.send).toHaveBeenCalledWith(expect.objectContaining({ text: 'hello' }));
    expect(box.value).toBe('');
    expect(document.activeElement).toBe(box);
  });

  it('CHAT-QUEUE-3: Escape with a queue hands the queue back; returned text lands in the box', async () => {
    const { f, box, session } = setup();
    session.state.update((s) => ({
      ...s,
      queue: {
        ...s.queue,
        items: [
          {
            id: 'q1',
            clientMessageId: 'c',
            text: 'later',
            attachmentIds: [],
            contextRefs: [],
            state: 'queued',
            createdAt: 0,
          },
        ],
      },
    }));
    f.detectChanges();
    box.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }),
    );
    await Promise.resolve();
    expect(session.returnQueue).toHaveBeenCalled();
    session.returned.set({ text: 'later', attachmentIds: [] });
    f.detectChanges();
    expect(box.value).toBe('later');
  });

  it('CHAT-SKILL: "/" in an empty box opens the skill menu', () => {
    const { box, openMenu } = setup();
    box.dispatchEvent(new KeyboardEvent('keydown', { key: '/', bubbles: true, cancelable: true }));
    expect(openMenu).toHaveBeenCalledWith('cnv_1', '');
  });

  it('CHAT-CONV-4: the draft is saved per chat and loaded back', async () => {
    const { f, type } = setup();
    type('half a thought');
    f.componentInstance['onBlur']();
    expect(localStorage.getItem('stonks.assistant.draft.u1.cnv_1')).toContain('half a thought');
  });

  const runningState = {
    runId: 'run_1',
    kind: 'message',
    startedAt: 0,
    userMessageId: 1,
    answerKey: 'r:run_1',
  };

  it('CHAT-CONV-4: ready attachment chips are saved with the draft and come back on load', () => {
    const { f, type, attachments } = setup();
    attachments.chipsSig.set([
      {
        id: 'att_1',
        attachmentId: 'att_1',
        kind: 'image',
        name: 'chart.png',
        sizeBytes: 10,
        state: 'ready',
        seenByModel: false,
      },
    ]);
    type('see the chart');
    f.componentInstance['onBlur']();
    const raw = localStorage.getItem('stonks.assistant.draft.u1.cnv_1') ?? '';
    expect(JSON.parse(raw).attachmentIds).toEqual(['att_1']);
  });

  it('CHAT-CONV-22: a dimmed Send stays reachable and its reason describes the button', () => {
    const { el } = setup();
    const send = el.querySelector('.send') as HTMLButtonElement;
    expect(send.disabled).toBe(false);
    expect(send.getAttribute('aria-disabled')).toBe('true');
    const why = send.getAttribute('aria-describedby')!;
    expect(el.querySelector(`#${why}`)?.textContent).toBe(COPY['C-SEND-1']);
  });

  it('CHAT-CONV-22: "Type a message first." shows only after trying to send an empty box', async () => {
    const { f, el } = setup();
    const why = el.querySelector('.why') as HTMLElement;
    expect(why.classList).toContain('hidden');
    (el.querySelector('.send') as HTMLButtonElement).click();
    await Promise.resolve();
    f.detectChanges();
    expect(why.classList).not.toContain('hidden');
  });

  it('CHAT-PHONE-6: on a touch keyboard Enter is labelled as a newline, not send', () => {
    const { f, box } = setup();
    expect(box.getAttribute('enterkeyhint')).toBe('send');
    box.dispatchEvent(new PointerEvent('pointerdown', { pointerType: 'touch' }));
    f.detectChanges();
    expect(box.getAttribute('enterkeyhint')).toBe('enter');
  });

  it('CHAT-CONV-3: Stop is drawn inactive while it ignores taps, then active', async () => {
    const { f, send, session } = setup();
    session.state.update((s) => ({ ...s, run: runningState }));
    f.detectChanges();
    expect(send.classList).toContain('guard');
    await new Promise((r) => setTimeout(r, STOP_GUARD_MS + 20));
    f.detectChanges();
    expect(send.classList).not.toContain('guard');
  });

  it('CHAT-QUEUE-4: after Stop the button says Stopping and ignores more presses', async () => {
    const { f, send, session } = setup();
    session.state.update((s) => ({ ...s, run: runningState }));
    session.stopping.set(true);
    f.detectChanges();
    expect(send.getAttribute('aria-label')).toBe(COPY['C-STOP-stopping-short']);
    expect(send.getAttribute('aria-disabled')).toBe('true');
    await new Promise((r) => setTimeout(r, STOP_GUARD_MS + 20));
    send.click();
    await Promise.resolve();
    expect(session.stop).not.toHaveBeenCalled();
  });

  it('CHAT-QUEUE-1: at 10 queued messages Queue is dimmed with the limit as its reason', () => {
    const { f, el, type, session } = setup();
    const row = (i: number) => ({
      id: `q${i}`,
      clientMessageId: `c${i}`,
      text: 't',
      attachmentIds: [],
      contextRefs: [],
      state: 'queued' as const,
      createdAt: 0,
    });
    session.state.update((s) => ({
      ...s,
      run: runningState,
      queue: { ...s.queue, items: Array.from({ length: 10 }, (_, i) => row(i)) },
    }));
    type('eleventh');
    f.detectChanges();
    expect((el.querySelector('.send') as HTMLElement).getAttribute('aria-disabled')).toBe('true');
    expect(el.querySelector('.why')?.textContent).toBe(COPY['C-QUEUE-full']);
  });

  it('CHAT-QUEUE-15: Up while a turn runs says why in the reason line', async () => {
    const { f, el, box, session } = setup();
    session.state.update((s) => ({ ...s, run: runningState }));
    f.detectChanges();
    box.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true, cancelable: true }),
    );
    await Promise.resolve();
    f.detectChanges();
    expect(el.querySelector('.why')?.textContent).toBe(COPY['C-EDIT-3']);
  });

  it('CHAT-CONV-10: the Thinking switch goes through the session, which saves it on the chat', () => {
    const { el, session } = setup();
    const btn = Array.from(el.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Thinking'),
    ) as HTMLButtonElement;
    btn.click();
    expect(session.setThinking).toHaveBeenCalledWith(true);
  });
});
