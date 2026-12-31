import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { Job } from '../api/models';
import { RunningJobsService } from '../core/jobs/running-jobs.service';
import { RunningJobs, jobLink, runningRow } from './running-jobs';

function job(over: Partial<Job> & { id: string }): Job {
  return {
    kind: 'lab_run',
    status: 'running',
    progress: 0.42,
    params: {},
    created_at: '2026-12-06T10:00:00Z',
    started_at: '2026-12-06T10:00:01Z',
    ...over,
  } as Job;
}

class FakeRunning {
  readonly list = signal<readonly Job[]>([]);
  readonly said = signal('');
  readonly jobs = this.list.asReadonly();
  readonly count = () => this.list().length;
  readonly announcement = this.said.asReadonly();
  watchers = 0;
  watch(): void {
    this.watchers++;
  }
}

describe('jobLink', () => {
  it('opens a job on the page that shows it and everything else on the Jobs page', () => {
    expect(jobLink(job({ id: 'j1', kind: 'lab_run' }))).toEqual({
      path: '/lab',
      query: { job: 'j1' },
    });
    expect(jobLink(job({ id: 'j2', kind: 'backtest' })).path).toBe('/lab');
    expect(jobLink(job({ id: 'j4', kind: 'factor_bench' }))).toEqual({
      path: '/lab/factors/bench',
      query: { job: 'j4' },
    });
    expect(jobLink(job({ id: 'j3', kind: 'ingest' }))).toEqual({
      path: '/ops/jobs',
      query: { job: 'j3' },
    });
  });
});

describe('runningRow', () => {
  it('names the job, its step line, percent and time left', () => {
    const row = runningRow(
      job({
        id: 'a',
        progress: 0.42,
        eta_seconds: 600,
        steps: [{ key: 'tune', label: 'Tuning', done: 7, total: 20, unit: 'trial' }],
      } as Partial<Job> & { id: string }),
    );
    expect(row.label).toBe('Lab run');
    expect(row.line).toBe('Tuning: 7 of 20 trials');
    expect(row.percent).toBe('42%');
    expect(row.eta).toBe('about 10 min left');
  });

  it('says a queued job waits, with no percent', () => {
    const row = runningRow(job({ id: 'q', status: 'queued', progress: 0, kind: 'ingest' }));
    expect(row.label).toBe('Data update');
    expect(row.line).toBe('Waiting for a worker');
    expect(row.percent).toBeNull();
  });

  it('falls back to the plain message without a tree', () => {
    expect(runningRow(job({ id: 'm', message: 'Loading prices' })).line).toBe('Loading prices');
  });
});

describe('RunningJobs', () => {
  let fake: FakeRunning;

  beforeEach(() => {
    fake = new FakeRunning();
    TestBed.configureTestingModule({
      providers: [provideRouter([]), { provide: RunningJobsService, useValue: fake }],
    });
  });

  function render() {
    const fixture = TestBed.createComponent(RunningJobs);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    return { fixture, el };
  }

  it('starts the shared poll and shows nothing while nothing runs', () => {
    const { el } = render();
    expect(fake.watchers).toBe(1);
    expect(el.querySelector('button')).toBeNull();
  });

  it('shows the count and opens a list of links on click', () => {
    fake.list.set([
      job({ id: 'a', kind: 'lab_run', progress: 0.5 }),
      job({ id: 'b', kind: 'ingest', status: 'queued', progress: 0 }),
    ]);
    const { fixture, el } = render();
    const button = el.querySelector<HTMLButtonElement>('button.jobs-button')!;
    expect(button.textContent).toContain('2');
    expect(button.textContent).toContain('Jobs: 1 running, 1 waiting');
    expect(button.getAttribute('aria-expanded')).toBe('false');

    button.click();
    fixture.detectChanges();
    expect(button.getAttribute('aria-expanded')).toBe('true');
    const sheet = el.querySelector('#running-jobs')!;
    expect(sheet.textContent).toContain('Running jobs');
    const links = [...sheet.querySelectorAll<HTMLAnchorElement>('a')];
    expect(links.map((a) => a.getAttribute('href'))).toEqual([
      '/lab?job=a',
      '/ops/jobs?job=b',
      '/ops/jobs',
    ]);
    expect(links[0].textContent).toContain('50%');
    expect(links[2].textContent).toContain('All jobs');
  });

  it('closes on Escape and gives focus back to the button', () => {
    fake.list.set([job({ id: 'a' })]);
    const { fixture, el } = render();
    const button = el.querySelector<HTMLButtonElement>('button.jobs-button')!;
    button.click();
    fixture.detectChanges();
    el.querySelector('#running-jobs')!.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }),
    );
    fixture.detectChanges();
    expect(el.querySelector('#running-jobs')).toBeNull();
    expect(document.activeElement === button || !document.body.contains(button)).toBe(true);
  });

  it('closes when the last job ends', () => {
    fake.list.set([job({ id: 'a' })]);
    const { fixture, el } = render();
    el.querySelector<HTMLButtonElement>('button.jobs-button')!.click();
    fixture.detectChanges();
    fake.list.set([]);
    fixture.detectChanges();
    expect(el.querySelector('#running-jobs')).toBeNull();
    expect(el.querySelector('button.jobs-button')).toBeNull();
  });

  it('keeps a polite live region for starts and ends, even when hidden', () => {
    const { fixture, el } = render();
    fake.said.set('Lab run ended.');
    fixture.detectChanges();
    const live = el.querySelector('[aria-live="polite"]')!;
    expect(live.textContent?.trim()).toBe('Lab run ended.');
  });
});
