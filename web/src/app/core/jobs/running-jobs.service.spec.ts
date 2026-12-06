import {
  HttpTestingController,
  type TestRequest,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { DestroyRef, EnvironmentInjector, createEnvironmentInjector } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { provideApi } from '../../api/provide-api';
import type { Job } from '../../api/models';
import { page, tick } from '../../../testing/http';
import { RUNNING_JOBS_TIMING, RunningJobsService } from './running-jobs.service';

function job(over: Partial<Job> & { id: string }): Job {
  return {
    kind: 'lab_run',
    status: 'running',
    progress: 0.4,
    params: {},
    created_at: '2026-12-06T10:00:00Z',
    started_at: '2026-12-06T10:00:01Z',
    ...over,
  } as Job;
}

describe('RunningJobsService', () => {
  let http: HttpTestingController;
  let service: RunningJobsService;
  let scope: EnvironmentInjector;

  function setup(timing = { activeMs: 0, idleMs: 0, timeoutMs: 50 }) {
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: RUNNING_JOBS_TIMING, useValue: timing },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    service = TestBed.inject(RunningJobsService);
    scope = createEnvironmentInjector([], TestBed.inject(EnvironmentInjector));
  }

  afterEach(() => {
    if (!scope.destroyed) scope.destroy();
  });

  /** The `status` query of a list read. */
  const statusOf = (r: TestRequest) =>
    new URL(r.request.urlWithParams, 'http://x').searchParams.get('status');

  /** Wait for the pair of list reads (running, queued); the SDK sends them a few microtasks apart. */
  async function waitFor(): Promise<TestRequest[]> {
    const got: TestRequest[] = [];
    for (let i = 0; i < 200 && got.length < 2; i++) {
      got.push(...http.match((r) => r.url.split('?')[0] === '/api/jobs'));
      if (got.length < 2) await tick(1);
    }
    if (got.length < 2) throw new Error(`expected 2 /api/jobs reads, saw ${got.length}`);
    return got;
  }

  /** Answer the pair of list reads. */
  async function answer(running: Job[], queued: Job[] = []) {
    const pending = await waitFor();
    for (const req of pending) req.flush(page(statusOf(req) === 'queued' ? queued : running));
    await tick();
    await tick();
    return pending;
  }

  it('reads running and waiting jobs quietly, running first', async () => {
    setup();
    service.watch(scope.get(DestroyRef));
    const reqs = await answer([job({ id: 'a' })], [job({ id: 'b', status: 'queued' })]);
    expect(reqs.map(statusOf).sort()).toEqual(['queued', 'running']);
    expect(service.jobs().map((j) => j.id)).toEqual(['a', 'b']);
    expect(service.count()).toBe(2);
  });

  it('announces a start and an end, but not the first read', async () => {
    setup();
    service.watch(scope.get(DestroyRef));
    await answer([job({ id: 'a', kind: 'ingest' })]);
    expect(service.announcement()).toBe('');

    void service.refresh();
    await answer([job({ id: 'a', kind: 'ingest' }), job({ id: 'b', kind: 'lab_run' })]);
    expect(service.announcement()).toBe('Lab run started.');

    void service.refresh();
    await answer([job({ id: 'b', kind: 'lab_run', progress: 0.9 })]);
    expect(service.announcement()).toBe('Data update ended.');
  });

  it('keeps the list through a failed read and hides it after three', async () => {
    setup();
    service.watch(scope.get(DestroyRef));
    await answer([job({ id: 'a' })]);

    for (let i = 0; i < 2; i++) {
      void service.refresh();
      const reqs = await waitFor();
      reqs.forEach((r) => r.flush('down', { status: 503, statusText: 'Down' }));
      await tick();
      await tick();
      expect(service.count()).toBe(1);
    }
    void service.refresh();
    (await waitFor()).forEach((r) => r.flush('down', { status: 503, statusText: 'Down' }));
    await tick();
    await tick();
    expect(service.count()).toBe(0);
  });

  it('gives up on a read that hangs, so the loop never stalls', async () => {
    setup({ activeMs: 0, idleMs: 0, timeoutMs: 20 });
    service.watch(scope.get(DestroyRef));
    await waitFor(); // never answered
    await tick(40);
    // The hung read no longer blocks the next one.
    void service.refresh();
    expect((await waitFor()).length).toBe(2);
  });

  it('polls again on its own while jobs run, and stops when the last watcher goes', async () => {
    setup({ activeMs: 10, idleMs: 0, timeoutMs: 50 });
    service.watch(scope.get(DestroyRef));
    await answer([job({ id: 'a' })]);
    await tick(20);
    await answer([job({ id: 'a' })]);
    scope.destroy();
    // A read already on its way may still land; nothing new starts after it.
    await tick(5);
    http.match((r) => r.url.split('?')[0] === '/api/jobs').forEach((r) => r.flush(page([])));
    await tick(40);
    expect(http.match((r) => r.url.split('?')[0] === '/api/jobs').length).toBe(0);
  });
});
