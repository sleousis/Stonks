import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideFakeChart } from '../../../../testing/fake-chart';
import { ANNOUNCER } from '../contracts';
import { type ChatMessage, newMessage } from './chat-state';
import { COPY } from './copy';
import { MessageAnswer } from './message-answer';

function mount(m: ChatMessage, now = 0) {
  TestBed.configureTestingModule({
    providers: [
      provideRouter([]),
      provideFakeChart(),
      { provide: ANNOUNCER, useValue: { announce: vi.fn() } },
    ],
  });
  const f = TestBed.createComponent(MessageAnswer);
  f.componentRef.setInput('message', m);
  f.componentRef.setInput('tools', {});
  f.componentRef.setInput('orders', {});
  f.componentRef.setInput('now', now);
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

  it('CHAT-QUEUE-4: a stopped answer keeps its partial text with Stopped and Retry', () => {
    const { el } = mount({
      ...streaming,
      id: 2,
      streaming: false,
      ending: 'stopped',
      parts: [{ kind: 'text', messageId: 2, text: 'Half an answer', streaming: false }],
    });
    expect(el.textContent).toContain('Half an answer');
    expect(el.textContent).toContain(COPY['C-END-6']);
    expect(el.querySelector('[data-ending-action]')?.textContent?.trim()).toBe('Retry');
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
});
