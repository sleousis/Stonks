import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideFakeChart } from '../../../../testing/fake-chart';
import { ANNOUNCER } from '../contracts';
import { signal } from '@angular/core';

import { ChatSession } from './chat-session';
import { type ChatMessage, type ChatState, initialState, newMessage } from './chat-state';
import { COPY } from './copy';
import { LiveClock } from './live-clock';
import { MessageAnswer } from './message-answer';
import { order } from './testing';
import { activeLanguage } from '../../../core/i18n/language';

function mount(m: ChatMessage, now = 0) {
  TestBed.configureTestingModule({
    providers: [
      provideRouter([]),
      provideFakeChart(),
      { provide: ANNOUNCER, useValue: { announce: vi.fn() } },
    ],
  });
  TestBed.inject(LiveClock).coarse.set(now);
  const f = TestBed.createComponent(MessageAnswer);
  f.componentRef.setInput('message', m);
  f.componentRef.setInput('tools', {});
  f.componentRef.setInput('orders', {});
  f.detectChanges();
  return { f, el: f.nativeElement as HTMLElement };
}

const streaming = newMessage({
  key: 'r:1',
  role: 'assistant',
  id: null,
  streaming: true,
  parts: [{ kind: 'text', messageId: 2, text: 'Partial **ans', streaming: true }],
});

