import type { Figure, Grounding } from '../../../../api/assistant-events';
import { activeFormat, browserFormat } from '../../../../core/format/format';
import { COPY } from '../copy';
import {
  FIGURE_STYLES,
  GROUNDING_WAIT_MS,
  clearMarks,
  figureLabel,
  groundingNote,
  markFigures,
  marksOf,
  notCheckedLine,
  openingLines,
  quietLines,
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
  beforeEach(() =>
    activeFormat.set({ locale: 'en-GB', timeZone: 'Europe/Berlin', dateStyle: 'iso' }),
  );
  afterEach(() => activeFormat.set(browserFormat()));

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
    const flag = marks[0].querySelector('button.fig-flag')!;
    expect(flag.getAttribute('aria-label')).toBe(COPY['C-GRND-4-name']);
    // The mark is the second 12%, and the flag follows the figure.
    expect(marks[0].textContent).toBe('12%?');
    expect(r.querySelector('p')!.textContent).toBe('Up 12% this year, 12%? last.');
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
    // A text glyph as well as colour, and a name that says what the mark means.
    const u = root('<p>Up 12%</p>');
    markFigures(u, [{ text: '12%', occurrence: 0, status: 'unverified' }], 'Europe/Berlin');
    const flag = u.querySelector('.fig-unverified button') as HTMLButtonElement;
    expect(flag.textContent).toBe('?');
    expect(flag.getAttribute('aria-label')).toBe(COPY['C-GRND-4-name']);
    expect(r.querySelector('.fig-src')!.getAttribute('aria-label')).toMatch(
      /^Source: get_prices, AAPL\.US, as of 5 Dec, 22:00$/,
    );
    // A tap shows the words as text, so touch needs no hover.
    expect(flag.getAttribute('aria-expanded')).toBe('false');
    flag.click();
    expect(flag.getAttribute('aria-expanded')).toBe('true');
    expect(u.querySelector('.fig-note')!.textContent).toContain(COPY['C-GRND-4-name']);
    flag.click();
    expect(u.querySelector('.fig-note')).toBeNull();
    const src = r.querySelector('.fig-src') as HTMLButtonElement;
    src.click();
    expect(src.nextElementSibling?.classList).toContain('fig-note');
    clearMarks(r);
    expect(r.innerHTML).toBe('<p>189.50</p><pre><code>189.50</code></pre>');
    expect(figureLabel({ text: 'x', occurrence: 0, status: 'mixed_modes' }, 'Europe/Berlin')).toBe(
      COPY['C-GRND-11'],
    );
  });

  it('CHAT-A11Y-14: with a source handler, a mark with no source still shows its words on tap', () => {
    const r = root('<p>189.50 and 12%</p>');
    const opened: string[] = [];
    markFigures(
      r,
      [verified, { text: '12%', occurrence: 0, status: 'unverified' }],
      'Europe/Berlin',
      (f) => opened.push(f.source!.toolCallId!),
    );
    const src = r.querySelector('.fig-src') as HTMLButtonElement;
    // The source marker shows its words, and "Show data" in them opens the tool card.
    src.click();
    expect(opened).toEqual([]);
    (r.querySelector('.fig-note button') as HTMLButtonElement).click();
    expect(opened).toEqual(['t1']);
    src.click();
    expect(r.querySelector('.fig-note')).toBeNull();
    const flag = r.querySelector('.fig-flag') as HTMLButtonElement;
    expect(flag.getAttribute('aria-expanded')).toBe('false');
    flag.click();
    expect(flag.getAttribute('aria-expanded')).toBe('true');
    expect(r.querySelector('.fig-note')!.textContent).toContain(COPY['C-GRND-4-name']);
    expect(opened).toEqual(['t1']);
  });

  it('CHAT-A11Y-17: a data problem is underlined in another shape than an unverified figure, not only another colour', () => {
    const rule = (cls: string) =>
      FIGURE_STYLES.split('}')
        .filter((r) => r.includes(`.fig-${cls}`) && /text-decoration(-style)?:/.test(r))
        .join('}');
    expect(rule('unverified')).toMatch(/dotted/);
    expect(rule('data_quality')).toMatch(/text-decoration-style:\s*wavy/);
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
    // the words are the flag's name and show as text on a tap (CHAT-A11Y-14)
    expect(mark.querySelector('button.fig-flag')!.getAttribute('aria-label')).toContain(
      COPY['C-GRND-14'],
    );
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

  it('CHAT-TOOL-17: an answer opens with one line naming what could not be checked', () => {
    const one = g({ notChecked: [{ what: 'Read prices', reason: 'timed out' }] });
    expect(openingLines(one, 'UTC', 0)).toEqual(['Not checked: Read prices, timed out.']);
    const two = g({
      notChecked: [
        { what: 'Read prices', reason: 'timed out' },
        { what: 'Stop trading', reason: 'declined' },
      ],
    });
    const lines = openingLines(two, 'UTC', 0);
    expect(lines[0]).toBe('Not checked: Read prices (timed out), Stop trading (declined).');
    expect(lines.length).toBe(1);
    expect(notCheckedLine(g())).toBeNull();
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

  it('CHAT-GRND-15: a figure not from Stonks data offers Compute it', () => {
    const r = root('<p>Its return was 12.4% this year.</p>');
    const f: Figure = {
      text: '12.4%',
      occurrence: 0,
      status: 'not_from_stonks',
      computable: { kind: 'return', args: { figure: '12.4%' } },
    };
    const asked: Figure[] = [];
    markFigures(r, [f], 'UTC', undefined, { onCompute: (x) => asked.push(x) });
    expect(
      r.querySelector('.fig-not_from_stonks button.fig-flag')!.getAttribute('aria-label'),
    ).toContain(COPY['C-GRND-9']);
    const b = r.querySelector<HTMLButtonElement>('button.fig-act')!;
    expect(b.textContent).toBe(COPY['C-GRND-17']);
    b.click();
    expect(asked).toEqual([f]);
    clearMarks(r);
    expect(r.innerHTML).toBe('<p>Its return was 12.4% this year.</p>');
  });

  it('CHAT-GRND-15: no Compute it without a handler or a computable kind', () => {
    const r = root('<p>Worth 9.5 now.</p>');
    markFigures(r, [{ text: '9.5', occurrence: 0, status: 'not_from_stonks' }], 'UTC', undefined, {
      onCompute: () => undefined,
    });
    expect(r.querySelector('button.fig-act')).toBeNull();
  });

  it('CHAT-GRND-17: a data quality mark names the reason and links to it', () => {
    const r = root('<p>ACME closed at 41.25.</p>');
    const opened: string[] = [];
    markFigures(
      r,
      [
        {
          text: '41.25',
          occurrence: 0,
          status: 'data_quality',
          reason: 'ACME.US has bars set aside (price spike)',
          link: '/data?aside=ACME.US',
        },
      ],
      'UTC',
      undefined,
      { onLink: (l) => opened.push(l) },
    );
    expect(
      r.querySelector('.fig-data_quality button.fig-flag')!.getAttribute('aria-label'),
    ).toContain('price spike');
    r.querySelector<HTMLButtonElement>('button.fig-act')!.click();
    expect(opened).toEqual(['/data?aside=ACME.US']);
  });

  it('CHAT-GRND-16: mostly unchecked numbers open the answer, not its footer', () => {
    expect(openingLines(g({ mostlyUnverified: true }), 'UTC', 0)).toEqual([COPY['C-GRND-7']]);
    expect(COPY['C-GRND-7']).toBe('Most numbers here are not checked against Stonks data.');
    expect(groundingNote(g({ mostlyUnverified: true }), 1000, 9000)).toBeNull();
    expect(openingLines(g({ mostlyUnverified: true, state: 'timed_out' }), 'UTC', 0)).toEqual([]);
  });

  it('CHAT-GRND-19: a test before the cutoff opens the answer, one after it is stated under it', () => {
    const note = { tool: 'Start a backtest', start: '2020-01-01', end: null, cutoff: '2025-01-31' };
    const before = g({ cutoff: [{ ...note, after: false }] });
    expect(openingLines(before, 'UTC', 0)).toEqual([COPY['C-GRND-19']('31 Jan')]);
    expect(quietLines(before, 'UTC', 0)).toEqual([]);
    const after = g({ cutoff: [{ ...note, start: '2025-06-01', after: true }] });
    expect(quietLines(after, 'UTC', 0)).toEqual([COPY['C-GRND-12']('31 Jan')]);
    expect(openingLines(after, 'UTC', 0)).toEqual([]);
  });

  it('CHAT-GRND-20: broker data states its last sync, and a failed sync opens the answer', () => {
    const now = Date.UTC(2026, 11, 15, 15, 0);
    const at = Date.UTC(2026, 11, 15, 14, 0);
    const fresh = quietLines(g({ brokerSync: { at, failed: false, stale: false } }), 'UTC', now);
    expect(fresh.length).toBe(1);
    expect(fresh[0]).toContain('15 Dec');
    expect(fresh[0]).toContain('60 min ago');
    const failed = g({
      brokerSync: { at, failed: true, stale: true },
      stale: { kind: 'broker_sync', at },
    });
    expect(quietLines(failed, 'UTC', now)).toEqual([]);
    const [line] = openingLines(failed, 'UTC', now);
    expect(line.startsWith('Broker sync failed.')).toBe(true);
  });
});
