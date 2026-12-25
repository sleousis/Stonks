import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type { HealthReportView, IngestRunView, Page, TickRun } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { ToastService } from '../../core/notify/toast.service';
import { ADMIN } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { setTickers } from '../../../testing/ticker-field';
import { HealthPage } from './health.page';

const REPORT: HealthReportView = {
  checked_at: '2026-09-26T12:00:00Z',
  thresholds: {
    max_missed_sessions: 0,
    max_bar_age_days: 4,
    stuck_tick_minutes: 30,
    stuck_ingest_minutes: 120,
    ingest_failure_lookback_hours: 24,
  },
  healthy: false,
  checks: [
    { name: 'freshness:AAPL.US', ok: true, detail: 'latest bar 2026-09-25 (1d old, max 4d)' },
    { name: 'freshness:MSFT.US', ok: false, detail: 'latest bar 2026-09-19 (7d old, max 4d)' },
    { name: 'stuck_ticks', ok: true, detail: 'none' },
    { name: 'stuck_ingest_runs', ok: true, detail: 'none' },
    { name: 'ingest_failures', ok: false, detail: 'failed in last 24h: #7 (prices)' },
  ],
};

const FAILED_INGEST: Page<IngestRunView> = {
  items: [
    {
      id: 7,
      source: 'eodhd',
      kind: 'prices',
      started_at: '2026-09-26T06:00:00Z',
      finished_at: '2026-09-26T06:00:05Z',
      tickers_ok: 0,
      tickers_failed: 2,
      status: 'error',
      error: 'HTTP 402 payment required',
    },
  ],
  total: 1,
  limit: 10,
  offset: 0,
};

const NO_TICKS: Page<TickRun> = { items: [], total: 0, limit: 10, offset: 0 };
const LAST_RUN: Page<TickRun> = {
  items: [
    {
      id: 't-last',
      as_of: '2026-09-25',
      started_at: '2026-09-25T20:45:00Z',
      finished_at: '2026-09-25T20:46:00Z',
      status: 'ok',
      summary: null,
    },
  ],
  total: 1,
  limit: 1,
  offset: 0,
};
const RUNNING = {
  backend: 'api',
  hosted: false,
  running: true,
  recent: [],
  jobs: [
    {
      name: 'tick',
      action: 'tick',
      trigger: 'daily',
      next_as_of: null,
      next_run_at: '2099-09-28T20:45:00Z',
    },
  ],
};
const STOPPED = { ...RUNNING, running: false };
const FAILED_TICKS: Page<TickRun> = {
  items: [
    {
      id: '20260926-t9',
      started_at: '2026-09-26T20:45:00Z',
      finished_at: '2026-09-26T20:45:30Z',
      status: 'error',
      summary: { error: 'broker down', error_type: 'BrokerError' },
    } as TickRun,
  ],
  total: 1,
  limit: 10,
  offset: 0,
};

