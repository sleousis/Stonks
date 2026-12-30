import { activeFormat, browserFormat } from '../../core/format/format';
import { MARKETS_NOW, exchange, mover, reason } from '../../../testing/today-markets-fixtures';
import {
  USUAL_LANE,
  compareText,
  exchangeRow,
  factLine,
  httpsUrl,
  moveGauge,
  moveRow,
} from './markets-view';

const at = (iso: string) => Date.parse(iso);

describe('markets-view', () => {
  beforeEach(() =>
    activeFormat.set({ locale: 'en-US', timeZone: 'Europe/Berlin', dateStyle: 'iso' }),
  );
  afterAll(() => activeFormat.set(browserFormat()));

  describe('exchangeRow', () => {
    it('REQ-UX-TODAY-13: says when an open exchange closes, in your own time', () => {
      expect(exchangeRow(exchange(), MARKETS_NOW)).toEqual({
        calendar: 'XNYS',
        name: 'US stocks',
        open: true,
        when: 'Closes 22:00',
        left: '6h 00m',
      });
    });

    it('turns over by itself when the time comes, and gives up once both times are past', () => {
      const closed = exchangeRow(exchange(), at('2026-12-21T21:00:00Z'));
      expect(closed).toMatchObject({ open: false, when: 'Opens Tue 15:30', left: '17h 30m' });
      expect(exchangeRow(exchange(), at('2026-12-22T14:30:00Z'))).toBeNull();

      const early = exchange({ is_open: false, opens_at: '2026-12-21T14:30:00Z' });
      expect(exchangeRow(early, at('2026-12-21T14:21:30Z'))).toMatchObject({
        open: false,
        when: 'Opens 15:30',
        left: '9 min',
      });
      expect(exchangeRow(early, MARKETS_NOW)).toMatchObject({ open: true, when: 'Closes 22:00' });
    });

    it('says a holiday and an early close, but only for the session they are about', () => {
      const eve = exchange({ early_close: true, closes_at: '2026-12-24T18:00:00Z' });
      const eveNoon = at('2026-12-24T15:00:00Z');
      expect(exchangeRow({ ...eve, opens_at: '2026-12-28T14:30:00Z' }, eveNoon)?.when).toBe(
        'Closes early, at 19:00',
      );
      const before = { ...eve, is_open: false, opens_at: '2026-12-24T14:30:00Z' };
      expect(exchangeRow(before, at('2026-12-24T08:00:00Z'))?.when).toBe(
        'Opens 15:30, closes early at 19:00',
      );
      // After the short session: the next one is an ordinary day.
      const after = { ...eve, opens_at: '2026-12-28T14:30:00Z' };
      expect(exchangeRow(after, at('2026-12-24T20:00:00Z'))?.when).toBe('Opens Mon 15:30');
      const christmas = exchange({
        is_open: false,
        holiday: true,
        opens_at: '2026-12-28T14:30:00Z',
        closes_at: '2026-12-28T21:00:00Z',
      });
      expect(exchangeRow(christmas, at('2026-12-25T15:00:00Z'))?.when).toBe(
        'Holiday today. Opens Mon 15:30',
      );
      // Past midnight in Berlin, London's holiday was yesterday.
      const boxing = { ...christmas, calendar: 'XLON', opens_at: '2026-12-29T08:00:00Z' };
      expect(exchangeRow(boxing, at('2026-12-28T23:19:00Z'))?.when).toBe('Opens 09:00');
    });

    it('names a day further away by its date, and a market that never closes', () => {
      const long = exchange({ is_open: false, opens_at: '2026-12-29T14:30:00Z' });
      expect(exchangeRow(long, MARKETS_NOW)?.when).toBe('Opens 2026-12-29 15:30');
      const crypto = exchange({
        calendar: '24/7',
        always_open: true,
        opens_at: null,
        closes_at: null,
      });
      expect(exchangeRow(crypto, MARKETS_NOW)).toMatchObject({
        name: 'Crypto',
        open: true,
        when: 'Never closes',
        left: null,
      });
      expect(exchangeRow(exchange({ calendar: 'XNEW' }), MARKETS_NOW)?.name).toBe('XNEW');
    });
  });

  describe('a move against its usual day', () => {
    it('REQ-UX-TODAY-12: measures the move in usual days, not in percent', () => {
      // 1 usual day fills half of the lane's width, on the side it went.
      expect(moveGauge({ change_pct: 0.01, usual_pct: 0.01 })).toEqual({
        start: 50,
        width: USUAL_LANE.width / 2,
        up: true,
        broken: false,
      });
      const down = moveGauge({ change_pct: -0.02, usual_pct: 0.01 });
      expect(down).toEqual({ start: 25, width: 25, up: false, broken: false });
      // A calm bond and a wild coin that both moved two usual days look the same.
      expect(moveGauge({ change_pct: -0.2, usual_pct: 0.1 })).toEqual(down);
      expect(moveGauge({ change_pct: 0.3, usual_pct: 0.01 })).toEqual({
        start: 50,
        width: 50,
        up: true,
        broken: true,
      });
    });

    it('says it in words too, and says when there is nothing to compare with', () => {
      expect(compareText({ change_pct: -0.034, usual_pct: 0.01 })).toBe('3.4 times its usual day');
      expect(compareText({ change_pct: 0.25, usual_pct: 0.01 })).toBe('25 times its usual day');
      expect(compareText({ change_pct: 0.012, usual_pct: 0.01 })).toBe('A usual day');
      expect(compareText({ change_pct: 0.012, usual_pct: null })).toBe('Too few days to compare');
      expect(compareText({ change_pct: 0.012, usual_pct: 0 })).toBe('It rarely moves');
      expect(moveGauge({ change_pct: 0.012, usual_pct: null })).toBeNull();
      expect(moveGauge({ change_pct: 0.012, usual_pct: 0 })).toBeNull();
    });
  });

  describe('factLine', () => {
    it('says when results came out and how they compared', () => {
      const out = reason({
        kind: 'earnings',
        day: '2026-12-18',
        reported: true,
        timing: 'after',
        surprise_percent: 8,
      });
      expect(factLine(out)?.text).toBe(
        'Results after the close on 2026-12-18, 8% above the estimate',
      );
      expect(factLine({ ...out, timing: 'before', surprise_percent: -2.25 })?.text).toBe(
        'Results before the open on 2026-12-18, 2.3% below the estimate',
      );
      expect(factLine({ ...out, timing: null, surprise_percent: 0 })?.text).toBe(
        'Results on 2026-12-18, in line with the estimate',
      );
    });

    it('never says results are out when only the date is known', () => {
      const planned = reason({ kind: 'earnings', timing: 'before' });
      expect(factLine(planned)?.text).toBe('Results were planned for 2026-12-21');
    });

    it('states dividends, filings and headlines as they are', () => {
      expect(factLine(reason({ kind: 'dividend', amount: 0.25, currency: 'USD' }))?.text).toBe(
        'Ex-dividend date 2026-12-21, $0.25 a share',
      );
      expect(factLine(reason({ kind: 'dividend' }))?.text).toBe('Ex-dividend date 2026-12-21');
      expect(factLine(reason({ kind: 'filing', items: ['Departure of directors'] }))?.text).toBe(
        'SEC filing 2026-12-21: Departure of directors',
      );
      // Accepted at 23:30 UTC on the 21st: already the 22nd in Berlin.
      expect(factLine(reason({ kind: 'filing', at: '2026-12-21T23:30:00Z' }))?.text).toBe(
        'SEC filing 2026-12-22',
      );
      expect(
        factLine(reason({ kind: 'news', title: 'Up beats', source_name: 'Wire' })),
      ).toMatchObject({ text: 'Up beats', source: 'Wire', url: null });
      expect(factLine(reason({ kind: 'news' }))).toBeNull();
    });

    it('links only over https', () => {
      expect(httpsUrl('https://news.example/a')).toBe('https://news.example/a');
      for (const bad of [
        'http://news.example/a',
        'javascript:alert(1)',
        '//news.example',
        '',
        null,
      ])
        expect(httpsUrl(bad)).toBeNull();
    });
  });

  it('builds a row with its sign, price and currency', () => {
    expect(moveRow(mover({ change_pct: -0.0421 }))).toMatchObject({
      ticker: 'AAPL.US',
      name: 'Apple Inc.',
      change: '-4.21%',
      tone: 'loss',
      last: '$231.10',
      compare: '3.5 times its usual day',
      facts: [],
    });
  });
});
