import { DOCUMENT } from '@angular/common';
import { DestroyRef, Injectable, InjectionToken, computed, inject, signal } from '@angular/core';

import { JobsApiService } from '../../api/jobs-api.service';
import type { Job } from '../../api/models';
import { jobKindLabel } from '../../shared/progress-words';

/** How often the shell re-reads the running jobs: faster while any runs. */
export interface RunningJobsTiming {
  /** While at least one job runs or waits. */
  activeMs: number;
  /** While nothing runs. 0 turns polling off (tests). */
  idleMs: number;
  /** A read that takes longer than this counts as failed, so a hung call never stalls the loop. */
  timeoutMs: number;
}

export const RUNNING_JOBS_TIMING = new InjectionToken<RunningJobsTiming>('RUNNING_JOBS_TIMING', {
  providedIn: 'root',
  factory: () => ({ activeMs: 5_000, idleMs: 20_000, timeoutMs: 8_000 }),
});

/** Jobs listed per status. The top bar shows a handful; the Jobs page has the rest. */
const LIST_LIMIT = 50;
/** Failed reads in a row before the indicator hides rather than show stale jobs. */
const MAX_FAILURES = 3;

/**
 * The jobs the signed-in person may see that run or wait now, for the
 * running-jobs indicator in the top bar (docs/design/live-progress.md).
 *
 * One quiet poll for the whole shell: no toasts, every read time-bounded,
 * paused while the tab is hidden and read again on return. The API scopes
 * the list (your own jobs; admins see every job), so a viewer sees only what
 * they may see. `announcement` says when a job starts or ends, never on the
 * first read and never for percent changes.
 */
@Injectable({ providedIn: 'root' })
export class RunningJobsService {
  private readonly api = inject(JobsApiService);
  private readonly doc = inject(DOCUMENT);
  private readonly timing = inject(RUNNING_JOBS_TIMING);

  private readonly list = signal<readonly Job[]>([]);
  private readonly said = signal('');
  private watchers = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private inFlight = false;
  private failures = 0;
  /** Ids and labels of the last good read; null until the first one (no announcement then). */
  private known: Map<string, string> | null = null;
  private readonly onVisibility = () => this.sync();

  /** Running jobs first, then waiting ones, newest first within each. */
  readonly jobs = this.list.asReadonly();
  readonly count = computed(() => this.list().length);
  /** The last start or end, for a polite live region. */
  readonly announcement = this.said.asReadonly();

  /** Keep the list fresh until `destroyRef` goes. Watchers share one poll. */
  watch(destroyRef: DestroyRef): void {
    this.watchers += 1;
    if (this.watchers === 1) {
      this.doc.addEventListener('visibilitychange', this.onVisibility);
      this.sync();
    }
    destroyRef.onDestroy(() => {
      this.watchers -= 1;
      if (this.watchers > 0) return;
      this.doc.removeEventListener('visibilitychange', this.onVisibility);
      this.stopTimer();
    });
  }

  /** Read now. Never throws; a read already on the way is not doubled. */
  async refresh(): Promise<void> {
    if (this.inFlight) return;
    this.inFlight = true;
    try {
      const pages = await withTimeout(
        Promise.all([
          this.api.list({ status: 'running', limit: LIST_LIMIT }, true),
          this.api.list({ status: 'queued', limit: LIST_LIMIT }, true),
        ]),
        this.timing.timeoutMs,
      );
      if (!pages) {
        this.failed();
      } else {
        this.failures = 0;
        this.take([...sortNewest(pages[0].items), ...sortNewest(pages[1].items)]);
      }
    } catch {
      // Offline, signed out or a server error: say nothing.
      this.failed();
    } finally {
      this.inFlight = false;
      this.schedule();
    }
  }

  private take(jobs: Job[]): void {
    const seen = new Set<string>();
    const unique = jobs.filter((j) => (seen.has(j.id) ? false : (seen.add(j.id), true)));
    const next = new Map(unique.map((j) => [j.id, jobKindLabel(j.kind)]));
    if (this.known) {
      const started = [...next].filter(([id]) => !this.known!.has(id)).map(([, l]) => l);
      const ended = [...this.known].filter(([id]) => !next.has(id)).map(([, l]) => l);
      const parts = [...started.map((l) => `${l} started.`), ...ended.map((l) => `${l} ended.`)];
      if (parts.length) this.said.set(parts.join(' '));
    }
    this.known = next;
    this.list.set(unique);
  }

  private failed(): void {
    if (++this.failures < MAX_FAILURES) return;
    // Hide rather than show jobs that may have ended; the next good read
    // starts a fresh baseline, so nothing is announced for the gap.
    this.known = null;
    this.list.set([]);
  }

  private visible(): boolean {
    return this.doc.visibilityState !== 'hidden';
  }

  private sync(): void {
    if (this.watchers === 0) return;
    if (!this.visible()) {
      this.stopTimer();
      return;
    }
    this.stopTimer();
    void this.refresh();
  }

  private schedule(): void {
    this.stopTimer();
    if (this.watchers === 0 || !this.visible()) return;
    const wait = this.list().length ? this.timing.activeMs : this.timing.idleMs;
    if (wait <= 0) return;
    this.timer = setTimeout(() => void this.refresh(), wait);
  }

  private stopTimer(): void {
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
  }
}

function sortNewest(jobs: readonly Job[]): Job[] {
  return [...jobs].sort((a, b) =>
    (b.started_at ?? b.created_at).localeCompare(a.started_at ?? a.created_at),
  );
}

/** The promise's value, or null once `ms` pass first. */
function withTimeout<T>(work: Promise<T>, ms: number): Promise<T | null> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const timeout = new Promise<null>((resolve) => {
    timer = setTimeout(() => resolve(null), ms);
  });
  // A late failure after the timeout must not surface as unhandled.
  work.catch(() => undefined);
  return Promise.race([work, timeout]).finally(() => clearTimeout(timer));
}
