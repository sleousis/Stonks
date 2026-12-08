import { Injectable, inject, signal } from '@angular/core';
import type { CanDeactivateFn } from '@angular/router';

import { ConfirmService } from '../../core/confirm/confirm.service';
import { t } from '../../core/i18n/translate';

/** Whether System settings holds edits not saved yet (F91). */
@Injectable({ providedIn: 'root' })
export class SettingsDraft {
  readonly dirty = signal(false);
}

/** Asks before leaving System settings with unsaved edits (F91). */
export const confirmLeaveSettings: CanDeactivateFn<unknown> = () => {
  if (!inject(SettingsDraft).dirty()) return true;
  return inject(ConfirmService).confirm({
    title: t('Leave without saving?'),
    message: t('Your changes to the system settings are not saved yet. Leaving drops them.'),
    confirmLabel: t('Leave'),
    cancelLabel: t('Stay'),
    tone: 'danger',
  });
};
