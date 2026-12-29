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

/** The sign-in page, also for the code and the consent step. */
const SIGN_IN = /^\/login(?:[?#/]|$)/;

/**
 * Asks to keep editing or discard before leaving a page with typed input.
 * The way to sign-in is never held up: only Stonks goes there, when the
 * session ended or needs a step first, and it put the typed text aside for
 * after sign-in (`FormKeeperService`).
 */
export const confirmUnsavedChanges: CanDeactivateFn<HasUnsavedChanges> = (
  page,
  _route,
  _state,
  next,
) => {
  if (!page?.hasUnsavedChanges() || SIGN_IN.test(next?.url ?? '')) return true;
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
