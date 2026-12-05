import { TestBed } from '@angular/core/testing';
import type { ActivatedRouteSnapshot, RouterStateSnapshot } from '@angular/router';

import { ConfirmService } from '../../core/confirm/confirm.service';
import { SettingsDraft, confirmLeaveSettings } from './settings-draft';

describe('confirmLeaveSettings (F91)', () => {
  const run = () =>
    TestBed.runInInjectionContext(() =>
      confirmLeaveSettings(
        null,
        {} as ActivatedRouteSnapshot,
        {} as RouterStateSnapshot,
        {} as RouterStateSnapshot,
      ),
    );

  it('lets you leave when nothing is unsaved', () => {
    expect(run()).toBe(true);
  });

  it('asks before dropping unsaved edits', async () => {
    const confirm = vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(false);
    TestBed.inject(SettingsDraft).dirty.set(true);
    await expect(run()).resolves.toBe(false);
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({ confirmLabel: 'Leave', cancelLabel: 'Stay' }),
    );
  });
});
