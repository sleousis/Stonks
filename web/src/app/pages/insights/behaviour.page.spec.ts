import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { BehaviourBucketView, BehaviourView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { nextRequest, tick } from '../../../testing/http';
import { BehaviourPage, findings } from './behaviour.page';

const bucket = (label: string, trades = 0, pnl = 0, win_rate: number | null = null) =>
  ({ label, trades, pnl, win_rate }) as BehaviourBucketView;

function report(over: Partial<BehaviourView> = {}): BehaviourView {
  return {
    portfolio_id: 'pf_1',
    since: null,
    trades: 3,
    open_positions: 0,
    win_rate: 1 / 3,
    total_pnl: -5,
    avg_win: 100,
    avg_loss: -52.5,
    by_holding: [bucket('under a day', 1, -5, 0), bucket('1 to 5 days', 1, 100, 1)],
    by_weekday: [
      bucket('Mon', 1, 100, 1),
      bucket('Tue'),
      bucket('Wed', 2, -105, 0),
      bucket('Thu'),
      bucket('Fri'),
      bucket('Sat'),
      bucket('Sun'),
    ],
    disposition: { avg_days_winners: 2, avg_days_losers: 10, ratio: 5, present: true },
    overtrading: {
      active_days: 3,
      entries_per_active_day: 1,
      max_entries_in_a_day: 1,
      busy_days: 0,
      busy_day_pnl: 0,
      other_day_pnl: -5,
    },
    revenge: bucket('revenge', 1, -5, 0),
    versus_strategies: [
      bucket('with', 1, 100, 1),
      bucket('against', 2, -105, 0),
      bucket('no_view'),
    ],
    against_strategies_cost: -105,
    sources: { manual: 5, broker: 1 },
    ...over,
  };
}

describe('BehaviourPage', () => {
  let fixture: ComponentFixture<BehaviourPage>;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        {
          provide: PortfolioContextService,
          useValue: {
            selectedId: () => 'pf_1',
            current: () => ({ id: 'pf_1', base_currency: 'USD' }),
            live: () => false,
            state: () => 'ready',
            noBook: () => false,
            query: () => ({ portfolio_id: 'pf_1' }),
          },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  async function render(body: BehaviourView): Promise<HTMLElement> {
    fixture = TestBed.createComponent(BehaviourPage);
    fixture.detectChanges();
    (await nextRequest(http, '/api/insights/behaviour')).flush(body);
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
    return fixture.nativeElement as HTMLElement;
  }

  it('shows the summary, the habits and what going against the strategies cost', async () => {
    const el = await render(report());
    const text = el.textContent ?? '';
    expect(text).toContain('Closed trades');
    // BOOKS-X-1: the portfolio's PAPER or LIVE stamp sits next to the title.
    expect(el.querySelector('app-page-header .title-row app-book-stamp')).not.toBeNull();
    expect(text).toContain('33%');
    expect(text).toContain('You hold losers 5 times longer than winners.');
    expect(text).toContain('Against the strategies');
    expect(text).toContain('-$105.00');
    // weekend rows only when you traded then
    expect(text).not.toContain('Sat');
    // the trades it is based on, and when a rate shows (REQ-BOOKS-INS-13)
    expect(text).toContain('Based on 3 closed trades. A win rate shows for a group of 5 trades');
  });

  it('lays out each habit as its own labelled figure', async () => {
    const el = await render(report());
    const habits = el.querySelector('[aria-labelledby="bh-habits"]')!;
    const pairs = [...habits.querySelectorAll('dl.stats > div')].map((d) => [
      d.querySelector('dt')!.textContent!.trim(),
      d.querySelector('dd')!.textContent!.trim(),
    ]);
    expect(pairs).toEqual([
      ['Days held, winners', '2'],
      ['Days held, losers', '10'],
      ['Entries a trading day', '1'],
      ['Most in a day', '1'],
      ['Busy days', '0'],
      ['P&L on busy days', '$0.00'],
      ['P&L on other days', '-$5.00'],
      ['Revenge trades', '1'],
      ['P&L from revenge trades', '-$5.00'],
    ]);
  });

  it('says so when there are no closed trades', async () => {
    const el = await render(report({ trades: 0 }));
    expect(el.textContent).toContain('No closed trades yet');
  });

  it('marks the report partial when broker trades have no ticker (REQ-BOOKS-ST-2)', async () => {
    const el = await render(report({ unmatched_trades: 2, unmatched_symbols: ['IE00WORLD'] }));
    expect(el.querySelector('app-left-out-note')?.textContent).toContain(
      '2 broker trades are left out: Stonks knows no ticker for IE00WORLD.',
    );
  });

  it('writes plain findings', () => {
    const notes = findings(report(), 'USD');
    expect(notes).toHaveLength(3);
    expect(notes[1]).toContain('within a day of a losing exit');
    expect(
      findings(report({ disposition: { ...report().disposition, present: false } }), 'USD'),
    ).toHaveLength(2);
  });

  it('writes the findings money in the base currency, as the tables do', () => {
    const notes = findings(report(), 'EUR');
    expect(notes[1]).toContain('€');
    expect(notes.join(' ')).not.toContain('$');
  });

  it('signs a gain, so colour is never the only sign of it (REQ-UX-DS-8)', async () => {
    const el = await render(
      report({ overtrading: { ...report().overtrading, other_day_pnl: 12.5 } }),
    );
    expect(el.querySelector('[aria-labelledby="bh-habits"]')!.textContent).toContain('+$12.50');
  });
});
