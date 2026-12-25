import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { ExecutionQualityView, QualityGroupView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import { ExecutionQuality, kindLabel, recentMonths } from './execution-quality';

function group(overrides: Partial<QualityGroupView> = {}): QualityGroupView {
  return {
    key: 'limit_on_open',
    kind: 'limit_on_open',
    algo: null,
    orders: 12,
    filled: 9,
    part_filled: 1,
    unfilled: 2,
    working: 0,
    rejected: 0,
    fill_rate: 0.8,
    improvement_bps: 3.26,
    improved: 7,
    worse: 3,
    measured: 10,
    against_quote: 10,
    is_bps: 6.2,
    expected_bps: 5,
    model_gap_bps: 1.2,
    ...overrides,
  };
}

function report(overrides: Partial<ExecutionQualityView> = {}): ExecutionQualityView {
  return {
    portfolio_id: 'pf_default',
    month: '2026-03',
    start: '2026-03-01',
    end: '2026-03-31',
    complete: true,
    series: 'live',
    other_series_orders: 0,
    orders_without_decision: 0,
    base_currency: 'EUR',
    fx_missing: [],
    fx_missing_orders: 0,
    groups: [group()],
    ...overrides,
  };
}

describe('ExecutionQuality', () => {
  let fixture: ComponentFixture<ExecutionQuality>;
  let controller: HttpTestingController;
  let el: HTMLElement;

  beforeEach(() => {
    TestBed.configureTestingModule({
      imports: [ExecutionQuality],
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    controller = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(ExecutionQuality);
    el = fixture.nativeElement;
    fixture.detectChanges();
  });

  afterEach(() => controller.verify());

  async function answer(body: ExecutionQualityView): Promise<string | null> {
    const req = await nextRequest(controller, '/api/tca/quality');
    const month = new URL(req.request.urlWithParams, 'http://x').searchParams.get('month');
    req.flush(body);
    for (let i = 0; i < 4; i++) {
      await tick(5);
      fixture.detectChanges();
    }
    return month;
  }

  it('shows the last finished month by order type', async () => {
    const month = await answer(
      report({ groups: [group(), group({ key: 'algo:twap', kind: 'algo', algo: 'twap' })] }),
    );
    expect(month).toBe(recentMonths()[1]);
    const text = el.textContent ?? '';
    expect(text).toContain('Real money, in EUR.');
    expect(text).toContain('Limit on open');
    expect(text).toContain('Algo: TWAP');
    expect(text).toContain('80%');
    expect(text).toContain('3.3');
    expect(text).not.toContain('left out');
  });

  it('asks for the month picked', async () => {
    await answer(report());
    const pick = el.querySelector<HTMLSelectElement>('#quality-month')!;
    pick.value = recentMonths()[3];
    pick.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    expect(await answer(report({ groups: [] }))).toBe(recentMonths()[3]);
    expect(el.textContent).toContain('No orders to measure this month');
  });

  it('says what it leaves out', async () => {
    await answer(
      report({
        complete: false,
        other_series_orders: 4,
        orders_without_decision: 2,
        fx_missing: ['JPY'],
        fx_missing_orders: 1,
      }),
    );
    const text = el.textContent ?? '';
    expect(text).toContain('This month is still running.');
    expect(text).toContain('Paper orders of this month, left out: 4.');
    expect(text).toContain('Orders with no decision price, left out: 2.');
    expect(text).toContain('Orders left out until an exchange rate for JPY is loaded: 1.');
  });
});

describe('execution quality words', () => {
  it('names the months back over a new year', () => {
    expect(recentMonths(new Date(2026, 1, 15)).slice(0, 3)).toEqual([
      '2026-02',
      '2026-01',
      '2025-12',
    ]);
    expect(kindLabel({ kind: 'algo', algo: null })).toBe('Algo');
  });
});
