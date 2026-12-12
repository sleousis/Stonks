import { signal } from '@angular/core';

import { readStored, stringCodec, writeStored } from '../../core/storage/stored';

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
  // Storage blocked: the checklist shows the step as not done.
  writeStored(KEY + portfolioId, at, stringCodec);
  version.update((v) => v + 1);
}

/** Reactive inside a `computed`: it reads again after `rememberPreview`. */
export function lastPreview(portfolioId: string): string | null {
  version();
  return readStored(KEY + portfolioId, stringCodec, null);
}
