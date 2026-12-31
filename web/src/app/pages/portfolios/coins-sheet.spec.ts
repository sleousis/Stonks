import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { nextRequest, tick } from '../../../testing/http';
import { book } from '../../../testing/portfolio-fixtures';
import type { PortfolioCoinsView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { CoinsSheet, coinName, feeWords } from './coins-sheet';

const MAIN = book({ id: 'pf_1', name: 'Main' });
const URL = '/api/portfolios/pf_1/coins';
const KRAKEN = {
  name: 'kraken',
  label: 'Kraken',
  maker_bps: 40,
  taker_bps: 80,
  minimum: 0,
  max_fraction: null,
  source: 'https://www.kraken.com/features/fee-schedule',
  checked: '2026-12-22',
};
const IBKR = { ...KRAKEN, name: 'ibkr_crypto', label: 'IBKR', minimum: 1.75, max_fraction: 0.01 };

function coins(over: Partial<PortfolioCoinsView> = {}): PortfolioCoinsView {
  return {
    portfolio_id: 'pf_1',
    exchange: null,
    connection_id: null,
    quote_currency: null,
    fee_exchange: null,
    quote_currencies: ['EUR', 'USD'],
    fee_exchanges: [KRAKEN, IBKR],
    holdings: [],
    holdings_at: null,
    ...over,
  };
}

describe('CoinsSheet (REQ-LEAD-COIN-1, -13, -17)', () => {
  let controller: HttpTestingController;
  const confirm = vi.fn();

  beforeEach(() => {
    confirm.mockReset().mockResolvedValue(true);
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: ConfirmService, useValue: { confirm } },
      ],
    });
    vi.spyOn(TestBed.inject(SessionService), 'can').mockReturnValue(true);
    controller = TestBed.inject(HttpTestingController);
  });

  afterEach(() => controller.verify());

  async function opened(view: PortfolioCoinsView) {
    const fixture = TestBed.createComponent(CoinsSheet);
    fixture.detectChanges();
    void fixture.componentInstance.open(MAIN);
    (await nextRequest(controller, URL)).flush(view);
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const button = (text: string) =>
      [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === text);
    return { fixture, el, button };
  }

  it('says what an exchange charges, with its minimum and its cap', () => {
    expect(coinName('BTC-EUR.CC')).toBe('BTC');
    expect(feeWords(KRAKEN, 'EUR')).toBe(
      '0.80% for a market order, 0.40% for a limit order that waits.',
    );
    expect(feeWords(IBKR, 'USD')).toContain('1.75, but never above 1.00% of the order.');
  });

  it('saves the currency and the exchange of a portfolio with no connection', async () => {
    const { el, fixture } = await opened(coins());
    for (const [id, value] of [
      ['#coins-currency', 'EUR'],
      ['#coins-fees', 'kraken'],
    ]) {
      const select = el.querySelector<HTMLSelectElement>(id)!;
      select.value = value;
      select.dispatchEvent(new Event('change'));
    }
    fixture.detectChanges();
    expect(el.querySelector('#coins-fees-hint')!.textContent).toContain('0.80%');
    el.querySelector('form')!.dispatchEvent(new Event('submit', { cancelable: true }));
    const req = await nextRequest(controller, URL, 'PUT');
    expect(req.request.body).toEqual({ quote_currency: 'EUR', fee_exchange: 'kraken' });
    req.flush(coins({ quote_currency: 'EUR', fee_exchange: 'kraken' }));
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('form')).toBeNull();
  });

  const HELD = {
    ticker: 'BTC-EUR.CC',
    quantity: 0.5,
    managed: 0.2,
    adopted: 0,
    outside: 0.3,
    price: 50_000,
    currency: 'EUR',
  };
  const AT_KRAKEN = coins({
    exchange: 'Kraken',
    connection_id: 'con_1',
    quote_currency: 'EUR',
    fee_exchange: 'kraken',
    holdings: [HELD],
    holdings_at: '2026-12-31T06:00:00Z',
  });

  it('shows what Stonks leaves alone and hands it over only after a yes', async () => {
    const { el, button, fixture } = await opened(AT_KRAKEN);
    expect(el.querySelector('select')).toBeNull();
    expect(el.textContent).toContain('0.3 came from outside Stonks. Stonks never sells it.');
    expect(el.textContent).toContain('Your strategies may sell 0.2.');

    confirm.mockResolvedValueOnce(false);
    button('Let Stonks manage it')!.click();
    await tick();
    controller.expectNone(`${URL}/handover`);

    button('Let Stonks manage it')!.click();
    const req = await nextRequest(controller, `${URL}/handover`, 'POST');
    expect(req.request.body).toEqual({ ticker: 'BTC-EUR.CC', quantity: 0.3, action: 'adopt' });
    req.flush({ ...AT_KRAKEN, holdings: [{ ...HELD, managed: 0.5, adopted: 0.3, outside: 0 }] });
    await tick();
    fixture.detectChanges();
    expect(button('Let Stonks manage it')).toBeUndefined();

    button('Take back 0.3')!.click();
    const back = await nextRequest(controller, `${URL}/handover`, 'POST');
    expect(back.request.body).toEqual({ ticker: 'BTC-EUR.CC', quantity: 0.3, action: 'release' });
    back.flush(AT_KRAKEN);
    await tick();
  });

  it('says when nothing was read yet', async () => {
    const { el } = await opened({ ...AT_KRAKEN, holdings: [], holdings_at: null });
    expect(el.textContent).toContain('Nothing read yet. Sync the connection first.');
  });
});
