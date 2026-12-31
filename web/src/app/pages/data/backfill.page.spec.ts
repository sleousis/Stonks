import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { BackfillStatusView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { nextRequest, tick } from '../../../testing/http';
import { BackfillPage } from './backfill.page';
import { backfillSentence, budgetLine, canResume, phaseLeft } from './backfill-state';

export const RUNNING: BackfillStatusView = {
  state: 'running',
  running: true,
  paused: false,
  run_in_app: true,
  request: { phases: null, exchanges: ['US'], budget: null },
  started_at: '2026-12-05T06:00:00Z',
  stopped_at: null,
  last_stop: null,
  detail: null,
  error: null,
  units_done: 120,
  units_failed: 2,
  calls: 1300,
  phases: [
    {
      phase: 'prices',
      title: 'Daily prices',
      listed: true,
      done: 900,
      failed: 2,
      retry: 1,
      remaining: 97,
      calls: 1200,
      rows: 2_000_000,
      calls_left: 97,
      fetched_at: '2026-12-04T10:00:00Z',
      refresh_left: 41,
      refresh_days: 7,
    },
    {
      phase: 'fundamentals',
      title: 'Fundamentals',
      listed: false,
      done: 0,
      failed: 0,
      retry: 0,
      remaining: 0,
      calls: 0,
      rows: 0,
      calls_left: null,
    },
  ],
  today: { day: '2026-12-05', calls: 1300, vendor_used: 1450, vendor_limit: 100_000 },
  daily_budget: 5000,
  calls_left: 3700,
  eta_days: 0.4,
};

const FAILED = {
  items: [
    {
      phase: 'prices',
      title: 'Daily prices',
      unit: 'AAA.US',
      exchange: 'US',
      error: 'HTTP 500 from the vendor',
      attempts: 5,
      crashes: 0,
      failed_at: '2026-12-05T06:30:00Z',
    },
  ],
  total: 1,
  limit: 25,
  offset: 0,
};

describe('backfill words', () => {
  it('says what the backfill is doing in one sentence', () => {
    expect(backfillSentence(RUNNING)).toBe('Running. 120 parts stored, 2 failed in this run.');
    expect(backfillSentence({ ...RUNNING, state: 'paused', running: false, paused: true })).toBe(
      'Paused. Resume picks up where it stopped.',
    );
    expect(backfillSentence({ ...RUNNING, state: 'off', run_in_app: false })).toContain(
      'not set to run inside the app',
    );
    expect(
      backfillSentence({ ...RUNNING, state: 'failed', running: false, error: 'HTTP 402' }),
    ).toBe('Stopped with an error: HTTP 402');
  });

  it('says it paused itself, and why, when the disk is too full (REQ-DATA-BF-15)', () => {
    const paused = { ...RUNNING, state: 'paused', running: false, paused: true } as const;
    const detail = '10.0 GB free of 4.0 TB (0%) on the data disk';
    expect(backfillSentence({ ...paused, last_stop: 'disk', detail })).toBe(
      `Paused by itself: ${detail}`,
    );
    expect(backfillSentence({ ...paused, last_stop: 'stopped', detail: 'stop requested' })).toBe(
      'Paused. Resume picks up where it stopped.',
    );
  });

  it('offers Resume after it finished only when parts are waiting for a retry', () => {
    const finished = { ...RUNNING, state: 'finished', running: false } as const;
    expect(canResume(finished)).toBe(true);
    const none = RUNNING.phases.map((p) => ({ ...p, retry: 0 }));
    expect(canResume({ ...finished, phases: none })).toBe(false);
  });

  it('reads the calls today against the budget', () => {
    expect(budgetLine(RUNNING)).toBe('1,300 of 5,000 calls today. 3,700 left.');
  });

  it('says a phase not listed yet has nothing counted', () => {
    expect(phaseLeft(RUNNING.phases[0])).toBe('97');
    expect(phaseLeft(RUNNING.phases[1])).toBe('Not listed yet');
  });
});

describe('BackfillPage', () => {
  let fixture: ComponentFixture<BackfillPage>;
  let http: HttpTestingController;
  let el: HTMLElement;
  let admin: boolean;
  let answer: string | null;

  beforeEach(() => {
    admin = true;
    answer = 'Quiet evening';
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    vi.spyOn(TestBed.inject(ConfirmService), 'confirmWithReason').mockImplementation(() =>
      Promise.resolve(answer),
    );
    vi.spyOn(session, 'can').mockImplementation(() => admin);
    vi.spyOn(session, 'whyNot').mockImplementation(() => (admin ? null : 'Admins only.'));
  });

  afterEach(() => http.verify());

  async function render(view: BackfillStatusView = RUNNING) {
    fixture = TestBed.createComponent(BackfillPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
    (await nextRequest(http, '/api/ingest/backfill/status')).flush(view);
    await tick();
    fixture.detectChanges();
    if (admin && view.phases.some((p) => p.failed > 0)) {
      (await nextRequest(http, '/api/ingest/backfill/failed')).flush(FAILED);
      await tick();
      fixture.detectChanges();
    }
  }

  const button = (text: string) =>
    [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === text) ?? null;

  it('shows the state, the calls today against the budget, and every phase', async () => {
    await render();
    expect(el.querySelector('h1')?.textContent).toContain('Backfill');
    expect(el.querySelector('.state app-status-pill')?.textContent).toContain('Running');
    const budget = el.querySelector('.budget')!;
    expect(budget.textContent).toContain('1,300 of 5,000 calls today');
    const meter = budget.querySelector('[role="meter"]')!;
    expect(meter.getAttribute('aria-valuenow')).toBe('1300');
    expect(meter.getAttribute('aria-valuemax')).toBe('5000');
    expect(budget.textContent).toContain('1,450 of 100,000');
    const rows = [...el.querySelectorAll('.phases tbody tr')].map((r) =>
      r.textContent!.replace(/\s+/g, ' ').trim(),
    );
    // Progress and what is left lead; the raw counts sit in the detail.
    expect(rows[0]).toContain('Daily prices');
    expect(rows[0]).toContain('90%');
    expect(rows[0]).toContain('97');
    expect(rows[0]).toContain('Under a day');
    expect(rows[1]).toContain('Not listed yet');
    const phases = el.querySelector('.phases')!;
    phases.querySelector<HTMLButtonElement>('.row-toggle')!.click();
    fixture.detectChanges();
    expect(phases.textContent).toContain('1,200');
    // how old its data is, and how much of it waits for a new fetch
    expect(phases.textContent).toMatch(/To fetch again\s*41/);
    expect(phases.textContent).toMatch(/Last fetched\s*2026-12-04/);
  });

  it('pauses the backfill for an admin and shows the new state', async () => {
    await render();
    button('Pause')!.click();
    const req = await nextRequest(http, '/api/ingest/backfill/pause', 'POST');
    expect(req.request.body).toEqual({ reason: 'Quiet evening' });
    req.flush({ ...RUNNING, state: 'pausing' });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('.state app-status-pill')?.textContent).toContain('Pausing');
    expect(button('Pause')).toBeNull();
  });

  it('does nothing when no reason is given', async () => {
    answer = null;
    await render();
    button('Pause')!.click();
    await tick();
    http.expectNone((r) => r.url.includes('/pause'));
  });

  it('lists the failed parts with their error and tries a phase again', async () => {
    await render();
    const failed = el.querySelector('app-backfill-failed')!;
    expect(failed.textContent).toContain('AAA.US');
    expect(failed.textContent).toContain('HTTP 500 from the vendor');
    expect(failed.textContent).toContain('2 failed');
    failed.querySelector<HTMLButtonElement>('.btn')!.click();
    const req = await nextRequest(http, '/api/ingest/backfill/retry', 'POST');
    expect(req.request.body).toEqual({ reason: 'Quiet evening', phases: ['prices'] });
    req.flush({ units: 2, phases: ['prices'] });
    // the page reads the status again: nothing failed is left, so the list goes
    const phases = RUNNING.phases.map((p) => ({ ...p, failed: 0 }));
    (await nextRequest(http, '/api/ingest/backfill/status')).flush({ ...RUNNING, phases });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('app-backfill-failed')).toBeNull();
  });

  it('keeps the failed parts and their errors for admins', async () => {
    admin = false;
    await render();
    expect(el.querySelector('app-backfill-failed')).toBeNull();
  });

  it('resumes a paused backfill', async () => {
    await render({ ...RUNNING, state: 'paused', running: false, paused: true });
    expect(button('Pause')).toBeNull();
    button('Resume')!.click();
    const req = await nextRequest(http, '/api/ingest/backfill/resume', 'POST');
    req.flush(RUNNING);
    await tick();
    fixture.detectChanges();
    expect(button('Pause')).not.toBeNull();
  });

  it('keeps the controls for admins and says why', async () => {
    admin = false;
    await render();
    expect(button('Pause')).toBeNull();
    expect(el.textContent).toContain('Admins only.');
  });

  it('says once why every phase count is zero, and hides the zero columns', async () => {
    const idle = RUNNING.phases.map((p) => ({
      ...p,
      listed: false,
      done: 0,
      failed: 0,
      retry: 0,
      remaining: 0,
      calls: 0,
      calls_left: null,
    }));
    await render({ ...RUNNING, state: 'idle', running: false, phases: idle });
    const phases = el.querySelector('.phases')!;
    expect(phases.querySelector('.zero-note')?.textContent).toContain('Not started yet');
    const heads = [...phases.querySelectorAll('thead th')].map((th) => th.textContent?.trim());
    expect(heads).not.toContain('Failed');
  });

  it('says how to turn it on when the app does not run it', async () => {
    await render({ ...RUNNING, state: 'off', running: false, run_in_app: false });
    expect(el.textContent).toContain('Turn it on');
    expect(el.textContent).toContain('turns on the in-app backfill in its settings file');
    expect(el.querySelector('.budget')).toBeNull();
    expect(button('Pause')).toBeNull();
    expect(button('Resume')).toBeNull();
  });

  it('says when the counts are being refreshed instead of waiting for them', async () => {
    const note = 'the backfill status is being refreshed; the counts shown are the last ones read';
    await render({ ...RUNNING, note, summary_age_seconds: 42 });
    const shown = el.querySelector('.refreshing')!;
    expect(shown.getAttribute('role')).toBe('status');
    expect(shown.textContent).toContain(note);
    expect(shown.textContent).toContain('42 s old');
  });

  it('shows no refresh note when the counts are fresh', async () => {
    await render();
    expect(el.querySelector('.refreshing')).toBeNull();
  });

  it('shows the error with a retry when the status will not load', async () => {
    fixture = TestBed.createComponent(BackfillPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
    (await nextRequest(http, '/api/ingest/backfill/status')).flush(
      { title: 'x', status: 500, detail: 'boom' },
      { status: 500, statusText: 'Server Error' },
    );
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('Could not load the backfill');
  });

  it('sits under Data with the tabs of Data', async () => {
    await render();
    const tabs = [...el.querySelectorAll('app-data-tabs a')].map((a) => [
      a.textContent?.trim(),
      a.getAttribute('href'),
    ]);
    expect(tabs).toEqual([
      ['Prices', '/data'],
      ['Backfill', '/data/backfill'],
      ['Data quality', '/ops/data-quality'],
      ['Filing review', '/data/filing-review'],
    ]);
  });
  it('shows the live progress of the running phase when the server sends it', async () => {
    const now = new Date().toISOString();
    await render({
      ...RUNNING,
      progress: {
        root: {
          key: 'backfill',
          label: 'Backfill',
          status: 'running',
          done: 0,
          children: [
            {
              key: 'prices',
              label: 'Daily prices',
              status: 'running',
              done: 900,
              total: 1000,
              unit: 'part',
              detail: '3,700 of 5,000 calls left',
              weight: 1,
            },
            { key: 'fundamentals', label: 'Fundamentals', status: 'pending', done: 0 },
          ],
        },
        fraction: 0.45,
        active_path: [
          {
            key: 'prices',
            label: 'Daily prices',
            done: 900,
            total: 1000,
            unit: 'part',
            detail: '3,700 of 5,000 calls left',
          },
        ],
        updated_at: now,
        alive_at: now,
      },
    } as BackfillStatusView);
    const live = el.querySelector('.live-section app-live-progress')!;
    expect(live).not.toBeNull();
    expect(live.querySelector('.job-line')).toBeNull();
    expect(live.textContent).toContain('45%');
    expect(live.textContent).toContain('Daily prices: 900 of 1,000 parts');
    expect(live.textContent).toContain('3,700 of 5,000 calls left');
  });

  it('shows no live progress from a server that does not send it', async () => {
    await render();
    expect(el.querySelector('app-live-progress')).toBeNull();
  });
});