describe('HealthPage', () => {
  let fixture: ComponentFixture<HealthPage>;
  let http: HttpTestingController;
  let el: HTMLElement;

  async function flushAll(
    report: HealthReportView = REPORT,
    ticksPage: Page<TickRun> = NO_TICKS,
    schedule: object = RUNNING,
    version: object = {},
  ): Promise<void> {
    (await nextRequest(http, '/api/health/report')).flush(report);
    (await nextRequest(http, '/api/deploys/version')).flush({
      version: '1.2.3',
      sha: 'abcdef1234567',
      short_sha: 'abcdef1',
      pr: 112,
      source: 'release',
      ...version,
    });
    const ingest = await nextRequest(http, '/api/ingest/runs');
    expect(ingest.request.urlWithParams).toContain('status=error');
    ingest.flush(FAILED_INGEST);
    await flushTicks(ticksPage);
    (await nextRequest(http, '/api/schedule')).flush(schedule);
    (await nextRequest(http, '/api/strategies/summary')).flush({
      active: 3,
      shadow: 2,
      retired: 1,
      total: 6,
    });
    // The system alerts panel loads on its own, once.
    http
      .match((r) => r.url.split('?')[0] === '/api/alerts')
      .forEach((r) => r.flush({ items: [], total: 0, limit: 20, offset: 0 }));
    // So does the broker gateways panel (its own spec covers it).
    http
      .match((r) => r.url.split('?')[0] === '/api/brokers/gateways')
      .forEach((r) => r.flush({ configured: false, gateways: [] }));
    // And the reconcile panel (its own spec covers it).
    http.match((r) => r.url.split('?')[0] === '/api/reconcile/reports').forEach((r) => r.flush([]));
    // And the price check panel (its own spec covers it).
    http
      .match((r) => r.url.split('?')[0] === '/api/health/price-check')
      .forEach((r) => r.flush(null));
    await tick();
    fixture.detectChanges();
  }

  /** The failed runs (status=error) and the newest run (limit=1) load together. */
  async function flushTicks(failed: Page<TickRun>): Promise<void> {
    for (let i = 0; i < 50; i++) {
      const pending = http.match((r) => r.url.split('?')[0] === '/api/ticks');
      for (const r of pending) {
        r.flush(r.request.urlWithParams.includes('status=error') ? failed : LAST_RUN);
      }
      if (pending.length >= 2) return;
      await tick(1);
    }
  }

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(HealthPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
  });

  it('leads with the verdict sentence and keeps the counts in muted meta (F96)', async () => {
    await flushAll();
    const overall = el.querySelector('.overall')!;
    expect(overall.getAttribute('data-level')).toBe('warning');
    expect(overall.querySelector('h2')?.textContent).toContain('Something needs a look soon');
    // Five server checks and the scheduler check.
    const meta = overall.querySelector('.overall-meta')!.textContent!.replace(/\s+/g, ' ');
    expect(meta).toContain('2 of 6 checks failed.');
    expect(meta).toContain('Counted: 3 system checks and 2 tickers in Data freshness.');
    // The server version left the band for a muted footnote.
    expect(overall.textContent).not.toContain('1.2.3');
    expect(el.querySelector('.server')?.textContent).toContain(
      'Server version 1.2.3 · abcdef1 (#112)',
    );
    expect(el.querySelector('.server a')?.getAttribute('href')).toBe('/ops/deploys');
  });

  it('checks that a scheduler runs, first in the list (F6)', async () => {
    await flushAll();
    const first = el.querySelector('app-check-list li')!;
    expect(first.textContent).toContain('Scheduler running');
    expect(first.textContent).toContain('Passed');
    expect(first.textContent).toContain('The next trading run is at');
  });

  it('lets a stopped scheduler drive the verdict (F6)', async () => {
    await flushAll(
      { ...REPORT, healthy: true, checks: [{ name: 'stuck_ticks', ok: true, detail: 'none' }] },
      NO_TICKS,
      STOPPED,
    );
    const overall = el.querySelector('.overall')!;
    expect(overall.getAttribute('data-level')).toBe('critical');
    expect(overall.querySelector('h2')?.textContent).toMatch(
      /Scheduler stopped: the .+ trading run will not fire/,
    );
    expect(overall.textContent).not.toContain('All good');
    const first = el.querySelector('app-check-list li')!;
    expect(first.getAttribute('data-state')).toBe('failed');
    expect(first.textContent).toContain('Stopped');
  });

  it('shows strategy counts and the last run with its age (F22, F39)', async () => {
    await flushAll();
    const glance = el.querySelector('[aria-labelledby="glance-title"]')!.textContent!;
    expect(glance).toContain('3 approved, 2 on trial');
    expect(glance).toContain('2026-09-25');
    expect(glance).toContain('days ago');
    expect(glance).toContain('More than a trading day ago.');
  });

  it('shows the price check panel once', async () => {
    await flushAll();
    expect(el.querySelectorAll('app-price-check-panel').length).toBe(1);
  });

  it('lists only the stale tickers', async () => {
    await flushAll();
    const text = el.querySelector('[aria-labelledby="fresh-title"]')!.textContent!;
    expect(text).toContain('MSFT.US');
    expect(text).toContain('Latest price 2026-09-19, 7 days old.');
    expect(text).not.toContain('AAPL.US');
    expect(text).toContain('1 other ticker fresh.');
    expect(text).not.toContain('Good');
  });

  it('says all tickers are fresh instead of listing them', async () => {
    await flushAll({
      ...REPORT,
      checks: REPORT.checks.map((c) =>
        c.name === 'freshness:MSFT.US' ? { ...c, ok: true, detail: c.detail } : c,
      ),
    });
    const panel = el.querySelector('[aria-labelledby="fresh-title"]')!;
    expect(panel.textContent).toContain('All 2 tickers fresh.');
    expect(panel.querySelector('app-data-table')).toBeNull();
  });

  it('drops the stat strip and every bottom failure section (F82)', async () => {
    await flushAll(REPORT, FAILED_TICKS);
    expect(el.querySelector('.summary-strip')).toBeNull();
    expect(el.querySelector('[aria-labelledby="tick-fail-title"]')).toBeNull();
    expect(el.querySelector('[aria-labelledby="ingest-fail-title"]')).toBeNull();
    expect(el.textContent).not.toContain('No failed trading runs');
  });

  it('names every system check in words with what it watches', async () => {
    await flushAll({
      ...REPORT,
      checks: [
        ...REPORT.checks,
        { name: 'lab_queue', ok: true, detail: '1 queued, 0 running, 1 worker alive' },
        { name: 'risk_halts', ok: true, detail: 'no halt in force' },
        { name: 'var_violations', ok: true, detail: 'not enough days yet' },
      ],
    });
    const text = el.querySelector('[aria-labelledby="runs-title"]')!.textContent!;
    expect(text).toContain('System checks');
    expect(text).toContain('Lab workers');
    expect(text).toContain('Trading stops');
    expect(text).toContain('Risk estimate accuracy');
    expect(text).toContain('Not enough data yet');
    expect(text).toContain('1 waiting, 0 running, 1 worker up.');
    expect(text).toContain('Lab jobs sent to separate workers');
    expect(text).not.toMatch(/lab_queue|risk_halts|var_violations|worker\(s\)/);
    expect(text).not.toContain('Good');
    // Failing checks come first.
    expect(text.indexOf('Recent data update failures')).toBeLessThan(text.indexOf('Lab workers'));
    // Actions are for admins; this reader is not one.
    expect(el.querySelector('app-check-list .action')).toBeNull();
  });

  it('opens a failed check inline: each data update failure with its error (F82)', async () => {
    await flushAll();
    const row = [...el.querySelectorAll('app-check-list li')].find((li) =>
      li.textContent?.includes('Recent data update failures'),
    )!;
    const more = row.querySelector('details')!;
    expect(more.querySelector('summary')?.textContent).toContain('Show the failed update');
    expect(more.textContent).toContain('HTTP 402 payment required');
    expect(more.textContent).toContain('Daily prices');
  });

  it('opens the failed trading runs inline, each linked to its page (F82)', async () => {
    await flushAll(REPORT, FAILED_TICKS);
    const row = el.querySelector('.glance li.failed-ticks')!;
    const more = row.querySelector('details')!;
    expect(more.querySelector('summary')?.textContent).toContain('Show the failed run');
    expect(more.querySelector('a')?.getAttribute('href')).toBe('/orders/ticks/20260926-t9');
    expect(more.textContent).toContain('broker down');
  });

  it('says when it last checked, once', async () => {
    await flushAll();
    expect(el.querySelector('app-page-header')?.textContent).toContain('Checked');
    expect(el.querySelector('app-updated-ago')).toBeNull();
  });

  it('Refresh reloads the alerts too', async () => {
    await flushAll();
    [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Refresh')!.click();
    fixture.detectChanges();
    (await nextRequest(http, '/api/alerts')).flush({ items: [], total: 0, limit: 20, offset: 0 });
    await flushAll();
    http.verify();
  });

  it('is critical when a run is stuck', async () => {
    await flushAll({
      ...REPORT,
      checks: [{ name: 'stuck_ticks', ok: false, detail: 'running > 30m: t9' }],
    });
    expect(el.querySelector('.overall')!.getAttribute('data-level')).toBe('critical');
    expect(el.textContent).toContain('1 trading run running over 30 minutes.');
    expect(el.querySelector('.overall h2')?.textContent).toContain('Act now');
    expect(el.querySelector('app-check-list .limit')?.textContent).toContain(
      'Stuck when running over 30 min',
    );
  });

  it('is good when every check passes', async () => {
    await flushAll({
      ...REPORT,
      healthy: true,
      checks: [{ name: 'stuck_ticks', ok: true, detail: 'none' }],
    });
    expect(el.querySelector('.overall')!.getAttribute('data-level')).toBe('good');
    expect(el.querySelector('.overall h2')?.textContent).toContain('All good');
    expect(el.querySelector('.overall-meta')?.textContent).toContain('All 2 checks passed');
  });

  it('lists each degraded block with its sentence, and is not "All good" (P49)', async () => {
    await flushAll({
      ...REPORT,
      healthy: true,
      checks: [{ name: 'stuck_ticks', ok: true, detail: 'none' }],
      degraded: true,
      degraded_blocks: [
        {
          block: 'backfill_status',
          message:
            'The backfill status is slow to refresh: a read has run for 1 min, so the counts shown are 5 min old.',
          age_seconds: 312,
        },
        {
          block: 'lab_job',
          subject: 'job-1',
          message: 'The lab run job job-1 has made no progress for 1.6 h (40% done).',
          age_seconds: 5700,
        },
      ],
    });
    const overall = el.querySelector('.overall')!;
    expect(overall.getAttribute('data-level')).toBe('good');
    expect(overall.querySelector('h2')?.textContent).toContain(
      'Working, but some parts are slow or offline',
    );
    const section = el.querySelector('.degraded-section')!;
    expect(section.querySelector('h2')?.textContent).toContain('Slow or offline');
    const items = section.querySelectorAll('li');
    expect(items.length).toBe(2);
    expect(items[0].textContent).toContain('Backfill status');
    expect(items[0].textContent).toContain('the counts shown are 5 min old');
    expect(items[1].textContent).toContain('Lab job');
    expect(items[1].querySelector('a')?.getAttribute('href')).toBe('/lab');
  });

  it('shows no degraded section when nothing is degraded', async () => {
    await flushAll({ ...REPORT, degraded: false, degraded_blocks: [] });
    expect(el.querySelector('.degraded-section')).toBeNull();
  });

  it('shows the recent system alerts panel (UI-07)', async () => {
    await flushAll();
    expect(el.querySelector('app-alerts-panel')).not.toBeNull();
  });

  it('shows the broker gateways panel, not their checks among the runs', async () => {
    await flushAll({
      ...REPORT,
      checks: [
        { name: 'stuck_ticks', ok: true, detail: 'none' },
        { name: 'broker:live', ok: false, detail: 'live gateway down since 14:05' },
      ],
    });
    expect(el.querySelector('app-gateway-panel')).not.toBeNull();
    expect(el.querySelector('app-check-list')?.textContent).not.toContain('broker:live');
    expect(el.querySelector('.overall')!.getAttribute('data-level')).toBe('critical');
  });

  it('checks chosen tickers', async () => {
    await flushAll();
    setTickers(fixture, 'health-tickers', ['NVDA.US', 'TSLA.US']);
    el.querySelector<HTMLFormElement>('.ticker-form')!.dispatchEvent(new Event('submit'));
    fixture.detectChanges();
    const req = await nextRequest(http, '/api/health/report');
    expect(req.request.urlWithParams).toContain('tickers=NVDA.US');
    expect(req.request.urlWithParams).toContain('tickers=TSLA.US');
    req.flush(REPORT);
  });

  it('refreshes every panel', async () => {
    await flushAll();
    const refresh = [...el.querySelectorAll('button')].find(
      (b) => b.textContent?.trim() === 'Refresh',
    )!;
    refresh.click();
    await flushAll();
    http.verify();
  });

  it('explains a missing trading universe in plain words', async () => {
    await flushAll({
      ...REPORT,
      checks: REPORT.checks.filter((c) => !c.name.startsWith('freshness:')),
    });
    const text = el.querySelector('[aria-labelledby="fresh-title"]')!.textContent!;
    expect(text).toContain('No universe is set for trading yet. An admin chooses');
    expect(text).not.toContain('Ask your admin');
    expect(el.textContent).not.toMatch(/\[[a-z_.]+\]/);
    expect(el.textContent).not.toContain('ingest');
  });

  it('marks a report older than 10 minutes as out of date, with a refresh (REQ-OPS-HLT-18)', async () => {
    await flushAll();
    const stale = el.querySelector('.stale')!;
    expect(stale.getAttribute('role')).toBe('status');
    expect(stale.textContent).toContain('more than 10 minutes ago');
    const again = [...stale.querySelectorAll('button')].find((b) =>
      b.textContent?.includes('Refresh now'),
    )!;
    again.click();
    fixture.detectChanges();
    (await nextRequest(http, '/api/alerts')).flush({ items: [], total: 0, limit: 20, offset: 0 });
    await flushAll({ ...REPORT, checked_at: new Date().toISOString() });
    expect(el.querySelector('.stale')).toBeNull();
  });

  it('keeps the last report and says the server could not be reached (REQ-OPS-HLT-18)', async () => {
    await flushAll({ ...REPORT, checked_at: new Date().toISOString() });
    expect(el.querySelector('.stale')).toBeNull();
    [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Refresh')!.click();
    fixture.detectChanges();
    (await nextRequest(http, '/api/health/report')).flush(
      { detail: 'down' },
      { status: 503, statusText: 'Service Unavailable' },
    );
    await tick();
    fixture.detectChanges();
    const stale = el.querySelector('.stale')!;
    expect(stale.textContent).toContain('Could not reach Stonks. This is the last report, from');
    expect(el.querySelector('app-error-state')).toBeNull();
  });

  it('shows "no data yet" with the next step on a fresh install, never red (REQ-OPS-HLT-17)', async () => {
    const noData =
      'no data yet: run the first data update (Data > Updates in the console, or stonks ingest prices)';
    await flushAll({
      ...REPORT,
      healthy: true,
      checks: [
        { name: 'freshness:AAPL.US', ok: false, warning: true, detail: noData },
        { name: 'freshness:MSFT.US', ok: false, warning: true, detail: noData },
        { name: 'stuck_ticks', ok: true, detail: 'none' },
      ],
    });
    const overall = el.querySelector('.overall')!;
    expect(overall.getAttribute('data-level')).toBe('good');
    expect(overall.textContent).toContain('Nothing failed, but not every check ran');
    const fresh = el.querySelector('[aria-labelledby="fresh-title"]')!.textContent!;
    expect(fresh).toContain('No data yet');
    expect(fresh).toContain('first data update');
    expect(fresh).not.toContain('Failed');
  });

  it('reads the verdict out in a polite live region (REQ-OPS-XC-12)', async () => {
    await flushAll();
    const live = el.querySelector('[aria-live="polite"]')!;
    expect(live.getAttribute('aria-atomic')).toBe('true');
    expect(live.textContent).toContain('Something needs a look soon.');
    expect(live.textContent).toContain('2 of 6 checks failed');
  });

  it('shows the data folder when the server sends it to an admin (REQ-OPS-DEP-19)', async () => {
    await flushAll(REPORT, NO_TICKS, RUNNING, { data_folder: '/srv/stonks/data' });
    const server = el.querySelector('.server')!.textContent!;
    expect(server).toContain('Data folder');
    expect(server).toContain('/srv/stonks/data');
  });

  it('shows no data folder to anyone else', async () => {
    await flushAll();
    expect(el.querySelector('.server')!.textContent).not.toContain('Data folder');
  });

  it('keeps Run checks now for admins', async () => {
    await flushAll();
    const run = [...el.querySelectorAll('button')].find((b) =>
      b.textContent?.includes('Run checks now'),
    )!;
    expect(run.disabled).toBe(true);
  });
});

describe('HealthPage run checks now (admin)', () => {
  it('confirms, runs the checks, then reloads the report and the halt state', async () => {
    const confirm = vi.fn().mockResolvedValue(true);
    const refresh = vi.fn().mockResolvedValue(undefined);
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: ConfirmService, useValue: { confirm } },
        { provide: HaltStateService, useValue: { refresh } },
      ],
    });
    const http = TestBed.inject(HttpTestingController);
    const signingIn = TestBed.inject(SessionService).load();
    (await nextRequest(http, '/api/auth/me')).flush(ADMIN);
    await signingIn;
    const success = vi.spyOn(TestBed.inject(ToastService), 'success');
    const fixture = TestBed.createComponent(HealthPage);
    const el: HTMLElement = fixture.nativeElement;
    fixture.detectChanges();
    (await nextRequest(http, '/api/health/report')).flush(REPORT);
    await tick();
    fixture.detectChanges();

    const run = [...el.querySelectorAll('button')].find((b) =>
      b.textContent?.includes('Run checks now'),
    )!;
    expect(run.disabled).toBe(false);
    run.click();
    const post = await nextRequest(http, '/api/health/run', 'POST');
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({
        confirmLabel: 'Run checks now',
        tone: 'danger',
        message: expect.stringContaining('stops trading for everyone'),
      }),
    );
    expect(post.request.body).toEqual({ tickers: null });
    post.flush({ ...REPORT, healthy: true });
    await tick();
    (await nextRequest(http, '/api/health/report')).flush({ ...REPORT, healthy: true });
    await tick();
    expect(refresh).toHaveBeenCalled();
    expect(success).toHaveBeenCalledWith('Ran the health checks: all pass.');
  });

  it('gives an admin the actual fix, never "ask your admin"', async () => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    const http = TestBed.inject(HttpTestingController);
    const signingIn = TestBed.inject(SessionService).load();
    (await nextRequest(http, '/api/auth/me')).flush(ADMIN);
    await signingIn;
    const fixture = TestBed.createComponent(HealthPage);
    const el: HTMLElement = fixture.nativeElement;
    fixture.detectChanges();
    (await nextRequest(http, '/api/health/report')).flush({
      ...REPORT,
      checks: [
        { name: 'stuck_ticks', ok: false, detail: 'running > 30m: t1' },
        { name: 'risk_halts', ok: false, detail: '#3 kill_switch (global, all)' },
      ],
    });
    await tick();
    fixture.detectChanges();
    const fresh = el.querySelector('[aria-labelledby="fresh-title"]')!;
    expect(fresh.textContent).toContain('choose it as the trading universe in System settings');
    expect(el.textContent).not.toContain('Ask your admin');
    const links = [...el.querySelectorAll<HTMLAnchorElement>('app-check-list .action')].map((a) => [
      a.textContent?.trim(),
      a.getAttribute('href'),
    ]);
    // The scheduler check has not loaded here, so only the server checks act.
    expect(links).toEqual([
      ['Open trading runs', '/orders/ticks'],
      ['Open halts', '/ops/halts'],
    ]);
    expect(el.textContent).toContain('1 trading run running over 30 minutes.');
    expect(el.textContent).toContain('1 stop in force.');
  });
});
