import type { Figure, FigureSource } from '../../../../api/assistant-events';
import { activeFormat, browserFormat } from '../../../../core/format/format';
import { COPY } from '../copy';
import { markFigures } from './figure-marks';
import { mismatchWords, sourceWords } from './figure-source';

const ZONE = 'Europe/Berlin';
const YEAR = new Date().getFullYear();

const pe: FigureSource = {
  toolCallId: 't1',
  tool: 'Company figures',
  key: 'AAPL.US, KO.US',
  asOf: Date.UTC(YEAR, 11, 5, 21, 0),
  ticker: 'AAPL.US',
  field: 'pe',
  measure: { id: 'pe', label: 'P/E' },
  value: 28.4,
  unit: 'ratio',
};

function wrong(on: NonNullable<Figure['mismatch']>['on'], source: Partial<FigureSource> = {}) {
  const f: Figure = {
    text: '28.4',
    occurrence: 0,
    status: 'unverified',
    source: { ...pe, ...source },
    mismatch: { on },
  };
  return mismatchWords(f);
}

function answer(text: string): HTMLElement {
  const root = document.createElement('div');
  root.innerHTML = `<p>${text}</p>`;
  return root;
}

describe('where a figure comes from', () => {
  beforeEach(() => activeFormat.set({ locale: 'en-GB', timeZone: ZONE, dateStyle: 'iso' }));
  afterEach(() => activeFormat.set(browserFormat()));

  it('CHAT-GRND-1: the source names the ticker, the measure and the day', () => {
    expect(sourceWords(pe, ZONE)).toBe('Source: Company figures, AAPL.US, P/E, as of 5 Dec, 22:00');
    const close: FigureSource = {
      ...pe,
      tool: 'Prices',
      measure: { id: 'close', label: 'Close' },
      day: `${YEAR}-12-04`,
    };
    expect(sourceWords(close, ZONE)).toBe(
      'Source: Prices, AAPL.US, Close, 4 Dec, as of 5 Dec, 22:00',
    );
    expect(sourceWords({ ...close, day: '2019-12-04' }, ZONE)).toContain('4 Dec 2019');
  });

  it('CHAT-GRND-1: a figure from an attached file names the file and its row', () => {
    const file: FigureSource = {
      toolCallId: null,
      tool: 'Attached file',
      key: 'trades.csv',
      asOf: null,
      file: 'trades.csv',
      ticker: 'KO',
      measure: { id: 'realised_pnl', label: 'Realised profit or loss' },
      day: `${YEAR}-11-05`,
    };
    expect(sourceWords(file, ZONE)).toBe(
      'Source: your file trades.csv, KO, Realised profit or loss, 5 Nov',
    );
  });

  it('CHAT-GRND-1: a row with no ticker is named by its own name', () => {
    const cash: FigureSource = {
      toolCallId: 't1',
      tool: 'Portfolios',
      key: 'list_portfolios',
      asOf: null,
      row: 'Main',
      measure: { id: 'cash', label: 'Cash' },
    };
    expect(sourceWords(cash, ZONE)).toBe('Source: Portfolios, Main, Cash, as of now');
    expect(sourceWords({ ...pe, row: '250 call' }, ZONE)).toContain('AAPL.US, 250 call, P/E');
  });

  it('CHAT-GRND-1: a source without the newer fields reads as it did', () => {
    const old: FigureSource = { toolCallId: 't1', tool: 'Prices', key: 'AAPL.US', asOf: null };
    expect(sourceWords(old, ZONE)).toBe('Source: Prices, AAPL.US, as of now');
    expect(sourceWords({ ...old, field: 'free_float' }, ZONE)).toContain('AAPL.US, free float');
  });

  it('CHAT-GRND-2: a mixed-up figure says what the data holds', () => {
    expect(wrong('ticker')).toBe('In the data this is AAPL.US, P/E.');
    expect(wrong('unit')).toBe('In the data this is AAPL.US, P/E.');
    expect(wrong('row')).toBe(COPY['C-GRND-27']);
    const pnl = { measure: { id: 'unrealised_pnl', label: 'x' }, unit: 'money' as const };
    expect(wrong('sign', { ...pnl, value: -159.75 })).toBe(
      'In the data this is below zero: AAPL.US, Unrealised profit or loss.',
    );
    expect(wrong('sign', { ...pnl, value: 605.02 })).toContain('above zero');
    // 178 stocks fell: a count, so "above zero" would explain nothing.
    const fell = { measure: { id: 'decliners', label: 'x' }, unit: 'count' as const };
    expect(wrong('sign', { ...fell, value: 178, ticker: undefined })).toBe(
      'In the data this is Stocks that fell.',
    );
    expect(mismatchWords({ text: '12%', occurrence: 0, status: 'unverified' })).toBeNull();
  });

  it('CHAT-GRND-1: a tap shows the source beside the figure, and Show data opens its card', () => {
    const root = answer('A P/E of 28.4 is high.');
    const opened: string[] = [];
    const figure: Figure = { text: '28.4', occurrence: 0, status: 'verified', source: pe };
    markFigures(root, [figure], ZONE, (f) => opened.push(f.source!.toolCallId!));
    const dot = root.querySelector('.fig-src') as HTMLButtonElement;
    expect(dot.getAttribute('aria-expanded')).toBe('false');
    dot.click();
    expect(opened).toEqual([]);
    expect(dot.getAttribute('aria-expanded')).toBe('true');
    const note = root.querySelector('.fig-note')!;
    expect(note.textContent).toContain(dot.getAttribute('aria-label'));
    const show = note.querySelector('button')!;
    expect(show.textContent).toBe('Show data');
    show.click();
    expect(opened).toEqual(['t1']);
    dot.click();
    expect(root.querySelector('.fig-note')).toBeNull();
    expect(root.querySelectorAll('.fig-act').length).toBe(0);
  });

  it('CHAT-GRND-2: a mixed-up figure is flagged with the reason and the way to the data', () => {
    const root = answer('It trades at 28.4 dollars.');
    const opened: string[] = [];
    const figure: Figure = {
      text: '28.4',
      occurrence: 0,
      status: 'unverified',
      source: pe,
      mismatch: { on: 'measure', said: 'price' },
    };
    markFigures(root, [figure], ZONE, (f) => opened.push(f.source!.toolCallId!));
    const flag = root.querySelector('.fig-unverified .fig-flag') as HTMLButtonElement;
    expect(flag.getAttribute('aria-label')).toBe(
      'Unverified figure. In the data this is AAPL.US, P/E.',
    );
    flag.click();
    expect(root.querySelector('.fig-note')!.textContent).toContain('In the data this is AAPL.US');
    (root.querySelector('.fig-note button') as HTMLButtonElement).click();
    expect(opened).toEqual(['t1']);
  });

  it('CHAT-GRND-1: a figure from a file has no card to open', () => {
    const root = answer('KO lost 41.70 there.');
    const source: FigureSource = {
      toolCallId: null,
      tool: 'Attached file',
      key: 'trades.csv',
      asOf: null,
      file: 'trades.csv',
    };
    const figure: Figure = { text: '41.70', occurrence: 0, status: 'verified', source };
    markFigures(root, [figure], ZONE, () => undefined);
    (root.querySelector('.fig-src') as HTMLButtonElement).click();
    expect(root.querySelector('.fig-note')!.textContent).toContain('your file trades.csv');
    expect(root.querySelector('.fig-note button')).toBeNull();
  });
});
