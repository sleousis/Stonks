import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { BrokerInfo, LeaderboardRow, LeaderboardView } from '../../../api/models';
import { provideApi } from '../../../api/provide-api';
import { tick } from '../../../../testing/http';
import { figures, paper } from '../../../../testing/strategy-fixtures';
import { auditTable } from '../../../shared/ui/data-table/table-audit';
import { ReviewView, reviewOrder, reviewStandfirst } from './review-view';

function row(id: string, extra: Partial<LeaderboardRow> = {}): LeaderboardRow {
  return {
    rank: 1,
    strategy_id: id,
    strategy_name: null,
    class_path: 'stonks.strategies.examples.buy_and_hold:BuyAndHold',
    status: 'shadow',
    paper: paper(),
    figures: figures(),
    book_trades: 0,
    live_since: null,
    survival_passed: 4,
    survival_total: 4,
    golive_passed: false,
    ...extra,
  };
}

const BOARD: LeaderboardView = {
  sort: 'verdict',
  as_of: '2026-09-25',
  rows: [
    row('momentum_0a1b2c3d', { status: 'active', golive_passed: true }),
    row('value_1a2b3c4d'),
    row('trend_2b3c4d5e', { golive_passed: true }),
  ],
};

const PAPER_BROKER: BrokerInfo = {
  kind: 'simulated',
  paper: true,
  allow_live: false,
  credentials_configured: false,
  real_money_books: 0,
  trades_real_money: false,
};

