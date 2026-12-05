import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { LeaderboardRow, LeaderboardView } from '../../../api/models';
import { provideApi } from '../../../api/provide-api';
import { nextRequest, tick } from '../../../../testing/http';
import { paper } from '../../../../testing/strategy-fixtures';
import { RankedView, goliveLabel, rankedStandfirst, rowDecision, stageLabel } from './ranked-view';

function row(id: string, rank: number, extra: Partial<LeaderboardRow> = {}): LeaderboardRow {
  return {
    rank,
    strategy_id: id,
    strategy_name: null,
    class_path: 'stonks.strategies.examples.momentum:Momentum',
    status: 'shadow',
    paper: paper(),
    book_trades: 2,
    live_since: null,
    survival_passed: 3,
    survival_total: 4,
    golive_passed: false,
    ...extra,
  };
}

const BOARD: LeaderboardView = {
  sort: 'sharpe',
  as_of: '2026-09-25',
  rows: [
    row('mom_v2', 1, { golive_passed: true }),
    row('value_v1', 2, { status: 'active', golive_passed: true }),
  ],
};

describe('ranking labels', () => {
  it('names the status in ladder words, never Live (B1)', () => {
    expect(stageLabel({ status: 'shadow' })).toBe('On trial');
    expect(rowDecision(row('a', 1, { golive_passed: true, survival_passed: 4 })).label).toBe(
      'Ready to approve',
    );
    expect(stageLabel({ status: 'active' })).toBe('Approved');
    expect(stageLabel({ status: 'retired' })).toBe('Retired');
    expect(rowDecision(row('b', 1)).label).toBe('Failed tests');
    expect(goliveLabel(true)).toBe('Passed');
    expect(goliveLabel(false)).toBe('Failed');
    expect(goliveLabel(null)).toBe('Not checked');
  });
});

describe('RankedView (Strategies > Ranked)', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  it("shows a starter's title, never its id", async () => {
    const fixture = TestBed.createComponent(RankedView);
    fixture.detectChanges();
    (await nextRequest(http, '/api/strategies/leaderboard')).flush({
      ...BOARD,
      rows: [row('starter_trend', 1, { strategy_name: 'Starter: trend following' })],
    });
    await tick();
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelector('a.name .id')?.textContent?.trim()).toBe('Starter: trend following');
    expect(el.textContent).not.toContain('starter_trend');
  });

  it('ranks strategies and links each to its strategy page (F27)', async () => {
    const fixture = TestBed.createComponent(RankedView);
    fixture.detectChanges();
    const req = await nextRequest(http, '/api/strategies/leaderboard');
    expect(req.request.urlWithParams).toContain('sort=sharpe');
    req.flush(BOARD);
    await tick();
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    const links = [...el.querySelectorAll('a.name')].map((a) => a.getAttribute('href'));
    expect(links).toEqual(['/strategies/mom_v2', '/strategies/value_v1']);
    expect(el.textContent).toContain('Failed tests');
    expect(el.textContent).toContain('Momentum');
    expect(el.textContent).not.toContain(':Momentum');
    expect(el.textContent).toContain('Approved');
    expect(el.textContent).not.toMatch(/\bLive\b/);
    // One decision pill per row, never a status and a verdict side by side (F14).
    expect(el.querySelectorAll('tbody tr')[0].querySelectorAll('app-status-pill').length).toBe(1);
    expect(el.textContent).toContain('3 of 4');
    expect(el.textContent).toContain('+3.00%');

    const select = el.querySelector<HTMLSelectElement>('select')!;
    select.value = 'drawdown';
    select.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    const again = await nextRequest(http, '/api/strategies/leaderboard');
    expect(again.request.urlWithParams).toContain('sort=drawdown');
    again.flush({ ...BOARD, sort: 'drawdown' });
    await tick();
  });

  it('points to the lab when nothing is registered', async () => {
    const fixture = TestBed.createComponent(RankedView);
    fixture.detectChanges();
    (await nextRequest(http, '/api/strategies/leaderboard')).flush({
      sort: 'sharpe',
      as_of: null,
      rows: [],
    });
    await tick();
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('No strategies yet');
  });

  it('shows a rank only once a strategy has a trial result (F2)', async () => {
    const fixture = TestBed.createComponent(RankedView);
    fixture.detectChanges();
    (await nextRequest(http, '/api/strategies/leaderboard')).flush({
      ...BOARD,
      rows: [
        row('fresh', 1, { paper: paper({ days: 0 }) }),
        row('older', 2, { paper: paper({ days: 30 }) }),
      ],
    });
    await tick();
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    const ranks = [...el.querySelectorAll('a.name .rank')].map((r) => r.textContent?.trim());
    // The ranked one first, the one with no trial days after it with no number.
    expect(ranks).toEqual(['2', '']);
    expect(el.querySelectorAll('a.name .rank')[1].getAttribute('aria-label')).toBe(
      'Not ranked yet',
    );
  });

  it('builds its standfirst from the ranking', () => {
    expect(rankedStandfirst([])).toBe('No strategies to rank yet.');
    expect(rankedStandfirst([row('a', 1, { paper: paper({ days: 0 }) })])).toContain(
      'nothing is ranked',
    );
    expect(
      rankedStandfirst([
        row('a', 1, { paper: paper({ days: 4 }) }),
        row('b', 2, { paper: paper({ days: 0 }) }),
      ]),
    ).toBe('1 ranked by their trial result, 1 with no trial days yet.');
  });
});
