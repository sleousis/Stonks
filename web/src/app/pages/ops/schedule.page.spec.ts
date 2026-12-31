import { auditTable } from '../../shared/ui/data-table/table-audit';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, signal } from '@angular/core';
import { provideRouter } from '@angular/router';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type {
  BackupView,
  BrokerInfo,
  Job,
  JobRunsView,
  MeView,
  Page,
  ScheduleView,
  ScheduledRunView,
} from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { type JobHandle, JobsService } from '../../core/jobs/jobs.service';
import { ToastService } from '../../core/notify/toast.service';
import { ADMIN, TRADER } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { DeputyPracticeCard } from './deputy-practice-card';
import { KeyLocationsCard } from './key-locations-card';
import {
  DUE_GRACE_MS,
  MAX_TICK_MS,
  OFF_REASONS,
  SchedulePage,
  formatSize,
  jobRows,
  localWhen,
  nextTickDelay,
  schedulerState,
  startedBy,
} from './schedule.page';

/** The card has its own spec: stubbed here, so this one reads only the schedule and backups. */
@Component({ selector: 'app-key-locations-card', template: '' })
class KeysStub {}

@Component({ selector: 'app-deputy-practice-card', template: '' })
class PracticeStub {}

const inDays = (days: number) => new Date(Date.now() + days * 86_400_000).toISOString();

const SIMULATED: BrokerInfo = {
  kind: 'simulated',
  paper: true,
  allow_live: false,
  credentials_configured: false,
  real_money_books: 0,
  trades_real_money: false,
};
const ALPACA_LIVE: BrokerInfo = {
  kind: 'alpaca',
  paper: false,
  allow_live: true,
  credentials_configured: true,
  real_money_books: 0,
  trades_real_money: true,
};

const SCHEDULE: ScheduleView = {
  backend: 'in_process',
  hosted: true,
  jobs: [
    {
      name: 'tick',
      action: 'tick',
      trigger: 'XNYS close +45m',
      trigger_text: '45 minutes after the New York market closes, on trading days',
      next_run_at: inDays(1),
      next_as_of: inDays(1).slice(0, 10),
    },
    {
      name: 'health',
      action: 'health',
      trigger: 'every 240m',
      next_run_at: inDays(0.1),
      next_as_of: null,
    },
  ],
  recent: [
    {
      id: 'r2',
      job_name: 'tick',
      action: 'tick',
      run_key: '2026-09-25',
      scheduled_for: '2026-09-25T20:45:00Z',
      as_of: '2026-09-25',
      status: 'succeeded',
      catch_up: false,
      started_at: '2026-09-25T20:45:01Z',
      finished_at: '2026-09-25T20:46:00Z',
      detail: null,
      error: null,
    },
    {
      id: 'r1',
      job_name: 'tick',
      action: 'tick',
      run_key: '2026-09-24',
      scheduled_for: '2026-09-24T20:45:00Z',
      as_of: '2026-09-24',
      status: 'failed',
      catch_up: false,
      started_at: '2026-09-24T20:45:01Z',
      finished_at: '2026-09-24T20:45:30Z',
      detail: null,
      error: 'broker down',
    },
  ],
};

/** The trading run's history: one Run now by an admin that failed. */
const TICK_HISTORY: JobRunsView = {
  job: 'tick',
  action: 'tick',
  runs: [
    {
      ...SCHEDULE.recent[1],
      id: 'h1',
      run_key: 'manual:2026-09-24T20:45:00Z',
      origin: 'run_now',
      actor: 'admin',
      actor_name: 'Ada Admin',
      duration_seconds: 29,
      error: 'The trading run could not reach the broker.',
      error_detail: 'ConnectionError: gateway 127.0.0.1:4002 refused',
    },
  ],
};

function backupJob(over: Partial<Job> = {}): Job {
  return {
    id: 'job_b1',
    kind: 'backup',
    params: {},
    status: 'succeeded',
    progress: 1,
    created_at: '2026-09-25T02:00:00Z',
    finished_at: '2026-09-25T02:03:00Z',
    result: { backup_id: 'stonks-20260925T020000Z', pruned: ['a', 'b'] },
    ...over,
  };
}

const BACKUP: BackupView = {
  id: 'stonks-20260925T020000Z',
  created_at: '2026-09-25T02:00:00Z',
  size_bytes: 5 * 1024 * 1024,
};

function backupPage(items: BackupView[] = [BACKUP]): Page<BackupView> {
  return { items, total: items.length, limit: 50, offset: 0 };
}

