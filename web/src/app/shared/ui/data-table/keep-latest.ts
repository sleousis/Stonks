import { type Resource, type Signal, computed, effect, linkedSignal } from '@angular/core';

/**
 * The resource's value, or the last one it had while a new one loads.
 *
 * A server-paged table re-fetches on every page turn. A params change clears
 * the resource's value, so a template that checks `hasValue()` would swap the
 * table for a skeleton on each turn. Render from this signal instead and pass
 * `[busy]="res.isLoading()"`: the old page stays, dimmed, until the next one
 * arrives. An error clears it, so a retry starts from the loading state.
 *
 *   protected readonly page = keepLatest(this.orders);
 *
 * Rows of one portfolio must not stay under another one's name: pass the
 * picked portfolio as `of`, and the old page goes at once when it changes
 * (REQ-UX-SHELL-14).
 *
 *   keepLatest(this.orders, this.portfolioCtx.selectedId)
 */
export function keepLatest<T>(
  res: Resource<T>,
  of: () => unknown = () => null,
): Signal<T | undefined> {
  return linkedSignal<{ value: T | undefined; failed: boolean; of: unknown }, T | undefined>({
    source: () => ({
      value: res.hasValue() ? res.value() : undefined,
      failed: res.error() != null,
      of: of(),
    }),
    computation: (now, prev) => {
      if (now.failed) return undefined;
      if (now.value !== undefined) return now.value;
      return prev && prev.source.of === now.of ? prev.value : undefined;
    },
  });
}

/**
 * Like `keepLatest`, but a failed refresh keeps the last value too: a page
 * never loses what it already shows (REQ-STRAT-STATE-6). Show an error state
 * only while this is undefined, and `<app-refresh-note>` when it is not but
 * the resource has an error. `of` names what the value is about (a strategy
 * id, a sort): when it changes, the old value goes at once.
 *
 *   protected readonly shown = keepLoaded(this.board, this.sort);
 *
 * Call it in an injection context (a field initialiser).
 */
export function keepLoaded<T>(
  res: Resource<T>,
  of: () => unknown = () => null,
): Signal<T | undefined> {
  const shown = linkedSignal<{ value: T | undefined; of: unknown }, T | undefined>({
    source: () => ({ value: res.hasValue() ? res.value() : undefined, of: of() }),
    computation: (now, prev) =>
      now.value ?? (prev && prev.source.of === now.of ? prev.value : undefined),
  });
  // Signals are lazy: without a reader, a value that came and went while its
  // tab was closed would never have been kept.
  effect(() => void shown());
  return shown;
}

/**
 * For a list with filters: the rows on screen stay while the next page or
 * filter loads, and stay when that read fails, but never under a filter they
 * were not read with. `of` names the filter as one string, without the page.
 * With `undefined` and an error show the error state, else the refresh note.
 *
 *   protected readonly page = keepRows(this.list, () => `${this.q()}|${this.kind()}`);
 */
export function keepRows<T>(res: Resource<T>, of: () => string = () => ''): Signal<T | undefined> {
  interface Held {
    value: T | undefined;
    of: string;
  }
  const held = linkedSignal<Held & { failed: boolean }, Held>({
    source: () => ({
      value: res.hasValue() ? res.value() : undefined,
      failed: res.error() != null,
      of: of(),
    }),
    computation: (now, prev) => {
      if (now.value !== undefined) return { value: now.value, of: now.of };
      const before = prev?.value ?? { value: undefined, of: now.of };
      return now.failed && before.of !== now.of ? { value: undefined, of: now.of } : before;
    },
  });
  effect(() => void held());
  return computed(() => held().value);
}

/**
 * When the resource's last good value arrived (epoch ms), null before the
 * first one. A failed read keeps the time, so it says how old the value that
 * `keepLoaded()` still shows is. Call it in an injection context.
 */
export function loadedAt(res: Resource<unknown>): Signal<number | null> {
  const at = linkedSignal<{ value: unknown; busy: boolean }, number | null>({
    source: () => ({
      value: res.hasValue() ? res.value() : undefined,
      busy: res.isLoading(),
    }),
    computation: (now, prev) =>
      now.value !== undefined && !now.busy ? Date.now() : (prev?.value ?? null),
  });
  effect(() => void at());
  return at;
}
