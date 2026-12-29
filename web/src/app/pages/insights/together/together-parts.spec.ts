import { provideHttpClientTesting, HttpTestingController } from '@angular/common/http/testing';
import type { Type } from '@angular/core';
import { signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { TogetherView } from '../../../api/models';
import { provideApi } from '../../../api/provide-api';
import { PortfolioContextService } from '../../../core/portfolio/portfolio-context.service';
import { nextRequest, tick } from '../../../../testing/http';
import { AlikeGrid } from './alike-grid';
import { AmountLines } from './amount-lines';
import { BasketTry } from './basket-try';
import { CompanyRiskTable } from './company-risk';
import { PairList } from './pair-list';
import { RiskLedger, listed } from './risk-ledger';
import { BASKET, TOGETHER } from './together.fixtures';
import type { TypedName } from './together-model';

const text = (el: Element | null | undefined) =>
  (el?.textContent ?? '').replace(/\s+/g, ' ').trim();

function show<T>(type: Type<T>, view: TogetherView): ComponentFixture<T> {
  TestBed.configureTestingModule({ imports: [type], providers: [provideRouter([])] });
  const fixture = TestBed.createComponent(type);
  fixture.componentRef.setInput('view', view);
  fixture.detectChanges();
  return fixture;
}

describe('AmountLines', () => {
  it('keeps both amounts when they come before the page draws again', () => {
    TestBed.configureTestingModule({
      imports: [AmountLines],
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: PortfolioContextService, useValue: { selectedId: signal(null) } },
      ],
    });
    const fixture = TestBed.createComponent(AmountLines);
    fixture.componentRef.setInput('names', [{ ticker: 'NVDA.US' }, { ticker: 'KO.US' }]);
    fixture.componentRef.setInput('label', 'Names');
    fixture.componentRef.setInput('idPrefix', 'x');
    fixture.detectChanges();
    let last: TypedName[] = [];
    fixture.componentInstance.namesChange.subscribe((names) => (last = names));
    const el = fixture.nativeElement as HTMLElement;
    ['5000', '4000'].forEach((value, i) => {
      const field = el.querySelector<HTMLInputElement>(`#x-amount-${i}`)!;
      field.value = value;
      field.dispatchEvent(new Event('input'));
    });
    expect(last).toEqual([
      { ticker: 'NVDA.US', amount: 5000 },
      { ticker: 'KO.US', amount: 4000 },
    ]);
  });
});

describe('RiskLedger', () => {
  it('puts the group that acts like one first, with its sum, then its holdings', () => {
    const el = show(RiskLedger, TOGETHER).nativeElement as HTMLElement;
    const first = el.querySelector('tbody')!;
    expect(text(first.querySelector('.sum'))).toContain('NVDA.US and AMD.US act like one');
    expect(text(first.querySelector('.sum'))).toContain('0.82 alike on average');
    expect(text(first.querySelector('.sum .money .num'))).toBe('33.0%');
    expect(text(first.querySelector('.sum .risk .num'))).toBe('66.0%');
    expect([...first.querySelectorAll('tr:not(.sum) a')].map(text)).toEqual(['NVDA.US', 'AMD.US']);
  });

  it('draws money and risk on one scale', () => {
    const el = show(RiskLedger, TOGETHER).nativeElement as HTMLElement;
    const bar = (side: string) =>
      Number.parseFloat(
        el.querySelector<HTMLElement>(`.sum .${side} .bar`)!.style.getPropertyValue('inline-size'),
      );
    expect(bar('risk')).toBe(100);
    expect(bar('money')).toBeCloseTo(50, 5);
  });

  it('marks a holding that takes risk away in words and as an outline', () => {
    const el = show(RiskLedger, TOGETHER).nativeElement as HTMLElement;
    const gold = [...el.querySelectorAll('tbody tr')].find((r) => text(r).includes('GLD.US'))!;
    expect(text(gold)).toContain('Takes risk away');
    expect(gold.querySelector('.risk .bar')!.classList).toContain('minus');
  });

  it('counts cash as money without risk, and names what has no figure with why', () => {
    const el = show(RiskLedger, TOGETHER).nativeElement as HTMLElement;
    const cash = [...el.querySelectorAll('tbody')].at(-1)!;
    expect(text(cash)).toContain('Cash');
    expect(text(cash.querySelector('.money .num'))).toBe('10.0%');
    expect(text(cash.querySelector('.risk .num'))).toBe('0.0%');
    const out = text(el.querySelector('.out'));
    expect(out).toContain('NEW.US');
    expect(out).toContain('2.0% of the money');
    expect(out).toContain('14 days of returns in this period, 40 are needed.');
  });

  it('shows only the reasons when nothing could be measured', () => {
    const el = show(RiskLedger, { ...TOGETHER, holdings: [], groups: [] })
      .nativeElement as HTMLElement;
    expect(el.querySelector('table')).toBeNull();
    expect(text(el.querySelector('.out'))).toContain('NEW.US');
  });

  it('shows a dash, never a zero, for a holding with no share of the risk', () => {
    const [first, ...rest] = TOGETHER.holdings;
    const el = show(RiskLedger, {
      ...TOGETHER,
      groups: [],
      holdings: [{ ...first, risk_share: null }, ...rest],
    }).nativeElement as HTMLElement;
    const row = [...el.querySelectorAll('tbody tr')].find((r) => text(r).includes('NVIDIA'))!;
    expect(text(row.querySelector('.risk .num'))).toBe('–');
  });

  it('names at most four and counts the rest', () => {
    expect(listed(['A'])).toBe('A');
    expect(listed(['A', 'B', 'C'])).toBe('A, B and C');
    expect(listed(['A', 'B', 'C', 'D', 'E'])).toBe('A, B, C and 2 more');
  });
});