function finished(jobId: string): JobHandle {
  const event = { job_id: jobId, status: 'succeeded', progress: 1 } as const;
  return {
    jobId,
    event: signal(event),
    status: signal('succeeded'),
    progress: signal(1),
    message: signal(null),
    error: signal(null),
    errorDetail: signal(null),
    done: signal(true),
    finished: Promise.resolve(event),
    stop: () => undefined,
  };
}

describe('schedule helpers', () => {
  it('adds the latest run status to each job', () => {
    const rows = jobRows(SCHEDULE.jobs, SCHEDULE.recent);
    expect(rows[0]).toMatchObject({ name: 'tick', last_status: 'succeeded' });
    expect(rows[1]).toMatchObject({ name: 'health', last_status: null });
  });

  it('writes sizes in bytes, KB, MB and GB', () => {
    expect(formatSize(512)).toBe('512 B');
    expect(formatSize(1536)).toBe('1.5 KB');
    expect(formatSize(5 * 1024 * 1024)).toBe('5 MB');
    expect(formatSize(null)).toBe('–');
  });

  it('says in words why a live, sync or retrain job waits', () => {
    expect(OFF_REASONS['no_live_portfolio']).toBe('No portfolio trades at a broker.');
    expect(OFF_REASONS['no_connections']).toBe('No broker is connected.');
    expect(OFF_REASONS['no_learning_strategies']).toBe('No strategy learns from data.');
    expect(OFF_REASONS['offsite_off']).toBe('Backup off the machine is not set up.');
  });

  it('gives a daily time in the viewer zone with the server zone in brackets', () => {
    const at = '2026-10-11T05:00:00Z';
    const local = new Date(at);
    const pad = (n: number) => String(n).padStart(2, '0');
    const hhmm = `${pad(local.getHours())}:${pad(local.getMinutes())}`;
    const text = localWhen({
      trigger_text: 'Every day at 05:00 UTC',
      trigger: '',
      next_run_at: at,
    });
    expect(text).toBe(
      hhmm === '05:00' ? 'Every day at 05:00 UTC' : `Every day at ${hhmm} (05:00 UTC)`,
    );
    expect(
      localWhen({ trigger_text: 'Every 5 minutes', trigger: 'every 5m', next_run_at: at }),
    ).toBe('Every 5 minutes');
    expect(localWhen({ trigger_text: '', trigger: 'every 5m', next_run_at: null })).toBe(
      'every 5m',
    );
  });
});

