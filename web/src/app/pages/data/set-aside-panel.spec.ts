import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { ActivatedRoute, convertToParamMap, provideRouter } from '@angular/router';

import type { QuarantinedBarView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { nextRequest, page, tick } from '../../../testing/http';
import { auditTable } from '../../shared/ui/data-table/table-audit';
import { setTickers } from '../../../testing/ticker-field';
import { SetAsidePanel, reasonText } from './set-aside-panel';

const PATH = '/api/data/quarantine';
const BAR: QuarantinedBarView = {
  id: 1,
  run_id: 7,
  ticker: 'AAA.US',
  timestamp: '2026-01-05T00:00:00',
  interval: '1d',
  open: 10,
  high: 9,
  low: 11,
  close: 10,
  adj_close: 10,
  volume: 100,
  reasons: ['high_below_low', 'price_spike'],
  source: 'eodhd',
  quarantined_at: '2026-01-06T06:00:00Z',
};

describe('SetAsidePanel (REQ-DATA-QUAL-11)', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<SetAsidePanel>;
  let el: HTMLElement;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(SetAsidePanel);
    el = fixture.nativeElement;
    fixture.detectChanges();
  });
  afterEach(() => http.verify());

  async function settle() {
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  function change(selector: string, value: string) {
    const input = el.querySelector<HTMLInputElement>(selector)!;
    input.value = value;
    input.dispatchEvent(new Event('change'));
    fixture.detectChanges();
  }

  it('says why each price was set aside in plain words', async () => {
    const req = await nextRequest(http, PATH);
    expect(req.request.urlWithParams).toContain('limit=50');
    req.flush(page([BAR]));
    await settle();
    expect(el.textContent).toContain('AAA.US');
    expect(el.textContent).toContain('2026-01-05');
    expect(el.textContent).toContain('The high is below the low, A one-off price jump');
    expect(el.textContent).not.toMatch(/quarantin|high_below_low/i);
    expect(auditTable(el.querySelector('app-data-table')!)).toEqual([]);
    expect(reasonText(['something_new'])).toBe('Something new');
  });

  it('filters by ticker, reason and dates on the server, and clears them', async () => {
    (await nextRequest(http, PATH)).flush(page([BAR]));
    await settle();
    setTickers(fixture, 'aside-ticker', ['AAA.US']);
    (await nextRequest(http, PATH)).flush(page([BAR]));
    change('#aside-reason', 'price_spike');
    (await nextRequest(http, PATH)).flush(page([BAR]));
    change('#aside-start', '2026-01-01');
    (await nextRequest(http, PATH)).flush(page([BAR]));
    change('#aside-end', '2026-01-31');
    const req = await nextRequest(http, PATH);
    const q = new URL(req.request.urlWithParams, 'http://x').searchParams;
    expect(Object.fromEntries(q)).toMatchObject({
      ticker: 'AAA.US',
      reason: 'price_spike',
      start: '2026-01-01',
      end: '2026-01-31',
    });
    req.flush(page([]));
    await settle();
    expect(el.textContent).toContain('No prices match');
    [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Show all')!.click();
    fixture.detectChanges();
    const all = await nextRequest(http, PATH);
    expect(all.request.urlWithParams).not.toContain('ticker=');
    all.flush(page([]));
    await settle();
    expect(el.textContent).toContain('No prices set aside');
    expect(el.querySelector('#aside-reason')).toBeNull();
  });
});

describe('SetAsidePanel opened from a chat link (CHAT-GRND-17)', () => {
  it('lists the prices set aside for the ticker the link names', async () => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        {
          provide: ActivatedRoute,
          useValue: { snapshot: { queryParamMap: convertToParamMap({ aside: 'acme.us' }) } },
        },
      ],
    });
    const http = TestBed.inject(HttpTestingController);
    TestBed.createComponent(SetAsidePanel).detectChanges();
    const req = await nextRequest(http, PATH);
    const q = new URL(req.request.urlWithParams, 'http://x').searchParams;
    expect(q.get('ticker')).toBe('ACME.US');
    req.flush(page([]));
    http.verify();
  });
});
