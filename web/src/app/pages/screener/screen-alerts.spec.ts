import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { SavedScreenView, ScreenAlertView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ToastService } from '../../core/notify/toast.service';
import { TRADER } from '../../../testing/auth-fixtures';
import { nextRequest, page, tick } from '../../../testing/http';
import { SAVED } from '../../../testing/screener-fixtures';
import { ScreenAlerts, alertBody, cadenceLabel } from './screen-alerts';

const ALERT: ScreenAlertView = {
  screen_id: SAVED.id,
  screen_name: SAVED.name,
  enabled: true,
  cadence: 'weekly',
  weekday: 4,
  last_as_of: '2026-09-25',
  last_error: null,
  matched: 7,
  created_at: '2026-09-20T10:00:00Z',
  updated_at: '2026-09-25T22:00:00Z',
};

@Component({
  imports: [ScreenAlerts],
  template: `<app-screen-alerts [screens]="screens()" />`,
})
class Host {
  readonly screens = signal<readonly SavedScreenView[]>([SAVED]);
}

describe('cadenceLabel and alertBody', () => {
  it('reads and writes the cadence', () => {
    expect(cadenceLabel({ cadence: 'daily', weekday: null })).toBe('Daily');
    expect(cadenceLabel({ cadence: 'weekly', weekday: 4 })).toBe('Weekly on Friday');
    expect(alertBody('daily')).toEqual({ enabled: true, cadence: 'daily', weekday: null });
    expect(alertBody('2')).toEqual({ enabled: true, cadence: 'weekly', weekday: 2 });
  });
});

