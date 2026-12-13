import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { Page, StatementFlagView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import { setTickers } from '../../../testing/ticker-field';
import { DataQualityPage } from './data-quality.page';

const FLAGS: Page<StatementFlagView> = {
  items: [
    {
      ticker: 'AAPL.US',
      period_end: '2025-12-31',
      frequency: 'quarterly',
      check_id: 'balance_identity',
      severity: 'error',
      detail: 'assets differ from liabilities plus equity by 12%',
      flagged_at: '2026-09-25T06:00:00Z',
    },
  ],
  total: 1,
  limit: 50,
  offset: 0,
};

describe('DataQualityPage', () => {
  let fixture: ComponentFixture<DataQualityPage>;
  let http: HttpTestingController;
  let el: HTMLElement;

  async function settle(): Promise<void> {
    await tick();
    fixture.detectChanges();
    await tick();
    fixture.detectChanges();
  }

  beforeEach(async () => {
    TestBed.configureTestingModule({
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(DataQualityPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
    // The prices set aside have their own spec (set-aside-panel.spec.ts).
    (await nextRequest(http, '/api/data/quarantine')).flush({
      items: [],
      total: 0,
      limit: 50,
      offset: 0,
    });
  });

  afterEach(() => http.verify());

  it('lists flags with the ticker linked to the data page', async () => {
    const req = await nextRequest(http, '/api/statements/flags');
    expect(req.request.urlWithParams).toContain('limit=50');
    req.flush(FLAGS);
    await settle();
    expect(el.textContent).toContain('1 report period has figures that do not add up');
    expect(el.textContent).toContain('Balance identity');
    // What does not add up sits in the flag's detail.
    el.querySelector<HTMLButtonElement>('.row-toggle')!.click();
    await settle();
    expect(el.textContent).toContain('assets differ');
    const link = el.querySelector<HTMLAnchorElement>('app-data-table a')!;
    expect(link.getAttribute('href')).toBe('/data?instrument=AAPL.US');
    // A view of System > Data, beside Prices and Backfill.
    expect(el.querySelector('app-data-tabs a[href="/data/backfill"]')).not.toBeNull();
  });

  it('lists the prices set aside under the statement flags (REQ-DATA-QUAL-11)', async () => {
    (await nextRequest(http, '/api/statements/flags')).flush(FLAGS);
    await settle();
    expect(el.querySelector('app-set-aside-panel h2')?.textContent).toContain('Prices set aside');
  });

  it('filters by ticker and severity and says when nothing matches', async () => {
    (await nextRequest(http, '/api/statements/flags')).flush(FLAGS);
    await settle();

    // The shared ticker field applies at once: no Filter button (F89).
    expect([...el.querySelectorAll('button')].some((b) => b.textContent?.trim() === 'Filter')).toBe(
      false,
    );
    setTickers(fixture, 'flag-ticker', ['MSFT.US']);
    const byTicker = await nextRequest(http, '/api/statements/flags');
    expect(byTicker.request.urlWithParams).toContain('ticker=MSFT.US');
    byTicker.flush({ ...FLAGS, items: [], total: 0 });
    await settle();
    expect(el.textContent).toContain('No flags match');

    const select = el.querySelector<HTMLSelectElement>('#flag-severity')!;
    select.value = 'warning';
    select.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    const bySeverity = await nextRequest(http, '/api/statements/flags');
    expect(bySeverity.request.urlWithParams).toContain('severity=warning');
    bySeverity.flush({ ...FLAGS, items: [], total: 0 });
    await settle();
  });

  it('rows stay while the next page loads', async () => {
    const many = Array.from({ length: 50 }, (_, i) => ({
      ...FLAGS.items[0],
      ticker: `T${i}.US`,
    }));
    (await nextRequest(http, '/api/statements/flags')).flush({ ...FLAGS, items: many, total: 60 });
    await settle();
    const next = [...el.querySelectorAll<HTMLButtonElement>('button')].find(
      (b) => b.textContent?.trim() === 'Next',
    )!;
    next.click();
    fixture.detectChanges();
    const req = await nextRequest(http, '/api/statements/flags');
    expect(req.request.urlWithParams).toContain('offset=50');
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('app-loading-state')).toBeNull();
    expect(el.textContent).toContain('T0.US');
    req.flush({
      ...FLAGS,
      items: [{ ...FLAGS.items[0], ticker: 'LAST.US' }],
      total: 60,
      offset: 50,
    });
    await settle();
    expect(el.textContent).toContain('LAST.US');
    expect(el.textContent).not.toContain('T0.US');
  });

  it('says when it last updated', async () => {
    (await nextRequest(http, '/api/statements/flags')).flush(FLAGS);
    await settle();
    expect(el.querySelector('app-updated-ago')?.textContent).toContain('Updated just now');
  });

  it('explains an empty list in plain words', async () => {
    (await nextRequest(http, '/api/statements/flags')).flush({ ...FLAGS, items: [], total: 0 });
    await settle();
    expect(el.textContent).toContain('No statement flags');
    // Nothing to filter yet: no filters (F89).
    expect(el.querySelector('#flag-severity')).toBeNull();
    expect(el.textContent).toContain('Every company report we hold adds up.');
    expect(el.textContent).toContain('checked each time their figures are updated');
    expect(el.textContent).not.toContain('stonks');
    // The next step: update company reports on the Data page.
    const open = [...el.querySelectorAll<HTMLAnchorElement>('a')].find(
      (a) => a.textContent?.trim() === 'Open data',
    )!;
    expect(open.getAttribute('href')).toBe('/data');
  });
});