describe('ReviewView (Strategies > To review)', () => {
  let fixture: ComponentFixture<ReviewView>;
  let controller: HttpTestingController;
  let el: HTMLElement;

  beforeEach(() => {
    TestBed.configureTestingModule({
      imports: [ReviewView],
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    controller = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(ReviewView);
    el = fixture.nativeElement;
  });

  afterEach(() => controller.verify());

  async function flushAll(board = BOARD, broker = PAPER_BROKER): Promise<void> {
    for (let i = 0; i < 4; i++) {
      for (const req of controller.match(() => true)) {
        const path = req.request.url.split('?')[0];
        if (path === '/api/strategies/leaderboard') req.flush(board);
        else if (path === '/api/brokers') req.flush(broker);
        else throw new Error(`unexpected request ${path}`);
      }
      await tick(5);
      fixture.detectChanges();
    }
  }

  function names(): string[] {
    return [...el.querySelectorAll('.row-link')].map((a) => a.textContent?.trim() ?? '');
  }

  it('lists the ones on trial, ready first, with its standfirst from the data (F14)', async () => {
    const leads: string[] = [];
    fixture.componentInstance.lead.subscribe((t) => leads.push(t));
    fixture.detectChanges();
    await flushAll();
    expect(leads.at(-1)).toBe('1 ready to approve, 2 on trial. Open one to approve it.');
    const queue = el.querySelector('section[aria-labelledby="queue-title"]')!;
    expect([...queue.querySelectorAll('.row-link')].map((a) => a.textContent?.trim())).toEqual([
      'Trend 2b3c',
      'Value 1a2b',
    ]);
    // Kind names, never class names (M6).
    expect(el.textContent).toContain('Buy and hold');
    expect(el.textContent).not.toContain('BuyAndHold');
  });

  it('shows one decision pill per row and the evidence as sortable columns', async () => {
    fixture.detectChanges();
    await flushAll();
    const queue = el.querySelector('section[aria-labelledby="queue-title"]')!;
    const rows = [...queue.querySelectorAll('tbody tr')];
    expect(rows[0].querySelectorAll('app-status-pill').length).toBe(1);
    expect(rows[0].textContent).toContain('Ready to approve');
    expect(rows[0].querySelector('.evidence')).toBeNull();
    const headers = [...queue.querySelectorAll('thead th')].map((th) => th.textContent?.trim());
    expect(headers).toEqual(['Strategy', 'Status', 'Trial days', 'Tests passed', 'Trial return']);
    expect(queue.querySelectorAll('thead th button.sort').length).toBe(5);
    expect(rows[0].textContent).toContain('4 of 4');
    expect(auditTable(queue)).toEqual([]);
    expect(rows[1].textContent).toContain('Needs more data');
    // No orange anywhere: on trial is the normal state (F15).
    expect(el.querySelector('app-status-pill[data-tone="warn"]')).toBeNull();
  });

  it("opens each strategy's Review tab from the whole row (F117)", async () => {
    fixture.detectChanges();
    await flushAll();
    const first = el.querySelector<HTMLAnchorElement>('.row-link')!;
    expect(first.getAttribute('href')).toBe('/strategies/trend_2b3c4d5e?tab=review');
  });

  it('folds approved strategies into a closed group below (F14)', async () => {
    fixture.detectChanges();
    await flushAll();
    const group = el.querySelector<HTMLDetailsElement>('details.approved-group')!;
    expect(group.open).toBe(false);
    expect(group.querySelector('summary')?.textContent).toContain('Approved');
    expect(group.textContent).toContain('Momentum 0a1b');
    expect(names()).toContain('Momentum 0a1b');
  });

  it('says in one line that a paper broker moves no real money (F116)', async () => {
    fixture.detectChanges();
    await flushAll();
    const line = el.querySelector('.money-line')!;
    expect(line.querySelector('app-mode-stamp')?.textContent).toContain('PAPER');
    expect(line.textContent).toContain('moves no real money');
    expect(el.querySelector('section[aria-labelledby="broker-title"]')).toBeNull();
  });

  it('names the broker of a live Interactive Brokers account', async () => {
    fixture.detectChanges();
    await flushAll(BOARD, {
      ...PAPER_BROKER,
      kind: 'ibkr',
      paper: false,
      allow_live: true,
      trades_real_money: true,
    });
    const line = el.querySelector('.money-line')!;
    expect(line.querySelector('app-mode-stamp')?.textContent).toContain('LIVE');
    expect(line.textContent).toContain('Interactive Brokers live account');
    expect(line.textContent).not.toContain('Ibkr');
  });

  it('counts portfolios that trade real money behind a paper broker', async () => {
    fixture.detectChanges();
    await flushAll(BOARD, { ...PAPER_BROKER, real_money_books: 2, trades_real_money: true });
    const line = el.querySelector('.money-line')!;
    expect(line.querySelector('app-mode-stamp')?.textContent).toContain('LIVE');
    expect(line.textContent).toContain('2 portfolios at a real-money stage');
    expect(line.textContent).not.toContain('moves no real money');
  });

  it('never says no real money when the portfolios could not be counted', async () => {
    fixture.detectChanges();
    await flushAll(BOARD, { ...PAPER_BROKER, real_money_books: null, trades_real_money: null });
    const line = el.querySelector('.money-line')!;
    expect(line.querySelector('app-mode-stamp')?.textContent).toContain('LIVE');
    expect(line.textContent).toContain('Could not read whether a portfolio trades real money');
    expect(line.textContent).not.toContain('moves no real money');
  });

  it('uses trader words only (UX-09, B1)', async () => {
    fixture.detectChanges();
    await flushAll();
    expect(el.textContent).not.toMatch(/shadow|promot|regist|go-live|\blive\b/i);
  });

  it('points to the lab when nothing is on trial', async () => {
    fixture.detectChanges();
    await flushAll({ ...BOARD, rows: [] });
    expect(el.textContent).toContain('Nothing to review');
    expect(el.querySelector('a[href="/lab"]')).not.toBeNull();
  });

  it('orders the rows: ready, then on trial, then approved', () => {
    expect(reviewOrder(BOARD.rows).map((r) => r.strategy_id)).toEqual([
      'trend_2b3c4d5e',
      'value_1a2b3c4d',
      'momentum_0a1b2c3d',
    ]);
    expect(reviewStandfirst([])).toContain('Nothing is on trial');
  });
});
