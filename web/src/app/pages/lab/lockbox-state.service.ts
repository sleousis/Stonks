import { Injectable, computed, inject, resource, signal } from '@angular/core';

import { LabService } from '../../api/lab.service';
import { SessionService } from '../../core/auth/session.service';
import { ApiError } from '../../core/http/api-error';
import { ToastService } from '../../core/notify/toast.service';
import {
  FALLBACK_LOCKBOX_MONTHS,
  fallbackLockboxStart,
  isLockboxRefusal,
  lockboxSafeEnd,
  reachesLockbox,
} from './lockbox';

/**
 * The lockbox as the server has it (REQ-LAB-DATA-12, `GET /api/lab/lockbox`),
 * shared by every form that starts a lab run or a sweep. Until the server
 * answers, or when it cannot, the default of the last 12 months stands in.
 * It also remembers the ends the server refused, so the form can say so
 * next to the window instead of in a generic error.
 */
@Injectable({ providedIn: 'root' })
export class LabLockboxState {
  private readonly lab = inject(LabService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);

  /** Today, for the stand-in start. Tests replace it. */
  today: () => Date = () => new Date();

  private readonly view = resource({
    loader: () => this.lab.lockbox(),
  });

  readonly months = computed(() =>
    this.view.hasValue() ? this.view.value().months : FALLBACK_LOCKBOX_MONTHS,
  );
  /** The lockbox's first day, or null when it is off. */
  readonly start = computed<string | null>(() =>
    this.view.hasValue() ? (this.view.value().start ?? null) : fallbackLockboxStart(this.today()),
  );
  /**
   * The start the forms' default windows use: the server's first answer
   * (the stand-in until then). A later read, after a refusal, leaves the
   * forms' windows alone, so the refusal stays said next to the window.
   */
  readonly defaultStart = computed<string | null>(() => {
    if (this.firstStart === undefined && this.view.hasValue())
      this.firstStart = this.view.value().start ?? null;
    return this.firstStart === undefined ? fallbackLockboxStart(this.today()) : this.firstStart;
  });
  private firstStart: string | null | undefined;
  /** The last day a lab run reads without opening it. */
  readonly safeEnd = computed(() => lockboxSafeEnd(this.start()));
  readonly isAdmin = computed(() => this.session.isAdmin());

  /** Ends the server refused; a form keeps saying so while its end is one of them. */
  private readonly refused = signal<ReadonlySet<string>>(new Set());

  /** Does a window that ends on `end` read the lockbox? */
  reaches(end: string | null | undefined): boolean {
    if (!end) return false;
    return reachesLockbox(end, this.start()) || this.refused().has(end);
  }

  /** Would the server refuse it: it reaches the lockbox without an admin's reason. */
  blocks(end: string | null | undefined, reason: string): boolean {
    return this.reaches(end) && !(this.isAdmin() && !!reason.trim());
  }

  /** The `open_lockbox_reason` to send: an admin's reason, only when the window needs it. */
  reason(end: string | null | undefined, reason: string): string | undefined {
    const text = reason.trim();
    return this.isAdmin() && text && this.reaches(end) ? text : undefined;
  }

  /**
   * Start a lab run or sweep. The call must skip the error toast (it sends
   * `SILENT_HEADERS`): a lockbox refusal is shown next to the window, any
   * other failure is toasted here as usual. The error is thrown on.
   */
  async send<T>(end: string | null | undefined, call: () => Promise<T>): Promise<T> {
    try {
      return await call();
    } catch (err) {
      if (isLockboxRefusal(err) && end) {
        this.refused.update((s) => new Set([...s, end]));
        this.view.reload();
      } else if (err instanceof ApiError) {
        this.toasts.error(err.message, err.title);
      }
      throw err;
    }
  }
}
