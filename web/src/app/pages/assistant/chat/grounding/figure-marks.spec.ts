import type { Figure, Grounding } from '../../../../api/assistant-events';
import { COPY } from '../copy';
import {
  GROUNDING_WAIT_MS,
  clearMarks,
  figureLabel,
  groundingNote,
  markFigures,
  marksOf,
  openingLines,
} from './figure-marks';
import { answerInfo } from './answer-info';

function root(html: string): HTMLElement {
  const d = document.createElement('div');
  d.innerHTML = html;
  return d;
}

const verified: Figure = {
  text: '189.50',
  occurrence: 0,
  status: 'verified',
  source: {
    toolCallId: 't1',
    tool: 'get_prices',
    key: 'AAPL.US',
    asOf: Date.UTC(2026, 11, 5, 21, 0),
  },
};

function g(partial: Partial<Grounding> = {}): Grounding {
  return {
    messageId: 1,
    state: 'checked',
    figures: [],
    claims: [],
    memoryClaims: [],
    asOf: null,
    stale: null,
    notChecked: [],
    mostlyUnverified: false,
    ...partial,
  };
}

describe('figure marks', () => {
  it('CHAT-GRND-1: a matched figure gets a source marker button naming tool, key and as-of', () => {
    const r = root('<p>AAPL closed at 189.50 today.</p>');
    expect(markFigures(r, [verified], 'Europe/Berlin')).toBe(1);
    const b = r.querySelector('button.fig-src') as HTMLButtonElement;
    expect(b).toBeTruthy();
    expect(b.getAttribute('aria-label')).toContain('get_prices');
    expect(b.getAttribute('aria-label')).toContain('AAPL.US');
    expect(b.getAttribute('aria-label')).toContain('5 Dec');
  });

  it('CHAT-GRND-2: an unmatched figure is marked Unverified inline', () => {
    const r = root('<p>Up 12% this year, 12% last.</p>');
    markFigures(r, [{ text: '12%', occurrence: 1, status: 'unverified' }], 'Europe/Berlin');
    const marks = r.querySelectorAll('.fig-unverified');
    expect(marks.length).toBe(1);
    expect(marks[0].textContent).toContain(COPY['C-GRND-4-name']);
    expect(r.querySelector('p')!.textContent!.indexOf('Unverified')).toBeGreaterThan(
      r.querySelector('p')!.textContent!.indexOf('12%'),
    );
  });

  it('CHAT-A11Y-14: marks use text and shape, are buttons, and never touch code', () => {
    const r = root('<p>189.50</p><pre><code>189.50</code></pre>');
    markFigures(
      r,
      [verified, { text: '189.50', occurrence: 1, status: 'unverified' }],
      'Europe/Berlin',
    );
    expect(r.querySelector('pre')!.innerHTML).toBe('<code>189.50</code>');
    expect(r.querySelector('.fig-src')!.tagName).toBe('BUTTON');
    expect(figureLabel({ text: 'x', occurrence: 0, status: 'mixed_modes' }, 'Europe/Berlin')).toBe(
      COPY['C-GRND-11'],
    );
  });

  it('CHAT-GRND-1: marking twice is idempotent and clearMarks restores the text', () => {
    const r = root('<p>AAPL closed at 189.50 today.</p>');
    markFigures(r, [verified], 'Europe/Berlin');
    markFigures(r, [verified], 'Europe/Berlin');
    expect(r.querySelectorAll('.fig-src').length).toBe(1);
    clearMarks(r);
    expect(r.innerHTML).toBe('<p>AAPL closed at 189.50 today.</p>');
  });

  it('CHAT-STREAM-15: Checking figures until grounding arrives, then Unverified after 2 s', () => {
    expect(groundingNote(null, 1000, 1500)).toBe(COPY['C-GRND-1']);
    expect(groundingNote(null, 1000, 1000 + GROUNDING_WAIT_MS)).toBe(COPY['C-GRND-2']);
    expect(groundingNote(g({ state: 'timed_out' }), 1000, 1200)).toBe(COPY['C-GRND-2']);
    expect(groundingNote(g(), 1000, 9000)).toBeNull();
    expect(groundingNote(null, null, 9000)).toBeNull();
  });

  it('CHAT-GRND-1: figures inside generated text are DOM nodes, so model text never becomes HTML', () => {
    const r = root('<p>&lt;img src=x onerror=alert(1)&gt; 5</p>');
    markFigures(
      r,
      [{ text: '<img src=x onerror=alert(1)>', occurrence: 0, status: 'unverified' }],
      'Europe/Berlin',
    );
    expect(r.querySelector('img')).toBeNull();
  });

  it('CHAT-GRND-10: dates from model memory are marked inline like figures', () => {
    const r = root('<p>The split was on 3 March 2021.</p>');
    const marks = marksOf(g({ memoryClaims: [{ text: '3 March 2021', occurrence: 0 }] }));
    expect(markFigures(r, marks, 'Europe/Berlin')).toBe(1);
    const mark = r.querySelector('.fig-memory')!;
    expect(mark.textContent).toContain(COPY['C-GRND-14']);
  });

  it('CHAT-GRND-5: stale prices and an old broker sync open the answer', () => {
    const now = Date.UTC(2026, 11, 15, 15, 0);
    expect(
      openingLines(g({ stale: { kind: 'prices', day: '2026-12-10', sessions: 2 } }), 'UTC', now),
    ).toEqual([COPY['C-GRND-6']('10 Dec', 2)]);
    const sync = openingLines(
      g({ stale: { kind: 'broker_sync', at: Date.UTC(2026, 11, 13, 9, 0) } }),
      'UTC',
      now,
    );
    expect(sync.length).toBe(1);
    expect(sync[0]).toContain('13 Dec');
    expect(openingLines(g(), 'UTC', now)).toEqual([]);
    expect(openingLines(null, 'UTC', now)).toEqual([]);
  });

  it('CHAT-GRND-9: a past-day answer opens with as known on', () => {
    expect(openingLines(g({ asKnownOn: '2025-06-30' }), 'UTC', 0)).toEqual([
      COPY['C-GRND-16']('30 Jun'),
    ]);
  });

  it('CHAT-GRND-4: the info lists the oldest and newest data times in the person zone', () => {
    const view = answerInfo(
      g({ asOf: { oldest: Date.UTC(2026, 11, 10, 21, 0), newest: Date.UTC(2026, 11, 14, 21, 0) } }),
      null,
      'Europe/Berlin',
    );
    expect(view.lines[0]).toBe(COPY['C-GRND-10']('10 Dec, 22:00', '14 Dec, 22:00'));
  });
});
