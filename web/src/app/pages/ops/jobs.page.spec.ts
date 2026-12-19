import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { Job } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { JOB_FETCH, JOB_POLL_MS } from '../../core/jobs/jobs.service';
import { page, tick } from '../../../testing/http';
import { JobsPage } from './jobs.page';

const NOW = Date.parse('2026-12-06T10:10:00Z');

function job(patch: Partial<Job> & Record<string, unknown>): Job {
  return {
    id: 'j1',
    kind: 'backtest',
    status: 'succeeded',
    progress: 1,
    created_at: '2026-12-06T09:00:00Z',
    params: {},
    ...patch,
  } as Job;
}

const RUNNING = job({
  id: 'lr-1',
  kind: 'lab_run',
  status: 'running',
  progress: 0.42,
  created_at: '2026-12-06T08:00:00Z',
  eta_seconds: 1500,
  cancellable: true,
  steps: [
    { key: 'tuning', label: 'Tuning', done: 7, total: 20, unit: 'trial' },
    { key: 'trial-7', label: 'Trial 8', done: 3, total: 5, unit: 'fold' },
  ],
});
const QUEUED = job({ id: 'in-1', kind: 'ingest', status: 'queued', progress: 0 });
const FINISHED = job({
  id: 'bk-1',
  kind: 'backup',
  status: 'failed',
  progress: 0.3,
  error: 'Disk full.',
});

