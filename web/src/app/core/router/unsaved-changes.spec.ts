import { TestBed } from '@angular/core/testing';
import type { ActivatedRouteSnapshot, RouterStateSnapshot } from '@angular/router';

import { ConfirmService } from '../confirm/confirm.service';
import {
  type HasUnsavedChanges,
  confirmUnsavedChanges,
  leaveWithoutAsking,
  warnBeforeUnload,
} from './unsaved-changes';

describe('confirmUnsavedChanges (REQ-UX-PAGE-12)', () => {
  const run = (page: HasUnsavedChanges | null, to = '/orders') =>
    TestBed.runInInjectionContext(() =>
      confirmUnsavedChanges(
        page as HasUnsavedChanges,
        {} as ActivatedRouteSnapshot,
        {} as RouterStateSnapshot,
        { url: to } as RouterStateSnapshot,
      ),
    );

  it('lets you leave a page with nothing typed', () => {
    const confirm = vi.spyOn(TestBed.inject(ConfirmService), 'confirm');
    expect(run({ hasUnsavedChanges: () => false })).toBe(true);
    expect(run(null)).toBe(true);
    expect(confirm).not.toHaveBeenCalled();
  });

  it('asks to keep or discard what was typed', async () => {
    const confirm = vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(false);
    await expect(run({ hasUnsavedChanges: () => true })).resolves.toBe(false);
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({ confirmLabel: 'Discard', cancelLabel: 'Keep editing' }),
    );
    confirm.mockResolvedValue(true);
    await expect(run({ hasUnsavedChanges: () => true })).resolves.toBe(true);
  });

  it('never holds up the way to sign-in when the session ended', () => {
    const confirm = vi.spyOn(TestBed.inject(ConfirmService), 'confirm');
    const typed = { hasUnsavedChanges: () => true };
    expect(run(typed, '/login?next=%2Forders%2Fnew')).toBe(true);
    expect(run(typed, '/login?step=consent')).toBe(true);
    expect(confirm).not.toHaveBeenCalled();
    void run(typed, '/loginless');
    expect(confirm).toHaveBeenCalled();
  });

  it('makes the browser ask before a reload or close drops typed input', () => {
    const event = new Event('beforeunload', { cancelable: true }) as BeforeUnloadEvent;
    warnBeforeUnload(event, false);
    expect(event.defaultPrevented).toBe(false);
    warnBeforeUnload(event, true);
    expect(event.defaultPrevented).toBe(true);
  });

  // Last: once Stonks leaves on purpose, the flag stays for the page's life.
  it('never holds up a sign-out with the browser question', () => {
    leaveWithoutAsking();
    const event = new Event('beforeunload', { cancelable: true }) as BeforeUnloadEvent;
    warnBeforeUnload(event, true);
    expect(event.defaultPrevented).toBe(false);
  });
});
