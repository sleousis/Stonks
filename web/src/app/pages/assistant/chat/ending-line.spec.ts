import { TestBed } from '@angular/core/testing';

import { COPY } from './copy';
import { EndingLine, endingView } from './ending-line';

describe('ending line', () => {
  it('CHAT-QUEUE-4: a stopped answer reads Stopped and offers Retry', () => {
    const v = endingView('stopped', null, null, 8, false)!;
    expect(v.text).toBe(COPY['C-LIVE-4']);
    expect(v.action).toBe('retry');
    expect(v.failure).toBe(false);
  });

  it('CHAT-FAIL-20: an answer cut by a restart says so and offers Retry', () => {
    const v = endingView('interrupted', null, null, 8, false)!;
    expect(v.text).toBe(COPY['C-ERR-8']);
    expect(v.action).toBe('retry');
    expect(v.failure).toBe(true);
  });

  it('REQ-OPS-CD-53: a turn paused for an update says it goes on by itself', () => {
    const v = endingView('paused_update', null, null, 8, false)!;
    expect(v.text).toBe('Paused for an update, continues by itself');
    expect(v.action).toBeNull();
    expect(v.failure).toBe(false);
  });

  it('CHAT-STREAM-8: a length cut says so and offers Continue', () => {
    const v = endingView('length', null, null, 8, false)!;
    expect(v.text).toBe('Cut off at the length limit.');
    expect([v.action, v.actionLabel, v.failure]).toEqual(['continue', 'Continue', false]);
  });

  it('CHAT-STREAM-9: an answer lost to reasoning says the model ran out of room and offers Retry', () => {
    const v = endingView('empty_reasoning', null, null, 8, false)!;
    expect(v.text).toBe('The model ran out of room before answering.');
    expect([v.action, v.actionLabel]).toEqual(['retry', 'Retry']);
  });

  it('CHAT-STREAM-11: out of steps says how many tool steps ran and offers Keep going', () => {
    const v = endingView('max_steps', null, null, 16, false)!;
    expect(v.text).toBe('Stopped after 16 tool steps.');
    expect([v.action, v.actionLabel]).toEqual(['keep_going', 'Keep going']);
  });

  it('CHAT-FAIL-1: an answer at the time limit is an answer, not a failure, and offers Keep going', () => {
    const v = endingView('deadline', null, null, 8, false)!;
    expect(v.text).toBe('Stopped: the time for this answer ran out. Here is what was found.');
    expect([v.action, v.actionLabel, v.failure]).toEqual(['keep_going', 'Keep going', false]);
  });

  it('CHAT-FAIL-1: a turn stored as failed at the deadline by an earlier version still offers Retry', () => {
    const v = endingView('deadline', { code: 'turn_deadline', message: 'x' }, null, 8, false)!;
    expect([v.text, v.action, v.failure]).toEqual([COPY['C-ERR-5'], 'retry', true]);
  });

  it('CHAT-QUEUE-4: Retry is a button that emits', () => {
    const f = TestBed.createComponent(EndingLine);
    f.componentRef.setInput('ending', 'stopped');
    f.detectChanges();
    const spy = vi.fn();
    f.componentInstance.act.subscribe(spy);
    const b = f.nativeElement.querySelector('[data-ending-action]') as HTMLButtonElement;
    expect(b.textContent?.trim()).toBe('Retry');
    b.click();
    expect(spy).toHaveBeenCalledWith('retry');
  });

  it('CHAT-FAIL: real failures are a callout with a plain reason; admins see the fix', () => {
    const v = endingView(null, { code: 'model_offline', message: 'x' }, null, 8, true)!;
    expect(v.failure).toBe(true);
    expect(v.fix).toBeTruthy();
    expect(
      endingView(null, { code: 'model_offline', message: 'x' }, null, 8, false)!.fix,
    ).toBeNull();
    expect(endingView('length', null, null, 8, false)!.action).toBe('continue');
    expect(endingView('max_steps', null, null, 8, false)!.action).toBe('keep_going');
    expect(endingView(null, null, null, 8, false)).toBeNull();
  });

  it('C-LIVE-5: an offline model in front of you counts down, retries, and Esc cancels', () => {
    vi.useFakeTimers();
    try {
      const f = TestBed.createComponent(EndingLine);
      f.componentRef.setInput('error', {
        code: 'model_offline',
        message: 'x',
        retryAfterMs: 3000,
      });
      f.componentRef.setInput('autoRetry', true);
      f.detectChanges();
      const spy = vi.fn();
      f.componentInstance.act.subscribe(spy);
      const el = f.nativeElement as HTMLElement;
      expect(el.querySelector('.text')!.textContent!.trim()).toBe(COPY['C-LIVE-5'](3));
      vi.advanceTimersByTime(3000);
      f.detectChanges();
      expect(spy).toHaveBeenCalledWith('retry');
      expect(el.querySelector('.text')!.textContent!.trim()).toBe(COPY['C-ERR-1']);

      const g = TestBed.createComponent(EndingLine);
      g.componentRef.setInput('error', { code: 'model_offline', message: 'x', retryAfterMs: 5000 });
      g.componentRef.setInput('autoRetry', true);
      g.detectChanges();
      const spy2 = vi.fn();
      g.componentInstance.act.subscribe(spy2);
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
      vi.advanceTimersByTime(6000);
      g.detectChanges();
      expect(spy2).not.toHaveBeenCalled();
      expect(g.nativeElement.querySelector('[data-ending-action]')).not.toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it('CHAT-FAIL-22: the GPU busy with another program counts down and retries once, in front of you only', () => {
    vi.useFakeTimers();
    try {
      const f = TestBed.createComponent(EndingLine);
      f.componentRef.setInput('error', { code: 'gpu_busy', message: 'x', retryAfterMs: 2000 });
      f.componentRef.setInput('autoRetry', true);
      f.detectChanges();
      const spy = vi.fn();
      f.componentInstance.act.subscribe(spy);
      const el = f.nativeElement as HTMLElement;
      expect(el.querySelector('.text')!.textContent!.trim()).toBe(COPY['C-ERR-6'](2));
      expect(el.querySelector('[data-ending-action]')?.textContent?.trim()).toBe('Retry');
      vi.advanceTimersByTime(2000);
      f.detectChanges();
      expect(spy).toHaveBeenCalledWith('retry');
      expect(el.querySelector('.text')!.textContent!.trim()).toBe(COPY['C-ERR-6-plain']);
    } finally {
      vi.useRealTimers();
    }
  });

  it('CHAT-FAIL-22: without a retry time (a retry that failed again, or a reload) nothing retries by itself', () => {
    const view = endingView(null, { code: 'gpu_busy', message: 'x' }, null, 8, false)!;
    expect(view.text).toBe(COPY['C-ERR-6-plain']);
    expect(view.action).toBe('retry');
    expect(view.retryAfterMs).toBeUndefined();
    const f = TestBed.createComponent(EndingLine);
    f.componentRef.setInput('error', { code: 'gpu_busy', message: 'x', retryAfterMs: 2000 });
    f.detectChanges(); // loaded from history: autoRetry off
    expect(f.nativeElement.querySelector('.text').textContent.trim()).toBe(COPY['C-ERR-6-plain']);
  });

  it('C-LIVE-5: a failed answer loaded from history never retries by itself', () => {
    const f = TestBed.createComponent(EndingLine);
    f.componentRef.setInput('error', { code: 'model_offline', message: 'x', retryAfterMs: 3000 });
    f.detectChanges();
    expect(f.nativeElement.querySelector('.text').textContent.trim()).toBe(COPY['C-ERR-1']);
  });
});