describe('SchedulePage', () => {
  let fixture: ComponentFixture<SchedulePage>;
  let http: HttpTestingController;
  let el: HTMLElement;
  let confirm: ReturnType<typeof vi.fn>;
  let confirmWithReason: ReturnType<typeof vi.fn>;
  let track: ReturnType<typeof vi.fn>;
  let stepUp: ReturnType<typeof vi.fn>;

  async function settle(): Promise<void> {
    for (let i = 0; i < 4; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  function button(text: string): HTMLButtonElement | undefined {
    return [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === text);
  }

  async function setup(
    me: MeView,
    broker: BrokerInfo = SIMULATED,
    schedule: ScheduleView = SCHEDULE,
  ): Promise<void> {
    confirm = vi.fn().mockResolvedValue(true);
    confirmWithReason = vi.fn().mockResolvedValue('Missed run after an outage');
    track = vi.fn((id: string) => finished(id));
    stepUp = vi.fn().mockResolvedValue(true);
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: ConfirmService, useValue: { confirm, confirmWithReason } },
        { provide: JobsService, useValue: { track } },
        { provide: StepUpService, useValue: { ensure: stepUp } },
      ],
    });
    TestBed.overrideComponent(SchedulePage, {
      remove: { imports: [DeputyPracticeCard, KeyLocationsCard] },
      add: { imports: [PracticeStub, KeysStub] },
    });
    http = TestBed.inject(HttpTestingController);
    const signingIn = TestBed.inject(SessionService).load();
    (await nextRequest(http, '/api/auth/me')).flush(me);
    await signingIn;
    fixture = TestBed.createComponent(SchedulePage);
    el = fixture.nativeElement;
    fixture.detectChanges();
    const sched = await nextRequest(http, '/api/schedule');
    expect(sched.request.urlWithParams).toContain('limit=30');
    sched.flush(schedule);
    if (me.role === 'admin') {
      (await nextRequest(http, '/api/brokers')).flush(broker);
      const list = await nextRequest(http, '/api/backups');
      expect(list.request.urlWithParams).toContain('limit=50');
      list.flush(backupPage());
    }
    await settle();
    if (schedule.jobs.length) {
      (await nextRequest(http, `/api/schedule/jobs/${schedule.jobs[0].name}/runs`)).flush(
        schedule.jobs[0].name === 'tick' ? TICK_HISTORY : { ...TICK_HISTORY, runs: [] },
      );
    }
    await settle();
  }

  afterEach(() => {
    // A schedule reload can ask for the picked job's history again.
    for (const r of http.match((x) => x.url.startsWith('/api/schedule/jobs/'))) {
      r.flush({ ...TICK_HISTORY, runs: [] });
    }
    http.verify();
  });

  describe('as an admin', () => {
    beforeEach(() => setup(ADMIN));

    it('shows jobs, recent runs and backups', () => {
      const jobs = el.querySelector('[aria-labelledby="jobs-title"]')!;
      // A running scheduler needs no band: the standfirst says it runs.
      expect(el.querySelector('.stopped')).toBeNull();
      expect(el.querySelector('app-page-header')?.textContent).toContain(
        'The scheduler is running',
      );
      // Run now is grouped above the table (F94), never a button per row.
      expect(jobs.querySelectorAll('tbody button:not(.row-toggle)').length).toBe(0);
      // When in a few words; the full sentence is in the row's detail.
      expect(jobs.textContent).toContain('45 min after US close');
      const tradingToggle = [...jobs.querySelectorAll<HTMLButtonElement>('.row-toggle')].find((b) =>
        b.getAttribute('aria-label')?.includes('Trading run'),
      )!;
      tradingToggle.click();
      fixture.detectChanges();
      expect(jobs.textContent).toContain('45 minutes after the New York market closes');
      expect(jobs.textContent).not.toContain('XNYS close +45m');
      expect(jobs.textContent).toContain('Never');
      // Names read as trader words; the next run shows its time and a countdown.
      expect(jobs.textContent).toContain('Trading run');
      expect(jobs.textContent).toContain('Health check');
      expect(jobs.textContent).not.toMatch(/\btick\b/i);
      expect(jobs.querySelector('.next .num')).not.toBeNull();
      expect(jobs.querySelector('.until')!.textContent).toMatch(/in |due now/);
      expect(jobs.textContent).not.toContain('in_process');
      const runs = el.querySelector('[aria-labelledby="runs-title"]')!;
      // The error text sits in the run's detail.
      expect(runs.querySelector('tbody')!.textContent).not.toContain('broker down');
      for (const toggle of runs.querySelectorAll<HTMLButtonElement>('.row-toggle')) {
        toggle.click();
        fixture.detectChanges();
        if (runs.textContent?.includes('broker down')) break;
      }
      expect(runs.textContent).toContain('broker down');
      expect(auditTable(jobs)).toEqual([]);
      const backups = el.querySelector('[aria-labelledby="backups-title"]')!;
      expect(backups.textContent).toContain('5 MB');
      expect(backups.querySelector('button[aria-label^="Verify the backup from"]')).not.toBeNull();
      expect(el.textContent).not.toContain('command line');
      expect(el.textContent).not.toContain('[scheduler]');
      // One status vocabulary.
      expect(runs.textContent).toContain('Done');
      expect(runs.textContent).toContain('Failed');
      expect(el.textContent).not.toMatch(/\bsucceeded\b/i);
    });

    it("lists one job's last runs with who started them and the admin details", async () => {
      const history = el.querySelector('[aria-labelledby="history-title"]')!;
      expect(history.querySelector('caption')?.textContent).toContain(
        'The last 1 runs of the trading run',
      );
      expect(history.textContent).toContain('Run now by Ada Admin');
      expect(history.textContent).toContain('Failed');
      history.querySelector<HTMLButtonElement>('.row-toggle')?.click();
      fixture.detectChanges();
      expect(history.textContent).toContain('The trading run could not reach the broker.');
      expect(history.textContent).toContain('gateway 127.0.0.1:4002 refused');

      const picker = history.querySelector<HTMLSelectElement>('#history-job')!;
      picker.value = 'health';
      picker.dispatchEvent(new Event('change'));
      fixture.detectChanges();
      const req = await nextRequest(http, '/api/schedule/jobs/health/runs');
      expect(req.request.urlWithParams).toContain('limit=30');
      req.flush({ job: 'health', action: 'health', runs: [] });
      await settle();
      expect(history.textContent).toContain('This job has not run yet.');
    });

    it('reads the scheduler state out in a polite live region (REQ-OPS-XC-12)', () => {
      const live = el.querySelector('[aria-live="polite"]')!;
      expect(live.getAttribute('aria-atomic')).toBe('true');
      expect(live.textContent).toContain('The scheduler is running.');
      expect(live.textContent).toMatch(/recent runs? failed\./);
    });

    it('names a checked backup by when it was made, not by its id', async () => {
      el.querySelector<HTMLButtonElement>('button[aria-label^="Verify the backup from"]')!.click();
      (await nextRequest(http, `/api/backups/${BACKUP.id}/verify`, 'POST')).flush({
        backup_id: BACKUP.id,
        ok: true,
        problems: [],
      });
      await settle();
      const outcome = el.querySelector('.outcome')!;
      expect(outcome.textContent).toContain('The backup from');
      expect(outcome.textContent).toContain('checks out');
      expect(outcome.textContent).not.toContain(BACKUP.id);
    });

    it('asks a plain confirm in trader words for jobs that place no orders', async () => {
      const picker = el.querySelector<HTMLSelectElement>('#run-job')!;
      picker.value = 'health';
      picker.dispatchEvent(new Event('change'));
      fixture.detectChanges();
      button('Run now')!.click();
      const post = await nextRequest(http, '/api/schedule/health/run-now', 'POST');
      const options = confirmWithReason.mock.calls[0][0];
      expect(options.title).toBe('Run the health check now?');
      expect(options.typedConfirmation).toBeUndefined();
      expect(options.ticket).toBeUndefined();
      post.flush({ job: 'health', run_key: 'manual:x', as_of: '2026-09-26', status: 'started' });
      (await nextRequest(http, '/api/schedule')).flush(SCHEDULE);
      await settle();
    });

    it('result 500 after success shows inline error with retry (backup)', async () => {
      button('Back up now')!.click();
      (await nextRequest(http, '/api/backups', 'POST')).flush(
        backupJob({ id: 'job_b3', status: 'queued', result: null }),
      );
      await tick();
      for (const r of http.match((x) => x.url.split('?')[0] === '/api/backups')) {
        r.flush(backupPage());
      }
      (await nextRequest(http, '/api/backups/jobs/job_b3/result')).flush(
        { title: 'x', status: 500, detail: 'Result store unavailable.' },
        { status: 500, statusText: 'Server Error' },
      );
      await tick();
      for (const r of http.match((x) => x.url.split('?')[0] === '/api/backups')) {
        r.flush(backupPage());
      }
      await settle();
      const error = el.querySelector('app-job-progress app-error-state')!;
      expect(error.textContent).toContain('Backup finished, but its result could not load');
      error.querySelector('button')!.click();
      (await nextRequest(http, '/api/backups/jobs/job_b3/result')).flush({
        backup_id: 'stonks-20260926T120000Z',
        pruned: [],
      });
      await settle();
      expect(el.querySelector('app-job-progress app-error-state')).toBeNull();
    });

    it('backs up now, follows the job and names the backup', async () => {
      const success = vi.spyOn(TestBed.inject(ToastService), 'success');
      button('Back up now')!.click();
      const post = await nextRequest(http, '/api/backups', 'POST');
      post.flush(backupJob({ id: 'job_b2', status: 'queued', result: null }));
      await tick();
      for (const r of http.match((x) => x.url.split('?')[0] === '/api/backups')) {
        r.flush(backupPage());
      }
      (await nextRequest(http, '/api/backups/jobs/job_b2/result')).flush({
        backup_id: 'stonks-20260926T120000Z',
        pruned: [],
      });
      await tick();
      for (const r of http.match((x) => x.url.split('?')[0] === '/api/backups')) {
        r.flush(backupPage([{ ...BACKUP, id: 'stonks-20260926T120000Z' }, BACKUP]));
      }
      await settle();
      expect(track).toHaveBeenCalledWith('job_b2', expect.anything());
      expect(success).toHaveBeenCalledWith('Backed up the system.');
      expect(el.querySelector('app-job-progress')!.textContent).toContain('Backup: Finished.');
    });
  });

  describe('runs from outside the scheduler and jobs that are off', () => {
    const view: ScheduleView = {
      ...SCHEDULE,
      hosted: false,
      running: false,
      jobs: [
        ...SCHEDULE.jobs,
        {
          name: 'engine_start',
          action: 'engine_start',
          trigger: 'XNYS open -15m',
          next_run_at: inDays(1),
          next_as_of: null,
          off_reason: 'engine_off',
        },
      ],
      recent: [
        {
          id: 'tick_2026-09-24_a',
          job_name: 'tick',
          action: 'tick',
          run_key: 'outside:tick_2026-09-24_a',
          scheduled_for: '2026-09-24T21:00:00Z',
          as_of: '2026-09-24',
          status: 'partial',
          catch_up: false,
          started_at: '2026-09-24T21:00:00Z',
          finished_at: '2026-09-24T21:01:00Z',
          detail: { tick_id: 'tick_2026-09-24_a' },
          error: null,
          origin: 'outside',
        },
      ],
    };

    beforeEach(() => setup(ADMIN, SIMULATED, view));

    it('lists a trading run started by hand, so the page never says No runs yet after one', () => {
      const runs = el.querySelector('[aria-labelledby="runs-title"]')!;
      expect(runs.textContent).not.toContain('No runs yet');
      expect(runs.textContent).toContain('Trading run');
      expect(runs.textContent).toContain('Partly done');
      expect(runs.textContent).toContain('By hand');
      const link = runs.querySelector<HTMLAnchorElement>('tbody a')!;
      expect(link.getAttribute('href')).toBe('/orders/ticks/tick_2026-09-24_a');
      // The trading run job's Last run counts it.
      const jobs = el.querySelector('[aria-labelledby="jobs-title"]')!;
      const tickRow = [...jobs.querySelectorAll('tbody tr')].find((r) =>
        r.textContent?.includes('Trading run'),
      )!;
      expect(tickRow.textContent).toContain('Partly done');
    });

    it('folds jobs whose feature is off away from Run now', () => {
      const jobs = el.querySelector('[aria-labelledby="jobs-title"]')!;
      const options = [...jobs.querySelectorAll<HTMLOptionElement>('#run-job option')].map((o) =>
        o.textContent?.trim(),
      );
      expect(options).not.toContain('Intraday engine start');
      const off = jobs.querySelector('details.off-jobs')!;
      expect(off.textContent).toContain('Not in use yet (1)');
      expect(off.textContent).toContain('Intraday engine start');
      expect(off.textContent).toContain('Intraday trading is off.');
      expect(jobs.textContent).not.toContain('engine_start');
    });

    it('puts a stopped scheduler in a warn band at the top, with the command and the docs (F93)', () => {
      const band = el.querySelector('.stopped')!;
      expect(band.classList).toContain('band-warn');
      expect(band.querySelector('h2')?.textContent).toContain('Scheduler stopped');
      expect(band.textContent).toContain('No scheduler is running');
      expect(band.querySelector('code')?.textContent).toBe('uv run stonks schedule run');
      expect(band.querySelector('app-copy-button')).not.toBeNull();
      expect(band.querySelector('a')?.getAttribute('href')).toContain('operations.md#scheduler');
      expect(el.textContent).not.toContain('Ask your admin');
      expect(el.textContent).not.toContain('see Operations in the docs');
    });
  });

  describe('the trading run job, as an admin with a live broker', () => {
    beforeEach(() => setup(ADMIN, ALPACA_LIVE));

    it('Run now on a tick job with a live broker shows the LIVE stamp and needs the broker label', async () => {
      // The trading run row and its Run button wear the LIVE stamp (F94).
      expect(el.querySelector('.run-trading app-mode-stamp')?.textContent).toContain('LIVE');
      button('Run trading now…')!.click();
      const post = await nextRequest(http, '/api/schedule/tick/run-now', 'POST');
      const options = confirmWithReason.mock.calls[0][0];
      expect(post.request.body).toEqual({ reason: 'Missed run after an outage' });
      expect(options.ticket.live).toBe(true);
      expect(options.typedConfirmation).toBe('alpaca live');
      expect(options.typedConfirmation).not.toBe('tick');
      expect(options.tone).toBe('danger');
      expect(options.message).toContain('real money');
      expect(`${options.title} ${options.message}`).not.toMatch(/\btick/i);
      post.flush({ job: 'tick', run_key: 'manual:x', as_of: '2026-09-26', status: 'started' });
      (await nextRequest(http, '/api/schedule')).flush(SCHEDULE);
      await settle();
    });

    it('sends nothing when the ticket is closed', async () => {
      confirmWithReason.mockResolvedValue(null);
      button('Run trading now…')!.click();
      await settle();
      expect(http.match('/api/schedule/tick/run-now')).toEqual([]);
    });
  });

  describe('a job that sends real-money orders', () => {
    const LIVE_SCHEDULE: ScheduleView = {
      ...SCHEDULE,
      jobs: SCHEDULE.jobs.map((j) =>
        j.action === 'tick' ? { ...j, live_portfolios: [{ id: 'pf_live', name: 'Live book' }] } : j,
      ),
    };
    beforeEach(() => setup(ADMIN, SIMULATED, LIVE_SCHEDULE));

    it('asks a reason and RUN LIVE JOB, names the portfolios and sends both (OPS8)', async () => {
      button('Run trading now…')!.click();
      const post = await nextRequest(http, '/api/schedule/tick/run-now', 'POST');
      expect(confirm).not.toHaveBeenCalled();
      const options = confirmWithReason.mock.calls[0][0];
      expect(options.typedConfirmation).toBe('RUN LIVE JOB');
      expect(options.tone).toBe('danger');
      expect(options.reason).toBeDefined();
      expect(options.message).toContain('Live book');
      expect(post.request.body).toEqual({
        reason: 'Missed run after an outage',
        confirmation: 'RUN LIVE JOB',
      });
      post.flush({ job: 'tick', run_key: 'manual:x', as_of: '2026-09-26', status: 'started' });
      (await nextRequest(http, '/api/schedule')).flush(LIVE_SCHEDULE);
      await settle();
    });

    it('sends nothing when the live ticket is closed', async () => {
      confirmWithReason.mockResolvedValue(null);
      button('Run trading now…')!.click();
      await settle();
      expect(http.match('/api/schedule/tick/run-now')).toEqual([]);
    });
  });

  describe('a job coming due', () => {
    it('schedule reloads after next_run_at passes', async () => {
      const soon: ScheduleView = {
        ...SCHEDULE,
        jobs: [{ ...SCHEDULE.jobs[1], next_run_at: new Date(Date.now() + 300).toISOString() }],
      };
      await setup(TRADER, SIMULATED, soon);
      const reload = await nextRequest(http, '/api/schedule', 'GET', DUE_GRACE_MS + 3000);
      reload.flush(SCHEDULE);
      await settle();
      expect(el.querySelector('.until')!.textContent).toContain('in ');
    }, 10_000);

    // A tick reads the clock once. When it read it twice and the grace ran
    // out in between, the page slept a whole minute on "due now".
    it.each([1, 2, 3, 4])('reloads when the grace runs out at clock read %i', async (crossing) => {
      const at = Date.now() + 20_000;
      const due = at + DUE_GRACE_MS;
      await setup(TRADER, SIMULATED, {
        ...SCHEDULE,
        jobs: [{ ...SCHEDULE.jobs[1], next_run_at: new Date(at).toISOString() }],
      });
      let reads = 0;
      const clock = vi.spyOn(Date, 'now').mockImplementation(() => {
        reads += 1;
        return reads < crossing ? due - 1 : due;
      });
      try {
        document.dispatchEvent(new Event('visibilitychange'));
        const crossed = performance.now();
        clock.mockImplementation(() => due + performance.now() - crossed);
        (await nextRequest(http, '/api/schedule')).flush(SCHEDULE);
        await settle();
      } finally {
        clock.mockRestore();
      }
    });
  });

  describe('backups on disk, as an admin', () => {
    beforeEach(() => setup(ADMIN));

    it('verifies a backup and says what it found', async () => {
      el.querySelector<HTMLButtonElement>('button[aria-label^="Verify the backup from"]')!.click();
      (await nextRequest(http, `/api/backups/${BACKUP.id}/verify`, 'POST')).flush({
        backup_id: BACKUP.id,
        ok: false,
        problems: ['lake.duckdb: checksum mismatch'],
      });
      await settle();
      const outcome = el.querySelector('.outcome')!;
      expect(outcome.getAttribute('data-ok')).toBe('false');
      expect(outcome.textContent).toContain('checksum mismatch');
      expect(outcome.textContent).toContain('Do not restore from it.');
    });

    it('result 500 after success shows inline error with retry (restore)', async () => {
      el.querySelector<HTMLButtonElement>('button[aria-label^="Restore the backup from"]')!.click();
      (await nextRequest(http, `/api/backups/${BACKUP.id}/restore`, 'POST')).flush(
        backupJob({ id: 'job_r', kind: 'backup_restore', status: 'queued' }),
      );
      (await nextRequest(http, '/api/backups/restores/job_r/result')).flush(
        { title: 'x', status: 500, detail: 'Result store unavailable.' },
        { status: 500, statusText: 'Server Error' },
      );
      await settle();
      const error = el.querySelector('app-job-progress app-error-state')!;
      expect(error.textContent).toContain('Restore finished, but its result could not load');
      error.querySelector('button')!.click();
      (await nextRequest(http, '/api/backups/restores/job_r/result')).flush({
        backup_id: BACKUP.id,
        data_dir: '/data/restores/r1',
        next_steps: [],
        lake_migrations_applied: [],
        state_migrations_applied: [],
      });
      await settle();
      expect(el.querySelector('.outcome')!.textContent).toContain('/data/restores/r1');
    });

    it('restores only after the typed words and a step-up, and never touches the data in use', async () => {
      const success = vi.spyOn(TestBed.inject(ToastService), 'success');
      el.querySelector<HTMLButtonElement>('button[aria-label^="Restore the backup from"]')!.click();
      const post = await nextRequest(http, `/api/backups/${BACKUP.id}/restore`, 'POST');
      expect(confirmWithReason).toHaveBeenCalledWith(
        expect.objectContaining({
          tone: 'danger',
          typedConfirmation: `RESTORE ${BACKUP.id}`,
          message: expect.stringContaining('The data in use is never touched.'),
        }),
      );
      expect(stepUp).toHaveBeenCalledWith('Restore a backup');
      expect(post.request.body).toEqual({
        confirmation: `RESTORE ${BACKUP.id}`,
        reason: 'Missed run after an outage',
      });
      post.flush(backupJob({ id: 'job_r', kind: 'backup_restore', status: 'queued' }));
      (await nextRequest(http, '/api/backups/restores/job_r/result')).flush({
        backup_id: BACKUP.id,
        data_dir: '/data/restores/r1',
        next_steps: ['Stop the server.', 'Point the data folder at the restored copy.'],
        lake_migrations_applied: [],
        state_migrations_applied: [],
      });
      await settle();
      expect(track).toHaveBeenCalledWith('job_r', expect.anything());
      const outcome = el.querySelector('.outcome')!;
      expect(outcome.textContent).toContain('/data/restores/r1');
      expect(outcome.textContent).toContain('The data in use was not touched.');
      expect(outcome.querySelectorAll('ol li').length).toBe(2);
      expect(success).toHaveBeenCalledWith('Restored the backup into a new folder.');
      expect(outcome.querySelector('.copy-gap')).toBeNull();
    });

    it('warns when the backup copied its two stores far apart', async () => {
      el.querySelector<HTMLButtonElement>('button[aria-label^="Restore the backup from"]')!.click();
      (await nextRequest(http, `/api/backups/${BACKUP.id}/restore`, 'POST')).flush(
        backupJob({ id: 'job_r', kind: 'backup_restore', status: 'queued' }),
      );
      (await nextRequest(http, '/api/backups/restores/job_r/result')).flush({
        backup_id: BACKUP.id,
        data_dir: '/data/restores/r1',
        next_steps: [],
        lake_migrations_applied: [],
        state_migrations_applied: [],
        copy_gap_minutes: 12,
      });
      await settle();
      expect(el.querySelector('.copy-gap')!.textContent).toContain('copied 12 minutes apart');
    });

    it('says how many assistant chats deleted after the backup were deleted again (CHAT-PRIV-11)', async () => {
      el.querySelector<HTMLButtonElement>('button[aria-label^="Restore the backup from"]')!.click();
      (await nextRequest(http, `/api/backups/${BACKUP.id}/restore`, 'POST')).flush(
        backupJob({ id: 'job_r', kind: 'backup_restore', status: 'queued' }),
      );
      (await nextRequest(http, '/api/backups/restores/job_r/result')).flush({
        backup_id: BACKUP.id,
        data_dir: '/data/restores/r1',
        next_steps: [],
        lake_migrations_applied: [],
        state_migrations_applied: [],
        purged_chats_back: 3,
        purged_chats_kept: false,
      });
      await settle();
      const line = el.querySelector('.outcome [data-purged-chats]')!;
      expect(line.textContent).toContain(
        'Assistant chats deleted since the backup was taken: 3. They were deleted again.',
      );
    });

    it('says nothing about chats when no deleted chat came back', async () => {
      el.querySelector<HTMLButtonElement>('button[aria-label^="Restore the backup from"]')!.click();
      (await nextRequest(http, `/api/backups/${BACKUP.id}/restore`, 'POST')).flush(
        backupJob({ id: 'job_r', kind: 'backup_restore', status: 'queued' }),
      );
      (await nextRequest(http, '/api/backups/restores/job_r/result')).flush({
        backup_id: BACKUP.id,
        data_dir: '/data/restores/r1',
        next_steps: [],
        lake_migrations_applied: [],
        state_migrations_applied: [],
      });
      await settle();
      expect(el.querySelector('.outcome')).not.toBeNull();
      expect(el.querySelector('.outcome [data-purged-chats]')).toBeNull();
    });

    it('does nothing when the step-up is cancelled', async () => {
      stepUp.mockResolvedValue(false);
      el.querySelector<HTMLButtonElement>('button[aria-label^="Restore the backup from"]')!.click();
      await settle();
      expect(http.match(`/api/backups/${BACKUP.id}/restore`)).toEqual([]);
    });
  });

  describe('as a trader', () => {
    beforeEach(() => setup(TRADER));

    it('sees the schedule but cannot run jobs or back up', () => {
      const jobs = el.querySelector('[aria-labelledby="jobs-title"]')!;
      expect(jobs.querySelector('button[aria-label^="Run "]')).toBeNull();
      expect(jobs.textContent).toContain('Admins only.');
      const backUp = button('Back up now')!;
      expect(backUp.disabled).toBe(true);
      expect(backUp.parentElement!.textContent).toContain('Admins only.');
      expect(el.textContent).toContain('Backups are for admins');
    });
  });
});

