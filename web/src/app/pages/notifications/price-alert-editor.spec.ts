import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { PriceAlertQuote, PriceAlertView, WatchlistView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { nextRequest, tick } from '../../../testing/http';
import { setTickers } from '../../../testing/ticker-field';
import { PriceAlertEditor } from './price-alert-editor';
import { conditionText, targetText } from './price-alert-text';

function alert(over: Partial<PriceAlertView> = {}): PriceAlertView {
  return {
    id: 'pa_1',
    name: null,
    target_kind: 'ticker',
    ticker: 'AAA.US',
    watchlist_id: null,
    condition: 'crosses_above',
    level: 250,
    currency: 'USD',
    pct: null,
    window_days: null,
    enabled: true,
    created_at: '2026-09-20T10:00:00Z',
    updated_at: '2026-09-20T10:00:00Z',
    ...over,
  };
}

const TECH: WatchlistView = {
  id: 'wl_1',
  name: 'Tech',
  tickers: ['AAA.US', 'BBB.US'],
  created_at: '2026-09-01T00:00:00Z',
  updated_at: '2026-09-01T00:00:00Z',
};

describe('PriceAlertEditor', () => {
  let fixture: ComponentFixture<PriceAlertEditor>;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    vi.spyOn(session, 'can').mockReturnValue(true);
    vi.spyOn(session, 'whyNot').mockReturnValue(null);
    fixture = TestBed.createComponent(PriceAlertEditor);
    fixture.componentRef.setInput('watchlists', [TECH]);
    fixture.detectChanges();
  });

  afterEach(() => http.verify());

  const el = () => fixture.nativeElement as HTMLElement;
  function type(selector: string, value: string) {
    const input = el().querySelector<HTMLInputElement>(selector)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }
  function pick(group: string, label: string) {
    [...el().querySelectorAll<HTMLButtonElement>(`[aria-label="${group}"] [role="radio"]`)]
      .find((b) => b.textContent?.trim() === label)!
      .click();
    fixture.detectChanges();
  }
  const submit = () => el().querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
  /** Answer the editor's last-close lookup (REQ-NOTIF-PRICE-15). */
  async function quote(over: Partial<PriceAlertQuote> = {}) {
    const req = await nextRequest(http, '/api/price-alerts/quote');
    req.flush({
      ticker: 'AAA.US',
      has_prices: true,
      last_close: 175.5,
      last_close_on: '2026-09-25',
      currency: 'USD',
      known: true,
      ...over,
    });
    await tick();
    fixture.detectChanges();
    return req;
  }

  it('says what is missing', async () => {
    submit();
    fixture.detectChanges();
    expect(el().querySelector('#pa-ticker-error')?.textContent).toContain('Enter a ticker');
    expect(el().querySelector('#pa-level-error')?.textContent).toContain('above zero');
    await tick(5);
    expect(http.match(() => true)).toHaveLength(0);
  });

  it('makes a crossing alert on one ticker', async () => {
    const saved = vi.fn();
    fixture.componentInstance.saved.subscribe(saved);
    setTickers(fixture, 'pa-ticker', ['AAA.US']);
    const asked = await quote();
    expect(asked.request.urlWithParams).toContain('ticker=AAA.US');
    // The last close, its day and currency next to the level.
    expect(el().querySelector('.quote')?.textContent).toMatch(/Last close (US)?\$175\.50 on/);
    pick('Fires when the price', 'Falls below');
    type('#pa-level', '180');
    submit();
    const req = await nextRequest(http, '/api/price-alerts', 'POST');
    expect(req.request.body).toEqual({
      condition: 'crosses_below',
      ticker: 'AAA.US',
      watchlist_id: null,
      level: 180,
      pct: null,
      window_days: null,
      days_ahead: null,
      name: null,
      enabled: true,
      // A new alert fires once by default (REQ-NOTIF-PRICE-8).
      trigger_mode: 'once',
      cooldown_hours: null,
      expires_on: null,
      if_no_prices: 'refuse',
    });
    req.flush(alert({ condition: 'crosses_below', level: 180 }));
    await tick();
    expect(saved).toHaveBeenCalled();
    fixture.detectChanges();
    expect(el().querySelector<HTMLInputElement>('#pa-level')!.value).toBe('');
  });

  it('offers ticker suggestions in the ticker field', () => {
    const input = el().querySelector<HTMLInputElement>('#pa-ticker-input')!;
    expect(input.getAttribute('role')).toBe('combobox');
    expect(el().querySelector('#pa-ticker-label')?.textContent?.trim()).toBe('Ticker');
  });

  it('makes a move alert on a watchlist', async () => {
    pick('Watch', 'One of my lists');
    const select = el().querySelector<HTMLSelectElement>('#pa-watchlist')!;
    select.value = 'wl_1';
    select.dispatchEvent(new Event('change'));
    pick('Fires when the price', 'Moves by');
    type('#pa-pct', '8');
    type('#pa-days', '5');
    type('#pa-name', 'Tech swings');
    submit();
    const req = await nextRequest(http, '/api/price-alerts', 'POST');
    expect(req.request.body).toMatchObject({
      condition: 'moves_pct',
      ticker: null,
      watchlist_id: 'wl_1',
      level: null,
      pct: 8,
      window_days: 5,
      name: 'Tech swings',
    });
    req.flush(alert({ condition: 'moves_pct', pct: 8, window_days: 5 }));
    await tick();
  });

  it('makes an earnings alert with its own lead time (REQ-NOTIF-EVENT-3)', async () => {
    pick('Tell me about', 'Earnings');
    setTickers(fixture, 'pa-ticker', ['AAA.US']);
    expect(el().querySelector('#pa-level')).toBeNull();
    expect(el().querySelector('[aria-label="Fires when the price"]')).toBeNull();
    pick('How often', 'Every time');
    expect(el().querySelector('#pa-cooldown')).toBeNull();
    type('#pa-ahead', '31');
    submit();
    await tick();
    fixture.detectChanges();
    expect(el().querySelector('#pa-ahead-error')?.textContent).toContain('1 to 30');
    type('#pa-ahead', '10');
    submit();
    const req = await nextRequest(http, '/api/price-alerts', 'POST');
    expect(req.request.body).toMatchObject({
      condition: 'earnings_within',
      days_ahead: 10,
      level: null,
      pct: null,
      window_days: null,
      trigger_mode: 'every',
      cooldown_hours: null,
    });
    // A date needs no price, so nothing asks for one.
    http.expectNone((r) => r.url.includes('/quote'));
    req.flush(alert({ condition: 'earnings_within', level: null, days_ahead: 10 }));
    await tick();
  });

  it('opens an event alert with its lead time', () => {
    fixture.componentRef.setInput(
      'editing',
      alert({ condition: 'ex_dividend_within', level: null, days_ahead: 3 }),
    );
    fixture.detectChanges();
    expect(el().querySelector<HTMLInputElement>('#pa-ahead')?.value).toBe('3');
    expect(el().querySelector('.fixed')?.textContent).toContain('goes ex-dividend soon');
  });

  it('warns when the ticker has no prices and fetches them on save', async () => {
    setTickers(fixture, 'pa-ticker', ['NEW.US']);
    await quote({ ticker: 'NEW.US', has_prices: false, last_close: null, last_close_on: null });
    expect(el().querySelector('.quote.warn')?.textContent).toContain(
      'Stonks has no prices for NEW.US yet',
    );
    type('#pa-level', '11');
    submit();
    const req = await nextRequest(http, '/api/price-alerts', 'POST');
    expect(req.request.body).toMatchObject({ ticker: 'NEW.US', if_no_prices: 'fetch' });
    req.flush(alert({ ticker: 'NEW.US', level: 11, fetch_job_id: 'job_1' }));
    await tick();
  });

  it('makes an every-time alert with a cooldown and an end date', async () => {
    setTickers(fixture, 'pa-ticker', ['AAA.US']);
    await quote();
    type('#pa-level', '300');
    pick('How often', 'Every time');
    type('#pa-cooldown', '48');
    type('#pa-ends', '2027-06-30');
    submit();
    const req = await nextRequest(http, '/api/price-alerts', 'POST');
    expect(req.request.body).toMatchObject({
      trigger_mode: 'every',
      cooldown_hours: 48,
      expires_on: '2027-06-30',
    });
    req.flush(alert({ trigger_mode: 'every', cooldown_hours: 48, expires_on: '2027-06-30' }));
    await tick();
  });

  it('checks the percent and the days', async () => {
    pick('Fires when the price', 'Moves by');
    setTickers(fixture, 'pa-ticker', ['AAA.US']);
    await quote();
    type('#pa-pct', '0');
    type('#pa-days', '1.5');
    submit();
    fixture.detectChanges();
    expect(el().querySelector('#pa-pct-error')).not.toBeNull();
    expect(el().querySelector('#pa-days-error')?.textContent).toContain('whole days');
  });

  it('changes only the thresholds of an alert', async () => {
    fixture.componentRef.setInput('editing', alert({ name: 'Breakout' }));
    fixture.detectChanges();
    await quote();
    expect(el().querySelector('#pa-ticker-input')).toBeNull();
    expect(el().querySelector('.fixed')?.textContent).toContain('AAA.US');
    expect(el().querySelector('.fixed')?.textContent).toContain('rises above');
    expect(el().querySelector<HTMLInputElement>('#pa-level')!.value).toBe('250');
    type('#pa-level', '260');
    submit();
    const req = await nextRequest(http, '/api/price-alerts/pa_1', 'PATCH');
    expect(req.request.body).toEqual({
      level: 260,
      pct: null,
      window_days: null,
      days_ahead: null,
      name: 'Breakout',
      trigger_mode: 'once',
      cooldown_hours: null,
      expires_on: null,
    });
    req.flush(alert({ level: 260 }));
    await tick();
  });
});

describe('price alert words', () => {
  it('reads a rule in plain words', () => {
    expect(conditionText(alert())).toMatch(/^Rises above (US)?\$250\.00$/);
    expect(conditionText(alert({ condition: 'moves_pct', pct: 8, window_days: 1 }))).toBe(
      'Moves 8% either way in 1 day',
    );
    expect(targetText(alert({ target_kind: 'watchlist', watchlist_id: 'wl_1' }), [TECH])).toBe(
      'Every ticker in Tech',
    );
    expect(targetText(alert({ target_kind: 'watchlist', watchlist_id: 'gone' }), [])).toBe(
      'Every ticker in a list',
    );
  });
});
