import { type Resource, type Signal, linkedSignal } from '@angular/core';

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
