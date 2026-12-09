import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { ChatSession } from './chat-session';
import { type ChatState, initialState } from './chat-state';
import { COPY } from './copy';
import { LiveClock } from './live-clock';
import { SLOW_FIRST_TOKEN_MS, type StatusInput, StatusLine, statusLine } from './status-line';

const T = 1_765_000_000_000;

function s(partial: Partial<StatusInput>): StatusInput {
  return {
    status: null,
    running: true,
    sending: false,
    hasWork: false,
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
      s({ status: { phase: 'queued', startedAt: T } }),
      s({ status: { phase: 'loading_model', startedAt: T } }),
      s({ status: { phase: 'thinking', startedAt: T } }),
      s({ status: { phase: 'tool', startedAt: T, step: 2, maxSteps: 8, toolLabel: 'Get prices' } }),
      s({ status: { phase: 'writing', startedAt: T }, hasWork: true }),
      s({ status: { phase: 'checking_figures', startedAt: T }, hasWork: true }),
      s({ status: { phase: 'stopping', startedAt: T } }),
      s({ status: { phase: 'finishing_write', startedAt: T } }),
      s({ connection: 'reconnecting' }),
    ];
    for (const p of phases) expect(statusLine(p)?.text.length).toBeGreaterThan(0);
    expect(statusLine(s({ running: false, sending: false }))).toBeNull();
  });

  it('CHAT-STREAM: each server phase reads as its copy row', () => {
    const at = (phase: string, extra: Record<string, unknown> = {}) =>
      statusLine(s({ status: { phase, startedAt: T, ...extra } as StatusInput['status'] }))!.text;
    expect(at('queued')).toBe(COPY['C-STAT-13']);
    expect(at('queued', { ahead: 2 })).toBe(COPY['C-STAT-1'](2));
    expect(at('loading_model', { model: 'Gemma 4 12B' })).toBe(
      COPY['C-STAT-2-model']('Gemma 4 12B'),
    );
    expect(at('thinking')).toBe(COPY['C-STAT-3']);
    expect(at('writing')).toBe(COPY['C-STAT-5']);
    expect(at('stopping')).toBe(COPY['C-STAT-14']);
    expect(at('finishing_write')).toBe(COPY['C-STAT-15']);
    expect(at('idle_wait', { sinceMs: 12_000 })).toBe(COPY['C-STAT-9'](12));
  });

  it('CHAT-STREAM: a tool phase says the server label and the step', () => {
    const v = statusLine(
      s({
        status: {
          phase: 'tool',
          startedAt: T,
          step: 2,
          maxSteps: 8,
          label: 'Pulling prices for AAPL.US',
        },
      }),
    )!;
    expect(v.text).toBe(COPY['C-STAT-16']('Pulling prices for AAPL.US', 2, 8));
  });

  it('CHAT-STREAM: an unknown phase falls back to Thinking', () => {
    const v = statusLine(
      s({ status: { phase: 'summarizing', startedAt: T } as unknown as StatusInput['status'] }),
    )!;
    expect(v.text).toBe(COPY['C-STAT-3']);
  });

  it('F7: the slow first word shows only with no work yet, in loading or writing, after 10 s', () => {
    const late = T + SLOW_FIRST_TOKEN_MS + 1;
    const writing = { phase: 'writing', startedAt: T } as const;
    expect(statusLine(s({ status: writing, now: late }))!.text).toBe(COPY['C-STAT-6']);
    expect(statusLine(s({ status: writing, now: late, hasWork: true }))!.text).toBe(
      COPY['C-STAT-5'],
    );
    expect(statusLine(s({ status: writing, now: T + 5000 }))!.text).toBe(COPY['C-STAT-5']);
    expect(statusLine(s({ status: { phase: 'thinking', startedAt: T }, now: late }))!.text).toBe(
      COPY['C-STAT-3'],
    );
    expect(statusLine(s({ now: late }))!.text).toBe(COPY['C-STAT-start']);
  });

  it('CHAT-STREAM-6: a model load says Starting the model, never a stall', () => {
    const sw = { status: 'loading', estimate_seconds: 42, slow: false };
    const v = statusLine(
      s({
        status: { phase: 'loading_model', startedAt: T, switch: sw },
        now: T + SLOW_FIRST_TOKEN_MS * 9,
      }),
    )!;
    expect(v.text).toBe('Starting the model, usually about 42 s');
    expect(v.elapsedFrom).toBe(T);
    expect(v.tone).toBe('waiting');
    const slow = statusLine(
      s({ status: { phase: 'loading_model', startedAt: T, switch: { ...sw, slow: true } } }),
    )!;
    expect(slow.text).toContain('slower than usual');
    const warm = statusLine(
      s({ status: { phase: 'loading_model', startedAt: T, switch: { status: 'warming' } } }),
    )!;
    expect(warm.text).toBe(COPY['C-STAT-warming']);
  });

  it('CHAT-STREAM-6: a load the status check reports shows before any turn event', () => {
    const v = statusLine(s({ status: null, modelLoadingSince: T - 5000, now: T + 20_000 }))!;
    expect(v.text).toBe(COPY['C-STAT-loading'](null, false));
  });

  it('CHAT-QUEUE-4: after Stop the line says Stopping', () => {
    const v = statusLine(s({ stopping: true, status: { phase: 'writing', startedAt: T } }))!;
    expect(v.text).toBe(COPY['C-STAT-14']);
  });

  it('CHAT-CONV-3: a failed stop says so', () => {
    expect(statusLine(s({ stopError: COPY['C-STOP-failed'] }))!.text).toBe(COPY['C-STOP-failed']);
  });

  it('P49: a quiet stream keeps its phase, adds Checking the server and stalls the mark', () => {
    const v = statusLine(s({ status: { phase: 'thinking', startedAt: T }, quiet: true }))!;
    expect(v.text).toBe(`${COPY['C-STAT-3']} · ${COPY['C-LIVE-3']}`);
    expect(v.tone).toBe('stalled');
    expect(statusLine(s({ status: { phase: 'idle_wait', startedAt: T } }))!.tone).toBe('stalled');
  });

  it('CHAT-STREAM: tokens show from the first usage event, with ~ while estimated', () => {
    expect(statusLine(s({}))!.tokens).toBeNull();
    expect(statusLine(s({ usage: { completionTokens: 1300, estimated: true } }))!.tokens).toBe(
      '~1.3k tokens',
    );
    expect(statusLine(s({ usage: { completionTokens: 1300, estimated: false } }))!.tokens).toBe(
      '1.3k tokens',
    );
  });
});

