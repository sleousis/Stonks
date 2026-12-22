import { TestBed } from '@angular/core/testing';

import { ANNOUNCER, MODEL_PORT } from '../contracts';
import { MODEL_COPY } from './model-copy';
import {
  CANCELLED_SHOWN_MS,
  READY_SHOWN_MS,
  SwitchStrip,
  slowModeView,
  stripView,
} from './switch-strip';
import { GEMMA, QWEN, T0, aSwitch, fakeModels } from './testing';

describe('stripView: every switch state has its exact words', () => {
  it('CHAT-MODEL-3: unloading, loading with seconds and the usual time, warming, ready', () => {
    const un = stripView(aSwitch({ status: 'unloading' }), T0, 'Gemma 4 12B')!;
    expect(un.text).toBe('Unloading Gemma 4 12B');
    const load = stripView(aSwitch({ status: 'loading', loadStartedAt: T0 }), T0 + 6_400, null)!;
    expect(load.text).toBe('Loading Qwen3.5 9B');
    expect(load.elapsedS).toBe(6);
    expect(load.after).toBe('(usually about 9 s)');
    expect(load.actions).toEqual(['cancel']);
    expect(stripView(aSwitch({ status: 'warming' }), T0, null)!.text).toBe('Warming up Qwen3.5 9B');
    const ready = stripView(aSwitch({ status: 'ready', finishedAt: T0 }), T0 + 1_000, null)!;
    expect(ready.text).toBe('Qwen3.5 9B is ready');
  });

  it('CHAT-MODEL-3: the ready line closes after 3 s', () => {
    const sw = aSwitch({ status: 'ready', finishedAt: T0 });
    expect(stripView(sw, T0 + READY_SHOWN_MS - 1, null)).not.toBeNull();
    expect(stripView(sw, T0 + READY_SHOWN_MS, null)).toBeNull();
  });

  it('CHAT-MODEL-4: with fewer than 3 loads it says first loads can take up to a minute, never a percentage', () => {
    const v = stripView(aSwitch({ estimateS: null, firstLoads: true }), T0 + 2_000, null)!;
    expect(v.after).toBe('First loads on this server can take up to a minute');
    expect(`${v.text} ${v.after}`).not.toMatch(/%/);
  });

  it('CHAT-MODEL-5: past twice the estimate it says Taking longer than usual, keeps counting and offers Cancel', () => {
    const v = stripView(aSwitch({ slow: true }), T0 + 41_000, null)!;
    expect(v.note).toBe('Taking longer than usual');
    expect(v.elapsedS).toBe(41);
    expect(v.tone).toBe('warn');
    expect(v.actions).toContain('cancel');
  });

  it('CHAT-MODEL-25: waiting behind another chat names the loaded model, the count and the wait', () => {
    const v = stripView(
      aSwitch({ status: 'waiting', waitingForOtherChat: true, queuePosition: 1, waitS: 40 }),
      T0,
      'Gemma 4 12B',
    )!;
    expect(v.text).toBe(
      'Waiting for the model: another chat is using Gemma 4 12B. Your switch starts after 1 request, about 40 s',
    );
    expect(v.actions).toEqual(['cancel']);
  });

  it('CHAT-MODEL-28: a switch for a scheduled task says so', () => {
    const v = stripView(
      aSwitch({ reason: 'scheduled', mine: false, toLabel: 'Gemma 4 12B' }),
      T0,
      null,
    )!;
    expect(v.text).toBe('Loading Gemma 4 12B for a scheduled task');
    expect(v.actions).toEqual([]);
  });

  it('CHAT-MODEL-7: a cancel that must load the old model back shows the server note', () => {
    const v = stripView(
      aSwitch({
        status: 'cancelled',
        finishedAt: T0,
        notice: 'Gemma 4 12B was unloaded. Going back takes about 9 s',
      }),
      T0 + CANCELLED_SHOWN_MS + 5_000,
      null,
    )!;
    expect(v.text).toBe('Switch cancelled');
    expect(v.note).toBe('Gemma 4 12B was unloaded. Going back takes about 9 s');
  });

  it('CHAT-MODEL-10: a pick replaced by a newer one shows nothing', () => {
    expect(
      stripView(
        aSwitch({ status: 'cancelled', errorCode: 'superseded', finishedAt: T0 }),
        T0,
        null,
      ),
    ).toBeNull();
  });

  it('CHAT-MODEL-12: the server not answering counts down to the retry and offers Retry now', () => {
    const v = stripView(
      aSwitch({ status: 'failed', errorCode: 'unreachable', retryAt: T0 + 15_000, finishedAt: T0 }),
      T0 + 1_000,
      null,
    )!;
    expect(v.text).toBe('The model server is not answering. Retrying in 14 s');
    expect(v.actions).toEqual(['retry_now', 'dismiss']);
    expect(v.announce).toBe('Model switch failed: the model server is not answering');
  });

  it.each([
    ['stuck', 'The model server is stuck. Your admin has been told', ['try_again', 'dismiss']],
    ['not_installed', 'Qwen3.5 9B is not installed on the server', ['dismiss']],
    [
      'load_rejected',
      'Qwen3.5 9B could not load. The model file may be damaged',
      ['try_again', 'dismiss'],
    ],
    [
      'low_memory',
      'Not enough free memory on the server to load Qwen3.5 9B. Try again in a few minutes',
      ['try_again', 'dismiss'],
    ],
    [
      'out_of_memory',
      'The server ran out of memory while loading Qwen3.5 9B',
      ['try_again', 'dismiss'],
    ],
    [
      'paused',
      'Model switching is paused after repeated failures. Try again at 15:42',
      ['dismiss'],
    ],
  ])('CHAT-MODEL-13 to -17: %s shows the server sentence', (code, error, actions) => {
    const v = stripView(
      aSwitch({ status: 'failed', errorCode: code, error, finishedAt: T0 }),
      T0,
      null,
    )!;
    expect(v.text).toBe(error);
    expect(v.tone).toBe('error');
    expect(v.actions).toEqual(actions);
  });

  it('CHAT-MODEL-32: a failure announces the short reason', () => {
    const v = stripView(
      aSwitch({ status: 'failed', errorCode: 'low_memory', error: 'x', finishedAt: T0 }),
      T0,
      null,
    )!;
    expect(v.announce).toBe('Model switch failed: not enough free memory');
  });

  it('CHAT-MODEL-14: admins see the fix line', () => {
    const v = stripView(
      aSwitch({
        status: 'failed',
        errorCode: 'not_installed',
        error: 'Qwen3.5 9B is not installed on the server',
        adminHint: 'Run: ollama pull qwen3.5:9b-q4_K_M',
      }),
      T0,
      null,
    )!;
    expect(v.note).toBe('Run: ollama pull qwen3.5:9b-q4_K_M');
  });

  it('CHAT-MODEL-18: a model partly on the processor says answers will be slow until dismissed', () => {
    const v = stripView(
      aSwitch({ status: 'ready', placement: 'partial', finishedAt: T0 }),
      T0 + 60_000,
      null,
    )!;
    expect(v.text).toBe('Qwen3.5 9B is running partly on the processor, so answers will be slow');
    expect(v.actions).toEqual(['dismiss']);
  });

  it('CHAT-MODEL-22: a restart mid-switch offers Try again', () => {
    const v = stripView(aSwitch({ status: 'interrupted', finishedAt: T0 }), T0, null)!;
    expect(v.text).toBe('The switch to Qwen3.5 9B was interrupted by a restart');
    expect(v.actions).toContain('try_again');
  });

  it("another person's failed switch is not yours to retry", () => {
    expect(
      stripView(
        aSwitch({ status: 'failed', mine: false, errorCode: 'stuck', error: 'x' }),
        T0,
        null,
      ),
    ).toBeNull();
  });
});

