import type { DividendEvent, EarningsEvent, EconomicEvent } from '../../api/models';
import { activeFormat, browserFormat } from '../../core/format/format';
import {
  agendaDayLabel,
  calendarFreshness,
  dividendItem,
  earningsItem,
  economicItem,
  reportTiming,
  groupByDay,
  relativeDay,
  filingItemsLabel,
  addDays,
  comparisonLabel,
  economicRelease,
  economicValue,
  importanceLabel,
  daysBetween,
  parseCountries,
  parseTickers,
  safeUrl,
  scopeQuery,
  sentimentWord,
  summarizeSentiment,
  timingLabel,
  reportWhen,
  windowError,
  withHolders,
} from './calendar-view';

describe('calendar view helpers', () => {
  it('reads typed tickers in upper case, once each', () => {
    expect(parseTickers(' aapl.us, msft.us\nAAPL.US;nvda.us ')).toEqual([
      'AAPL.US',
      'MSFT.US',
      'NVDA.US',
    ]);
    expect(parseTickers('')).toEqual([]);
  });

  it('keeps only country codes', () => {
    expect(parseCountries('us, de, eu, United States')).toEqual(['US', 'DE', 'EU']);
  });

  it('builds the scope part of the query', () => {
    expect(scopeQuery({ scope: 'holdings', watchlistId: null, tickers: [] })).toEqual({
      scope: 'holdings',
    });
    expect(scopeQuery({ scope: 'watchlists', watchlistId: 'wl_1', tickers: [] })).toEqual({
      scope: 'watchlists',
      watchlist_id: 'wl_1',
    });
    expect(scopeQuery({ scope: 'watchlists', watchlistId: null, tickers: [] })).toEqual({
      scope: 'watchlists',
    });
    expect(scopeQuery({ scope: 'tickers', watchlistId: null, tickers: ['A.US', 'B.US'] })).toEqual({
      scope: 'tickers',
      tickers: 'A.US,B.US',
    });
    // Nothing to ask until some tickers are named.
    expect(scopeQuery({ scope: 'tickers', watchlistId: null, tickers: [] })).toBeNull();
    expect(scopeQuery({ scope: 'all', watchlistId: 'wl_1', tickers: ['A.US'] })).toEqual({
      scope: 'all',
    });
  });

  it('moves dates by whole days across month ends', () => {
    expect(addDays('2026-09-27', 30)).toBe('2026-10-27');
    expect(addDays('2026-03-01', -1)).toBe('2026-02-28');
    expect(daysBetween('2026-09-27', '2026-10-27')).toBe(30);
  });

  it('checks the window', () => {
    expect(windowError('2026-09-27', '2026-10-27')).toBeNull();
    expect(windowError('2026-10-27', '2026-09-27')).toBe('The end comes before the start.');
    expect(windowError('2026-01-01', '2026-12-31')).toBe('Pick at most 120 days.');
    expect(windowError('', '2026-12-31')).toBe('Pick both dates.');
  });

  it('names the time of a report and the basis of a release', () => {
    expect(timingLabel('before')).toBe('Before the open');
    expect(timingLabel('after')).toBe('After the close');
    expect(timingLabel('during')).toBe('During the day');
    expect(timingLabel(null)).toBe('Time not given');
    expect(comparisonLabel('yoy')).toBe('Year on year');
    expect(comparisonLabel('none')).toBe('Level');
    expect(importanceLabel('high')).toBe('High');
    expect(importanceLabel('medium')).toBe('Medium');
    expect(importanceLabel('low')).toBe('Low');
  });

  it('puts sentiment in words', () => {
    expect(sentimentWord(0.4)).toBe('Positive');
    expect(sentimentWord(-0.3)).toBe('Negative');
    expect(sentimentWord(0.05)).toBe('Neutral');
    expect(sentimentWord(null)).toBe('No score');
  });

  it('sums sentiment per ticker, weighted by articles', () => {
    const rows = summarizeSentiment([
      { ticker: 'B.US', day: '2026-09-25', sentiment: 0.5, article_count: 1 },
      { ticker: 'A.US', day: '2026-09-25', sentiment: 0.2, article_count: 3 },
      { ticker: 'A.US', day: '2026-09-26', sentiment: -0.6, article_count: 1 },
      { ticker: 'A.US', day: '2026-09-27', sentiment: null, article_count: 2 },
    ]);
    expect(rows.map((r) => r.ticker)).toEqual(['A.US', 'B.US']);
    const a = rows[0];
    expect(a.latest).toBe(-0.6);
    expect(a.latestDay).toBe('2026-09-26');
    expect(a.average).toBeCloseTo((0.2 * 3 - 0.6) / 4);
    expect(a.articles).toBe(6);
    expect(a.days).toBe(3);
  });

  it('lets only web links out', () => {
    expect(safeUrl('https://example.com/a')).toBe('https://example.com/a');
    expect(safeUrl('javascript:alert(1)')).toBeNull();
    expect(safeUrl(null)).toBeNull();
  });
});

