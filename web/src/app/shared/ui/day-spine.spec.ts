import { activeFormat, browserFormat } from '../../core/format/format';
import { type SpineMark, daySpine, placeLabels } from './day-spine';

const MARKET = {
  calendar: 'XNYS',
  is_open: false,
  today: {
    date: '2026-09-28',
    pre_open: '2026-09-28T08:00:00Z',
    open: '2026-09-28T13:30:00Z',
    close: '2026-09-28T20:00:00Z',
  },
  next: {
    date: '2026-09-29',
    pre_open: '2026-09-29T08:00:00Z',
    open: '2026-09-29T13:30:00Z',
    close: '2026-09-29T20:00:00Z',
  },
};

describe('daySpine', () => {
  beforeEach(() => activeFormat.set({ locale: 'en-US', timeZone: 'UTC', dateStyle: 'iso' }));
  afterEach(() => activeFormat.set(browserFormat()));

  it('lays the session over the local day: pre hatched, regular, then after hours', () => {
    const s = daySpine(MARKET, Date.parse('2026-09-28T06:00:00Z'));
    expect(s.segments.map((x) => x.kind)).toEqual(['pre', 'regular', 'post']);
    expect(s.segments[1].left).toBeCloseTo(13.5 / 24);
    expect(s.segments[1].width).toBeCloseTo(6.5 / 24);
    expect(s.now).toBeCloseTo(6 / 24);
  });

  it("puts the exchange's own time on each mark's tooltip (REQ-UX-DS-7)", () => {
    const s = daySpine(
      { ...MARKET, time_zone: 'America/New_York' },
      Date.parse('2026-09-28T06:00:00Z'),
      '2026-09-28T20:45:00Z',
    );
    const titles = Object.fromEntries(s.marks.map((m) => [m.kind, m.title]));
    expect(titles).toEqual({
      open: 'Exchange time: 09:30 New York',
      close: 'Exchange time: 16:00 New York',
      run: 'Exchange time: 16:45 New York',
    });
  });

  it('splits a stretch that runs past midnight', () => {
    const late = {
      ...MARKET,
      today: { ...MARKET.today, close: '2026-09-28T22:00:00Z' },
    };
    const post = daySpine(late, Date.parse('2026-09-28T06:00:00Z')).segments.filter(
      (x) => x.kind === 'post',
    );
    expect(post).toHaveLength(2);
    expect(post[1].left).toBe(0);
    expect(post[1].width).toBeCloseTo(2 / 24);
  });

  it('marks the next run within a day', () => {
    const s = daySpine(MARKET, Date.parse('2026-09-28T06:00:00Z'), '2026-09-28T20:45:00Z');
    expect(s.marks.find((m) => m.kind === 'run')!.label).toBe('Run 20:45');
    const far = daySpine(MARKET, Date.parse('2026-09-28T06:00:00Z'), '2026-10-02T20:45:00Z');
    expect(far.marks.some((m) => m.kind === 'run')).toBe(false);
  });
});

describe('placeLabels (REQ-UX-SHELL-19)', () => {
  const mark = (kind: SpineMark['kind'], at: number): SpineMark => ({
    kind,
    at,
    label: kind,
    title: null,
  });
  /** Open 16:30, close 23:00, run 23:45: a day in Athens. */
  const MARKS = [mark('open', 16.5 / 24), mark('close', 23 / 24), mark('run', 23.75 / 24)];
  const GREEK = { open: 88, close: 94, run: 82 };

  /** The px two shown labels share, at most. */
  function overlap(widths: Record<string, number>, spine: number): number {
    const places = placeLabels(MARKS, widths, spine);
    const boxes = Object.entries(places)
      .map(([k, x]) => [x - widths[k] / 2, x + widths[k] / 2])
      .sort((a, b) => a[0] - b[0]);
    return Math.max(0, ...boxes.slice(1).map((b, i) => boxes[i][1] - b[0]));
  }

  it('never lets two labels touch, however long the words and short the line', () => {
    for (let spine = 60; spine <= 900; spine += 7) expect(overlap(GREEK, spine)).toBe(0);
  });

  it('keeps the run, then the open, and drops the close first', () => {
    const places = placeLabels(MARKS, GREEK, 400);
    expect(Object.keys(places)).toEqual(['run', 'open']);
    expect(Object.keys(placeLabels(MARKS, GREEK, 160))).toEqual(['run']);
  });

  it('shows all three where they fit', () => {
    const early = [mark('open', 0.3), mark('close', 0.6), mark('run', 0.9)];
    expect(Object.keys(placeLabels(early, GREEK, 600))).toHaveLength(3);
  });

  it('moves a label near an end inward, so it stays off its neighbours in the rail', () => {
    const x = placeLabels(MARKS, GREEK, 400).run!;
    expect(x + GREEK.run / 2).toBeLessThanOrEqual(400 + 12);
  });

  it('shows none before the widths are known', () => {
    expect(placeLabels(MARKS, {}, 400)).toEqual({});
    expect(placeLabels(MARKS, GREEK, 0)).toEqual({});
  });
});
