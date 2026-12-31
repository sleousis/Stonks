import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { TradeDecisionView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { nextRequest, tick } from '../../../testing/http';
import { OUTCOME_LABELS, WhyNotPanel, decisionDetail, groupDecisions } from './why-not-panel';

function row(
  step: string,
  detail: Record<string, unknown>,
  extra: Partial<TradeDecisionView> = {},
): TradeDecisionView {
  return {
    tick_id: 't1',
    portfolio_id: 'pf',
    as_of: '2026-03-20',
    ticker: 'AAA.US',
    step,
    outcome: 'kept_out',
    strategy_id: null,
    strategies: [],
    score: null,
    detail,
    summary: 'AAA.US: kept out',
    step_text: '',
    ...extra,
  };
}

describe('why not panel', () => {
  it('names each outcome in plain words', () => {
    expect(OUTCOME_LABELS['kept_out']).toBe('Kept out');
    expect(OUTCOME_LABELS['trimmed']).toBe('Trimmed');
  });

  it('shows the quantities a risk rule changed', () => {
    const text = decisionDetail(
      row('risk_rule', { rule: 'sector_cap', original_quantity: 10, adjusted_quantity: 4 }),
    );
    expect(text).toBe('10 to 4 shares');
  });

  it('shows the quantities the lot rule rounded', () => {
    const text = decisionDetail(row('lots', { original_quantity: 10, adjusted_quantity: 8 }));
    expect(text).toBe('10 to 8 shares');
  });

  it('says the smallest order when that dropped it (REQ-LEAD-COIN-11)', () => {
    const detail = { original_quantity: 0.00001, adjusted_quantity: 0, reason: 'below_min_value' };
    expect(decisionDetail(row('lots', detail))).toBe(
      '0.00001 to 0 shares. Worth less than the smallest order the broker takes.',
    );
  });

  it('shows the target and current weight inside the buffer', () => {
    expect(decisionDetail(row('buffer', { target_weight: 0.5, current_weight: 0.48 }))).toBe(
      'target 50%, now 48%',
    );
  });

  it('names the pick that won the book', () => {
    expect(decisionDetail(row('rank', { winner: 'mom' }))).toBe('Mom won the book');
    // the winner's name, never its id
    expect(decisionDetail(row('rank', { winner: 'bah_aaa' }))).toBe('Bah aaa won the book');
    expect(decisionDetail(row('held', {}))).toBe('');
  });
});

describe('grouping the decisions', () => {
  const items = [
    row('traded', {}, { tick_id: 't2', as_of: '2026-03-21', ticker: 'A', outcome: 'traded' }),
    row('held', {}, { tick_id: 't2', as_of: '2026-03-21', ticker: 'B', outcome: 'held' }),
    row('rank', {}, { tick_id: 't1', as_of: '2026-03-20', ticker: 'C' }),
  ];

  it('shows only the latest run and hides plain holds by default', () => {
    const groups = groupDecisions(items, false);
    expect(groups.map((g) => g.day)).toEqual(['2026-03-21']);
    expect(groups[0].rows.map((r) => r.ticker)).toEqual(['A']);
  });

  it('shows the option orders checked the same day with the latest run', () => {
    const option = (day: string) =>
      row('risk_rule', {}, { tick_id: `options:${day}`, as_of: day, ticker: 'OPT' });
    const same = groupDecisions([option('2026-03-21'), ...items], false);
    expect(same[0].rows.map((r) => r.ticker)).toEqual(['OPT', 'A']);
    const later = groupDecisions([items[0], option('2026-03-20')], false);
    expect(later.flatMap((g) => g.rows).map((r) => r.ticker)).toEqual(['A']);
  });

  it('shows every row, grouped by day, when asked', () => {
    const groups = groupDecisions(items, true);
    expect(groups.map((g) => [g.day, g.rows.length])).toEqual([
      ['2026-03-21', 2],
      ['2026-03-20', 1],
    ]);
  });
});

describe('WhyNotPanel on a trading run', () => {
  it("reads only that run's rows, in the picked portfolio (F68)", async () => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        {
          provide: PortfolioContextService,
          useValue: { selectedId: signal('pf_1'), state: signal('ready'), noBook: signal(false) },
        },
      ],
    });
    const http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(WhyNotPanel);
    fixture.componentRef.setInput('tickId', 't9');
    fixture.detectChanges();
    const req = await nextRequest(http, '/api/decisions');
    expect(req.request.urlWithParams).toContain('tick_id=t9');
    expect(req.request.urlWithParams).toContain('portfolio_id=pf_1');
    req.flush({ items: [row('traded', {}, { tick_id: 't9', outcome: 'traded' })], total: 1 });
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('h2')!.textContent).toContain(
      'Why did a ticker trade or not on this run?',
    );
    // One run: no "Show all" toggle that would reach past it.
    expect(el.textContent).not.toContain('Show all');
    http.verify();
  });
});

describe('WhyNotPanel with no portfolio', () => {
  it('reads nothing and says nothing is recorded yet (REQ-STRAT-UI-8)', async () => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        {
          provide: PortfolioContextService,
          useValue: { selectedId: signal(null), state: signal('ready'), noBook: signal(true) },
        },
      ],
    });
    const http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(WhyNotPanel);
    fixture.componentRef.setInput('strategyId', 'mom');
    fixture.detectChanges();
    await tick(5);
    fixture.detectChanges();
    expect(http.match((r) => r.url.startsWith('/api/decisions'))).toEqual([]);
    expect((fixture.nativeElement as HTMLElement).textContent).toContain('Nothing recorded yet');
  });
});
