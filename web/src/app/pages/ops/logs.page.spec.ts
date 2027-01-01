import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import { ADMIN } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { refreshFails } from '../../../testing/refresh';
import type { AppLogsView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { LogsPage } from './logs.page';

const URL = '/api/ops/logs';
const VIEW: AppLogsView = {
  since: '2026-12-13T08:00:00Z',
  level: null,
  run_id: null,
  lines: [
    {
      number: 2,
      at: '2026-12-13T09:00:00Z',
      level: 'error',
      event: 'tick_failed',
      run_id: 'tick_1',
      fields: { note: '*** left' },
      exception: 'Traceback\nValueError: boom',
    },
    { number: 1, at: null, level: 'info', event: 'started', run_id: null, fields: {} },
  ],
};

describe('LogsPage', () => {
  let fixture: ComponentFixture<LogsPage>;
  let http: HttpTestingController;
  let el: HTMLElement;

  async function settle(): Promise<void> {
    await tick();
    fixture.detectChanges();
    await tick();
    fixture.detectChanges();
  }

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [...provideApi(), provideHttpClientTesting()] });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(LogsPage);
    el = fixture.nativeElement;
  });

  afterEach(() => http.verify());

  it('lists the last 500 lines with their fields and the error trace', async () => {
    fixture.detectChanges();
    const req = await nextRequest(http, URL);
    expect(req.request.urlWithParams).toContain('limit=500');
    expect(req.request.urlWithParams).not.toContain('level=');
    req.flush(VIEW);
    await settle();
    const lines = [...el.querySelectorAll('.lines li')];
    expect(lines.length).toBe(2);
    expect(lines[0].querySelector('.event')!.textContent).toBe('tick_failed');
    expect(lines[0].textContent).toContain('*** left');
    expect(lines[0].querySelector('pre')!.textContent).toContain('ValueError: boom');
    expect(lines[1].querySelector('pre')).toBeNull();
    expect(el.textContent).toContain('2 lines, newest first');
  });

  it('keeps the lines when a refresh fails, and never shows them for another filter', async () => {
    fixture.detectChanges();
    (await nextRequest(http, URL)).flush(VIEW);
    await settle();
    await refreshFails(fixture, http, URL);
    expect(el.querySelectorAll('.lines li').length).toBe(2);
    expect(el.querySelector('app-refresh-note')!.textContent).toContain('Could not refresh');

    // Another level is another log: its failure must not pass off the old lines as its own.
    el.querySelectorAll<HTMLButtonElement>('[role="radio"]')[2].click();
    fixture.detectChanges();
    const failed = { status: 500, statusText: 'Server error' };
    (await nextRequest(http, URL)).flush({ title: 'x', status: 500, detail: 'x' }, failed);
    await settle();
    expect(el.querySelectorAll('.lines li').length).toBe(0);
    expect(el.querySelector('app-error-state')).not.toBeNull();
  });

  it('filters by level, and by a run from its id on a line', async () => {
    fixture.detectChanges();
    (await nextRequest(http, URL)).flush(VIEW);
    await settle();
    el.querySelectorAll<HTMLButtonElement>('[role="radio"]')[2].click();
    fixture.detectChanges();
    const errors = await nextRequest(http, URL);
    expect(errors.request.urlWithParams).toContain('level=error');
    // The old lines stay while the next ones load.
    expect(el.querySelectorAll('.lines li').length).toBe(2);
    errors.flush({ ...VIEW, lines: [VIEW.lines[0]] });
    await settle();
    el.querySelector<HTMLButtonElement>('.link')!.click();
    fixture.detectChanges();
    const run = await nextRequest(http, URL);
    expect(run.request.urlWithParams).toContain('run_id=tick_1');
    expect(run.request.urlWithParams).toContain('level=error');
    run.flush({ ...VIEW, lines: [] });
    await settle();
    expect(el.textContent).toContain('No lines match');
    expect(el.querySelector<HTMLInputElement>('#log-run')!.value).toBe('tick_1');
  });

  it('opens on the run a link names', async () => {
    fixture.componentRef.setInput('run', 'req_abc');
    fixture.detectChanges();
    const req = await nextRequest(http, URL);
    expect(req.request.urlWithParams).toContain('run_id=req_abc');
    req.flush(VIEW);
    await settle();
  });

  it('says so when the log cannot be read', async () => {
    fixture.detectChanges();
    (await nextRequest(http, URL)).flush(
      { title: 'Forbidden', status: 403, code: 'forbidden' },
      { status: 403, statusText: 'Forbidden' },
    );
    // A refusal makes the console ask again what this person may do.
    (await nextRequest(http, '/api/auth/me')).flush(ADMIN);
    await settle();
    expect(el.textContent).toContain('Could not load the log');
  });
});
