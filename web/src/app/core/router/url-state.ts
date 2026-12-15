import {
  type WritableSignal,
  computed,
  effect,
  inject,
  linkedSignal,
  untracked,
} from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router, convertToParamMap } from '@angular/router';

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
  const router = inject(Router);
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
    void router.navigate([], {
      relativeTo: route,
      queryParams: { [key]: value === fallback ? null : value },
      queryParamsHandling: 'merge',
      replaceUrl: true,
    });
  });
  return state;
}
