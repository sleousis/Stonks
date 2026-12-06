import { TestBed } from '@angular/core/testing';

import { ANNOUNCER } from '../contracts';
import { Announcer, announcementFor } from './announcer';
import { initialState, reduce } from './chat-state';
import { COPY } from './copy';
import { answerScript, ev, resetSeq } from './testing';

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
    await Promise.resolve();
    fixture.detectChanges();
    const regions = (fixture.nativeElement as HTMLElement).querySelectorAll('[role="status"]');
    expect(regions.length).toBe(1);
    expect(regions[0].classList).toContain('visually-hidden');
    expect(regions[0].textContent?.trim()).toBe('Answer ready');
  });
});