describe('SwitchStrip', () => {
  function setup() {
    const model = fakeModels();
    const said: string[] = [];
    TestBed.configureTestingModule({
      providers: [
        { provide: MODEL_PORT, useValue: model },
        { provide: ANNOUNCER, useValue: { announce: (t: string) => said.push(t) } },
      ],
    });
    const f = TestBed.createComponent(SwitchStrip);
    f.componentRef.setInput('now', T0);
    f.detectChanges();
    return { f, model, said, el: f.nativeElement as HTMLElement };
  }

  it('CHAT-MODEL-32: each phase is announced once, the seconds sit outside the words and focus stays', () => {
    const { f, model, said, el } = setup();
    const focused = document.activeElement;
    model.current.set(aSwitch({ status: 'unloading' }));
    f.detectChanges();
    model.current.set(aSwitch({ status: 'loading' }));
    for (let i = 1; i <= 5; i++) {
      f.componentRef.setInput('now', T0 + i * 1000);
      f.detectChanges();
    }
    model.current.set(aSwitch({ status: 'ready', finishedAt: T0 + 5_000 }));
    f.detectChanges();
    expect(said).toEqual([MODEL_COPY.announceStart('Qwen3.5 9B'), 'Qwen3.5 9B is ready']);
    expect(document.activeElement).toBe(focused);
    expect(el.querySelector('[aria-live]')).toBeNull();
  });

  it('CHAT-MODEL-7, CHAT-MODEL-31: Cancel switch is a button that cancels your switch', () => {
    const { f, model, el } = setup();
    model.current.set(aSwitch({ status: 'loading' }));
    f.componentRef.setInput('now', T0 + 3_000);
    f.detectChanges();
    const secs = el.querySelector('.secs') as HTMLElement;
    expect(secs.getAttribute('aria-hidden')).toBe('true');
    expect(secs.textContent).toContain('3 s');
    const btn = Array.from(el.querySelectorAll('button')).find(
      (b) => b.textContent?.trim() === 'Cancel switch',
    )!;
    btn.click();
    expect(model.cancel).toHaveBeenCalledWith('msw_1');
  });

  it('CHAT-MODEL-24: the away line shows when nothing runs', () => {
    const { f, model, el } = setup();
    model.awayLine.set('Switched to Qwen3.5 9B while you were away');
    f.detectChanges();
    expect(el.textContent).toContain('Switched to Qwen3.5 9B while you were away');
  });

  it('CHAT-MODEL-12: Retry now asks the store to retry', () => {
    const { f, model, el } = setup();
    model.current.set(
      aSwitch({ status: 'failed', errorCode: 'unreachable', retryAt: T0 + 15_000, finishedAt: T0 }),
    );
    f.detectChanges();
    (
      Array.from(el.querySelectorAll('button')).find(
        (b) => b.textContent?.trim() === 'Retry now',
      ) as HTMLButtonElement
    ).click();
    expect(model.retry).toHaveBeenCalledWith('msw_1');
  });
});

