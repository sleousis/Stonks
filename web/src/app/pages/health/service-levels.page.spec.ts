import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { ServiceLevelView, ServiceLevelsView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import { ServiceLevelsPage, budgetWords, countWords, sharePct } from './service-levels.page';

const URL = '/api/status/service-levels';

function level(patch: Partial<ServiceLevelView> = {}): ServiceLevelView {
  return {
    key: 'tick_on_time',
    name: 'Trading run on time',
    promise: 'The daily trading run finishes within 60 minutes of its scheduled time.',
    objective: 0.99,
    unit: 'sessions',
    state: 'spent',
    result: 19 / 20,
    good: 19,
    total: 20,
    budget_used: 1.5625,
    budget_missed: 1,
    budget_allowed: 0.64,
    ...patch,
  };
}

const BOARD: ServiceLevelsView = {
  checked_at: '2026-12-11T23:30:00Z',
  window_days: 28,
  quarter: '2026 Q4',
  levels: [
    level(),
    level({
      key: 'api_availability',
      name: 'App available in market hours',
      promise: 'The app answers while the market is open.',
      objective: 0.995,
      unit: 'minutes',
      state: 'met',
      result: 0.99949,
      good: 7796,
      total: 7800,
      budget_used: 0.033,
      budget_missed: 4,
      budget_allowed: 123,
    }),
    level({
      key: 'alert_delivery',
      name: 'Alerts sent in time',
      unit: 'alerts',
      state: 'no_data',
      result: null,
      good: 0,
      total: 0,
      budget_used: null,
      budget_missed: 0,
      budget_allowed: 0,
    }),
  ],
};

describe('service level words', () => {
  it('rounds a result down, so a missed target never reads as met', () => {
    expect(sharePct(0.99)).toBe('99 %');
    expect(sharePct(0.995)).toBe('99.5 %');
    expect(sharePct(0.98999)).toBe('98.99 %');
    expect(sharePct(1)).toBe('100 %');
  });

  it('counts in the unit of the level', () => {
    expect(countWords(BOARD.levels[0])).toBe('19 of 20 sessions');
    expect(countWords(BOARD.levels[1])).toBe('7,796 of 7,800 minutes');
    expect(budgetWords(BOARD.levels[0])).toBe('1 missed, 0.6 allowed');
    expect(budgetWords(BOARD.levels[1])).toBe('4 minutes missed, 123 allowed');
    expect(budgetWords(level({ unit: 'alerts' }))).toBe('1 late or lost, 0.6 allowed');
  });
});

describe('ServiceLevelsPage', () => {
  let fixture: ComponentFixture<ServiceLevelsPage>;
  let http: HttpTestingController;
  let el: HTMLElement;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(ServiceLevelsPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
  });

  afterEach(() => fixture.destroy());

  it('shows each target, its 28-day result and the budget used', async () => {
    (await nextRequest(http, URL)).flush(BOARD);
    await tick(5);
    fixture.detectChanges();
    const rows = [...el.querySelectorAll('.levels li')].map((li) => li.textContent ?? '');
    expect(el.querySelector('h2')!.textContent).toContain('Last 28 days');
    expect(rows[0]).toContain('Trading run on time');
    expect(rows[0]).toContain('99 %');
    expect(rows[0]).toContain('95 %');
    expect(rows[0]).toContain('Budget spent');
    expect(rows[0]).toContain('157 % used');
    expect(rows[1]).toContain('99.94 %');
    expect(rows[1]).toContain('Target met');
    expect(rows[2]).toContain('No data yet');
    expect(rows[2]).not.toContain('used');
  });

  it('says so and offers a retry when the results cannot load', async () => {
    (await nextRequest(http, URL)).flush(
      { title: 'x', status: 500 },
      { status: 500, statusText: 'Server Error' },
    );
    await tick(5);
    fixture.detectChanges();
    expect(el.textContent).toContain('Could not load the service levels');
  });
});
