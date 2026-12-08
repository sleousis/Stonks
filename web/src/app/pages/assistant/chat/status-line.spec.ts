import { TestBed } from '@angular/core/testing';

import { ANNOUNCER } from '../contracts';

import { COPY } from './copy';
import { SLOW_FIRST_TOKEN_MS, type StatusInput, StatusLine, statusLine } from './status-line';

const T = 1_765_000_000_000;

function s(partial: Partial<StatusInput>): StatusInput {
  return {
    status: null,
    running: true,
    sending: false,
    hasText: false,
    connection: 'open',
    maxSteps: 8,
    runStartedAt: T,
    now: T + 1000,
    ...partial,
  };
}

describe('statusLine', () => {
  it('CHAT-STREAM-4: from send to the final event the line always has words', () => {
    const phases: StatusInput[] = [
      s({ running: false, sending: true, runStartedAt: null }),
      s({}),
      s({ status: { phase: 'queued', startedAt: T, ahead: 1 } }),
      s({ status: { phase: 'loading_model', startedAt: T } }),
      s({ status: { phase: 'thinking', startedAt: T } }),
      s({ status: { phase: 'tool', startedAt: T, step: 2, maxSteps: 8, toolLabel: 'Get prices' } }),
      s({ status: { phase: 'writing', startedAt: T }, hasText: true }),
      s({ status: { phase: 'checking_figures', startedAt: T }, hasText: true }),
      s({ connection: 'reconnecting' }),
    ] as StatusInput[];
    for (const p of phases) expect(statusLine(p)?.text.length).toBeGreaterThan(0);
    expect(statusLine(s({ running: false, sending: false }))).toBeNull();
  });

  it('CHAT-FAIL-3: a slow first token shows an elapsed timer and Cancel', () => {
    const v = statusLine(s({ now: T + SLOW_FIRST_TOKEN_MS + 1 }))!;
    expect(v.text).toBe(COPY['C-STAT-6']);
    expect(v.action).toBe('cancel');
    expect(v.elapsedFrom).toBe(T);
    expect(statusLine(s({ now: T + SLOW_FIRST_TOKEN_MS + 1, hasText: true }))!.action).toBe('stop');
  });

  it('CHAT-STREAM-6: a model load says Starting the model with its timer, never a stall', () => {
    const sw = { status: 'loading', estimate_seconds: 42, slow: false };
    const v = statusLine(
      s({
        status: { phase: 'loading_model', startedAt: T, switch: sw },
        now: T + SLOW_FIRST_TOKEN_MS * 9,
      }),
    )!;
    expect(v.text).toBe('Starting the model, usually about 42 s');
    expect(v.elapsedFrom).toBe(T);
    expect(v.action).toBe('stop');
    const slow = statusLine(
      s({ status: { phase: 'loading_model', startedAt: T, switch: { ...sw, slow: true } } }),
    )!;
    expect(slow.text).toBe(COPY['C-STAT-loading'](42, true));
    expect(slow.text).toContain('slower than usual');
    const warm = statusLine(
      s({ status: { phase: 'loading_model', startedAt: T, switch: { status: 'warming' } } }),
    )!;
    expect(warm.text).toBe(COPY['C-STAT-warming']);
    expect(warm.phase).not.toBe(v.phase);
  });

  it('CHAT-STREAM-6: a load the status check reports shows before any turn event', () => {
    const v = statusLine(s({ status: null, modelLoadingSince: T - 5000, now: T + 20_000 }))!;
    expect(v.text).toBe(COPY['C-STAT-loading'](null, false));
    expect(v.elapsedFrom).toBe(T - 5000);
    expect(v.action).toBe('stop');
  });

  it('CHAT-STREAM-4: a started turn with no event yet says it is starting, with Stop', () => {
    const v = statusLine(s({ status: null }))!;
    expect(v.text).toBe(COPY['C-STAT-start']);
    expect(v.action).toBe('stop');
  });

  it('CHAT-A11Y-15: the timer sits outside every live region and the words do not tick', () => {
    const f = TestBed.createComponent(StatusLine);
    f.componentRef.setInput('state', s({ now: T + 3000 }));
    f.detectChanges();
    const el = f.nativeElement as HTMLElement;
    const timer = el.querySelector('.timer')!;
    expect(timer.textContent).toBe('3 s');
    expect(timer.getAttribute('aria-hidden')).toBe('true');
    expect(el.querySelector('[aria-live], [role="status"]')).toBeNull();
    const words = el.querySelector('.text')!.textContent;
    f.componentRef.setInput('state', s({ now: T + 4000 }));
    f.detectChanges();
    expect(el.querySelector('.text')!.textContent).toBe(words);
    expect(timer.textContent).toBe('4 s');
  });

  it('CHAT-TOOL-2: Stop on the status line emits stop', () => {
    const f = TestBed.createComponent(StatusLine);
    f.componentRef.setInput('state', s({}));
    f.detectChanges();
    const spy = vi.fn();
    f.componentInstance.stop.subscribe(spy);
    (f.nativeElement.querySelector('.act') as HTMLButtonElement).click();
    expect(spy).toHaveBeenCalled();
  });

  it('CHAT-QUEUE-4: after Stop the line says Stopping and ignores more presses', () => {
    const v = statusLine(s({ stopping: true, status: { phase: 'writing', startedAt: T } }))!;
    expect(v.text).toBe(COPY['C-STOP-stopping-short']);
    expect(v.action).toBeNull();
  });

  it('CHAT-CONV-3: a failed stop says so with Stop active again', () => {
    const v = statusLine(s({ stopError: COPY['C-STOP-failed'] }))!;
    expect(v.text).toBe(COPY['C-STOP-failed']);
    expect(v.action).toBe('stop');
  });

  it('CHAT-A11Y-15: each phase is announced once when it starts, never the timer', () => {
    const said: string[] = [];
    TestBed.configureTestingModule({
      providers: [{ provide: ANNOUNCER, useValue: { announce: (t: string) => said.push(t) } }],
    });
    const f = TestBed.createComponent(StatusLine);
    f.componentRef.setInput('state', s({ status: { phase: 'thinking', startedAt: T } }));
    f.detectChanges();
    f.componentRef.setInput(
      'state',
      s({ status: { phase: 'thinking', startedAt: T }, now: T + 5000 }),
    );
    f.detectChanges();
    f.componentRef.setInput(
      'state',
      s({ status: { phase: 'writing', startedAt: T }, hasText: true }),
    );
    f.detectChanges();
    expect(said).toEqual([COPY['C-STAT-3'], COPY['C-STAT-5']]);
  });

  it('CHAT-A11Y-4: Cancel on the status line is named for what it cancels', () => {
    const f = TestBed.createComponent(StatusLine);
    f.componentRef.setInput('state', s({ status: { phase: 'queued', startedAt: T, ahead: 1 } }));
    f.detectChanges();
    expect((f.nativeElement.querySelector('.act') as HTMLElement).getAttribute('aria-label')).toBe(
      'Cancel the answer',
    );
  });
});
