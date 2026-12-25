import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { QualityDayView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import { auditTable } from '../../shared/ui/data-table/table-audit';
import { QualityDaysPanel } from './quality-days-panel';

const PATH = '/api/data/quality/days';
const DAYS: QualityDayView[] = [
  {
    day: '2026-12-11',
    set_aside: 3,
    reasons: { missing_price: 1, price_spike: 2 },
    warnings: 4,
    warning_codes: { calendar_gap: 3, something_new: 1 },
  },
  {
    day: '2026-12-09',
    set_aside: 1,
    reasons: { missing_price: 1 },
    warnings: 0,
    warning_codes: {},
  },
];

describe('QualityDaysPanel (REQ-DATA-QUAL-15)', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<QualityDaysPanel>;
  let el: HTMLElement;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(QualityDaysPanel);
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

  it('counts the prices set aside and the warnings of each day, in plain words', async () => {
    expect(el.querySelector('app-loading-state')).not.toBeNull();
    (await nextRequest(http, PATH)).flush(DAYS);
    await settle();
    const rows = [...el.querySelectorAll('tbody tr')].map((r) => r.textContent ?? '');
    expect(rows[0]).toContain('2026-12-11');
    expect(rows[0]).toContain('A one-off price jump: 2, A price is missing: 1');
    expect(rows[0]).toContain('Trading days are missing: 3, Something new: 1');
    expect(rows[1]).toContain('2026-12-09');
    expect(rows[1]).toContain('None');
    expect(el.textContent).not.toMatch(/quarantin|price_spike|calendar_gap/i);
    expect(auditTable(el.querySelector('app-data-table')!)).toEqual([]);
  });

  it('says so when the checks found nothing', async () => {
    (await nextRequest(http, PATH)).flush([]);
    await settle();
    expect(el.textContent).toContain('Nothing found in the last 30 days');
  });

  it('shows an error with a retry when nothing has loaded', async () => {
    (await nextRequest(http, PATH)).flush(
      { title: 'x', status: 500, detail: 'boom' },
      { status: 500, statusText: 'Server Error' },
    );
    await settle();
    el.querySelector<HTMLButtonElement>('app-error-state button')!.click();
    (await nextRequest(http, PATH)).flush(DAYS);
    await settle();
    expect(el.querySelectorAll('tbody tr').length).toBeGreaterThan(1);
  });
});
