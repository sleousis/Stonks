import { Injectable } from '@angular/core';
import {
  EMPTY,
  type MonoTypeOperatorFunction,
  NEVER,
  BehaviorSubject,
  concat,
  defer,
  filter,
  takeUntil,
} from 'rxjs';

/** The page has reloaded long before this. New calls go out again if the reload was refused. */
export const RELOAD_GRACE_MS = 5000;

/**
 * A sign-out is under way: the page is about to reload on the sign-in page.
 * Until then nothing more is asked in the old session's name. A read that is
 * still on its way would come back 401 once the session ends, and that 401
 * would send the page to sign-in a second time, to come back here.
 */
@Injectable({ providedIn: 'root' })
export class SigningOut {
  private readonly under = new BehaviorSubject(false);

  start(): void {
    this.under.next(true);
  }

  /** The reload was asked for. A form with unsaved text may still refuse it. */
  reloading(): void {
    setTimeout(() => this.under.next(false), RELOAD_GRACE_MS);
  }

  /** Cancels a call at the sign-out. It never answers, so no page shows an error first. */
  drop<T>(): MonoTypeOperatorFunction<T> {
    const started = this.under.pipe(filter((out) => out));
    return (call) =>
      concat(
        call.pipe(takeUntil(started)),
        defer(() => (this.under.value ? NEVER : EMPTY)),
      );
  }
}
