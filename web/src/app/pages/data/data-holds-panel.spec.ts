import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { DataHoldsView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import { DataHoldsPanel } from './data-holds-panel';

const PAPER = { portfolio_id: 'p1', portfolio_name: 'Practice', live: false };
const LIVE = { portfolio_id: 'p2', portfolio_name: 'Savings', live: true };

describe('DataHoldsPanel (REQ-DATA-FRESH-8)', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
  });

  async function render(answer: DataHoldsView | null): Promise<HTMLElement> {
    const fixture = TestBed.createComponent(DataHoldsPanel);
    fixture.detectChanges();
    const req = await nextRequest(http, '/api/data/holds');
    if (answer) req.flush(answer);
    else req.flush({ title: 'x', status: 500 }, { status: 500, statusText: 'x' });
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
    return fixture.nativeElement as HTMLElement;
  }
  const text = (n: Element) => n.textContent!.replace(/\s+/g, ' ').trim();

  it('names the ticker, the reason and PAPER or LIVE for each buy held back', async () => {
    const el = await render({
      halt: null,
      held_orders: [
        { ticker: 'AAA.US', reason: 'stale_price', detail: 'x', as_of: null, books: [PAPER] },
        { ticker: 'BBB.US', reason: 'price_gap', detail: 'x', as_of: null, books: [LIVE, PAPER] },
        { ticker: 'CCC.US', reason: 'quarantine', detail: 'x', as_of: null, books: [PAPER] },
      ],
    });
    const rows = [...el.querySelectorAll('.orders > li')];
    expect(rows.map((r) => text(r.querySelector('.ticker')!))).toEqual([
      'AAA.US',
      'BBB.US',
      'CCC.US',
    ]);
    expect(text(rows[0])).toContain('No fresh price');
    expect(text(rows[1])).toContain('Two price sources disagree');
    expect(text(rows[2])).toContain('failed our checks');
    const stamps = [...rows[1].querySelectorAll('.books > li')].map(text);
    expect(stamps[0]).toMatch(/^Savings LIVE/);
    expect(stamps[1]).toMatch(/^Practice PAPER/);
  });

  it('names only the real-money books a lost price source stops (REQ-DATA-LOSS-2)', async () => {
    const el = await render({
      halt: {
        halt_id: 1,
        since: '2026-12-01T10:00:00Z',
        reason: 'source_gone',
        tickers: [],
        books: [LIVE],
      },
      held_orders: [
        { ticker: 'AAA.US', reason: 'backup_source', detail: 'x', as_of: null, books: [LIVE] },
      ],
    });
    expect(text(el)).toContain('New real-money buys are stopped');
    expect(text(el)).not.toContain('every portfolio');
    expect(text(el.querySelector('.orders > li')!)).toContain('backup source');
  });

  it('names the tickers and the portfolios behind a halt, and counts the rest', async () => {
    const el = await render({
      halt: {
        halt_id: 4,
        since: '2026-10-01T08:00:00Z',
        reason: 'stale_price',
        tickers: ['AAA.US', 'BBB.US'],
        more: 3,
        books: [LIVE],
      },
      held_orders: [],
    });
    expect(text(el)).toContain('prices are out of date');
    expect(text(el.querySelector('.names')!)).toBe('AAA.US, BBB.US and 3 more');
    expect(text(el.querySelector('.books')!)).toMatch(/^Savings LIVE/);
  });

  it('shows nothing while nothing is held', async () => {
    const el = await render({ halt: null, held_orders: [], held_tickers: [] });
    expect(text(el)).toBe('');
  });

  it('never looks clear when it could not be read', async () => {
    const el = await render(null);
    expect(text(el)).toContain('Could not read what our data holds back');
  });
});