describe('MessageAnswer', () => {
  it('CHAT-STREAM-5: under reduced motion the caret does not blink and text has no animation', () => {
    mount(streaming);
    const css = Array.from(document.querySelectorAll('style'))
      .map((s) => s.textContent ?? '')
      .join('\n');
    const reduced = css.split('prefers-reduced-motion: reduce').slice(1).join('');
    expect(reduced).toMatch(/div\.open[^{]*::after[^{]*\{[^}]*animation:\s*none/);
    expect(css).not.toMatch(/\.md-block[^{]*\{[^}]*animation:\s*(?!none)/);
  });

  it('CHAT-A11Y-20: a finished answer in another language than the console carries its lang', () => {
    activeLanguage.set('el');
    try {
      const done = (text: string) =>
        newMessage({
          key: 'r:9',
          role: 'assistant',
          id: 9,
          streaming: false,
          parts: [{ kind: 'text', messageId: 9, text, streaming: false }],
        });
      const english = 'Your portfolio is up 2% this week and the cash is in the paper book.';
      const el = mount(done(english)).el;
      expect(el.querySelector('app-markdown')?.getAttribute('lang')).toBe('en');
      TestBed.resetTestingModule();
      const greek = mount(done('Το χαρτοφυλάκιο σου ανέβηκε αυτή την εβδομάδα.')).el;
      expect(greek.querySelector('app-markdown')?.hasAttribute('lang')).toBe(false);
      TestBed.resetTestingModule();
      // While it streams nothing is guessed, so the voice does not flip mid answer.
      const live = mount({
        ...streaming,
        parts: [{ kind: 'text', messageId: 2, text: english, streaming: true }],
      }).el;
      expect(live.querySelector('app-markdown')?.hasAttribute('lang')).toBe(false);
    } finally {
      activeLanguage.set('en');
    }
  });

  it('CHAT-STREAM-13: the caret shows only on the streaming answer, and the answer is aria-busy', () => {
    const live = mount(streaming).el;
    expect(live.querySelectorAll('div.open').length).toBe(1);
    expect(live.querySelector('.answer')?.getAttribute('aria-busy')).toBe('true');
    TestBed.resetTestingModule();
    const done = mount({
      ...streaming,
      id: 2,
      streaming: false,
      parts: [{ kind: 'text', messageId: 2, text: 'Done.', streaming: false }],
    }).el;
    expect(done.querySelectorAll('div.open').length).toBe(0);
    expect(done.querySelector('.answer')?.getAttribute('aria-busy')).toBe('false');
  });

  it('CHAT-A11Y-11: answer text takes its direction from its words, code blocks stay ltr, long words wrap', () => {
    const { el } = mount({
      ...streaming,
      id: 2,
      streaming: false,
      parts: [
        {
          kind: 'text',
          messageId: 2,
          text: 'مرحبا https://example.com/' + 'a'.repeat(120) + '\n\n```\nx = 1\n```',
          streaming: false,
        },
      ],
    });
    expect(el.querySelector('app-markdown.text')?.getAttribute('dir')).toBe('auto');
    expect(el.querySelector('pre')?.getAttribute('dir')).toBe('ltr');
    const css = Array.from(document.querySelectorAll('style'))
      .map((s) => s.textContent ?? '')
      .join('\n');
    expect(css).toMatch(/app-message-answer \.answer\s*\{[^}]*overflow-wrap:\s*anywhere/);
  });

  it('CHAT-PHONE-8: a long press on a finished answer opens its actions as a sheet', () => {
    vi.useFakeTimers();
    const { f, el } = mount({
      ...streaming,
      id: 2,
      streaming: false,
      parts: [{ kind: 'text', messageId: 2, text: 'Done.', streaming: false }],
    });
    const answer = el.querySelector('.answer') as HTMLElement;
    answer.dispatchEvent(new PointerEvent('pointerdown', { pointerType: 'touch', bubbles: true }));
    vi.advanceTimersByTime(600);
    f.detectChanges();
    expect(el.querySelector('app-message-actions .menu.sheet')).not.toBeNull();
    vi.useRealTimers();
  });

  it('CHAT-QUEUE-4: a stopped answer keeps its partial text with Stopped and Retry', () => {
    const { el } = mount({
      ...streaming,
      id: 2,
      streaming: false,
      ending: 'stopped',
      parts: [{ kind: 'text', messageId: 2, text: 'Half an answer', streaming: false }],
    });
    expect(el.textContent).toContain('Half an answer');
    expect(el.textContent).toContain(COPY['C-LIVE-4']);
    expect(el.querySelector('[data-ending-action]')?.textContent?.trim()).toBe('Retry');
  });

  it('CHAT-STREAM-11: out of steps counts the tool steps that really ran, Keep going included', () => {
    const { el } = mount({
      ...streaming,
      id: 2,
      streaming: false,
      ending: 'max_steps',
      summary: {
        elapsedMs: 9000,
        steps: 16,
        toolSteps: 16,
        completionTokens: null,
        tokensPerSecond: null,
        changes: 0,
      },
      parts: [{ kind: 'text', messageId: 2, text: 'Found these.', streaming: false }],
    });
    expect(el.textContent).toContain(COPY['C-END-3'](16));
    expect(el.querySelector('[data-ending-action]')?.textContent?.trim()).toBe('Keep going');
  });

  it('CHAT-STREAM-9: an answer lost to reasoning shows its ending line, never a blank bubble', () => {
    const { el } = mount({
      ...streaming,
      id: 2,
      streaming: false,
      ending: 'empty_reasoning',
      parts: [],
    });
    expect(el.textContent).toContain(COPY['C-END-2']);
    expect(el.querySelector('app-markdown.text')).toBeNull();
  });

  it('CHAT-STREAM-15: a finished answer says Checking figures until grounding arrives', () => {
    const m = {
      ...streaming,
      id: 2,
      streaming: false,
      textEndedAt: 1000,
      parts: [{ kind: 'text' as const, messageId: 2, text: 'Up 5%.', streaming: false }],
    };
    expect(mount(m, 1500).el.textContent).toContain(COPY['C-GRND-1']);
    TestBed.resetTestingModule();
    expect(mount(m, 4000).el.textContent).toContain(COPY['C-GRND-2']);
  });

  it('CHAT-STREAM-15: the "About this answer" button sits on the figures line, not on a line of its own', () => {
    const { el } = mount(
      {
        ...streaming,
        id: 2,
        streaming: false,
        textEndedAt: 1000,
        info: { model: 'gemma' },
        parts: [{ kind: 'text', messageId: 2, text: 'Up 5%.', streaming: false }],
      },
      4000,
    );
    const meta = el.querySelector('.meta');
    expect(meta).not.toBeNull();
    expect(meta!.querySelector('.grnd')).not.toBeNull();
    expect(meta!.querySelector('app-answer-info button')).not.toBeNull();
  });

  it('CHAT-STATE-6: a failed turn with no text shows no "About this answer" button', () => {
    const { el } = mount({
      ...streaming,
      id: 2,
      streaming: false,
      error: { code: 'model_offline', message: 'Cannot reach the model.', partialKept: false },
      info: { model: 'gemma' },
      parts: [],
    });
    expect(el.querySelector('app-answer-info')).toBeNull();
  });

  it('CHAT-SAFE-30: the info popover lists what shaped the answer and its speed (CHAT-OBS-3)', () => {
    const { f, el } = mount({
      ...streaming,
      id: 2,
      streaming: false,
      info: {
        model: 'qwen3:14b',
        skill: 'Risk check',
        skillVersion: 3,
        tools: ['get_prices'],
        memories: ['I hold EUR.'],
        tokensPerSecond: 14,
        firstTokenMs: 1900,
        totalTokens: 1240,
      },
      parts: [{ kind: 'text', messageId: 2, text: 'x', streaming: false }],
    });
    (el.querySelector('app-answer-info button') as HTMLButtonElement).click();
    f.detectChanges();
    const pop = el.querySelector('app-answer-info .pop')!.textContent ?? '';
    expect(pop).toContain('Model: qwen3:14b');
    expect(pop).toContain('Skill: Risk check, version 3');
    expect(pop).toContain('Tools: get_prices');
    expect(pop).toContain('Memories used: I hold EUR.');
    expect(pop).toContain('14 tok/s, first token 1.9 s, 1,240 tokens');
  });

  it('CHAT-MSG-5: a regenerated answer shows "< 2/2 >" and switches to the earlier answer', () => {
    const done = newMessage({
      key: 'm:6',
      role: 'assistant',
      id: 6,
      parts: [{ kind: 'text', messageId: 6, text: 'Second answer', streaming: false }],
    });
    const { f, el } = mount(done);
    f.componentRef.setInput('versions', {
      messageId: 5,
      index: 2,
      count: 2,
      siblingIds: [2, 5],
      changedData: [false, false],
    });
    f.detectChanges();
    const spy = vi.fn();
    f.componentInstance.switchVersion.subscribe(spy);
    expect(el.querySelector('.foot .pos')?.textContent).toBe('2/2');
    (el.querySelector('[data-step="prev"]') as HTMLButtonElement).click();
    expect(spy).toHaveBeenCalledWith(2);
    f.componentRef.setInput('running', true);
    f.detectChanges();
    expect(el.querySelector('[data-step="prev"]')?.getAttribute('aria-disabled')).toBe('true');
  });

  it('CHAT-PERF: during a run the answer does not re-render on the 1 s tick; only its live line does', () => {
    const T = 1_765_000_000_000;
    const st = signal<ChatState>({
      ...initialState('cnv_1'),
      run: { runId: 'trn_1', kind: 'message', startedAt: T, userMessageId: 1, answerKey: 'r:1' },
      status: { phase: 'tool', startedAt: T, label: 'Pulling prices' },
    });
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        provideFakeChart(),
        { provide: ANNOUNCER, useValue: { announce: vi.fn() } },
        {
          provide: ChatSession,
          useValue: {
            state: st,
            connection: signal('open'),
            stopping: signal(false),
            stopError: signal(null),
            quiet: signal(false),
            lastDeltaAt: signal(0),
          },
        },
      ],
    });
    const clock = TestBed.inject(LiveClock);
    clock.second.set(T + 1000);
    const spy = vi.spyOn(MessageAnswer.prototype as unknown as { rowsOf: () => unknown }, 'rowsOf');
    const f = TestBed.createComponent(MessageAnswer);
    f.componentRef.setInput('message', {
      ...streaming,
      runId: 'trn_1',
      parts: [{ kind: 'tools', ids: ['c1'] }],
    });
    f.componentRef.setInput('tools', {
      c1: {
        id: 'c1',
        name: 'get_prices',
        args: '',
        result: '{}',
        meta: null,
        startedAt: T,
        endedAt: T + 500,
        widgets: [],
        orderIds: [],
      },
    });
    f.componentRef.setInput('orders', {});
    f.componentRef.setInput('live', true);
    f.detectChanges();
    const el = f.nativeElement as HTMLElement;
    expect(el.querySelector('app-status-line .fig')!.textContent).toBe('1.0 s');
    const calls = spy.mock.calls.length;
    for (let i = 2; i < 6; i++) {
      clock.second.set(T + i * 1000);
      f.detectChanges();
    }
    expect(spy.mock.calls.length).toBe(calls);
    expect(el.querySelector('app-status-line .fig')!.textContent).toBe('5.0 s');
    spy.mockRestore();
  });

  it('CHAT-GENUI-10: Re-check price on a draft card reaches the chat as recheckOrder', () => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        provideFakeChart(),
        { provide: ANNOUNCER, useValue: { announce: vi.fn() } },
      ],
    });
    const f = TestBed.createComponent(MessageAnswer);
    const m = newMessage({
      key: 'r:9',
      role: 'assistant',
      id: 9,
      streaming: false,
      parts: [{ kind: 'tools', ids: ['call_o'] }],
    });
    const row = {
      id: 'call_o',
      name: 'draft_order',
      args: '{}',
      result: null,
      meta: null,
      startedAt: 0,
      endedAt: 1,
      widgets: [],
      orderIds: ['drf_1'],
    };
    f.componentRef.setInput('message', m);
    f.componentRef.setInput('tools', { call_o: row });
    f.componentRef.setInput('orders', { drf_1: order({ status: 'needs_recheck' }) });
    f.detectChanges();
    const spy = vi.fn();
    f.componentInstance.recheckOrder.subscribe(spy);
    (f.nativeElement.querySelector('[data-recheck]') as HTMLButtonElement).click();
    expect(spy).toHaveBeenCalledWith('drf_1');
  });
});
