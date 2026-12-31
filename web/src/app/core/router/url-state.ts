import {
  Injectable,
  PendingTasks,
  type WritableSignal,
  computed,
  effect,
  inject,
  linkedSignal,
  untracked,
} from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { ActivatedRoute, type Params, Router, convertToParamMap } from '@angular/router';
import { EMPTY } from 'rxjs';

/**
 * Writes page choices into the address, together: a filter and the page it
 * resets change in the same moment, and two navigations at once would drop
 * the first. Parameters still on their way go along with the next write.
 */
@Injectable({ providedIn: 'root' })
export class AddressWriter {
  private readonly router = inject(Router);
  private readonly tasks = inject(PendingTasks);
  private next: Params = {};
  private sending: Params = {};
  private route: ActivatedRoute | null = null;
  private queued = false;
  /** The page is not at rest while a choice waits for its write. */
  private done: (() => void) | null = null;

  /** Set query parameters in place (null removes one), keeping the others. */
  set(route: ActivatedRoute, params: Params): void {
    if (route !== this.route) this.sending = {};
    this.route = route;
    Object.assign(this.next, params);
    if (this.queued) return;
    this.queued = true;
    this.done = this.tasks.add();
    queueMicrotask(() => this.send());
  }

  private send(): void {
    const params = { ...this.sending, ...this.next };
    this.sending = params;
    this.next = {};
    this.queued = false;
    const done = this.done;
    void this.router
      .navigate([], {
        relativeTo: this.route,
        queryParams: params,
        queryParamsHandling: 'merge',
        replaceUrl: true,
      })
      .finally(() => {
        if (this.sending === params) this.sending = {};
        done?.();
      });
  }
}

/**
 * A page choice kept in the address (REQ-UX-NAV-12): a tab, a filter, a
 * sort or a range. Back returns to the same view and a copied link opens it
 * for another person. The signal reads `?key=` (an unknown value falls back),
 * and setting it rewrites the address in place, keeping the other parameters.
 * The fallback leaves the address clean. Call it in a component's fields.
 *
 *   protected readonly range = queryState('range', 'all', ['all', '30', '90']);
 */
export function queryState<const T extends string>(
  key: string,
  fallback: NoInfer<T>,
  allowed: readonly T[],
): WritableSignal<T> {
  const route = inject(ActivatedRoute);
  const address = inject(AddressWriter);
  const params = toSignal(route.queryParamMap, {
    initialValue: route.snapshot?.queryParamMap ?? convertToParamMap({}),
  });
  const fromUrl = computed<T>(() => {
    const raw = params().get(key);
    return allowed.includes(raw as T) ? (raw as T) : fallback;
  });
  const state = linkedSignal(fromUrl);
  effect(() => {
    const value = state();
    if (value === untracked(fromUrl)) return;
    address.set(route, { [key]: value === fallback ? null : value });
  });
  return state;
}

/** Waits for `ready` in {@link queryPage}: nothing to compare the filters with yet. */
const NOT_READY = Symbol('not ready');

/**
 * The offset of a page the API cuts, kept in the address as a page number
 * from 1 (`?fills-page=3`), so Back and a copied link open the same page
 * (REQ-UX-NAV-12). Page one leaves the address clean. When `source` (the
 * filters) changes the reader starts again from page one. `ready` says when
 * the filters are known: the portfolio picker loads after the page, and its
 * first answer is not a change the reader made.
 *
 *   protected readonly offset = queryPage('fills-page', PAGE_SIZE, this.filterKey);
 */
export function queryPage(
  key: string,
  pageSize: number,
  source: () => unknown = () => null,
  ready: () => boolean = () => true,
): WritableSignal<number> {
  const route = inject(ActivatedRoute, { optional: true });
  const address = inject(AddressWriter);
  const params = toSignal(route?.queryParamMap ?? EMPTY, {
    initialValue: route?.snapshot?.queryParamMap ?? convertToParamMap({}),
  });
  const fromUrl = computed(() => (pageNumber(params().get(key)) - 1) * pageSize);
  const state = linkedSignal<{ url: number; on: unknown }, number>({
    source: () => ({ url: fromUrl(), on: ready() ? JSON.stringify(source() ?? null) : NOT_READY }),
    computation: ({ url, on }, prev) => {
      if (!prev || prev.source.url !== url) return url;
      const known = on !== NOT_READY && prev.source.on !== NOT_READY;
      return known && prev.source.on !== on ? 0 : prev.value;
    },
  });
  effect(() => {
    const value = state();
    if (!route || value === untracked(fromUrl)) return;
    const page = Math.floor(value / pageSize) + 1;
    address.set(route, { [key]: page > 1 ? String(page) : null });
  });
  return state;
}

/** A page number from an address: 1 when it is missing or not a page. */
export function pageNumber(raw: string | null): number {
  return raw && /^[1-9]\d{0,5}$/.test(raw) ? Number(raw) : 1;
}