describe('JobsPage', () => {
  let fixture: ComponentFixture<JobsPage>;
  let http: HttpTestingController;
  let el: HTMLElement;
  let running: Job[];
  let queued: Job[];
  let lists: number;
  let made: object[];

  function respond(): void {
    for (const req of http.match((r) => r.url.split('?')[0] === '/api/jobs')) {
      lists++;
      const status = new URL(req.request.urlWithParams, 'http://x').searchParams.get('status');
      if (status === 'running') req.flush(page(running));
      else if (status === 'queued') req.flush(page(queued));
      else req.flush(page([FINISHED, ...running]));
    }
  }

  async function settle(rounds = 4): Promise<void> {
    for (let i = 0; i < rounds; i++) {
      respond();
      for (const req of http.match((r) => r.url.startsWith('/api/assistant/created-objects'))) {
        req.flush(made);
      }
      for (const req of http.match((r) => /^\/api\/jobs\/[^/]+$/.test(r.url.split('?')[0]))) {
        req.flush(RUNNING);
      }
      await tick(5);
      fixture.detectChanges();
    }
  }

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] });
    vi.setSystemTime(NOW);
    running = [RUNNING];
    queued = [QUEUED];
    lists = 0;
    made = [];
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: JOB_FETCH, useValue: () => Promise.reject(new Error('no stream')) },
        { provide: JOB_POLL_MS, useValue: 60_000 },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(JobsPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
  });

  afterEach(() => {
    fixture.destroy();
    http.match(() => true).forEach((r) => r.flush(page([])));
    vi.useRealTimers();
  });

  const rows = (section: string) => [...el.querySelectorAll(`[data-group="${section}"] .job-row`)];

  it('lists running jobs first, each with a thin bar, percent, deepest step and ETA', async () => {
    await settle();
    const active = rows('active');
    expect(active.map((r) => r.querySelector('.row-label')!.textContent!.trim())).toEqual([
      'Lab run',
      'Data update',
    ]);
    const lab = active[0];
    expect(lab.querySelector('.row-pct')!.textContent).toBe('42% overall');
    expect(lab.textContent).toContain('Trial 8 of 20: 3 of 5 folds');
    expect(lab.textContent).toContain('about 25 min left');
    expect(lab.querySelector<HTMLElement>('.row-fill')!.style.transform).toBe('scaleX(0.42)');
    expect(active[1].textContent).toContain('Waiting for a worker');

    const done = rows('finished');
    expect(done).toHaveLength(1);
    expect(done[0].textContent).toContain('Backup');
    expect(done[0].querySelector('.row-fill')).toBeNull();
  });

  it('says a chat started the job, with a link back to it (CHAT-TOOL-10)', async () => {
    made = [
      {
        kind: 'job',
        objectId: 'lr-1',
        conversationId: 'cnv_3',
        conversationTitle: 'Tune momentum',
        toolCallId: 'r1',
        createdAt: '2026-12-06T08:00:00Z',
      },
    ];
    await settle();
    rows('active')[0].querySelector<HTMLButtonElement>('button')!.click();
    await settle();
    const origin = el.querySelector('.row-detail app-assistant-origin')!;
    expect(origin.textContent).toContain('Created by assistant');
    expect(origin.querySelector('a')!.getAttribute('href')).toBe('/assistant/cnv_3');
  });

  it('marks a stalled job with its step and drops its stale ETA', async () => {
    running = [
      job({
        ...RUNNING,
        progress: 0.54,
        stalled_since: '2026-12-06T09:30:00Z',
        stalled_step: 'Robustness tests: Out-of-sample test, Simulating: 0 of 14 days',
        server_time: '2026-12-06T10:10:00Z',
      }),
    ];
    await settle();
    const lab = rows('active')[0];
    expect(lab.querySelector('[data-tag="stalled"]')!.textContent).toContain('Stalled');
    expect(lab.textContent).toContain(
      'Stalled for 40 min in Robustness tests: Out-of-sample test, Simulating: 0 of 14 days.',
    );
    expect(lab.textContent).not.toContain('min left');
  });

  it('names the step a counted leaf belongs to', async () => {
    running = [
      job({
        ...RUNNING,
        steps: [
          { key: 'survival', label: 'Robustness tests', done: 0 },
          { key: 'oos', label: 'Out-of-sample test', done: 0 },
          { key: 'simulate', label: 'Simulating', done: 0, total: 14, unit: 'day' },
        ],
      }),
    ];
    await settle();
    expect(rows('active')[0].textContent).toContain('Out-of-sample test, Simulating: 0 of 14 days');
  });

  it('opens a row in place with the full live progress', async () => {
    await settle();
    const toggle = rows('active')[0].querySelector<HTMLButtonElement>('button.row-toggle')!;
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    toggle.click();
    await settle();
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    const live = rows('active')[0].querySelector('app-live-progress')!;
    expect(live).not.toBeNull();
    expect(live.textContent).toContain('Tuning: 7 of 20 trials');
    toggle.click();
    fixture.detectChanges();
    expect(rows('active')[0].querySelector('app-live-progress')).toBeNull();
  });

  it('opens the row a link names (?job=), as the top bar opens it', async () => {
    fixture.componentRef.setInput('job', 'in-1');
    await settle();
    const open = rows('active').find((r) => r.textContent!.includes('Data update'))!;
    expect(open.querySelector('.row-toggle')!.getAttribute('aria-expanded')).toBe('true');
    expect(open.querySelector('app-live-progress')).not.toBeNull();
    // Opened once: closing it by hand keeps it closed on the next read.
    open.querySelector<HTMLButtonElement>('.row-toggle')!.click();
    await settle();
    expect(open.querySelector('.row-toggle')!.getAttribute('aria-expanded')).toBe('false');
  });

  it('reads again every 2 s while anything runs, and stops when nothing does', async () => {
    await settle();
    const first = lists;
    vi.advanceTimersByTime(2100);
    await settle();
    expect(lists).toBeGreaterThan(first);

    running = [];
    vi.advanceTimersByTime(2100);
    await settle();
    const quiet = lists;
    // Only the queued ingest is left: it still counts as active.
    vi.advanceTimersByTime(2100);
    await settle();
    expect(lists).toBeGreaterThan(quiet);

    queued = [];
    vi.advanceTimersByTime(2100);
    await settle();
    const idle = lists;
    vi.advanceTimersByTime(4200);
    await settle();
    expect(lists).toBe(idle);
  });

  it('says so when there are no jobs', async () => {
    running = [];
    for (let i = 0; i < 4; i++) {
      for (const req of http.match((r) => r.url.split('?')[0] === '/api/jobs')) req.flush(page([]));
      await tick(5);
      fixture.detectChanges();
    }
    expect(el.textContent).toContain('No jobs yet');
  });
});
