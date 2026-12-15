import { TestBed } from '@angular/core/testing';

import { ANNOUNCE_GAP_MS, ANNOUNCER, SimpleAnnouncer } from '../contracts';
import { Announcer, announcementFor } from './announcer';
import { initialState, reduce } from './chat-state';
import { COPY } from './copy';
import { answerScript, ev, interleavedScript, resetSeq } from './testing';

describe('announcer', () => {
  beforeEach(() => resetSeq());

  it('CHAT-A11Y-5: announces state changes only, never streamed tokens', () => {
    let s = initialState('cnv_1');
    const said: string[] = [];
    for (const e of answerScript('trn_1', 1, 2, ['Hello ', 'world', '!'])) {
      const before = s;
      s = reduce(s, e);
      const text = announcementFor(e, before, s);
      if (text) said.push(text);
    }
    expect(said).toEqual([COPY['C-A11Y-1'], COPY['C-A11Y-3']]);
    expect(said.join(' ')).not.toContain('Hello');
  });

  it('CHAT-A11Y: the live moments of spec 4.10 are each said once, never the stream or counts', () => {
    let s = initialState('cnv_1');
    const said: string[] = [];
    const events = interleavedScript();
    const plan = (active: number) =>
      ev({
        type: 'CUSTOM',
        name: 'stonks.plan',
        seq: 0,
        runId: 'trn_1',
        value: {
          runId: 'trn_1',
          items: [
            { id: 'a', text: 'Read prices', status: active === 0 ? 'active' : 'done' },
            { id: 'b', text: 'Compare', status: active === 1 ? 'active' : 'pending' },
          ],
        },
      } as never);
    const script = [
      events[0],
      plan(0),
      plan(0),
      ...events.slice(1, 12),
      plan(1),
      ...events.slice(12),
    ];
    for (const e of script) {
      const before = s;
      s = reduce(s, e);
      const text = announcementFor(e, before, s);
      if (text) said.push(text);
    }
    expect(said).toEqual([
      COPY['C-A11Y-1'],
      COPY['C-A11Y-plan'](1, 2, 'Read prices'),
      COPY['C-A11Y-thinking'],
      COPY['C-THINK-2']('1.2 s'),
      'Prices',
      COPY['C-A11Y-plan'](2, 2, 'Compare'),
      COPY['C-THINK-2']('0.8 s'),
      COPY['C-A11Y-3'],
    ]);
    expect(said.join(' ')).not.toContain('Need prices');
    expect(said.join(' ')).not.toContain('tokens');
  });

  it('CHAT-A11Y-5: a failed tool is announced once with its label', () => {
    let s = initialState('cnv_1');
    const meta = {
      toolCallId: 'k',
      tool: 'get_prices',
      label: 'Prices',
      badge: 'reads' as const,
      status: 'failed' as const,
    };
    const e1 = ev({ type: 'CUSTOM', name: 'stonks.tool_meta', value: meta });
    const first = announcementFor(e1, s, (s = reduce(s, e1)));
    const e2 = ev({ type: 'CUSTOM', name: 'stonks.tool_meta', value: meta });
    const second = announcementFor(e2, s, reduce(s, e2));
    expect(first).toBe('Tool failed: Prices');
    expect(second).toBeNull();
  });

  it('CHAT-A11Y-5: a stop, a failure and a waiting confirm each have their sentence', () => {
    const s = initialState('cnv_1');
    expect(
      announcementFor(
        ev({
          type: 'RUN_FINISHED',
          threadId: 'c',
          runId: 'r',
          outcome: 'success',
          result: { ending: 'stopped', assistantMessageId: 1 },
        }),
        s,
        s,
      ),
    ).toBe(COPY['C-A11Y-7']);
    expect(
      announcementFor(
        ev({
          type: 'RUN_ERROR',
          message: 'Cannot reach the model.',
          code: 'model_offline',
          partialKept: false,
        }),
        s,
        s,
      ),
    ).toBe('Answer failed: Cannot reach the model.');
    expect(
      announcementFor(
        ev({
          type: 'RUN_FINISHED',
          threadId: 'c',
          runId: 'r',
          outcome: 'interrupt',
          interrupts: [
            {
              id: 'i',
              reason: 'confirm',
              toolCallId: 't',
              expiresAt: 0,
              payload: { kind: 'generic', tool: 'x', label: 'x', verb: 'x', lines: [] },
            },
          ],
          result: { ending: 'awaiting_confirm', assistantMessageId: null },
        }),
        s,
        s,
      ),
    ).toBe(COPY['C-A11Y-10']);
  });

  it('CHAT-A11Y-1: renders one visually hidden role="status" region', async () => {
    const fixture = TestBed.createComponent(Announcer);
    TestBed.inject(ANNOUNCER).announce('Answer ready');
    await new Promise((r) => setTimeout(r, ANNOUNCE_GAP_MS + 20));
    fixture.detectChanges();
    const regions = (fixture.nativeElement as HTMLElement).querySelectorAll('[role="status"]');
    expect(regions.length).toBe(1);
    expect(regions[0].classList).toContain('visually-hidden');
    expect(regions[0].textContent?.trim()).toBe('Answer ready');
  });

  it('CHAT-A11Y-5: two announcements in one batch are both spoken, in order, never merged', async () => {
    const a = new SimpleAnnouncer();
    const seen: string[] = [];
    a.announce('Tool failed: Prices');
    a.announce('Answer ready');
    for (let i = 0; i < 8; i++) {
      await new Promise((r) => setTimeout(r, ANNOUNCE_GAP_MS / 2));
      const m = a.message();
      if (m && seen.at(-1) !== m) seen.push(m);
    }
    expect(seen).toEqual(['Tool failed: Prices', 'Answer ready']);
  });

  it('CHAT-A11Y-5: the same sentence twice is read twice (the region empties between)', async () => {
    const a = new SimpleAnnouncer();
    const values: string[] = [];
    a.announce('Copied');
    a.announce('Copied');
    for (let i = 0; i < 10; i++) {
      await new Promise((r) => setTimeout(r, ANNOUNCE_GAP_MS / 3));
      values.push(a.message());
    }
    const spoken = values.filter((v, i) => v && values[i - 1] !== v).length;
    expect(spoken).toBe(2);
  });

  it('CHAT-STATE-7: a draft, an alert or a run started is announced with its confirmation line', () => {
    let s = initialState('cnv_1');
    const said: string[] = [];
    const script = answerScript('trn_1', 1, 2, ['Done.']);
    const outcome = (changes: { summary: string; link?: string }[], suggestedOrders: number) =>
      ev({
        type: 'CUSTOM',
        name: 'stonks.outcome',
        runId: 'trn_1',
        value: {
          runId: 'trn_1',
          changes: changes.map((c, i) => ({ ...c, toolCallId: `c${i}`, undo: false })),
          suggestedOrders,
          ordersPlaced: 0,
        },
      } as never);
    const finish = script[script.length - 1];
    const events = [
      ...script.slice(0, -1),
      outcome([{ summary: 'Created price alert for AAPL.US', link: '/alerts' }], 0),
      finish,
    ];
    for (const e of events) {
      const before = s;
      s = reduce(s, e);
      const text = announcementFor(e, before, s);
      if (text) said.push(text);
    }
    expect(said).toContain(COPY['C-OUT-2'](1, 'Created price alert for AAPL.US'));
    expect(said[said.length - 1]).toBe(COPY['C-A11Y-3']);

    // A suggested order is said too; a turn that changed nothing says nothing extra.
    const before = s;
    const drafted = reduce(s, outcome([], 1));
    expect(announcementFor(outcome([], 1), before, drafted)).toBe(COPY['C-OUT-3'](1));
    const none = reduce(s, outcome([], 0));
    expect(announcementFor(outcome([], 0), s, none)).toBeNull();
  });
});