describe('filingItemsLabel', () => {
  it('names each item, or its code when no name is known', () => {
    expect(
      filingItemsLabel({
        items: ['2.02', '9.01'],
        item_names: ['Results of operations', 'Exhibits'],
      }),
    ).toBe('Results of operations, Exhibits');
    expect(filingItemsLabel({ items: ['5.02'], item_names: [] })).toBe('Item 5.02');
    expect(filingItemsLabel({ items: [], item_names: [] })).toBe('');
  });

  it('names an economic release with what it compares', () => {
    expect(economicRelease({ event_type: 'CPI', comparison: 'yoy' })).toBe('CPI (year on year)');
    expect(economicRelease({ event_type: 'GDP', comparison: 'qoq' })).toBe(
      'GDP (quarter on quarter)',
    );
    expect(economicRelease({ event_type: 'ISM PMI', comparison: 'none' })).toBe('ISM PMI');
  });

  it('gives economic values their unit', () => {
    expect(economicValue(2.5, { event_type: 'CPI', comparison: 'yoy' })).toBe('2.5%');
    expect(economicValue(4.25, { event_type: 'Interest Rate Decision', comparison: 'none' })).toBe(
      '4.25%',
    );
    expect(economicValue(210, { event_type: 'Non Farm Payrolls', comparison: 'none' })).toBe(
      '210K jobs',
    );
    expect(economicValue(52.1, { event_type: 'ISM PMI', comparison: 'none' })).toBe('52.1');
    expect(economicValue(null, { event_type: 'CPI', comparison: 'yoy' })).toBe('–');
  });

  it('groups agenda events by day, earliest first, by time within a day', () => {
    const a = earningsItem({
      ticker: 'AAPL.US',
      period_end: '2026-09-30',
      report_date: '2026-10-29',
      before_after_market: 'after',
      eps_estimate: 1.6,
      currency: 'USD',
    });
    const b = earningsItem({
      ticker: 'MSFT.US',
      period_end: '2026-09-30',
      report_date: '2026-10-29',
      before_after_market: 'before',
    });
    const c = dividendItem({ ticker: 'KO.US', ex_date: '2026-10-01', amount: 0.51 });
    const days = groupByDay([a, b, c]);
    expect(days.map((d) => d.day)).toEqual(['2026-10-01', '2026-10-29']);
    expect(days[1].items.map((i) => i.ticker)).toEqual(['MSFT.US', 'AAPL.US']);
    expect(a.when).toBe('After close');
    expect(a.figures[0]).toEqual({ label: 'Estimate', value: '$1.60' });
    expect(groupByDay([a, c], true).map((d) => d.day)).toEqual(['2026-10-29', '2026-10-01']);
  });

  it('names today, tomorrow and yesterday', () => {
    expect(relativeDay('2026-10-12', '2026-10-12')).toBe('Today');
    expect(relativeDay('2026-10-13', '2026-10-12')).toBe('Tomorrow');
    expect(relativeDay('2026-10-11', '2026-10-12')).toBe('Yesterday');
    expect(relativeDay('2026-10-20', '2026-10-12')).toBeNull();
  });
});

