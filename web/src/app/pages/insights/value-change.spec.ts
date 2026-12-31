import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed, type ComponentFixture } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { ValueChangeView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { nextRequest, tick } from '../../../testing/http';
import { VALUE_CHANGE } from './insights.fixtures';
import { ValueChange, causeLines } from './value-change';

const URL_ = '/api/insights/value-change';

describe('ValueChange (REQ-PORT-PNL-22)', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<ValueChange>;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        {
          provide: PortfolioContextService,
          useValue: { selectedId: signal('pf_2'), query: () => ({ portfolio_id: 'pf_2' }) },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  async function render(body: ValueChangeView): Promise<HTMLElement> {
    fixture = TestBed.createComponent(ValueChange);
    fixture.componentRef.setInput('portfolio', 'pf_2');
    fixture.detectChanges();
    (await nextRequest(http, URL_)).flush(body);
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }
  const line = (el: HTMLElement, cause: string) =>
    el.querySelector(`[data-cause="${cause}"]`)?.textContent ?? '';
  const block = (el: HTMLElement, selector: string) =>
    el.querySelector(`.statement ${selector}`)?.textContent ?? '';

  it('goes from the first value to the last, cause by cause', async () => {
    const el = await render(VALUE_CHANGE);
    expect(block(el, '.edge')).toContain('$100,000.00');
    expect(line(el, 'price')).toContain('+$900.00');
    expect(line(el, 'exchange_rates')).toContain('-$40.00');
    expect(line(el, 'trades')).toContain('+$120.00');
    expect(line(el, 'dividends')).toContain('+$30.00');
    expect(line(el, 'costs')).toContain('-$20.00');
    expect(line(el, 'costs')).toContain('Fees -\u2060$12.00, slippage -\u2060$5.00');
    expect(line(el, 'cash')).toContain('+$5.00');
    expect(block(el, '.edge:last-child')).toContain('$106,000.00');
  });

  it('keeps money moved in out of the gain', async () => {
    const el = await render(VALUE_CHANGE);
    expect(block(el, '.sum')).toContain('+$1,000.00');
    expect(block(el, '.moved')).toContain('+$5,000.00');
    expect(block(el, '.moved')).toContain('Never a gain');
    expect(el.querySelector('.moved .gain')).toBeNull();
    const table = el.querySelector('app-data-table')!.textContent ?? '';
    expect(table).toContain('AAPL.US');
    expect(table).toContain('Cash, no holding');
    expect(table).not.toContain('5,007');
    expect(table).not.toContain('5,000');
  });

  it('says what is left over and why', async () => {
    const el = await render(VALUE_CHANGE);
    expect(line(el, 'unexplained')).toContain('+$5.00');
    expect(el.querySelector('.reasons')?.textContent).toContain(
      '+$5.00: cash moved with no entry behind it',
    );
  });

  it('names each place when two leftovers cancel, and the missing prices', async () => {
    const el = await render({
      ...VALUE_CHANGE,
      unexplained: { shares: 50, cash: 0, prices: -50, currency: 'USD' },
      unpriced: ['XYZ.US'],
      fx_missing: ['GBP'],
    });
    const said = el.querySelector('.reasons')?.textContent ?? '';
    expect(said).toContain('+$50.00: shares came or went');
    expect(said).toContain('-\u2060$50.00: the saved values');
    expect(said).toContain('XYZ.US');
    expect(said).toContain('No exchange rate from GBP to USD');
  });

  it('shows no gain when a deposit could not be converted', async () => {
    const el = await render({ ...VALUE_CHANGE, gain: null, fx_missing: ['JPY'] });
    expect(block(el, '.sum')).not.toMatch(/\d/);
    expect(el.querySelector('.reasons')?.textContent).toContain(
      'Money you moved in or out could not be converted',
    );
    const rows = [...el.querySelectorAll('app-data-table tbody tr')];
    const account = rows.find((r) => r.textContent?.includes('Cash, no holding'));
    expect(account?.querySelectorAll('td, th')[1]?.textContent).not.toMatch(/\d/);
  });

  it('shows no gain when cash went up with no listed reason (REQ-LEAD-CASH-5)', async () => {
    const el = await render({ ...VALUE_CHANGE, gain: null, unconfirmed: 500 });
    expect(block(el, '.sum')).not.toMatch(/\d/);
    const reasons = el.querySelector('.reasons')?.textContent;
    expect(reasons).toContain('500');
    expect(reasons).toContain('not confirmed as a deposit');
    expect(reasons).not.toContain('could not be converted');
  });

  it('says so when nothing is left over', async () => {
    const el = await render({
      ...VALUE_CHANGE,
      parts: { ...VALUE_CHANGE.parts!, unexplained: -1e-9 },
      unexplained: { shares: 0, cash: -1e-9, prices: 0, currency: 'USD' },
    });
    expect(line(el, 'unexplained')).toContain('$0.00');
    expect(line(el, 'unexplained')).not.toContain('-$0.00');
    expect(line(el, 'unexplained')).toContain('Every change is accounted for');
    expect(el.querySelector('.reasons')).toBeNull();
  });

  it('asks for the picked period and keeps the last answer meanwhile', async () => {
    const el = await render(VALUE_CHANGE);
    [...el.querySelectorAll<HTMLButtonElement>('[role="radio"]')]
      .find((b) => b.textContent?.trim() === '1M')!
      .click();
    fixture.detectChanges();
    const req = await nextRequest(http, URL_);
    expect(req.request.urlWithParams).toContain('period=1m');
    fixture.detectChanges();
    expect(el.querySelector('.statement.stale')).not.toBeNull();
    req.flush({
      ...VALUE_CHANGE,
      period: '1m',
      start_day: null,
      start_value: null,
      change: null,
      gain: null,
      parts: null,
      costs: null,
      unexplained: null,
      holdings: [],
      account: null,
    });
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('Not enough history for this period');
    expect(el.querySelector('.statement')).toBeNull();
  });

  it('shows an error with a retry', async () => {
    fixture = TestBed.createComponent(ValueChange);
    fixture.componentRef.setInput('portfolio', 'pf_2');
    fixture.detectChanges();
    (await nextRequest(http, URL_)).flush(
      { detail: 'database is busy' },
      { status: 503, statusText: 'Unavailable' },
    );
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    el.querySelector<HTMLButtonElement>('app-error-state button')!.click();
    fixture.detectChanges();
    (await nextRequest(http, URL_)).flush(VALUE_CHANGE);
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('.statement')).not.toBeNull();
  });

  it('draws each bar from where the last one ended', () => {
    const none = { exchange_rates: 0, dividends: 0, cash: 0, deposits: 900, unexplained: 0 };
    const lines = causeLines(
      { ...none, price: 100, trades: -150, costs: -50, total: 800, currency: 'USD' },
      {},
    );
    const at = (key: string) => lines.find((l) => l.key === key)!;
    // The running total goes 0, 100, -50, -100: a span of 200.
    expect([at('price').left, at('price').width]).toEqual([50, 50]);
    expect([at('trades').left, at('trades').width]).toEqual([25, 75]);
    expect([at('costs').left, at('costs').width]).toEqual([0, 25]);
  });

  it('draws no bar for a rounding rest that reads $0.00 (U-04)', () => {
    const none = { price: 0, trades: 0, exchange_rates: 0, dividends: 0, costs: 0, cash: 0 };
    const lines = causeLines(
      { ...none, deposits: 500, unexplained: -4e-13, total: 500, currency: 'USD' },
      {},
    );
    expect(lines.map((l) => l.width)).toEqual(lines.map(() => 0));
  });
});
