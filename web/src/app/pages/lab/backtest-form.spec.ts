import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { TRADER } from '../../../testing/auth-fixtures';
import {
  setTickers,
  setUnresolved,
  submitButton,
  tickerChips,
} from '../../../testing/ticker-field';
import { nextRequest, tick } from '../../../testing/http';
import { CATALOG, MOMENTUM } from '../../../testing/lab-fixtures';
import type { BacktestRequest, MeView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { BacktestFormView } from './backtest-form';

describe('BacktestFormView', () => {
  let fixture: ComponentFixture<BacktestFormView>;
  let controller: HttpTestingController;
  let el: HTMLElement;
  let emitted: BacktestRequest[];

  beforeEach(() => {
    emitted = [];
    TestBed.configureTestingModule({
      imports: [BacktestFormView],
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    controller = TestBed.inject(HttpTestingController);
  });

  afterEach(() => controller.verify());

  async function create(me: MeView = TRADER): Promise<void> {
    const loading = TestBed.inject(SessionService).load();
    (await nextRequest(controller, '/api/auth/me')).flush(me);
    await loading;
    fixture = TestBed.createComponent(BacktestFormView);
    fixture.componentRef.setInput('classes', CATALOG);
    fixture.componentRef.setInput('costModels', [
      { name: 'realistic', description: 'Retail fees and spread.', settings: {} },
    ]);
    fixture.componentInstance.submitted.subscribe((r) => emitted.push(r));
    el = fixture.nativeElement;
    fixture.detectChanges();
  }

  function type(selector: string, value: string): void {
    const node = el.querySelector<HTMLInputElement>(selector)!;
    node.value = value;
    node.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  function choose(selector: string, value: string): void {
    const node = el.querySelector<HTMLSelectElement>(selector)!;
    node.value = value;
    node.dispatchEvent(new Event('change'));
    fixture.detectChanges();
  }

  function submit(): void {
    submitButton(el).click();
    fixture.detectChanges();
  }

  it('starts from the tickers of a watchlist opened in the lab', async () => {
    await create();
    fixture.componentRef.setInput('tickers', 'AAPL.US, MSFT.US');
    fixture.detectChanges();
    expect(tickerChips(el, 'bt-tickers')).toEqual(['AAPL.US', 'MSFT.US']);
  });

  it('emits the request with parameters, tickers and flat costs', async () => {
    await create();
    el.querySelector<HTMLInputElement>(`input[value="${MOMENTUM.class_path}"]`)!.click();
    fixture.detectChanges();
    setTickers(fixture, 'bt-tickers', ['AAPL.US']);
    type('#bt-param-lookback_days', '40');
    choose('#bt-cost', 'flat');
    type('#bt-slippage', '3');
    submit();
    expect(emitted).toHaveLength(1);
    expect(emitted[0]).toMatchObject({
      strategy: { class_path: MOMENTUM.class_path, params: { lookback_days: 40 } },
      universe: ['AAPL.US'],
      slippage_bps: 3,
      fee_per_trade: 0,
    });
    expect(emitted[0].cost_model).toBeUndefined();
  });

  it('sends the IBKR fees a person picks', async () => {
    await create();
    fixture.componentRef.setInput('costModels', [
      { name: 'ibkr_tiered', description: 'IBKR Pro Tiered commissions.', settings: {} },
      { name: 'ibkr_fixed', description: 'IBKR Pro Fixed commissions.', settings: {} },
    ]);
    fixture.detectChanges();
    el.querySelector<HTMLInputElement>(`input[value="${MOMENTUM.class_path}"]`)!.click();
    fixture.detectChanges();
    setTickers(fixture, 'bt-tickers', ['AAPL.US']);
    for (const preset of ['ibkr_tiered', 'ibkr_fixed']) {
      choose('#bt-cost', preset);
      submit();
    }
    expect(emitted.map((r) => r.cost_model)).toEqual(['ibkr_tiered', 'ibkr_fixed']);
  });

  it('sends the test currency only when a person picks one', async () => {
    await create();
    el.querySelector<HTMLInputElement>(`input[value="${MOMENTUM.class_path}"]`)!.click();
    fixture.detectChanges();
    setTickers(fixture, 'bt-tickers', ['AAPL.US']);
    submit();
    choose('#bt-currency', 'EUR');
    submit();
    expect(emitted[0]).not.toHaveProperty('account_currency');
    expect(emitted[1].account_currency).toBe('EUR');
  });

  it('asks whose fees coins pay only when the test has a coin (REQ-LEAD-COIN-1)', async () => {
    await create();
    el.querySelector<HTMLInputElement>(`input[value="${MOMENTUM.class_path}"]`)!.click();
    fixture.detectChanges();
    setTickers(fixture, 'bt-tickers', ['AAPL.US']);
    fixture.detectChanges();
    expect(el.querySelector('#bt-coin-fees')).toBeNull();
    setTickers(fixture, 'bt-tickers', ['BTC-EUR.CC']);
    fixture.detectChanges();
    expect(el.querySelector('#bt-coin-fees')).not.toBeNull();
    (await nextRequest(controller, '/api/lab/crypto-exchanges')).flush([
      {
        name: 'kraken',
        label: 'Kraken Pro spot',
        maker_bps: 40,
        taker_bps: 80,
        minimum: 0,
        max_fraction: null,
        source: '',
        checked: '',
      },
    ]);
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('#bt-coin-fees')!.textContent).toContain('Kraken Pro spot');
    submit();
    expect(emitted[0]).not.toHaveProperty('crypto_exchange');
    fixture.componentInstance['patch']({ coinFees: 'kraken' });
    submit();
    expect(emitted[1].crypto_exchange).toBe('kraken');
  });

  it('blocks an incomplete form and says what to fix', async () => {
    await create();
    submit();
    expect(emitted).toEqual([]);
    expect(el.textContent).toContain('Pick a strategy.');
    expect(el.textContent).toContain('Fix the 2 highlighted fields to run it.');
  });

  it('holds the run while a typed ticker matches no instrument', async () => {
    await create();
    el.querySelector<HTMLInputElement>(`input[value="${MOMENTUM.class_path}"]`)!.click();
    fixture.detectChanges();
    setTickers(fixture, 'bt-tickers', ['AAPL.US']);
    setUnresolved(fixture, 'bt-tickers', ['ZZZQ']);
    submit();
    expect(emitted).toEqual([]);
    expect(el.querySelector('#bt-tickers-error')?.textContent).toContain(
      'ZZZQ matches no instrument. Fix or remove it.',
    );
    setUnresolved(fixture, 'bt-tickers', []);
    submit();
    expect(emitted).toHaveLength(1);
  });

  it('offers fills at stored trades for bars shorter than a day (REQ-LEAD-TICK-4)', async () => {
    await create();
    fixture.componentRef.setInput('intervals', [
      { code: '1d', seconds: 86_400 },
      { code: '5m', seconds: 300 },
    ]);
    fixture.detectChanges();
    expect(el.querySelector('#bt-fill-from')).toBeNull();
    el.querySelector<HTMLInputElement>(`input[value="${MOMENTUM.class_path}"]`)!.click();
    fixture.detectChanges();
    setTickers(fixture, 'bt-tickers', ['AAPL.US']);
    choose('#bt-interval', '5m');
    expect(el.querySelector('#bt-fill-from-hint')?.textContent).toContain('estimated from the bar');
    choose('#bt-fill-from', 'trades');
    submit();
    expect(emitted.at(-1)?.fill_from).toBe('trades');
  });

  it('explains the default costs without server setting names', async () => {
    await create();
    const hint = el.querySelector('#bt-cost-hint')!.textContent!;
    expect(hint).toContain('your admin set up');
    expect(hint).not.toMatch(/\[[a-z_.]+\]/);
    choose('#bt-cost', 'realistic');
    expect(el.querySelector('#bt-cost-hint')!.textContent).toContain('Retail fees and spread.');
  });

  it('shows a note instead of Run to someone without lab access', async () => {
    await create({ ...TRADER, role: 'viewer', scopes: ['read'] });
    expect(() => submitButton(el)).toThrow('No submit button');
    expect(el.querySelector('.permission-note')?.textContent).toContain(
      'This needs the Trader role. Ask an admin to give it to you.',
    );
  });
});
