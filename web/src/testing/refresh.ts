import type { HttpTestingController } from '@angular/common/http/testing';
import type { ComponentFixture } from '@angular/core/testing';

import { nextRequest, tick } from './http';

/**
 * The page's own background refresh (`autoRefresh()`, the `auto` field) runs
 * and every read in `paths` fails, as when Stonks is busy for a moment.
 */
export async function refreshFails(
  fixture: ComponentFixture<unknown>,
  http: HttpTestingController,
  ...paths: string[]
): Promise<void> {
  (fixture.componentInstance as { auto: { refresh(): void } }).auto.refresh();
  fixture.detectChanges();
  for (const path of paths) {
    const failed = { status: 500, statusText: 'Server error' };
    (await nextRequest(http, path)).flush({ title: 'Busy', status: 500, detail: 'busy' }, failed);
  }
  for (let i = 0; i < 3; i++) {
    await tick();
    fixture.detectChanges();
  }
}
