/**
 * Pure helpers for the calendar subscription panel (REQ-UNIV-CAL-17, -23):
 * the full feed URL, its webcal form and Google Calendar's subscribe link.
 */

import { t } from '../../core/i18n/translate';

/** The feed's full https URL: the server's public URL, else this origin plus the path. */
export function feedUrl(path: string, url: string | null | undefined, origin: string): string {
  return url || `${origin.replace(/\/$/, '')}${path}`;
}

/** The same feed as a `webcal://` link, which calendar apps open as a subscription. */
export function webcalUrl(httpsUrl: string): string {
  return httpsUrl.replace(/^https?:\/\//i, 'webcal://');
}

/**
 * Google Calendar's "add by URL" screen with the feed filled in. Google
 * fetches the feed from its own servers, so the URL must be reachable from
 * the internet, and Google refreshes it on its own schedule.
 */
export function googleSubscribeUrl(httpsUrl: string): string {
  return `https://calendar.google.com/calendar/r?cid=${encodeURIComponent(webcalUrl(httpsUrl))}`;
}

/** What the page says after Google sent the browser back (`?push=`). */
export function pushOutcome(push: string | null, reason: string | null): string | null {
  switch (push) {
    case 'connected':
      return t('Google Calendar is connected. Pick the calendar to write to.');
    case 'declined':
      return t(
        'Google Calendar was not connected: the consent was cancelled. Connect it again to give it.',
      );
    case 'failed':
      return t('Google Calendar was not connected: {reason}. Connect it again.', {
        reason: reason || t('something went wrong'),
      });
    default:
      return null;
  }
}