describe('AlikeGrid', () => {
  it('has each pair once and opens on the closest', () => {
    const el = show(AlikeGrid, TOGETHER).nativeElement as HTMLElement;
    expect(el.querySelectorAll('.cell')).toHaveLength(10);
    expect(text(el.querySelector('.readout'))).toContain('AMD.US and NVDA.US');
    expect(text(el.querySelector('.readout .figure'))).toBe('0.82');
    expect(text(el.querySelector('.say'))).toBe('Very alike, 0.77 to 0.87 is likely.');
    // one stop in the tab order
    expect(el.querySelectorAll('.cell[tabindex="0"]')).toHaveLength(1);
  });

  it('moves with the arrow keys and reads the pair it lands on', () => {
    const fixture = show(AlikeGrid, TOGETHER);
    const el = fixture.nativeElement as HTMLElement;
    document.body.append(el);
    const cell = (at: string) => el.querySelector<HTMLElement>(`[data-at="${at}"]`)!;
    cell('1:0').focus();
    const press = (key: string) => {
      document.activeElement!.dispatchEvent(
        new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }),
      );
      fixture.detectChanges();
    };
    press('ArrowDown');
    press('ArrowRight');
    expect(document.activeElement).toBe(cell('2:1'));
    expect(text(el.querySelector('.readout'))).toContain('NVDA.US and SPY.US');
    expect(text(el.querySelector('.say'))).toContain('7% is the same companies');
    // past the stair there is nothing to land on
    press('ArrowRight');
    expect(document.activeElement).toBe(cell('2:1'));
    el.remove();
  });

  it('marks opposite ways apart and says each cell in words', () => {
    const el = show(AlikeGrid, TOGETHER).nativeElement as HTMLElement;
    const opposite = el.querySelector('[data-at="4:1"]')!;
    expect(opposite.classList).toContain('opposite');
    expect(opposite.getAttribute('aria-label')).toBe('GLD.US and NVDA.US: -0.28, Opposite ways');
  });
});

describe('PairList', () => {
  it('lists the closest pairs, and the least alike on request', () => {
    const fixture = show(PairList, TOGETHER);
    const el = fixture.nativeElement as HTMLElement;
    const rows = () => [...el.querySelectorAll('li')].map(text);
    expect(rows()).toHaveLength(6);
    expect(rows()[0]).toContain('AMD.US and NVDA.US');
    el.querySelectorAll<HTMLElement>('app-segmented button')[1].click();
    fixture.detectChanges();
    expect(rows()[0]).toContain('GLD.US and NVDA.US');
    expect(rows()[0]).toContain('Opposite ways');
  });
});

