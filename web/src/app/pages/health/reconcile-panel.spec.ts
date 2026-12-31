import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { ReconcileReportView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import {
  ReconcilePanel,
  causeWords,
  differenceText,
  itemWords,
  kindWords,
  reconcileState,
  sideText,
} from './reconcile-panel';

function report(over: Partial<ReconcileReportView> = {}): ReconcileReportView {
  return {
    id: 'rec_1',
    portfolio_id: 'pf_live',
    kind: 'sod',
    as_of: '2026-09-28',
    taken_at: '2026-09-28T12:30:00+00:00',
    status: 'clean',
    items: [],
    explained: [],
    external: { positions: {}, orders: [] },
    summary: {},
    detail: null,
    halt_id: null,
    paused: [],
    ...over,
  };
}

const DRIFT = report({
  id: 'rec_2',
  kind: 'eod',
  status: 'drift',
  halt_id: 7,
  paused: ['sub_1'],
  items: [
    {
      kind: 'position_qty',
      key: 'AAPL.US',
      ours: 10,
      broker: 9,
      material: true,
      explained: false,
      detail: 'Stonks owns 10, the broker holds 9',
      ticker: 'AAPL.US',
      difference: -1,
      value: 200,
      currency: 'USD',
      cause: 'external_trade',
    },
  ],
  external: {
    positions: { 'MSFT.US': 3 },
    orders: [{ broker_order_id: '77', ticker: 'MSFT.US', side: 'buy', quantity: 5 }],
  },
});

describe('reconcile words', () => {
  it('names each status, kind and item', () => {
    expect(reconcileState(report()).label).toBe('Matches');
    expect(reconcileState(DRIFT)).toEqual({
      status: 'halted',
      label: 'Drift, buys halted',
      tone: 'negative',
    });
    expect(reconcileState(report({ status: 'outage' })).label).toBe('Broker unreachable');
    expect(reconcileState(report({ status: 'fault' })).label).toBe('Broker fault');
    expect(reconcileState(report({ status: 'warn' })).label).toBe('Look at it');
    expect(kindWords('eod')).toBe('End of day');
    expect(itemWords(DRIFT.items[0])).toBe('Position differs');
    expect(itemWords({ ...DRIFT.items[0], kind: 'odd_thing' })).toBe('odd thing');
    // cancelled or not: the detail says which, so the label claims neither
    expect(itemWords({ ...DRIFT.items[0], kind: 'stale_order' })).toBe(
      'Order waiting at the broker',
    );
  });
});

describe('what a difference is worth and why (REQ-EXEC-REC-13)', () => {
  const item = DRIFT.items[0];

  it('signs the difference and puts a value next to it', () => {
    expect(differenceText(item)).toMatch(/1, worth .*200/);
    expect(differenceText({ ...item, difference: 2, value: null })).toBe('+2');
    expect(differenceText({ ...item, difference: null })).toBeNull();
    // money already: no second amount
    expect(differenceText({ ...item, kind: 'cash', difference: -5, value: 5 })).not.toContain(
      'worth',
    );
  });

  it('suggests a cause, and says so when there is none', () => {
    expect(causeWords(item)).toBe('A trade made outside Stonks');
    expect(causeWords({ ...item, cause: 'corporate_action' })).toContain('split');
    expect(causeWords({ ...item, cause: null })).toBe('Not clear yet');
  });

  it('reads a side that is a word, a figure or missing', () => {
    expect([sideText(null), sideText(10), sideText('partially_filled')]).toEqual([
      'None',
      '10',
      'partially filled',
    ]);
  });
});

describe('ReconcilePanel', () => {
  let fixture: ComponentFixture<ReconcilePanel>;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  async function render(reports: ReconcileReportView[]): Promise<HTMLElement> {
    fixture = TestBed.createComponent(ReconcilePanel);
    fixture.detectChanges();
    (await nextRequest(http, '/api/reconcile/reports')).flush({
      items: reports,
      total: reports.length,
      limit: 10,
      offset: 0,
    });
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('names the portfolio, never its id (REQ-UX-COPY-4)', async () => {
    const ctx = TestBed.inject(PortfolioContextService);
    vi.spyOn(ctx, 'nameOf').mockImplementation((id) => (id === 'pf_live' ? 'Growth' : 'Portfolio'));
    const el = await render([report()]);
    expect(el.querySelector('.report-head')?.textContent).toContain('Growth');
    expect(el.textContent).not.toContain('pf_');
  });

  it('names the part below one share to sell at the broker (REQ-LEAD-BUY-10)', async () => {
    const held = report({
      external: { positions: {}, orders: [], fractions: { 'SXR8.XETRA': 0.3512 } },
    });
    const el = await render([held, report({ id: 'rec_3' })]);
    const [first, second] = [...el.querySelectorAll('.report')];
    const parts = first.querySelector('.parts')!.textContent!.replace(/\s+/g, ' ');
    expect(parts).toContain('Sell this part at your broker');
    expect(parts).toContain('SXR8.XETRA');
    expect(parts).toContain('0.3512');
    expect(second.querySelector('.parts')).toBeNull();
  });

  it('stays hidden while there is no report', async () => {
    const el = await render([]);
    expect(el.querySelector('section')).toBeNull();
  });

  it('shows drift with its items, the halt and the owner holdings kept apart', async () => {
    const el = await render([DRIFT, report()]);
    const cards = [...el.querySelectorAll('.report')];
    expect(cards.length).toBe(2);
    expect(el.querySelector('.drift')?.textContent).toContain('1 with drift');

    const drift = cards[0];
    expect(drift.getAttribute('data-state')).toBe('halted');
    expect(drift.textContent).toContain('End of day');
    expect(drift.textContent).toContain('Position differs');
    expect(drift.textContent).toContain('AAPL.US');
    expect(drift.textContent).toContain('Halt #7');
    expect(drift.textContent).toContain('2 of your own holdings or orders');

    const clean = cards[1];
    expect(clean.textContent).toContain('Matches');
    expect(clean.querySelector('.items')).toBeNull();
  });
});
