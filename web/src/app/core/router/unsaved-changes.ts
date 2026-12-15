import { inject } from '@angular/core';
import type { CanDeactivateFn } from '@angular/router';

import { ConfirmService } from '../confirm/confirm.service';
import { t } from '../i18n/translate';

/**
 * A page that holds typed input not saved or sent yet (REQ-UX-PAGE-12).
 * Its route adds `canDeactivate: [confirmUnsavedChanges]`, and its host
 * listens for `window:beforeunload` with `warnBeforeUnload`.
 */
export interface HasUnsavedChanges {
  hasUnsavedChanges(): boolean;
}

/** Asks to keep editing or discard before leaving a page with typed input. */
export const confirmUnsavedChanges: CanDeactivateFn<HasUnsavedChanges> = (page) => {
  if (!page?.hasUnsavedChanges()) return true;
  return inject(ConfirmService).confirm({
    title: t('Discard what you typed?'),
    message: t('What you typed on this page is not saved or sent yet. Leaving drops it.'),
    confirmLabel: t('Discard'),
    cancelLabel: t('Keep editing'),
    tone: 'danger',
  });
};

/** Set once Stonks itself leaves the page (a sign-out, another user). */
let leaving = false;

/**
 * Stonks loads a new page on purpose (`HARD_NAVIGATE`: a sign-out, idle or
 * not, or another user on this tab). The browser must not hold that up
 * with "Leave site?": an idle sign-out has to hide the page, and the typed
 * text is kept for after sign-in (`FormKeeperService`).
 */
export function leaveWithoutAsking(): void {
  leaving = true;
}

/** The browser's own "Leave site?" question before a reload or close drops input. */
export function warnBeforeUnload(event: BeforeUnloadEvent, unsaved: boolean): void {
  if (unsaved && !leaving) event.preventDefault();
}
