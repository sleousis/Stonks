import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { PriceAlertView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { nextRequest, page, tick } from '../../../testing/http';
import { TickerAlerts, alertsOn } from './ticker-alerts';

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

describe('alertsOn', () => {
  it('keeps the alerts on the ticker and on the lists it is in', () => {
    const lists: Record<string, string[]> = { wl_1: ['AAA.US'], wl_2: ['BBB.US'] };
    const all = [
      alert(),
      alert({ id: 'pa_2', ticker: 'BBB.US' }),
      alert({ id: 'pa_3', target_kind: 'watchlist', ticker: null, watchlist_id: 'wl_1' }),
      alert({ id: 'pa_4', target_kind: 'watchlist', ticker: null, watchlist_id: 'wl_2' }),
    ];
    expect(alertsOn(all, 'AAA.US', (id) => lists[id] ?? []).map((a) => a.id)).toEqual([
      'pa_1',
      'pa_3',
    ]);
  });
});

describe('TickerAlerts', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  it('marks the alert a notification opened the page for (REQ-NOTIF-PRICE-10)', async () => {
    const fixture = TestBed.createComponent(TickerAlerts);
    fixture.componentRef.setInput('ticker', 'AAA.US');
    fixture.componentRef.setInput('highlight', 'pa_2');
    fixture.detectChanges();
    (await nextRequest(http, '/api/price-alerts')).flush(
      page([alert(), alert({ id: 'pa_2', level: 300 }), alert({ id: 'pa_9', ticker: 'ZZZ.US' })]),
    );
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
    const el = fixture.nativeElement as HTMLElement;
    const items = [...el.querySelectorAll<HTMLElement>('li[data-alert]')];
    expect(items.map((li) => li.dataset['alert'])).toEqual(['pa_1', 'pa_2']);
    const picked = el.querySelector<HTMLElement>('li.picked')!;
    expect(picked.dataset['alert']).toBe('pa_2');
    expect(picked.getAttribute('aria-current')).toBe('true');
    expect(picked.textContent).toContain('This alert fired');
    expect(el.querySelector('#price-alerts')).not.toBeNull();
  });

  it('says when there is no alert on the ticker', async () => {
    const fixture = TestBed.createComponent(TickerAlerts);
    fixture.componentRef.setInput('ticker', 'AAA.US');
    fixture.detectChanges();
    (await nextRequest(http, '/api/price-alerts')).flush(page([]));
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
    expect((fixture.nativeElement as HTMLElement).textContent).toContain(
      'No price alerts on AAA.US.',
    );
  });
});
