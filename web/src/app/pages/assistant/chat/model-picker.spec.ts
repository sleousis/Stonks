import { TestBed } from '@angular/core/testing';

import { ATTACHMENTS_PORT, MODEL_PORT } from '../contracts';
import { ChatSession } from './chat-session';
import { ModelPicker, pickerRows } from './model-picker';
import { GEMMA, QWEN, aSwitch, fakeAttachments, fakeModels, fakeSession } from './testing';

describe('pickerRows', () => {
  it('CHAT-MODEL-31: each model has its name, one-line hint and state', () => {
    const rows = pickerRows([GEMMA, QWEN], 'gemma', {
      locked: false,
      defaultId: 'gemma',
      hasImage: false,
    });
    expect(rows.map((r) => [r.label, r.hint, r.state, r.current])).toEqual([
      ['Gemma 4 12B', 'Quickest to answer and best at reading charts', 'Loaded', true],
      [
        'Qwen3.5 9B',
        'Lighter on the GPU and writes faster once it starts',
        'About 9 s to load',
        false,
      ],
    ]);
  });

  it('CHAT-CONV-15: each model shows its capability badges (tools, images, thinking)', () => {
    const rows = pickerRows(
      [GEMMA, { ...QWEN, supportsVision: false, supportsThinking: false }],
      'gemma',
      { locked: false, defaultId: 'gemma', hasImage: false },
    );
    expect(rows.map((r) => r.badges)).toEqual([['Tools', 'Images', 'Thinking'], ['Tools']]);
  });

  it('CHAT-MODEL-14, -15: a model not installed or that failed to load cannot be picked', () => {
    const rows = pickerRows(
      [GEMMA, { ...QWEN, state: 'not_installed', stateText: 'Not installed' }],
      'gemma',
      { locked: false, defaultId: 'gemma', hasImage: false },
    );
    expect(rows[1].disabled).toBe(true);
    expect(rows[1].state).toBe('Not installed');
    const failed = pickerRows(
      [GEMMA, { ...QWEN, state: 'load_failed', stateText: 'Load failed, try again at 15:42' }],
      'gemma',
      { locked: false, defaultId: 'gemma', hasImage: false },
    );
    expect(failed[1]).toMatchObject({ disabled: true, state: 'Load failed, try again at 15:42' });
  });

  it('CHAT-MODEL-38: an admin lock shows the others as Locked by your admin', () => {
    const rows = pickerRows([GEMMA, QWEN], 'gemma', {
      locked: true,
      defaultId: 'gemma',
      hasImage: false,
    });
    expect(rows[1]).toMatchObject({ state: 'Locked by your admin', disabled: true });
    expect(rows[0].disabled).toBe(false);
  });

  it('CHAT-MODEL-29: with an image attached, a model without vision says so before the switch', () => {
    const blind = { ...QWEN, supportsVision: false };
    const rows = pickerRows([GEMMA, blind], 'gemma', {
      locked: false,
      defaultId: 'gemma',
      hasImage: true,
    });
    expect(rows[1].warning).toBe(
      'Qwen3.5 9B cannot read images. Remove the image or switch to Gemma 4 12B',
    );
  });

  it('CHAT-MODEL-30: a model without a training cutoff says research is off', () => {
    const rows = pickerRows([GEMMA, QWEN], 'gemma', {
      locked: false,
      defaultId: 'gemma',
      hasImage: false,
    });
    expect(rows[1].warning).toBe(
      'Research needs a model with a known training cutoff. Qwen3.5 9B has none',
    );
    expect(rows[0].warning).toBeNull();
  });
});

