import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { TRADER } from '../../../testing/auth-fixtures';
import { nextRequest, page, tick } from '../../../testing/http';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { DataTable, type TableColumn } from '../ui/data-table/data-table';
import { TICKER_HELP } from './instrument-names.service';

interface Row {
  ticker: string;
  qty: number;
}

@Component({
  imports: [DataTable],
  template: `<app-data-table caption="Orders" [rows]="rows" [columns]="columns" [rowKey]="key" />`,
})
class Host {
  readonly rows: Row[] = [
    { ticker: 'AAPL.US', qty: 1 },
    { ticker: 'ZZZ.US', qty: 2 },
    { ticker: 'AAPL.US', qty: 3 },
  ];
  readonly key = (r: Row) => `${r.ticker}${r.qty}`;
  columns: TableColumn<Row>[] = [
    { key: 'ticker', label: 'Ticker' },
    { key: 'qty', label: 'Qty', format: 'number' },
  ];
}

const TECH = {
  id: 'wl_1',
  name: 'Tech',
  tickers: ['AAPL.US'],
  created_at: '2026-12-15T00:00:00Z',
  updated_at: '2026-12-15T00:00:00Z',
};

describe('Tickers in a table (REQ-UX-COPY-9, REQ-UX-NAV-10)', () => {
  let http: HttpTestingController;

  async function render(on: boolean, signedIn = true) {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: TICKER_HELP, useValue: on },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    if (signedIn) {
      const loading = TestBed.inject(SessionService).load();
      (await nextRequest(http, '/api/auth/me')).flush(TRADER);
      await loading;
    }
    const fixture = TestBed.createComponent(Host);
    fixture.detectChanges();
    return { fixture, el: fixture.nativeElement as HTMLElement };
  }

  afterEach(() => http.verify());

  it('asks once for the names of all rows and shows them under the codes', async () => {
    const { fixture, el } = await render(true);
    (await nextRequest(http, '/api/watchlists')).flush(page([TECH]));
    const names = await nextRequest(http, '/api/market/instrument-names');
    expect(names.request.urlWithParams).toContain('tickers=AAPL.US&tickers=ZZZ.US');
    names.flush({ names: { 'AAPL.US': 'Apple Inc' } });
    await tick();
    fixture.detectChanges();
    const cells = [...el.querySelectorAll('tbody tr td:first-child')];
    expect(cells[0].querySelector('app-ticker-name')?.textContent?.trim()).toBe('Apple Inc');
    expect(cells[1].querySelector('app-ticker-name')?.textContent?.trim()).toBe('');
    expect(cells[2].querySelector('app-ticker-name')?.textContent?.trim()).toBe('Apple Inc');
    // Watch sits in every row and says which list it means.
    const watch = cells.map((c) => c.querySelector<HTMLButtonElement>('app-watch-button button')!);
    expect(watch.map((b) => b.getAttribute('aria-pressed'))).toEqual(['true', 'false', 'true']);
    expect(watch[1].textContent?.replace(/\s+/g, ' ').trim()).toBe('Watch ZZZ.US');
  });

  it('shows the code alone when the names cannot be read, and asks again later', async () => {
    const { el } = await render(true);
    (await nextRequest(http, '/api/watchlists')).flush(page([TECH]));
    (await nextRequest(http, '/api/market/instrument-names')).flush(null, {
      status: 503,
      statusText: 'busy',
    });
    await tick();
    expect(el.querySelector('tbody td')?.textContent).toContain('AAPL.US');
    TestBed.createComponent(Host).detectChanges();
    (await nextRequest(http, '/api/market/instrument-names')).flush({ names: {} });
  });

  it('asks nothing for someone who is not signed in', async () => {
    const { el } = await render(true, false);
    await tick(5);
    expect(el.textContent).toContain('AAPL.US');
    http.match((r) => r.url.includes('/api/watchlists')).forEach((r) => r.flush(page([])));
    http.expectNone((r) => r.url.includes('instrument-names'));
  });

  it('stays plain where the app did not turn it on', async () => {
    const { el } = await render(false);
    await tick(5);
    expect(el.querySelector('app-watch-button')).toBeNull();
  });
});
