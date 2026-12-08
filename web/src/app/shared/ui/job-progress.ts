import { ChangeDetectionStrategy, Component, input, signal } from '@angular/core';

import { msg } from '../../core/i18n/translate';
import type { JobHandle } from '../../core/jobs/jobs.service';
import { LiveProgress, type PlainError, jobText } from './live-progress';

/** "Waiting for a worker", the job's own message while it runs, then how it ended. */
export { jobText };

/**
 * The read of a finished job's result. GET errors are not toasted, so a
 * failed read is kept here and `<app-job-progress [result]>` shows it inline
 * with Try again, instead of a silent "Finished.".
 *
 *   protected readonly restored = new JobResult<RestoreResultView>();
 *   const view = await this.restored.load(() => this.ops.restoreResult(job.id));
 */
export class JobResult<T> {
  private readonly valueSignal = signal<T | null>(null);
  private readonly errorSignal = signal<unknown>(null);
  private readonly loadingSignal = signal(false);
  private loader: (() => Promise<T>) | null = null;

  /** The loaded result, or null. */
  readonly value = this.valueSignal.asReadonly();
  /** The last read's error, or null. */
  readonly error = this.errorSignal.asReadonly();
  readonly loading = this.loadingSignal.asReadonly();

  /** Reads the result; null when the read failed (the error is kept for Retry). */
  load(loader: () => Promise<T>): Promise<T | null> {
    this.loader = loader;
    return this.retry();
  }

  /** Reads again with the last loader. */
  async retry(): Promise<T | null> {
    const loader = this.loader;
    if (!loader) return null;
    this.errorSignal.set(null);
    this.loadingSignal.set(true);
    try {
      const value = await loader();
      this.valueSignal.set(value);
      return value;
    } catch (err) {
      this.errorSignal.set(err ?? new Error(msg('The result could not load.')));
      return null;
    } finally {
      this.loadingSignal.set(false);
    }
  }

  /** Forget the last result and error (a new job starts). */
  reset(): void {
    this.loader = null;
    this.valueSignal.set(null);
    this.errorSignal.set(null);
  }
}

/**
 * A followed background job, shown by `<app-live-progress>`: status, the
 * overall bar with percent and time left, what it is doing now down to the
 * sub-step, and the error when it fails. Put a Cancel button in the
 * `jobActions` slot (it shows only while the job can be cancelled); pass a
 * `JobResult` to show a failed result read with Try again.
 *
 *   <app-job-progress label="Backup" [handle]="run" [result]="backupResult" />
 */
@Component({
  selector: 'app-job-progress',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [LiveProgress],
  template: `
    <app-live-progress
      [handle]="handle()"
      [label]="label()"
      [result]="result()"
      [open]="open()"
      [plain]="plain()"
    >
      <ng-content select="[jobActions]" ngProjectAs="[jobActions]" />
      <ng-content />
    </app-live-progress>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
  `,
})
export class JobProgress {
  readonly handle = input.required<JobHandle>();
  readonly label = input(msg('Job'));
  /** The result read after the job, to show a failed read with Try again. */
  readonly result = input<JobResult<unknown> | null>(null);
  /** Open every step from the start. */
  readonly open = input(false);
  /** Turns a raw failure into plain words. */
  readonly plain = input<PlainError>((text, details) => ({ text, details }));
}