describe('StatusLine', () => {
  function mount(state: Partial<ChatState>) {
    const st = signal<ChatState>({ ...initialState('cnv_1'), ...state });
    const session = {
      state: st,
      connection: signal('open'),
      stopping: signal(false),
      stopError: signal<string | null>(null),
      quiet: signal(false),
      lastDeltaAt: signal(0),
    };
    TestBed.configureTestingModule({
      providers: [{ provide: ChatSession, useValue: session }],
    });
    const clock = TestBed.inject(LiveClock);
    const f = TestBed.createComponent(StatusLine);
    f.detectChanges();
    return { f, clock, session, el: f.nativeElement as HTMLElement };
  }

  const run = { runId: 'trn_1', kind: 'message', startedAt: T, userMessageId: 1, answerKey: 'r:1' };

  it('CHAT-A11Y-15: the timer and tokens sit outside every live region and the words do not tick', () => {
    const { f, clock, el } = mount({ run, status: { phase: 'thinking', startedAt: T } });
    clock.second.set(T + 3000);
    f.detectChanges();
    const timer = el.querySelector('.fig')!;
    expect(timer.textContent).toBe('3.0 s');
    expect(timer.getAttribute('aria-hidden')).toBe('true');
    expect(el.querySelector('[aria-live], [role="status"]')).toBeNull();
    const words = el.querySelector('.text')!.textContent;
    clock.second.set(T + 64_000);
    f.detectChanges();
    expect(el.querySelector('.text')!.textContent).toBe(words);
    expect(timer.textContent).toBe('1 m 4 s');
  });

  it('F10: the line has no Stop button, only the Esc hint', () => {
    const { el } = mount({ run, status: { phase: 'writing', startedAt: T } });
    expect(el.querySelector('button')).toBeNull();
    expect(el.querySelector('.hint')!.textContent).toBe(COPY['C-LIVE-1']);
  });

  it('spec 4.3: the mark pulses only while deltas flow and goes still when quiet', () => {
    const { f, clock, session, el } = mount({ run, status: { phase: 'writing', startedAt: T } });
    // One second into the run: not yet the slow first-token note.
    clock.second.set(T + 1000);
    f.detectChanges();
    expect(el.querySelector('.line')!.getAttribute('data-tone')).toBe('waiting');
    session.lastDeltaAt.set(Date.now());
    f.detectChanges();
    expect(el.querySelector('.line')!.getAttribute('data-tone')).toBe('active');
    session.quiet.set(true);
    f.detectChanges();
    expect(el.querySelector('.line')!.getAttribute('data-tone')).toBe('stalled');
  });
});
