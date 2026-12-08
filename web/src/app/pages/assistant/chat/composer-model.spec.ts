import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { SessionService } from '../../../core/auth/session.service';
import { ConfirmService } from '../../../core/confirm/confirm.service';
import { ANNOUNCER, ATTACHMENTS_PORT, MODEL_PORT, SKILL_PORT, STATUS_PORT } from '../contracts';
import { ChatSession } from './chat-session';
import { Composer } from './composer';
import { MODEL_COPY } from './model-copy';
import {
  GEMMA,
  QWEN,
  aSwitch,
  fakeAttachments,
  fakeModels,
  fakeSession,
  fakeStatus,
} from './testing';

function setup(models = fakeModels()) {
  localStorage.clear();
  const session = fakeSession();
  const said: string[] = [];
  TestBed.configureTestingModule({
    providers: [
      { provide: ChatSession, useValue: session },
      { provide: ATTACHMENTS_PORT, useValue: fakeAttachments() },
      { provide: STATUS_PORT, useValue: fakeStatus() },
      { provide: MODEL_PORT, useValue: models },
      { provide: SKILL_PORT, useValue: { openMenu: vi.fn() } },
      { provide: ANNOUNCER, useValue: { announce: (t: string) => said.push(t) } },
      { provide: ConfirmService, useValue: { confirm: vi.fn(async () => true) } },
      { provide: SessionService, useValue: { me: signal({ user_id: 'u1' }) } },
    ],
  });
  const f = TestBed.createComponent(Composer);
  f.componentRef.setInput('draftKey', 'cnv_1');
  f.componentRef.setInput('conversationId', 'cnv_1');
  f.detectChanges();
  const el = f.nativeElement as HTMLElement;
  const toggle = () => el.querySelector('[role="switch"]') as HTMLButtonElement | null;
  const note = () => el.querySelector('.think-note') as HTMLElement;
  return { f, el, session, said, models, toggle, note };
}

describe('Composer: model picker and Thinking', () => {
  it('CHAT-THINK-1: Thinking is a switch, off by default, beside the model picker', () => {
    const { el, toggle } = setup();
    expect(el.querySelector('app-model-picker .trigger')?.textContent).toContain('Gemma 4 12B');
    expect(toggle()?.getAttribute('aria-checked')).toBe('false');
    expect(toggle()?.textContent?.trim()).toBe('Thinking');
  });

  it('CHAT-THINK-3: turning it on says what it costs on this model, from its recent answers', () => {
    const { f, session, toggle, note, said } = setup();
    session.state.update((s) => ({ ...s, conversation: { ...s.conversation, model: 'qwen' } }));
    f.detectChanges();
    toggle()!.click();
    f.detectChanges();
    expect(session.setThinking).toHaveBeenCalledWith(true);
    const words = MODEL_COPY.thinkingSlower(25, 'Qwen3.5 9B');
    expect(words).toBe(
      'Thinking makes answers slower: about 25 s before the answer starts with Qwen3.5 9B',
    );
    expect(note().textContent?.trim()).toBe(words);
    expect(note().classList.contains('visually-hidden')).toBe(false);
    expect(said).toContain(words);
  });

  it('CHAT-THINK-3: with no history it says Thinking can add 30 s or more', () => {
    const models = fakeModels({ models: [{ ...GEMMA, thinkingFirstAnswerS: null }, QWEN] });
    const { f, toggle, note } = setup(models);
    toggle()!.click();
    f.detectChanges();
    expect(note().textContent?.trim()).toBe('Thinking can add 30 s or more');
  });

  it('CHAT-THINK-7: on a model that cannot think the switch is disabled with the reason, and the choice is kept', () => {
    const models = fakeModels({ models: [{ ...GEMMA, supportsThinking: false }, QWEN] });
    const { f, session, toggle, note } = setup(models);
    session.state.update((s) => ({ ...s, conversation: { ...s.conversation, thinking: true } }));
    f.detectChanges();
    expect(toggle()!.getAttribute('aria-disabled')).toBe('true');
    expect(toggle()!.getAttribute('aria-checked')).toBe('false');
    expect(note().textContent?.trim()).toBe('Gemma 4 12B does not support thinking');
    toggle()!.click();
    f.detectChanges();
    expect(session.setThinking).not.toHaveBeenCalled();
    // The same chat on a model that can think: the choice applies again.
    session.state.update((s) => ({ ...s, conversation: { ...s.conversation, model: 'qwen' } }));
    f.detectChanges();
    expect(toggle()!.getAttribute('aria-checked')).toBe('true');
  });

  it('CHAT-THINK-9: an admin turned thinking off for every chat', () => {
    const models = fakeModels();
    models.thinkingAllowed.set(false);
    const { f, toggle, note } = setup(models);
    toggle()!.click();
    f.detectChanges();
    expect(note().textContent?.trim()).toBe('Thinking is turned off by your admin');
  });

  it('CHAT-THINK-7: the switch is hidden when no model can think', () => {
    const models = fakeModels({
      models: [
        { ...GEMMA, supportsThinking: false },
        { ...QWEN, supportsThinking: false },
      ],
    });
    const { toggle } = setup(models);
    expect(toggle()).toBeNull();
  });

  it('CHAT-MODEL-7: Escape in an empty composer cancels your running switch', () => {
    const { el, models, session } = setup();
    models.current.set(aSwitch({ status: 'loading' }));
    const box = el.querySelector('textarea') as HTMLTextAreaElement;
    box.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }),
    );
    expect(models.cancel).toHaveBeenCalledWith('msw_1');
    expect(session.stop).not.toHaveBeenCalled();
  });

  it("CHAT-MODEL-7: Escape leaves someone else's switch alone", () => {
    const { el, models } = setup();
    models.current.set(aSwitch({ status: 'loading', mine: false }));
    const box = el.querySelector('textarea') as HTMLTextAreaElement;
    box.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }),
    );
    expect(models.cancel).not.toHaveBeenCalled();
  });
});

describe('Composer: a pick queued during an answer', () => {
  it('CHAT-MODEL-9: keeps "after this answer" readable under the bar', () => {
    const models = fakeModels();
    models.afterAnswer.set({ cnv_1: 'qwen' });
    const { el } = setup(models);
    expect(el.querySelector('.after-note')?.textContent?.trim()).toBe(
      'Qwen3.5 9B after this answer',
    );
  });
});
