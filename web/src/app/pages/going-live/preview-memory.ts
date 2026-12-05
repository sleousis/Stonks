import { signal } from '@angular/core';

/**
 * When the owner last ran the dry-run preview of a portfolio, on this
 * browser only. The Going live checklist shows the preview step as done
 * from it. A per-viewer convenience: private windows or blocked storage
 * simply show the step as not done. A preview run on the Going live page
 * updates its checklist at once (the version signal).
 */
const KEY = 'stonks.preview.';
const version = signal(0);

export function rememberPreview(portfolioId: string, at: string = new Date().toISOString()): void {
  try {
    localStorage.setItem(KEY + portfolioId, at);
  } catch {
    // Storage blocked: the checklist shows the step as not done.
  }
  version.update((v) => v + 1);
}

/** Reactive inside a `computed`: it reads again after `rememberPreview`. */
export function lastPreview(portfolioId: string): string | null {
  version();
  try {
    return localStorage.getItem(KEY + portfolioId);
  } catch {
    return null;
  }
}
