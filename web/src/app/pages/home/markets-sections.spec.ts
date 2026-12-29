import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type Type } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { TodayMarketsView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { activeFormat, browserFormat } from '../../core/format/format';
import { ADMIN, TRADER, problem } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import {
  MARKETS_NOW,
  exchange,
  markets,
  mover,
  reason,
} from '../../../testing/today-markets-fixtures';
import { ExchangesSection } from './exchanges-section';
import { HEADLINES_SHOWN, HeadlinesSection } from './headlines-section';
import { HomeStore } from './home-store';
import { IndexCharts } from './index-charts';
import { MovesSection } from './moves-section';

const URL = '/api/today/markets';

describe('the markets sections of Today', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    activeFormat.set({ locale: 'en-US', timeZone: 'Europe/Berlin', dateStyle: 'iso' });
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting(), HomeStore],
    });
    http = TestBed.inject(HttpTestingController);
  });
  afterEach(() => {
    vi.useRealTimers();
    http.verify();
  });
  afterAll(() => activeFormat.set(browserFormat()));

  async function render<T>(type: Type<T>, answer: TodayMarketsView, me = TRADER) {
    const session = TestBed.inject(SessionService);
    const loading = session.load();
    (await nextRequest(http, '/api/auth/me')).flush(me);
    await loading;
    const fixture = TestBed.createComponent(type);
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelector('app-loading-state')).not.toBeNull();
    (await nextRequest(http, URL)).flush(answer);
    await tick();
    fixture.detectChanges();
    return { fixture, el };
  }
  /** The words as read: each cell's text apart, as the template puts no space between cells. */
  const text = (el: Element | null) => {
    const parts: string[] = [];
    const walk = el && document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    while (walk?.nextNode()) parts.push(walk.currentNode.textContent ?? '');
    return parts.join(' ').replace(/\s+/g, ' ').trim();
  };

  describe('What moved', () => {
    it('REQ-UX-TODAY-12: lists what you hold, then what you watch, with the facts under each', async () => {
      const { el } = await render(
        MovesSection,
        markets({
          held: 2,
          watched: 1,
          quiet: 3,
          movers: [
            mover({
              reasons: [
                reason({ kind: 'earnings', reported: true, timing: 'before', surprise_percent: 8 }),
                reason({
                  kind: 'news',
                  title: 'Apple beats',
                  source_name: 'Wire',
                  url: 'https://news.example/a',
                }),
              ],
            }),
            mover({
              ticker: 'BTC-USD.CC',
              name: null,
              held: false,
              change_pct: -0.01,
              day: '2026-12-20',
            }),
          ],
        }),
      );
      expect([...el.querySelectorAll('h3')].map(text)).toEqual([
        'In your portfolios',
        'On your watchlists',
      ]);
      const [held, watched] = [...el.querySelectorAll('.move')];
      expect(held.querySelector('a.ticker')?.getAttribute('href')).toBe('/charts/AAPL.US');
      expect(text(held)).toContain('+4.20%');
      expect(text(held)).toContain('3.5 times its usual day');
      expect([...held.querySelectorAll('.facts li')].map(text)).toEqual([
        'Results before the open on 2026-12-21, 8% above the estimate',
        'Apple beats (opens in a new tab) Wire',
      ]);
      const link = held.querySelector('.facts a');
      expect(link?.getAttribute('rel')).toBe('noopener noreferrer');
      expect(watched.querySelector('.bar')?.classList.contains('up')).toBe(false);
      expect(text(el)).toContain('They may explain the move, or not.');
      expect(text(el)).toContain(
        '3 more of your names are not listed, as their moves stand out less.',
      );
      // One date that covers every row: the oldest.
      expect(text(el.querySelector('app-as-of'))).toContain('As of 2026-12-20');
    });

    it('says how to start when you hold and watch nothing', async () => {
      const { el } = await render(MovesSection, markets());
      expect(text(el)).toContain('Nothing held or watched yet');
      expect(el.querySelector('a.btn')?.getAttribute('href')).toBe('/watchlists');
      expect(el.querySelector('.head')).toBeNull();
    });

    it('explains the lines under a name only when there are some', async () => {
      const { el } = await render(MovesSection, markets({ held: 1, movers: [mover()] }));
      expect(el.querySelectorAll('.move').length).toBe(1);
      expect(text(el)).not.toContain('They may explain the move');
      expect(text(el)).not.toContain('There are no recent prices');
    });

    it('names what has no price and what is not stored, never a guess', async () => {
      const { el } = await render(
        MovesSection,
        markets({
          held: 8,
          unpriced: ['AAA.US', 'BBB.US'],
          unpriced_count: 8,
          missing: ['prices', 'calendars'],
        }),
      );
      expect(text(el)).toContain('There are no recent prices for what you hold and watch');
      expect(text(el)).toContain('No recent price for AAA.US, BBB.US and 6 more.');
      expect(text(el)).toContain('No earnings or dividend dates are stored.');
      expect(text(el)).not.toContain('They may explain the move');
    });

    it('never says stored data does not exist when only its read broke', async () => {
      const { el } = await render(
        MovesSection,
        markets({ held: 1, unread: ['prices', 'calendars', 'indices'] }),
      );
      expect(text(el)).toContain('Could not read this just now.');
      expect(text(el)).toContain('Could not read the dates around these moves.');
      expect(text(el)).not.toContain('There are no recent prices');
      expect(text(el)).not.toContain('are stored');
    });

    it('says so when the read fails, and asks again', async () => {
      const fixture = TestBed.createComponent(MovesSection);
      fixture.detectChanges();
      (await nextRequest(http, URL)).flush(problem(503, 'still_reading'), {
        status: 503,
        statusText: 'Busy',
      });
      await tick();
      fixture.detectChanges();
      const el: HTMLElement = fixture.nativeElement;
      expect(text(el)).toContain('Could not load what moved');
      el.querySelector<HTMLButtonElement>('app-error-state button')?.click();
      fixture.detectChanges();
      (await nextRequest(http, URL)).flush(markets());
      await tick();
      fixture.detectChanges();
      expect(text(el)).toContain('Nothing held or watched yet');
    });
  });

  describe('Exchanges', () => {
    it('REQ-UX-TODAY-13: turns over by itself, and never guesses past the times it knows', async () => {
      vi.useFakeTimers({ toFake: ['Date'], now: MARKETS_NOW });
      const { fixture, el } = await render(
        ExchangesSection,
        markets({ follows_exchanges: true, exchanges: [exchange()] }),
      );
      expect(text(el.querySelector('li'))).toBe('US stocks Open now Closes 22:00 6h 00m');
      const now = fixture.componentInstance['now'];
      now.set(Date.parse('2026-12-21T21:00:00Z'));
      fixture.detectChanges();
      expect(text(el.querySelector('li'))).toContain('Closed now Opens Tue 15:30');
      now.set(Date.parse('2026-12-22T14:30:00Z'));
      fixture.detectChanges();
      expect(text(el)).toContain('The hours of your exchanges are not known right now.');
      // A computer with a wrong clock must not make the page ask in a loop.
      await tick(5);
      http.expectNone(URL);
    });

    it('says when the list is only a start', async () => {
      vi.useFakeTimers({ toFake: ['Date'], now: MARKETS_NOW });
      const { el } = await render(ExchangesSection, markets({ exchanges: [exchange()] }));
      expect(text(el)).toContain('These are the usual ones.');
    });
  });

  describe('Indices', () => {
    const line = {
      name: 'S&P 500',
      ticker: 'GSPC.INDX',
      stand_in: false,
      last: 6912.3,
      change_pct: 0.0042,
      span_change_pct: 0.051,
      first_day: '2026-09-22',
      as_of: '2026-12-21',
      closes: [1, 2, 3],
    };

    it('REQ-UX-TODAY-14: draws each index with its change, and never a fund price as the level', async () => {
      const { el } = await render(
        IndexCharts,
        markets({
          indices: [
            line,
            { ...line, name: 'Nasdaq 100', ticker: 'QQQ.US', stand_in: true, last: 612 },
          ],
        }),
      );
      const [index, fund] = [...el.querySelectorAll('li')];
      expect(text(index)).toBe('S&P 500 +0.42% 6,912.30 +5.1% since 2026-09-22');
      expect(index.querySelector('svg')).not.toBeNull();
      expect(index.querySelector('a')?.getAttribute('href')).toBe('/charts/GSPC.INDX');
      expect(text(fund)).toContain('Fund QQQ.US');
      expect(text(fund)).not.toContain('612');
    });

    it('says what is missing, with the way to fix it only for who can', async () => {
      const { el } = await render(IndexCharts, markets({ missing: ['indices'] }));
      expect(text(el)).toContain('No index prices are stored yet.');
      expect(text(el)).toContain('Your admin can load them.');
      expect(el.querySelector('a')).toBeNull();
    });

    it('says when the charts could not be read', async () => {
      const { el } = await render(IndexCharts, markets({ unread: ['indices'] }));
      expect(text(el)).toContain('Could not read this just now.');
      expect(text(el)).not.toContain('No index prices');
    });

    it('offers an admin the data page', async () => {
      const { el } = await render(IndexCharts, markets({ missing: ['indices'] }), ADMIN);
      expect(el.querySelector('a')?.getAttribute('href')).toBe('/data');
    });
  });

  describe('Headlines', () => {
    const story = (n: number, over = {}) => ({
      id: `h${n}`,
      title: `Story ${n}`,
      source_name: 'Wire',
      published_at: '2026-12-21T12:00:00Z',
      url: `https://news.example/${n}`,
      tickers: ['AAPL.US'],
      ...over,
    });

    it('REQ-UX-TODAY-15: shows outside text as text and links only over https', async () => {
      const { el } = await render(
        HeadlinesSection,
        markets({
          headlines_about: 'followed',
          headlines: [
            story(1, { title: '<img src=x onerror=alert(1)> & co' }),
            story(2, { url: 'http://news.example/2' }),
            story(3, { url: 'javascript:alert(1)' }),
          ],
        }),
      );
      const rows = [...el.querySelectorAll('li')];
      expect(text(rows[0].querySelector('bdi'))).toBe('<img src=x onerror=alert(1)> & co');
      expect(el.querySelector('img')).toBeNull();
      expect(rows.map((r) => r.querySelector('a')?.getAttribute('href') ?? null)).toEqual([
        'https://news.example/1',
        null,
        null,
      ]);
      expect(rows[0].querySelector('a')?.getAttribute('rel')).toBe('noopener noreferrer');
    });

    it('starts short and opens the rest in place', async () => {
      const all = Array.from({ length: 8 }, (_, i) => story(i));
      const { fixture, el } = await render(HeadlinesSection, markets({ headlines: all }));
      expect(el.querySelectorAll('li').length).toBe(HEADLINES_SHOWN);
      const more = el.querySelector<HTMLButtonElement>('button.more');
      expect(text(more)).toBe('Show 3 more');
      more?.click();
      fixture.detectChanges();
      expect(el.querySelectorAll('li').length).toBe(8);
      expect(more?.getAttribute('aria-expanded')).toBe('true');
      expect(text(el)).toContain('About the indices, until you hold or watch something');
    });

    it('says there is no news source, apart from a quiet week', async () => {
      const { el } = await render(HeadlinesSection, markets({ missing: ['news'] }));
      expect(text(el)).toContain('come with a paid data plan, and none are stored yet.');
      expect(text(el)).toContain('Your admin can add a plan that includes it.');
      expect(el.querySelector('.hint a')).toBeNull();
    });

    it('a read that broke is not a quiet week', async () => {
      const { el } = await render(HeadlinesSection, markets({ unread: ['news'] }));
      expect(text(el)).toContain('Could not read this just now.');
      expect(text(el)).not.toContain('No headlines');
    });

    it('a quiet week is not a missing source', async () => {
      const { el } = await render(HeadlinesSection, markets());
      expect(text(el)).toContain('No headlines in the last few days.');
    });
  });
});
