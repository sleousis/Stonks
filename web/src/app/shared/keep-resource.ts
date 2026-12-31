import {
  type ResourceRef,
  type ResourceSnapshot,
  type ResourceStatus,
  type Signal,
  type WritableSignal,
  computed,
  effect,
  linkedSignal,
} from '@angular/core';

import { ApiError } from '../core/http/api-error';

/** A resource that does not lose its value when a later read fails. */
export interface KeptResource<T> extends ResourceRef<T> {
  /** Why the last read failed while an older value is still on screen. */
  readonly refreshError: Signal<Error | undefined>;
  hasValue(this: T extends undefined ? this : never): this is KeptResource<Exclude<T, undefined>>;
  hasValue(): boolean;
}

/** Stonks said this person may not see it, or it is gone: nothing old stays. */
const REFUSED = new Set([401, 403, 404, 410]);

/**
 * `res`, but a failed reload keeps the last value: a page never loses what it
 * already shows because one background read failed (REQ-STRAT-STATE-6). A plain
 * resource drops its value then, and the page swaps its list for an error.
 *
 *   protected readonly halts = keeping(resource({ loader: () => this.api.list() }));
 *   protected readonly auto = autoRefresh(() => [this.halts]);
 *
 *   @if (auto.stale()) {
 *     <app-refresh-note [at]="auto.updatedAt()" (retry)="auto.refresh()" />
 *   }
 *
 * `error()` is set only while there is nothing to show, so a template draws
 * its error state from it as before. The page must show the note: an old
 * value may never look like a fresh one. An answer that refuses the read
 * (signed out, no permission, gone) drops the value at once.
 *
 * The value belongs to what was asked: other params drop it. When the params
 * are built anew on every read, `of` says what the value is about instead,
 * and it stays while that is the same. Call it in an injection context.
 */
export function keeping<T>(res: ResourceRef<T>, of?: () => unknown): KeptResource<T> {
  interface Now {
    value: { is: T } | undefined;
    status: ResourceStatus;
    refused: boolean;
    of: unknown;
  }
  const held = linkedSignal<Now, { is: T } | undefined>({
    source: () => {
      const error = res.error();
      return {
        value: res.hasValue() ? { is: res.value() as T } : undefined,
        status: res.status(),
        refused: error instanceof ApiError && REFUSED.has(error.status),
        of: of?.(),
      };
    },
    computation: (now, prev) => {
      if (now.value) return now.value;
      if (now.status === 'idle' || now.refused) return undefined;
      const same = of ? prev?.source.of === now.of : now.status !== 'loading';
      return same ? prev?.value : undefined;
    },
  });
  // Signals are lazy: without a reader, a value that came and went would
  // never have been kept.
  effect(() => void held());

  const value = computed(() => {
    const kept = held();
    return kept ? kept.is : res.value();
  });
  const error = computed(() => (held() ? undefined : res.error()));
  const status = computed<ResourceStatus>(() => {
    const now = res.status();
    if (!held()) return now;
    return now === 'error' ? 'resolved' : now === 'loading' ? 'reloading' : now;
  });
  const kept: KeptResource<T> = {
    value: Object.assign(value, {
      set: (next: T) => res.set(next),
      update: (fn: (now: T) => T) => res.set(fn(value())),
      asReadonly: () => value,
    }) as unknown as WritableSignal<T>,
    error,
    status,
    isLoading: res.isLoading,
    snapshot: computed(
      () =>
        (error()
          ? { status: 'error', error: error() }
          : { status: status(), value: value() }) as ResourceSnapshot<T>,
    ),
    refreshError: computed(() => (held() ? res.error() : undefined)),
    hasValue: () => held() !== undefined || res.hasValue(),
    set: (next: T) => res.set(next),
    update: (fn: (now: T) => T) => res.set(fn(value())),
    reload: () => res.reload(),
    destroy: () => res.destroy(),
    asReadonly: () => kept,
  } as unknown as KeptResource<T>;
  return kept;
}
