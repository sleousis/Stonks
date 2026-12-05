import {
  codeOf,
  countLabel,
  looksLikeList,
  mergeMessage,
  mergeTickers,
  pickMatch,
  splitTickers,
  takeTyped,
} from './ticker-parse';

describe('ticker parsing', () => {
  it('splits a pasted list on commas, spaces, semicolons and new lines', () => {
    expect(splitTickers('aapl, msft;nvda\nGOOGL.US\t brk-b.us  ')).toEqual([
      'AAPL',
      'MSFT',
      'NVDA',
      'GOOGL.US',
      'BRK-B.US',
    ]);
  });

  it('dedupes in order and drops quotes and dollar signs from spreadsheet pastes', () => {
    expect(splitTickers('"AAPL", $aapl, \'MSFT\'')).toEqual(['AAPL', 'MSFT']);
    expect(splitTickers(' ,; ')).toEqual([]);
  });

  it('tells a pasted list from a single word', () => {
    expect(looksLikeList('AAPL MSFT')).toBe(true);
    expect(looksLikeList('AAPL,')).toBe(true);
    expect(looksLikeList('  apple  ')).toBe(false);
  });

  it('commits typed tokens at a comma or semicolon, keeping the rest', () => {
    expect(takeTyped('aapl, ms')).toEqual({ complete: ['AAPL'], rest: 'ms' });
    expect(takeTyped('aapl;msft;')).toEqual({ complete: ['AAPL', 'MSFT'], rest: '' });
    // A space alone does not commit: names have spaces.
    expect(takeTyped('apple inc')).toEqual({ complete: [], rest: 'apple inc' });
  });

  it('reads the code before the exchange', () => {
    expect(codeOf('AAPL.US')).toBe('AAPL');
    expect(codeOf('BTC-USD.CC')).toBe('BTC-USD');
    expect(codeOf('aapl')).toBe('AAPL');
  });

  it('picks the exact id first, then the first id whose code is the bare token', () => {
    const ranked = ['AAPL.US', 'AAPL.MX', 'AAPLX.US'];
    expect(pickMatch('aapl', ranked)).toBe('AAPL.US');
    expect(pickMatch('aapl.mx', ranked)).toBe('AAPL.MX');
    expect(pickMatch('aapl.de', ranked)).toBeNull();
    expect(pickMatch('appl', ranked)).toBeNull();
    expect(pickMatch('  ', ranked)).toBeNull();
  });

  it('merges with dedupe and counts what was already there', () => {
    const r = mergeTickers(['AAPL.US', 'MSFT.US'], ['msft.us', 'NVDA.US', 'NVDA.US']);
    expect(r.tickers).toEqual(['AAPL.US', 'MSFT.US', 'NVDA.US']);
    expect(r.added).toEqual(['NVDA.US']);
    expect(r.duplicates).toBe(2);
    expect(r.overMax).toBe(0);
  });

  it('respects the cap and counts what it left out', () => {
    const r = mergeTickers(['A.US'], ['B.US', 'C.US', 'D.US'], 2);
    expect(r.tickers).toEqual(['A.US', 'B.US']);
    expect(r.overMax).toBe(2);
  });

  it('reports a merge in one plain sentence', () => {
    expect(mergeMessage({ added: new Array(503).fill('x'), duplicates: 2, overMax: 0 }, null)).toBe(
      'Added 503, 2 already in the list.',
    );
    expect(mergeMessage({ added: [], duplicates: 3, overMax: 0 }, null)).toBe(
      'Nothing new added, 3 already in the list.',
    );
    expect(mergeMessage({ added: ['A'], duplicates: 0, overMax: 4 }, 1)).toBe(
      'Added 1. 4 left out: this field takes at most 1 ticker.',
    );
    expect(countLabel(12)).toBe('12 tickers');
    expect(countLabel(1)).toBe('1 ticker');
  });
});
