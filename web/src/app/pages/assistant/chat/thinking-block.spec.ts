import { TestBed } from '@angular/core/testing';

import type { ThinkingPart } from './chat-state';
import { COPY } from './copy';
import { LiveClock } from './live-clock';
import { ThinkingBlock, thinkingLabel, thinkingTail } from './thinking-block';
import { ViewPrefs } from './view-prefs';

const T = 1_765_000_000_000;

function part(over: Partial<ThinkingPart> = {}): ThinkingPart {
  return {
    kind: 'thinking',
    segment: 0,
    text: 'one\ntwo\nthree\nfour',
    startedAt: T,
    endedAt: null,
    durationMs: null,
    ...over,
  };
}

describe('thinking block', () => {
  beforeEach(() => localStorage.clear());

  it('CHAT-THINK: the tail keeps the last three lines', () => {
    expect(thinkingTail('a\nb\nc\nd\n')).toBe('b\nc\nd');
    expect(thinkingTail('x'.repeat(2000)).length).toBeLessThanOrEqual(480);
  });

  it('CHAT-THINK: live, done and stopped headers', () => {
    expect(thinkingLabel(part(), T + 4200)).toBe(COPY['C-THINK-1']('4.2 s'));
    expect(thinkingLabel(part({ endedAt: T + 12_000, durationMs: 12_000 }), 0)).toBe(
      COPY['C-THINK-2']('12 s'),
    );
    expect(thinkingLabel(part({ endedAt: T + 3000, stopped: true }), 0)).toBe(
      COPY['C-THINK-3']('3.0 s'),
    );
  });

  function mount(p: ThinkingPart, streaming: boolean) {
    const f = TestBed.createComponent(ThinkingBlock);
    f.componentRef.setInput('part', p);
    f.componentRef.setInput('streaming', streaming);
    f.detectChanges();
    return { f, el: f.nativeElement as HTMLElement };
  }

  it('CHAT-THINK: a streaming segment is open with an aria-hidden tail and no button', () => {
    const { el } = mount(part(), true);
    expect(el.querySelector('button')).toBeNull();
    const tail = el.querySelector('.tail')!;
    expect(tail.getAttribute('aria-hidden')).toBe('true');
    expect(tail.textContent!.trim()).toBe('two\nthree\nfour');
    expect(el.querySelector('.fold')!.classList.contains('shut')).toBe(false);
  });

  it('CHAT-THINK: an ended segment folds to Thought for, and Enter or a click opens the full text', () => {
    const { f, el } = mount(part({ endedAt: T + 2000, durationMs: 2000 }), true);
    const b = el.querySelector('button')!;
    expect(b.textContent).toContain(COPY['C-THINK-2']('2.0 s'));
    expect(b.getAttribute('aria-expanded')).toBe('false');
    expect(el.querySelector('.fold')!.classList.contains('shut')).toBe(true);
    b.click();
    f.detectChanges();
    expect(b.getAttribute('aria-expanded')).toBe('true');
    expect(el.querySelector('.body')!.textContent).toBe('one\ntwo\nthree\nfour');
  });

  it('CHAT-THINK: verbose opens every finished block', () => {
    const { f, el } = mount(part({ endedAt: T + 2000 }), false);
    TestBed.inject(ViewPrefs).toggleVerbose();
    f.detectChanges();
    expect(el.querySelector('button')!.getAttribute('aria-expanded')).toBe('true');
    expect(el.querySelector('.body')).not.toBeNull();
  });

  it('CHAT-PERF: a finished block does not read the ticker', () => {
    const { f, el } = mount(part({ endedAt: T + 2000, durationMs: 2000 }), false);
    const before = el.innerHTML;
    TestBed.inject(LiveClock).second.set(T + 99_000);
    f.detectChanges();
    expect(el.innerHTML).toBe(before);
  });
});
