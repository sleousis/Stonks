import { Injectable, effect, inject, untracked } from '@angular/core';

import { AuthService } from '../../api/auth.service';
import { SessionService } from '../auth/session.service';
import { FormatService } from './format.service';

/**
 * The person's time zone (REQ-ACCT-ID-9), kept on their account so it is
 * the same in every browser, in quiet hours, summaries and messages.
 *
 * - The account's zone wins over this device's while they are signed in,
 *   so a trip abroad changes nothing until they change it.
 * - An account with no zone yet gets this device's, once. The server only
 *   fills in an empty one, so a second device never replaces a choice.
 *   It waits until the notices are accepted: the server refuses every
 *   change before that (REQ-ACCT-REG-6). It also waits for a first password
 *   an admin set to be replaced (REQ-ACCT-AUTH-12).
 * - Signed out (or with an API token) the choice stays on this device.
 *
 * The region format for figures and dates (REQ-QUAL-I18N-4) follows the
 * account the same way: kept on it, applied after sign-in, gone at sign-out.
 * It is never filled in from a device, so a new account follows the browser.
 *
 * Instantiated at startup (app.config).
 */
@Injectable({ providedIn: 'root' })
export class TimeZoneService {
  private readonly session = inject(SessionService);
  private readonly auth = inject(AuthService);
  private readonly format = inject(FormatService);
  /** `user_id:zone` last applied, so a refresh of `me` never undoes a choice. */
  private seen: string | null = null;
  /** The person whose empty zone waits for them to accept the notices. */
  private waiting: string | null = null;

  constructor() {
    effect(() => {
      this.session.me();
      untracked(() => this.followAccount());
    });
    effect(() => {
      const due = this.session.consentDue();
      const me = this.session.me();
      if (!me || this.waiting !== me.user_id || me.password_change_due) return;
      // Still waiting for the notices; unknown (null) after a password change.
      if (due?.length) return;
      this.waiting = null;
      untracked(() => void this.fillIn(me.user_id));
    });
  }

  /** Applies the signed-in account's zone now (the auth guard calls it before a page is built). */
  followAccount(): void {
    const me = this.session.me();
    if (!me) {
      this.seen = null;
      this.waiting = null;
      this.format.setAccountZone(null);
      this.format.setAccountLocale(null);
      return;
    }
    const locale = me.via === 'session' ? (me.number_locale ?? null) : null;
    const key = `${me.user_id}:${me.timezone ?? ''}:${locale ?? ''}`;
    if (key === this.seen) return;
    this.seen = key;
    this.format.setAccountZone(me.timezone ?? null);
    this.format.setAccountLocale(locale);
    // A deputy may not save one (REQ-OPS-ABS-2) and reads this device's zone.
    if (me.timezone === null && me.via === 'session' && me.role !== 'deputy') {
      void this.fillIn(me.user_id);
    }
  }

  /**
   * The person's own choice; null means this device's zone. It shows at
   * once. Rejects when the account could not keep it, with the old zone back.
   */
  async choose(zone: string | null): Promise<void> {
    if (this.session.me()?.via !== 'session') {
      this.format.update({ timeZone: zone });
      return;
    }
    const before = this.format.accountZone();
    const next = zone ?? this.format.browser.timeZone;
    this.format.setAccountZone(next);
    try {
      await this.auth.setTimezone(next);
    } catch (err) {
      if (this.format.accountZone() === next) this.format.setAccountZone(before);
      throw err;
    }
  }

  /**
   * The person's region format for figures and dates; null means this
   * device's. It shows at once. Signed in it is kept on the account only,
   * so it never stays on a shared device after sign-out. Rejects when the
   * account could not keep it, with the old format back.
   */
  async chooseLocale(locale: string | null): Promise<void> {
    if (this.session.me()?.via !== 'session') {
      this.format.update({ locale });
      return;
    }
    const before = this.format.accountLocale();
    this.format.setAccountLocale(locale);
    try {
      await this.auth.setFormat(locale);
      // "Browser default" must win over a format this browser kept from before.
      if (locale === null) this.format.update({ locale: null });
    } catch (err) {
      if (this.format.accountLocale() === locale) this.format.setAccountLocale(before);
      throw err;
    }
  }

  private async fillIn(userId: string): Promise<void> {
    if (this.session.me()?.password_change_due) {
      this.waiting = userId;
      return;
    }
    try {
      if ((await this.session.loadConsents()).length) {
        this.waiting = userId;
        return;
      }
      if (this.session.me()?.user_id !== userId) return;
      const kept = await this.auth.fillInTimezone(this.format.active().timeZone);
      // They may have signed out, or picked a zone, while this ran.
      if (this.session.me()?.user_id === userId && this.format.accountZone() === null) {
        this.format.setAccountZone(kept.timezone);
      }
    } catch {
      // Offline or an unknown zone: this device's zone shows; the next visit tries again.
    }
  }
}