describe('ScreenAlerts', () => {
  let http: HttpTestingController;

  beforeEach(async () => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    const loading = TestBed.inject(SessionService).load();
    (await nextRequest(http, '/api/auth/me')).flush(TRADER);
    await loading;
  });

  afterEach(() => http.verify());

  async function render(alerts: ScreenAlertView[] = [ALERT], dropped: string[] = []) {
    const fixture = TestBed.createComponent(Host);
    fixture.detectChanges();
    (await nextRequest(http, '/api/screener/alerts')).flush(page(alerts));
    (await nextRequest(http, '/api/screener/alerts/events')).flush(
      page([
        {
          id: 1,
          screen_id: SAVED.id,
          screen_name: SAVED.name,
          as_of: '2026-09-25',
          tickers: ['AAA.US', 'BBB.US'],
          dropped,
          matched: 7,
          created_at: '2026-09-25T22:00:00Z',
        },
      ]),
    );
    await tick();
    fixture.detectChanges();
    return fixture;
  }

  it('shows each saved screen with its alert and the names found', async () => {
    const fixture = await render();
    const root = fixture.nativeElement as HTMLElement;
    expect(root.textContent).toContain('Weekly on Friday');
    expect(root.textContent).toContain('7 matched');
    const tags = [...root.querySelectorAll('.events .ticker-tag')].map((t) => t.textContent);
    expect(tags).toEqual(['AAA.US', 'BBB.US']);
    const select = root.querySelector('select') as HTMLSelectElement;
    expect(select.labels?.[0]?.textContent).toContain(`When ${SAVED.name} alerts`);
  });

  it('shows the names that dropped out apart from the new ones', async () => {
    const fixture = await render([ALERT], ['ZZZ.US']);
    const groups = [...(fixture.nativeElement as HTMLElement).querySelectorAll('.events .tickers')];
    expect(groups.map((g) => [...g.children].map((c) => c.textContent))).toEqual([
      ['New', 'AAA.US', 'BBB.US'],
      ['Dropped out', 'ZZZ.US'],
    ]);
  });

  it('turns drop-outs on without touching the schedule (REQ-UNIV-SALRT-6)', async () => {
    const fixture = await render();
    const root = fixture.nativeElement as HTMLElement;
    const box = root.querySelector<HTMLInputElement>('.alert input[type="checkbox"]')!;
    expect(box.checked).toBe(false);
    expect(box.labels?.[0]?.textContent).toContain(SAVED.name);
    box.click();
    const put = await nextRequest(http, `/api/screener/screens/${SAVED.id}/alert`, 'PUT');
    expect(put.request.body).toEqual({
      cadence: 'weekly',
      weekday: 4,
      enabled: true,
      notify_dropped: true,
    });
    put.flush({ ...ALERT, notify_dropped: true });
    (await nextRequest(http, '/api/screener/alerts')).flush(
      page([{ ...ALERT, notify_dropped: true }]),
    );
    await tick();
    fixture.detectChanges();
    expect(box.checked).toBe(true);
  });

  it('puts the box back when the switch cannot be saved', async () => {
    const fixture = await render();
    const box = (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement>(
      '.alert input[type="checkbox"]',
    )!;
    box.click();
    (await nextRequest(http, `/api/screener/screens/${SAVED.id}/alert`, 'PUT')).flush(
      { title: 'Server error', status: 500, detail: 'busy' },
      { status: 500, statusText: 'Server Error' },
    );
    await tick();
    fixture.detectChanges();
    expect(box.checked).toBe(false);
  });

  it('shows the last run time and why a paused alert does not run', async () => {
    const fixture = await render([
      {
        ...ALERT,
        last_run_at: '2026-09-25T22:00:00Z',
        last_error: 'the universe was deleted',
        failures: 3,
        paused: 'This alert does not run, because your role can no longer manage alerts.',
      },
    ]);
    const root = fixture.nativeElement as HTMLElement;
    expect(root.textContent).toContain('Last run');
    expect(root.textContent).toContain('your role can no longer manage alerts');
    expect(root.textContent).toContain('The last run failed: the universe was deleted');
  });

  it('turns an alert on from the When select', async () => {
    const fixture = await render([]);
    const root = fixture.nativeElement as HTMLElement;
    expect(root.textContent).toContain('No alert.');
    const select = root.querySelector('select') as HTMLSelectElement;
    select.value = 'daily';
    select.dispatchEvent(new Event('change'));
    const put = await nextRequest(http, `/api/screener/screens/${SAVED.id}/alert`, 'PUT');
    expect(put.request.body).toEqual({ enabled: true, cadence: 'daily', weekday: null });
    put.flush({ ...ALERT, cadence: 'daily', weekday: null, last_as_of: null });
    (await nextRequest(http, '/api/screener/alerts')).flush(
      page([{ ...ALERT, cadence: 'daily', weekday: null, last_as_of: null }]),
    );
    await tick();
    fixture.detectChanges();
    expect(root.textContent).toContain('Not run yet.');
  });

  it('puts the select back to the stored schedule when a save fails', async () => {
    const fixture = await render();
    const root = fixture.nativeElement as HTMLElement;
    const select = root.querySelector('select') as HTMLSelectElement;
    const before = select.value;
    select.value = 'daily';
    select.dispatchEvent(new Event('change'));
    (await nextRequest(http, `/api/screener/screens/${SAVED.id}/alert`, 'PUT')).flush(
      { title: 'Server error', status: 500, detail: 'busy' },
      { status: 500, statusText: 'Server Error' },
    );
    await tick();
    fixture.detectChanges();
    expect(select.value).toBe(before);
  });

  it('removes an alert at once and puts it back on Undo (REQ-UX-SAFE-9)', async () => {
    const fixture = await render();
    const root = fixture.nativeElement as HTMLElement;
    const remove = root.querySelector(
      `button[aria-label="Remove the alert on ${SAVED.name}"]`,
    ) as HTMLButtonElement;
    remove.click();
    await tick();
    const del = await nextRequest(http, `/api/screener/screens/${SAVED.id}/alert`, 'DELETE');
    del.flush(null, { status: 204, statusText: 'No Content' });
    (await nextRequest(http, '/api/screener/alerts')).flush(page([]));
    await tick();
    fixture.detectChanges();
    expect(root.textContent).toContain('No alert.');

    void TestBed.inject(ToastService).toasts().at(-1)!.action!.run!();
    (await nextRequest(http, `/api/screener/screens/${SAVED.id}/alert/restore`, 'POST')).flush({});
    (await nextRequest(http, '/api/screener/alerts')).flush(page([]));
    await tick();
  });
});
