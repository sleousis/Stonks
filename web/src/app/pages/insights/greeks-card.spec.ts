import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import type { PortfolioGreeksView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { nextRequest, tick } from '../../../testing/http';
import { GreeksCard } from './greeks-card';

const BOOK: PortfolioGreeksView = {
  mode: 'paper',
  live: false,
  portfolio_id: 'pf_2',
  base_currency: 'EUR',
  as_of: '2026-03-31',
  option_positions: 2,
  oldest_quote: '2026-03-30',
  dollar_delta: 9500,
  dollar_gamma: -120,
  vega: -40,
  theta: 12,
  by_underlying: [
    {
      underlying: 'AAPL.US',
      shares: 100,
      option_positions: 1,
      dollar_delta: 9500,
      dollar_gamma: -120,
      vega: -40,
      theta: 12,
    },
  ],
  unknown: ['MSFT.US:2027-01-15:C:999'],
};

describe('GreeksCard', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        {
          provide: PortfolioContextService,
          useValue: { selectedId: signal('pf_2'), query: () => ({ portfolio_id: 'pf_2' }) },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  async function render(body: PortfolioGreeksView): Promise<HTMLElement> {
    const fixture = TestBed.createComponent(GreeksCard);
    fixture.componentRef.setInput('portfolio', 'pf_2');
    fixture.detectChanges();
    const req = await nextRequest(http, '/api/risk/greeks');
    expect(req.request.urlWithParams).toContain('portfolio_id=pf_2');
    req.flush(body);
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('shows the four sums in the base currency, and each underlying', async () => {
    const el = await render(BOOK);
    const sums = el.querySelector('.greeks')!.textContent ?? '';
    for (const word of ['Dollar delta', 'Dollar gamma', 'Vega', 'Theta']) {
      expect(sums).toContain(word);
    }
    expect(sums).toContain('€9,500');
    expect(el.querySelector('app-data-table')!.textContent).toContain('AAPL.US');
  });

  it('names what could not be priced', async () => {
    const el = await render(BOOK);
    const note = el.querySelector('app-left-out-note')!;
    expect(note.textContent).toContain('Partial');
    expect(note.textContent).toContain('1 left out, because there is no price');
    expect(note.textContent).toContain('MSFT.US:2027-01-15:C:999');
  });

  it('says one sentence for a portfolio with no options', async () => {
    const el = await render({ ...BOOK, option_positions: 0, by_underlying: [], unknown: [] });
    expect(el.textContent).toContain('This portfolio holds no options.');
    expect(el.querySelector('.greeks')).toBeNull();
  });
});