describe('CompanyRiskTable', () => {
  it('shows a company once, with what is held directly and through funds', () => {
    const el = show(CompanyRiskTable, TOGETHER).nativeElement as HTMLElement;
    const all = text(el);
    expect(all).toContain('The rest of SPY.US');
    expect(all).toContain('NVIDIA (NVDA.US)');
    expect(all).toContain('20.0% directly, the rest through SPY.US');
    expect(all).toContain('40 smaller companies');
    expect(all).toContain('Not split, no list of what they own: GLD.US.');
  });

  it('says when a list of holdings is old', () => {
    const [fund] = TOGETHER.funds;
    const el = show(CompanyRiskTable, { ...TOGETHER, funds: [{ ...fund, stale: true }] })
      .nativeElement as HTMLElement;
    expect(text(el)).toContain('The list is more than 120 days old.');
  });
});

describe('BasketTry', () => {
  const selected = signal<string | null>('pf_2');

  function start() {
    TestBed.configureTestingModule({
      imports: [BasketTry],
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        {
          provide: PortfolioContextService,
          useValue: { selectedId: selected, query: () => ({ portfolio_id: selected() }) },
        },
      ],
    });
    const fixture = TestBed.createComponent(BasketTry);
    fixture.componentRef.setInput('portfolio', 'pf_2');
    fixture.componentRef.setInput('span', { period: '6m', start: null, as_of: null });
    fixture.componentRef.setInput('currency', 'USD');
    fixture.detectChanges();
    return { fixture, http: TestBed.inject(HttpTestingController) };
  }
  const press = async (fixture: ComponentFixture<BasketTry>) => {
    (fixture.nativeElement as HTMLElement)
      .querySelector('form')!
      .dispatchEvent(new Event('submit', { cancelable: true }));
    await tick();
    fixture.detectChanges();
  };

  it('asks for a name and an amount before it compares', async () => {
    const { fixture } = start();
    const el = fixture.nativeElement as HTMLElement;
    await press(fixture);
    expect(text(el.querySelector('[role=alert]'))).toBe('Add at least one name to try.');
    fixture.componentInstance['names'].set([{ ticker: 'DUK.US' }]);
    await press(fixture);
    expect(text(el.querySelector('[role=alert]'))).toBe('Give an amount above zero for each name.');
  });

  it('compares the portfolio with and without it, and orders nothing', async () => {
    const { fixture, http } = start();
    const el = fixture.nativeElement as HTMLElement;
    fixture.componentInstance['names'].set([{ ticker: 'DUK.US', amount: 5000 }]);
    await press(fixture);
    const req = await nextRequest(http, '/api/insights/together', 'POST');
    expect(req.request.body).toMatchObject({
      source: 'portfolio',
      portfolio_id: 'pf_2',
      period: '6m',
      basket: [{ ticker: 'DUK.US', amount: 5000 }],
      pairs: false,
    });
    req.flush(BASKET);
    await tick();
    fixture.detectChanges();
    const rows = [...el.querySelectorAll('.changes tbody tr')].map((r) =>
      [...r.querySelectorAll('td')].map(text),
    );
    expect(rows[0]).toEqual(['2.4', '2.7']);
    expect(rows[3]).toEqual(['$10,000.00', '$5,000.00']);
    // only the basket's own names, not what is held already
    const bought = [...el.querySelectorAll('.bought li')].map(text);
    expect(bought).toHaveLength(1);
    expect(bought[0]).toMatch(/^DUK\.US ?5\.0% of the money, 3\.0% of the risk/);
    expect(bought[0]).toContain('Moves most like XEL.US (0.74)');
    expect(bought[0]).toContain('0.4% of your money is already in it through SPY.US');
    // the days can be fewer than the page's own, so they stand with the figures
    expect(text(el)).toMatch(/Both sides use the same days: 250, from .+ to .+\./);
    expect(text(el)).toContain('Nothing is ordered.');
  });

  it('gives no comparison when a name cannot be measured, and says why', async () => {
    const { fixture, http } = start();
    const el = fixture.nativeElement as HTMLElement;
    fixture.componentInstance['names'].set([{ ticker: 'NEW.US', amount: 5000 }]);
    await press(fixture);
    (await nextRequest(http, '/api/insights/together', 'POST')).flush({
      ...BASKET,
      basket: { ...BASKET.basket!, after: null, rows: [], unmeasured: ['NEW.US'] },
    });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('.changes')).toBeNull();
    expect(text(el.querySelector('.callout'))).toContain('14 days of returns');
  });
});