describe('nextTickDelay', () => {
  const NOW = Date.parse('2026-12-05T12:00:00.000Z');
  const job = (msFromNow: number | null) => ({
    ...SCHEDULE.jobs[0],
    next_run_at: msFromNow == null ? null : new Date(NOW + msFromNow).toISOString(),
  });

  it('ticks once a minute at most, even with no jobs', () => {
    expect(nextTickDelay([], NOW)).toBe(MAX_TICK_MS);
    expect(nextTickDelay([job(null)], NOW)).toBe(MAX_TICK_MS);
  });

  it('waits for the minute to turn when the countdown shows hours and minutes', () => {
    // "in 3h 58m": the text changes when 3h 57m 59s is left.
    expect(nextTickDelay([job(3 * 3_600_000 + 58 * 60_000 + 20_000)], NOW)).toBe(20_000);
  });

  it('ticks every second in the last hour, where seconds show', () => {
    expect(nextTickDelay([job(5 * 60_000 + 3_400)], NOW)).toBe(400);
  });

  it('caps a far job at a minute', () => {
    expect(nextTickDelay([job(3 * 86_400_000 + 1_800_000)], NOW)).toBe(MAX_TICK_MS);
  });

  it('wakes when the reload grace of a due job passes, then stops caring', () => {
    expect(nextTickDelay([job(-500)], NOW)).toBe(DUE_GRACE_MS - 500);
    expect(nextTickDelay([job(-DUE_GRACE_MS - 1)], NOW)).toBe(MAX_TICK_MS);
  });

  it('follows the soonest change across jobs', () => {
    expect(nextTickDelay([job(2 * 3_600_000 + 30_000), job(10_700)], NOW)).toBe(700);
  });
});

describe('startedBy', () => {
  const run = (over: Partial<ScheduledRunView>) =>
    ({ origin: 'schedule', catch_up: false, actor: 'scheduler', ...over }) as ScheduledRunView;

  it('names the schedule, a catch-up, an admin and a run from outside', () => {
    expect(startedBy(run({}))).toBe('Schedule');
    expect(startedBy(run({ catch_up: true }))).toBe('Schedule, caught up');
    expect(startedBy(run({ origin: 'run_now', actor: 'admin' }))).toBe('Run now');
    expect(startedBy(run({ origin: 'run_now', actor: 'admin', actor_name: 'Ada' }))).toBe(
      'Run now by Ada',
    );
    expect(startedBy(run({ origin: 'outside', actor: 'outside' }))).toBe('By hand');
  });
});

describe('schedulerState', () => {
  it('says the scheduler could not be checked when the heartbeat is unknown', () => {
    const state = schedulerState({ hosted: false, running: null });
    expect(state.running).toBeNull();
    expect(state.text).toContain('Could not check');
  });

  it('says stopped only when the server says so', () => {
    expect(schedulerState({ hosted: false, running: false }).running).toBe(false);
    expect(schedulerState({ hosted: true, running: null }).running).toBe(true);
  });
});
