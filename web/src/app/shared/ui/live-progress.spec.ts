import { Component, type WritableSignal, signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type { JobStatus } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import type { JobProgressDoc, ProgressNode, ProgressStep } from '../../core/jobs/progress';
import type { JobHandle } from '../../core/jobs/jobs.service';
import { LiveProgress } from './live-progress';

const NOW = Date.parse('2026-12-06T10:10:00Z');
const ago = (s: number) => new Date(NOW - s * 1000).toISOString();

interface FakeHandle extends JobHandle {
  set: {
    status: WritableSignal<JobStatus | null>;
    progress: WritableSignal<number>;
    tree: WritableSignal<JobProgressDoc | null>;
    steps: WritableSignal<ProgressStep[]>;
    updatedAt: WritableSignal<string | null>;
    aliveAt: WritableSignal<string | null>;
    cancellable: WritableSignal<boolean | null>;
    cancelRequested: WritableSignal<boolean>;
    stalledSince: WritableSignal<string | null>;
    stalledStep: WritableSignal<string | null>;
    contactLost: WritableSignal<boolean>;
    error: WritableSignal<string | null>;
    done: WritableSignal<boolean>;
    eta: WritableSignal<number | null>;
    message: WritableSignal<string | null>;
  };
  retried: number;
}

function fakeHandle(status: JobStatus | null = 'running'): FakeHandle {
  const set = {
    status: signal<JobStatus | null>(status),
    progress: signal(0),
    tree: signal<JobProgressDoc | null>(null),
    steps: signal<ProgressStep[]>([]),
    updatedAt: signal<string | null>(null),
    aliveAt: signal<string | null>(null),
    cancellable: signal<boolean | null>(null),
    cancelRequested: signal(false),
    stalledSince: signal<string | null>(null),
    stalledStep: signal<string | null>(null),
    contactLost: signal(false),
    error: signal<string | null>(null),
    done: signal(false),
    eta: signal<number | null>(null),
    message: signal<string | null>(null),
  };
  const h = {
    jobId: 'job_1',
    event: signal(null),
    status: set.status,
    progress: set.progress,
    message: set.message,
    error: set.error,
    errorDetail: signal(null),
    done: set.done,
    finished: Promise.resolve(null),
    tree: set.tree,
    steps: set.steps,
    eta: set.eta,
    etaBasis: signal('rough'),
    updatedAt: set.updatedAt,
    aliveAt: set.aliveAt,
    serverTime: signal(null),
    skewMs: signal(0),
    cancellable: set.cancellable,
    cancelRequested: set.cancelRequested,
    stalledSince: set.stalledSince,
    stalledStep: set.stalledStep,
    contactLost: set.contactLost,
    retryNow: () => h.retried++,
    stop: () => undefined,
    set,
    retried: 0,
  };
  return h as unknown as FakeHandle;
}

function node(partial: Partial<ProgressNode> & { key: string }): ProgressNode {
  return { label: partial.key, status: 'pending', done: 0, ...partial };
}

/** A lab run tuning trial 8 of 20, on fold 3 of 5. */
function tuningTree(fraction = 0.42): JobProgressDoc {
  const trial = node({
    key: 'trial-7',
    label: 'Trial 8',
    status: 'running',
    done: 3,
    total: 5,
    unit: 'fold',
    started_at: ago(60),
    updated_at: ago(4),
  });
  return {
    root: node({
      key: 'job',
      label: 'Lab run',
      status: 'running',
      children: [
        node({
          key: 'data',
          label: 'Loading data',
          status: 'done',
          weight: 2,
          started_at: ago(300),
          finished_at: ago(250),
        }),
        node({
          key: 'tuning',
          label: 'Tuning',
          status: 'running',
          done: 7,
          total: 20,
          unit: 'trial',
          weight: 45,
          started_at: ago(250),
          eta_seconds: 900,
          hidden_done: 4,
          children: [trial],
        }),
        node({ key: 'survival', label: 'Robustness tests', weight: 44 }),
      ],
    }),
    fraction,
    eta_seconds: 1500,
    eta_basis: 'rough',
    active_path: [
      { key: 'tuning', label: 'Tuning', done: 7, total: 20, unit: 'trial' },
      { key: 'trial-7', label: 'Trial 8', done: 3, total: 5, unit: 'fold' },
    ],
    updated_at: ago(4),
    alive_at: ago(2),
  };
}

function running(h: FakeHandle, tree = tuningTree()): void {
  h.set.tree.set(tree);
  h.set.steps.set(tree.active_path ?? []);
  h.set.progress.set(tree.fraction);
  h.set.updatedAt.set(tree.updated_at ?? null);
  h.set.aliveAt.set(tree.alive_at ?? null);
  h.set.eta.set(tree.eta_seconds ?? null);
}

describe('LiveProgress', () => {
  let fixture: ComponentFixture<LiveProgress>;
  let el: HTMLElement;

  beforeEach(() => {
    vi.useFakeTimers({
      toFake: ['Date', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'],
    });
    vi.setSystemTime(NOW);
    TestBed.configureTestingModule({
      providers: [{ provide: SessionService, useValue: { isAdmin: signal(false) } }],
    });
  });

  afterEach(() => vi.useRealTimers());

  function render(h: JobHandle, label = 'Lab run'): void {
    fixture = TestBed.createComponent(LiveProgress);
    fixture.componentRef.setInput('label', label);
    fixture.componentRef.setInput('handle', h);
    fixture.detectChanges();
    el = fixture.nativeElement as HTMLElement;
  }

  const text = () => el.textContent!.replace(/\s+/g, ' ');

  it('shows a queued job waiting, with no bar', () => {
    render(fakeHandle('queued'));
    expect(text()).toContain('Lab run: Waiting for a worker');
    expect(el.querySelector('progress')).toBeNull();
  });

  it('shows the overall bar, the active path and when it last moved', () => {
    const h = fakeHandle();
    running(h);
    render(h);
    expect(el.querySelector('.pct')!.textContent).toBe('42%');
    expect(text()).toContain('about 25 min left');
    const lines = [...el.querySelectorAll('.path .line-text')].map((l) => l.textContent!.trim());
    expect(lines).toEqual(['Tuning: 7 of 20 trials', 'Trial 8 of 20: 3 of 5 folds']);
    expect(text()).toContain('about 15 min left in this step');
    expect(text()).toContain('Updated 4 s ago');
    const bar = el.querySelector('progress')!;
    expect(bar.value).toBeCloseTo(0.42);
    expect(bar.getAttribute('aria-valuetext')).toBe(
      '42 percent. Tuning: 7 of 20 trials, Trial 8 of 20: 3 of 5 folds',
    );
    const fill = el.querySelector<HTMLElement>('.fill')!;
    expect(fill.style.transform).toBe('scaleX(0.42)');
  });

  it('drops a task list line whose numbered task follows it', () => {
    const h = fakeHandle();
    const tree = tuningTree(0.52);
    tree.active_path = [
      { key: 'survival', label: 'Robustness tests', done: 0, total: null },
      { key: 'walk_forward', label: 'Walk-forward test', done: 0, total: null },
      { key: 'folds', label: 'Folds', done: 0, total: 4, unit: 'fold' },
      { key: 'task-0', label: 'Fold 1', done: 0, total: null },
      { key: 'tuning', label: 'Tuning', done: 4, total: 150, unit: 'trial' },
      { key: 'task-4', label: 'Trial 5', done: 0, total: null },
    ];
    running(h, tree);
    render(h);
    const lines = [...el.querySelectorAll('.path .line-text')].map((l) => l.textContent!.trim());
    expect(lines).toEqual([
      'Robustness tests',
      'Walk-forward test',
      'Fold 1 of 4, Tuning: 4 of 150 trials, Trial 5 of 150',
    ]);
  });

  it('counts "updated" on the server clock and ticks every second', () => {
    const h = fakeHandle();
    running(h);
    render(h);
    vi.advanceTimersByTime(3000);
    fixture.detectChanges();
    expect(text()).toContain('Updated 7 s ago');
  });

  it('falls back to the bar and message of an old server', () => {
    const h = fakeHandle();
    h.set.progress.set(0.5);
    h.set.message.set('metric price (1 of 2)');
    render(h);
    expect(el.querySelector('progress')!.value).toBe(0.5);
    expect(text()).toContain('50%');
    expect(text()).toContain('metric price (1 of 2)');
    expect(text()).not.toContain('Show all steps');
    expect(text()).not.toContain('Updated');
  });

  it('never moves the shown percent backwards while running', () => {
    const h = fakeHandle();
    running(h, tuningTree(0.42));
    render(h);
    running(h, tuningTree(0.4));
    fixture.detectChanges();
    expect(el.querySelector('.pct')!.textContent).toBe('42%');
    running(h, tuningTree(0.5));
    fixture.detectChanges();
    expect(el.querySelector('.pct')!.textContent).toBe('50%');
  });

  it('opens every step with status words, pruned units and step counts', () => {
    const h = fakeHandle();
    running(h);
    render(h);
    const toggle = [...el.querySelectorAll('button')].find((b) =>
      b.textContent!.includes('Show all steps'),
    )!;
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    expect(el.querySelector('.tree')).toBeNull();
    toggle.click();
    fixture.detectChanges();
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    expect(toggle.textContent).toContain('Hide steps');
    const tree = el.querySelector('.tree')!;
    const t = tree.textContent!.replace(/\s+/g, ' ');
    expect(t).toContain('Loading data');
    expect(t).toContain('Done');
    expect(t).toContain('Running');
    expect(t).toContain('Waiting');
    expect(t).toContain('and 4 earlier trials');
    expect(t).toContain('50 s');
  });

  it('warns when nothing moved for a while but the job is alive', () => {
    const h = fakeHandle();
    const tree = { ...tuningTree(), updated_at: ago(300) };
    running(h, tree);
    render(h);
    const note = el.querySelector('[data-note="stalled"]')!;
    expect(note.textContent).toContain('Nothing has moved for 5 min. Fold 4 is still running.');
    expect(el.querySelector('[data-note="gone"]')).toBeNull();
  });

  it('shows the server stall mark with its step, no ETA, and offers to run again', () => {
    const h = fakeHandle();
    const tree = { ...tuningTree(), updated_at: ago(31 * 60), eta_seconds: 709 };
    running(h, tree);
    h.set.stalledSince.set(ago(31 * 60));
    h.set.stalledStep.set('Robustness tests: Out-of-sample test, Simulating: 0 of 14 days');
    fixture = TestBed.createComponent(LiveProgress);
    fixture.componentRef.setInput('label', 'Lab run');
    fixture.componentRef.setInput('handle', h);
    fixture.componentRef.setInput('canRerun', true);
    let reruns = 0;
    fixture.componentInstance.rerun.subscribe(() => reruns++);
    fixture.detectChanges();
    el = fixture.nativeElement as HTMLElement;
    const note = el.querySelector('[data-note="server-stalled"]')!;
    expect(note.textContent).toContain(
      'Stalled for 31 min in Robustness tests: Out-of-sample test, Simulating: 0 of 14 days. ' +
        'Cancel it, or run it again.',
    );
    expect(el.querySelector('[data-tag="stalled"]')!.textContent).toContain('Stalled');
    expect(el.querySelector('.eta')).toBeNull();
    expect(el.querySelector('[data-note="stalled"]')).toBeNull();
    note.querySelector('button')!.click();
    expect(reruns).toBe(1);
  });

  it('says the percent is the overall one', () => {
    const h = fakeHandle();
    running(h);
    render(h);
    expect(el.querySelector('.pct-of')!.textContent).toContain('overall');
  });

  it('offers no rerun when the page does not ask for it', () => {
    const h = fakeHandle();
    running(h, { ...tuningTree(), updated_at: ago(40 * 60) });
    h.set.stalledSince.set(ago(40 * 60));
    render(h);
    const note = el.querySelector('[data-note="server-stalled"]')!;
    expect(note.textContent).toContain('Stalled for 40 min.');
    expect(note.querySelector('button')).toBeNull();
  });

  it('tells a silent server apart from a slow step', () => {
    const h = fakeHandle();
    const tree = { ...tuningTree(), updated_at: ago(300), alive_at: ago(130) };
    running(h, tree);
    render(h);
    expect(el.querySelector('[data-note="gone"]')!.textContent).toContain(
      'No word from this job for 2 min. The server may have restarted.',
    );
    expect(el.querySelector('[data-note="stalled"]')).toBeNull();
  });

  it('offers Try again while the connection is lost', () => {
    const h = fakeHandle();
    running(h);
    h.set.contactLost.set(true);
    render(h);
    const note = el.querySelector('[data-note="lost"]')!;
    expect(note.textContent).toContain('Lost contact with the server. Retrying.');
    note.querySelector('button')!.click();
    expect(h.retried).toBe(1);
  });

  it('shows Cancel only when the job can be cancelled, and the stopping note after', () => {
    @Component({
      imports: [LiveProgress],
      template: `<app-live-progress label="Lab run" [handle]="h"
        ><button jobActions type="button">Stop this run</button></app-live-progress
      >`,
    })
    class Host {
      h = fakeHandle();
    }
    const host = TestBed.createComponent(Host);
    running(host.componentInstance.h);
    host.componentInstance.h.set.cancellable.set(true);
    host.detectChanges();
    const root = host.nativeElement as HTMLElement;
    expect(root.querySelector('.job-line button')?.textContent).toBe('Stop this run');

    host.componentInstance.h.set.cancelRequested.set(true);
    host.detectChanges();
    expect(root.querySelector('.job-line button')).toBeNull();
    expect(root.textContent).toContain('Stopping after the current step.');

    host.componentInstance.h.set.cancelRequested.set(false);
    host.componentInstance.h.set.cancellable.set(false);
    host.detectChanges();
    expect(root.querySelector('.job-line button')).toBeNull();
    [...root.querySelectorAll('button')]
      .find((b) => b.textContent!.includes('Show all steps'))!
      .click();
    host.detectChanges();
    expect(root.textContent).toContain('This job cannot be stopped part way.');
  });

  it('keeps the tree as "Where the time went" once finished', () => {
    const h = fakeHandle('succeeded');
    const tree = tuningTree(1);
    tree.root.status = 'done';
    for (const c of tree.root.children!) {
      c.status = 'done';
      c.started_at ??= ago(250);
      c.finished_at ??= ago(10);
    }
    running(h, tree);
    h.set.done.set(true);
    render(h, 'Backup');
    expect(text()).toContain('Backup: Finished.');
    expect(el.querySelector('progress')).toBeNull();
    const toggle = [...el.querySelectorAll('button')].find((b) =>
      b.textContent!.includes('Where the time went'),
    )!;
    toggle.click();
    fixture.detectChanges();
    expect(el.querySelector('.tree')!.textContent).toContain('4 min');
  });

  it('opens the failed step in the loss tone with the error under it', () => {
    const h = fakeHandle('failed');
    const tree = tuningTree();
    tree.root.children![1].status = 'failed';
    tree.root.children![1].children![0].status = 'failed';
    running(h, tree);
    h.set.error.set('Trial 8 ran out of memory.');
    h.set.done.set(true);
    render(h);
    const failed = el.querySelector('.tree [data-status="failed"]')!;
    expect(failed).not.toBeNull();
    expect(failed.textContent).toContain('Trial 8');
    expect(failed.querySelector('[role="alert"]')!.textContent).toContain('ran out of memory');
    expect(el.querySelectorAll('[role="alert"]').length).toBe(1);
  });

  it('announces step changes politely, at most once every 10 s, never the percent', () => {
    const h = fakeHandle();
    running(h);
    render(h);
    const region = el.querySelector('[aria-live="polite"]')!;
    expect(region.textContent!.trim()).toBe('Tuning. Trial 8 of 20: 3 of 5 folds');

    const next = tuningTree(0.6);
    next.active_path = [
      { key: 'survival', label: 'Robustness tests', done: 0, total: null },
      { key: 'permutation', label: 'Permutation test', done: 1, total: 1000, unit: 'permutation' },
    ];
    running(h, next);
    fixture.detectChanges();
    expect(region.textContent!.trim()).toBe('Tuning. Trial 8 of 20: 3 of 5 folds');
    vi.advanceTimersByTime(10_000);
    fixture.detectChanges();
    expect(region.textContent!.trim()).toBe(
      'Robustness tests. Permutation test: 1 of 1,000 permutations',
    );
    expect(region.textContent).not.toContain('%');
  });

  it('clears the announcement once the job ends', () => {
    const h = fakeHandle();
    running(h);
    render(h);
    const region = el.querySelector('[aria-live="polite"]')!;
    expect(region.textContent!.trim()).not.toBe('');
    h.set.status.set('succeeded');
    h.set.done.set(true);
    fixture.detectChanges();
    expect(region.textContent!.trim()).toBe('');
  });

  it('reads a bare progress document (the backfill)', () => {
    fixture = TestBed.createComponent(LiveProgress);
    fixture.componentRef.setInput('label', 'Backfill');
    fixture.componentRef.setInput('progress', tuningTree(0.3));
    fixture.componentRef.setInput('status', 'running');
    fixture.componentRef.setInput('headless', true);
    fixture.detectChanges();
    el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('.job-line')).toBeNull();
    expect(el.querySelector('.pct')!.textContent).toBe('30%');
    expect(text()).toContain('Tuning: 7 of 20 trials');
  });
});