describe('ModelPicker', () => {
  function setup() {
    const model = fakeModels();
    const session = fakeSession();
    TestBed.configureTestingModule({
      providers: [
        { provide: MODEL_PORT, useValue: model },
        { provide: ChatSession, useValue: session },
        { provide: ATTACHMENTS_PORT, useValue: fakeAttachments() },
      ],
    });
    const f = TestBed.createComponent(ModelPicker);
    f.componentRef.setInput('draftKey', 'cnv_1');
    f.detectChanges();
    const el = f.nativeElement as HTMLElement;
    const trigger = () => el.querySelector('.trigger') as HTMLButtonElement;
    return { f, el, model, session, trigger };
  }

  it('CHAT-CONV-15: the badges show on each row of the open picker', () => {
    const { f, el, trigger } = setup();
    trigger().click();
    f.detectChanges();
    const rows = el.querySelectorAll('.row');
    expect(rows.length).toBe(2);
    const badges = [...rows[0].querySelectorAll('.badge')].map((b) => b.textContent?.trim());
    expect(badges).toEqual(['Tools', 'Images', 'Thinking']);
  });

  it('CHAT-MODEL-9: the default is Gemma 4 12B and picking Qwen goes through the session', async () => {
    const { f, el, session, trigger } = setup();
    expect(trigger().textContent).toContain('Gemma 4 12B');
    trigger().click();
    f.detectChanges();
    expect(trigger().getAttribute('aria-expanded')).toBe('true');
    const qwen = el.querySelector('[data-model="qwen"]') as HTMLButtonElement;
    expect(qwen.getAttribute('role')).toBe('radio');
    qwen.click();
    await Promise.resolve();
    expect(session.setModel).toHaveBeenCalledWith('qwen');
    f.detectChanges();
    expect(el.querySelector('[role="dialog"]')).toBeNull();
  });

  it('CHAT-MODEL-9: a pick during an answer reads "after this answer" and offers Stop and switch', async () => {
    const { f, el, model, session, trigger } = setup();
    model.afterAnswer.set({ cnv_1: 'qwen' });
    f.detectChanges();
    expect(trigger().textContent).toContain('Qwen3.5 9B after this answer');
    trigger().click();
    f.detectChanges();
    const stop = Array.from(el.querySelectorAll('button')).find(
      (b) => b.textContent?.trim() === 'Stop and switch',
    )!;
    stop.click();
    await Promise.resolve();
    expect(session.setModel).toHaveBeenCalledWith('qwen', true);
  });

  it('CHAT-MODEL-26, -27: the picker says when another chat uses the model, and when it switched often', () => {
    const { f, el, model, trigger } = setup();
    model.othersUsing.set(true);
    model.busyMessage.set(
      'The model has switched often in the last 10 minutes. Each switch makes everyone wait',
    );
    trigger().click();
    f.detectChanges();
    expect(el.textContent).toContain(
      'Another chat is using Gemma 4 12B. Switching adds about 9 s for both of you',
    );
    expect(el.textContent).toContain('Each switch makes everyone wait');
  });

  it('CHAT-MODEL-31: the header chip opens the picker, and Escape closes it back to the button', () => {
    const { f, el, model, trigger } = setup();
    model.requestOpen();
    f.detectChanges();
    expect(el.querySelector('[role="dialog"]')).not.toBeNull();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    f.detectChanges();
    expect(el.querySelector('[role="dialog"]')).toBeNull();
    expect(document.activeElement).toBe(trigger());
  });

  it('spec 5.6: opened from More with the button hidden, Escape gives focus back to where it was', async () => {
    const { f, el, model, trigger } = setup();
    document.body.appendChild(el);
    const more = document.createElement('button');
    document.body.appendChild(more);
    more.focus();
    trigger().style.display = 'none';
    model.requestOpen();
    f.detectChanges();
    await Promise.resolve();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    f.detectChanges();
    expect(document.activeElement).toBe(more);
    more.remove();
    el.remove();
  });

  it('picking the model already loaded with no switch running does nothing', async () => {
    const { f, el, session, model, trigger } = setup();
    trigger().click();
    f.detectChanges();
    (el.querySelector('[data-model="gemma"]') as HTMLButtonElement).click();
    await Promise.resolve();
    expect(session.setModel).not.toHaveBeenCalled();
    // A running switch to Qwen: picking Gemma back goes through (CHAT-MODEL-10).
    model.current.set(aSwitch({ status: 'loading' }));
    trigger().click();
    f.detectChanges();
    (el.querySelector('[data-model="gemma"]') as HTMLButtonElement).click();
    await Promise.resolve();
    expect(session.setModel).toHaveBeenCalledWith('gemma');
  });
});

describe('ModelPicker keyboard', () => {
  it('Up and Down move between the models', () => {
    TestBed.configureTestingModule({
      providers: [
        { provide: MODEL_PORT, useValue: fakeModels() },
        { provide: ChatSession, useValue: fakeSession() },
        { provide: ATTACHMENTS_PORT, useValue: fakeAttachments() },
      ],
    });
    const f = TestBed.createComponent(ModelPicker);
    f.componentRef.setInput('draftKey', 'cnv_1');
    f.detectChanges();
    document.body.appendChild(f.nativeElement);
    const el = f.nativeElement as HTMLElement;
    (el.querySelector('.trigger') as HTMLButtonElement).click();
    f.detectChanges();
    const gemma = el.querySelector('[data-model="gemma"]') as HTMLButtonElement;
    gemma.focus();
    gemma.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
    expect(document.activeElement).toBe(el.querySelector('[data-model="qwen"]'));
    f.nativeElement.remove();
  });
});