describe('slowModeView: a chat on a model running on the processor (CHAT-FAIL-19)', () => {
  const base = {
    loaded: 'gemma',
    placement: 'partial' as const,
    chatModel: 'gemma',
    models: [GEMMA, QWEN],
    thinking: true,
    thinkingAllowed: true,
  };

  it('says slow mode and offers to turn Thinking off when it is on', () => {
    const v = slowModeView(base)!;
    expect(v.state).toBe('slow_mode');
    expect(v.tone).toBe('warn');
    expect(v.text).toBe(
      'Slow mode: Gemma 4 12B is running partly on the processor, so answers will be slow',
    );
    expect(v.note).toBe('Answers get more time before they count as stuck');
    expect(v.actions).toEqual(['thinking_off', 'dismiss']);
  });

  it('a model wholly on the processor says so', () => {
    expect(slowModeView({ ...base, placement: 'cpu' })!.text).toBe(
      'Slow mode: Gemma 4 12B is running on the processor only, so answers will be slow',
    );
  });

  it('offers no Thinking switch when Thinking is off, blocked or not supported', () => {
    expect(slowModeView({ ...base, thinking: false })!.actions).toEqual(['dismiss']);
    expect(slowModeView({ ...base, thinkingAllowed: false })!.actions).toEqual(['dismiss']);
    const noThink = { ...GEMMA, supportsThinking: false };
    expect(slowModeView({ ...base, models: [noThink] })!.actions).toEqual(['dismiss']);
  });

  it('shows nothing on the GPU, for another model or when nothing is loaded', () => {
    expect(slowModeView({ ...base, placement: 'gpu' })).toBeNull();
    expect(slowModeView({ ...base, placement: null })).toBeNull();
    expect(slowModeView({ ...base, chatModel: 'qwen' })).toBeNull();
    expect(slowModeView({ ...base, loaded: null })).toBeNull();
  });
});

describe('SwitchStrip slow mode (CHAT-FAIL-19)', () => {
  function setup(thinking = true) {
    const model = fakeModels();
    model.placement.set('partial');
    TestBed.configureTestingModule({
      providers: [
        { provide: MODEL_PORT, useValue: model },
        { provide: ANNOUNCER, useValue: { announce: () => undefined } },
      ],
    });
    const f = TestBed.createComponent(SwitchStrip);
    f.componentRef.setInput('now', T0);
    f.componentRef.setInput('chatModel', 'gemma');
    f.componentRef.setInput('thinking', thinking);
    f.detectChanges();
    return { f, model, el: f.nativeElement as HTMLElement };
  }
  const button = (el: HTMLElement, text: string) =>
    Array.from(el.querySelectorAll('button')).find((b) => b.textContent?.trim() === text);

  it('opens on a chat whose model is already loaded partly on the processor', () => {
    const { el } = setup();
    expect(el.querySelector('[data-state="slow_mode"]')).not.toBeNull();
    expect(el.textContent).toContain('Slow mode: Gemma 4 12B is running partly on the processor');
  });

  it('Turn Thinking off asks the chat to turn it off', () => {
    const { f, el } = setup();
    const off: boolean[] = [];
    f.componentInstance.thinkingOff.subscribe(() => off.push(true));
    button(el, 'Turn Thinking off')!.click();
    expect(off).toEqual([true]);
  });

  it('Dismiss hides it until the placement changes', () => {
    const { f, model, el } = setup(false);
    button(el, 'Dismiss')!.click();
    f.detectChanges();
    expect(el.querySelector('[data-state="slow_mode"]')).toBeNull();
    model.placement.set('cpu');
    f.detectChanges();
    expect(el.querySelector('[data-state="slow_mode"]')).not.toBeNull();
  });

  it('dismissing the after-load partial line does not bring the slow mode line back', () => {
    const { f, model, el } = setup();
    model.current.set(aSwitch({ status: 'ready', placement: 'partial', toModel: 'gemma' }));
    f.detectChanges();
    button(el, 'Dismiss')!.click();
    f.detectChanges();
    expect(el.querySelector('[data-region="model-switch"]')).toBeNull();
  });

  it('a running switch takes the line', () => {
    const { f, model, el } = setup();
    model.current.set(aSwitch({ status: 'loading' }));
    f.detectChanges();
    expect(el.querySelector('[data-state="slow_mode"]')).toBeNull();
    expect(el.querySelector('[data-state="loading"]')).not.toBeNull();
  });
});
