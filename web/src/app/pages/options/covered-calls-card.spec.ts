import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { CoveredCallRowView, CoveredCallsView } from '../../api/models';
import { OptionsService } from '../../api/options.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { CoveredCallsCard, callText } from './covered-calls-card';

const OK: CoveredCallRowView = {
  underlying: 'AAPL.US',
  currency: 'USD',
  shares: 250,
  status: 'ok',
  as_of: '2026-03-31',
  spot: 200,
  contracts: 2,
  contract_id: 'AAPL.US:2026-05-01:C:210',
  strike: 210,
  expiry: '2026-05-01',
  days: 31,
  delta: 0.3,
  premium: 3,
  premium_yield: 0.015,
  annualized_yield: 0.1766,
  income: 600,
};
const VIEW: CoveredCallsView = {
  portfolio_id: 'pf_default',
  delta: 0.3,
  dte: 30,
  rows: [
    OK,
    { underlying: 'MSFT.US', shares: 50, status: 'no_chain', contracts: 0, income: 0 },
    { ...OK, underlying: 'KO.US', shares: 60, status: 'too_few_shares', contracts: 0, income: 0 },
  ],
  income: 600,
};

describe('CoveredCallsCard', () => {
  it('names the call or the reason there is none', () => {
    expect(callText(OK)).toContain('210.00 call');
    expect(callText({ ...OK, status: 'no_chain' })).toBe('No stored chain');
    expect(callText({ ...OK, status: 'no_call' })).toBe('No liquid call near these targets');
  });

  it('shows a row per holding and asks again when the delta changes', async () => {
    const calls: [number, number][] = [];
    TestBed.configureTestingModule({
      imports: [CoveredCallsCard],
      providers: [
        {
          provide: PortfolioContextService,
          useValue: { state: signal('ready'), noBook: () => false, selectedId: () => 'pf_default' },
        },
        {
          provide: OptionsService,
          useValue: {
            coveredCalls: (d: number, n: number) => {
              calls.push([d, n]);
              return Promise.resolve(VIEW);
            },
          },
        },
      ],
    });
    const fixture = TestBed.createComponent(CoveredCallsCard);
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    const rows = [...el.querySelectorAll('tbody tr')];
    expect(rows.length).toBe(3);
    expect(rows[0].textContent).toContain('1.50%');
    expect(rows[0].textContent).toContain('$600.00');
    expect(rows[1].textContent).toContain('No stored chain');
    expect(rows[2].textContent).toContain('Under 100 shares');
    expect(calls).toEqual([[0.3, 30]]);
    const select = el.querySelector<HTMLSelectElement>('#cc-delta')!;
    select.value = '0.4';
    select.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    await fixture.whenStable();
    expect(calls.at(-1)).toEqual([0.4, 30]);
  });

  it('asks nothing for a trader with no portfolio', async () => {
    let asked = 0;
    TestBed.configureTestingModule({
      imports: [CoveredCallsCard],
      providers: [
        provideRouter([]),
        {
          provide: PortfolioContextService,
          useValue: { state: signal('ready'), noBook: () => true, selectedId: () => null },
        },
        {
          provide: OptionsService,
          useValue: { coveredCalls: () => (asked++, Promise.resolve(VIEW)) },
        },
      ],
    });
    const fixture = TestBed.createComponent(CoveredCallsCard);
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(asked).toBe(0);
    expect(fixture.nativeElement.querySelector('app-no-book')).not.toBeNull();
  });
});
