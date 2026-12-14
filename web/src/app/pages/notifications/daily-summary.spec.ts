import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { DigestView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { nextRequest, tick } from '../../../testing/http';
import { DailySummary } from './daily-summary';

const URL = '/api/notifications/digest';
const VIEW: DigestView = {
  send_time: '18:00',
  timezone: 'Europe/Berlin',
  categories: [
    { category: 'signal', received_7d: 31, digest: false },
    { category: 'risk', received_7d: 1, digest: false },
    { category: 'fill', received_7d: 0, digest: true },
    { category: 'deploy', received_7d: 4, digest: false },
  ],
};

describe('DailySummary', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<DailySummary>;

  async function render(admin = true): Promise<HTMLElement> {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    vi.spyOn(session, 'can').mockReturnValue(true);
    vi.spyOn(session, 'isAdmin').mockReturnValue(admin);
    vi.spyOn(session, 'whyNot').mockReturnValue(null);
    fixture = TestBed.createComponent(DailySummary);
    fixture.detectChanges();
    (await nextRequest(http, URL)).flush(VIEW);
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  afterEach(() => http.verify());

  const switches = (el: HTMLElement) => [
    ...el.querySelectorAll<HTMLInputElement>('input[type=checkbox]'),
  ];

  it('shows how many of each kind came in 7 days (REQ-NOTIF-PREF-11)', async () => {
    const el = await render(false);
    const rows = [...el.querySelectorAll('li .text')].map((r) =>
      r.textContent?.replace(/\s+/g, ' ').trim(),
    );
    // Updates go to admins only, so only they see the row.
    expect(rows).toEqual([
      'Signals31 in the last 7 days',
      'FillsNone in the last 7 days',
      'Risk alerts1 in the last 7 days',
    ]);
    expect(el.textContent).toContain('Europe/Berlin');
  });

  it('turns a kind into a daily summary (REQ-NOTIF-PREF-12)', async () => {
    const el = await render();
    expect(switches(el)).toHaveLength(4);
    switches(el)[0].click();
    const req = await nextRequest(http, URL, 'PUT');
    expect(req.request.body).toEqual({ categories: [{ category: 'signal', digest: true }] });
    req.flush({
      ...VIEW,
      categories: VIEW.categories.map((c) => ({ ...c, digest: c.category === 'signal' })),
    });
    await tick();
    fixture.detectChanges();
    expect(switches(el).map((s) => s.checked)).toEqual([true, false, false, false]);
  });

  it('puts the switch back when the save fails', async () => {
    const el = await render();
    switches(el)[0].click();
    const req = await nextRequest(http, URL, 'PUT');
    req.flush({ detail: 'no' }, { status: 500, statusText: 'Server Error' });
    await tick();
    fixture.detectChanges();
    expect(switches(el)[0].checked).toBe(false);
  });

  it('saves the time', async () => {
    const el = await render();
    const time = el.querySelector<HTMLInputElement>('#summary-at')!;
    const button = el.querySelector<HTMLButtonElement>('button.btn')!;
    expect(time.value).toBe('18:00');
    expect(button.disabled).toBe(true);
    time.value = '07:30';
    time.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    button.click();
    const req = await nextRequest(http, URL, 'PUT');
    expect(req.request.body).toEqual({ send_time: '07:30' });
    req.flush({ ...VIEW, send_time: '07:30' });
    await tick();
  });
});
