import { type DestroyRef, signal } from '@angular/core';

import type { JobHandle, JobsService } from '../../core/jobs/jobs.service';

/**
 * Follows one background job at a time and loads its result when it
 * succeeds. With `keepsPartial` it also asks for what a job that was
 * cancelled or stopped part way kept, and shows nothing when there is none. A result that fails to load is kept in `error` so the page can
 * show it inline with Retry (the error interceptor does not toast GETs).
 */
export class JobFollower<T> {
  readonly handle = signal<JobHandle | null>(null);
  readonly jobId = signal<string | null>(null);
  readonly result = signal<T | null>(null);
  readonly loading = signal(false);
  readonly error = signal<unknown>(null);

  constructor(
    private readonly jobs: JobsService,
    private readonly destroyRef: DestroyRef,
    private readonly load: (jobId: string) => Promise<T>,
    private readonly keepsPartial = false,
  ) {}

  /** Track `jobId`; resolves once it ended and its result loaded (or failed to). */
  async follow(jobId: string): Promise<void> {
    this.handle()?.stop();
    const handle = this.jobs.track(jobId, this.destroyRef);
    this.jobId.set(jobId);
    this.handle.set(handle);
    this.result.set(null);
    this.error.set(null);
    // A result still loading for the previous job is not this one's.
    this.loading.set(false);
    const last = await handle.finished;
    if (this.jobId() !== jobId) return;
    if (last?.status === 'succeeded') await this.loadResult(jobId);
    else if (this.keepsPartial && last) await this.loadPartial(jobId);
  }

  /** Stop following and forget the last job and its result. */
  clear(): void {
    this.handle()?.stop();
    this.handle.set(null);
    this.jobId.set(null);
    this.result.set(null);
    this.error.set(null);
    this.loading.set(false);
  }

  /** Load the result again after a failed load. */
  retry(): void {
    const id = this.jobId();
    if (id) void this.loadResult(id);
  }

  private async loadPartial(jobId: string): Promise<void> {
    try {
      const result = await this.load(jobId);
      if (this.jobId() === jobId) this.result.set(result);
    } catch {
      // It ended before anything finished: the job's own line says why.
    }
  }

  private async loadResult(jobId: string): Promise<void> {
    this.loading.set(true);
    this.error.set(null);
    try {
      const result = await this.load(jobId);
      if (this.jobId() === jobId) this.result.set(result);
    } catch (err) {
      if (this.jobId() === jobId) this.error.set(err);
    } finally {
      // A stale load never clears the spinner of the job followed since (UX-62).
      if (this.jobId() === jobId) this.loading.set(false);
    }
  }
}