describe('time zones on the calendar (REQ-UNIV-CAL-19)', () => {
  afterEach(() => activeFormat.set(browserFormat()));
  const zone = (timeZone: string) =>
    activeFormat.set({ locale: 'en-GB', timeZone, dateStyle: 'iso' });
  const report: EarningsEvent = {
    ticker: 'AAPL.US',
    name: 'Apple',
    period_end: '2026-09-30',
    report_date: '2026-10-29',
    before_after_market: 'after',
    session_edge_at: '2026-10-29T20:00:00Z',
    exchange_time_zone: 'America/New_York',
  } as EarningsEvent;

  it('shows the own time of a report with the exchange time next to it', () => {
    zone('Europe/Berlin');
    expect(reportTiming(report)).toBe('After the close, 21:00 (Exchange time: 16:00 New York)');
    expect(earningsItem(report).meta).toContain('21:00 (Exchange time: 16:00 New York)');
    expect(reportTiming({ ...report, session_edge_at: null })).toBe('After the close');
  });

  it('never moves an all-day date, whatever the zone', () => {
    const dividend = { ticker: 'KO.US', ex_date: '2026-10-29', amount: 0.5 } as DividendEvent;
    for (const tz of ['Pacific/Kiritimati', 'Pacific/Pago_Pago', 'Europe/Berlin', 'UTC']) {
      zone(tz);
      expect(earningsItem(report).day).toBe('2026-10-29');
      expect(dividendItem(dividend).day).toBe('2026-10-29');
      expect(agendaDayLabel('2026-10-29')).toContain('29');
    }
  });

  it('puts a release on the day it falls on for the person', () => {
    const release = {
      country: 'US',
      event_time: '2026-10-29T18:00:00Z',
      event_type: 'Fed Interest Rate Decision',
      comparison: 'none',
      importance: 'high',
    } as EconomicEvent;
    zone('Europe/Berlin');
    expect(economicItem(release)).toMatchObject({ day: '2026-10-29', when: '19:00' });
    zone('Asia/Tokyo');
    expect(economicItem(release)).toMatchObject({ day: '2026-10-30', when: '03:00' });
  });

  describe('estimated dates, holders and freshness', () => {
    const report: EarningsEvent = {
      ticker: 'AAPL.US',
      period_end: '2026-09-30',
      report_date: '2026-10-29',
      before_after_market: 'after',
    };

    it('flags an estimated report date only when the source says so', () => {
      expect(earningsItem({ ...report, date_status: 'estimated' }).estimated).toBe(true);
      expect(earningsItem({ ...report, date_status: 'confirmed' }).estimated).toBe(false);
      expect(earningsItem(report).estimated).toBe(false);
      expect(reportWhen({ ...report, date_status: 'estimated' })).toBe(
        'After the close, estimated date',
      );
      expect(reportWhen(report)).toBe('After the close');
    });

    it('adds the holding portfolios to held tickers only', () => {
      const items = [earningsItem(report), earningsItem({ ...report, ticker: 'KO.US' })];
      const held = withHolders(items, {
        'AAPL.US': [{ portfolio_id: 'pf_1', name: 'Main', trading: 'live' }],
      });
      expect(held[0].holders).toEqual([{ portfolio_id: 'pf_1', name: 'Main', trading: 'live' }]);
      expect(held[1].holders).toBeUndefined();
      expect(withHolders(items, undefined)).toBe(items);
    });

    it('says how fresh the calendars are', () => {
      const now = new Date('2026-12-15T09:00:00Z');
      expect(calendarFreshness(null, true, now).tone).toBe('never');
      expect(calendarFreshness('2026-12-15T06:00:00Z', false, now)).toEqual({
        tone: 'ok',
        text: 'Calendars updated 3h ago.',
      });
      const stale = calendarFreshness('2026-12-13T06:00:00Z', true, now);
      expect(stale.tone).toBe('stale');
      expect(stale.text).toContain('last updated 2d ago');
    });
  });
});
