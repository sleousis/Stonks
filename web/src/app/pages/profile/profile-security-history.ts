import { ChangeDetectionStrategy, Component, computed, inject, resource } from '@angular/core';

import { queryPage } from '../../core/router/url-state';
import { AuditService } from '../../api/audit.service';
import type { SecurityEventView } from '../../api/models';
import { formatDateTime } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';

export const HISTORY_PAGE = 20;

/** Plain words for the recorded actions a person sees about themselves. */
const ACTIONS: Readonly<Record<string, string>> = {
  'auth.login.password': msg('Password accepted at sign-in'),
  'auth.login_failed': msg('Wrong password at sign-in'),
  'auth.login.not_ready': msg('Sign-in before the account was ready'),
  'auth.mfa.verify': msg('Signed in with a code'),
  'auth.mfa.failed': msg('Wrong code at sign-in'),
  'auth.mfa.enrol': msg('Authenticator app set up'),
  'auth.mfa.reset': msg('Two-step sign-in reset'),
  'auth.mfa.reset_check': msg('Code accepted for a password reset'),
  'auth.mfa.recovery_requested': msg('Reset of two-step sign-in asked for'),
  'auth.mfa.recovery_confirmed': msg('Reset of two-step sign-in confirmed by email'),
  'auth.mfa.recovery_cancelled': msg('Reset of two-step sign-in cancelled'),
  'auth.mfa.recovered': msg('Two-step sign-in reset after the wait'),
  'auth.passkey.add': msg('Passkey added'),
  'auth.passkey.remove': msg('Passkey removed'),
  'auth.passkey.refused': msg('Passkey refused'),
  'auth.password.change': msg('Password changed'),
  'auth.password.reset': msg('Password reset by an admin'),
  'auth.password.reset_requested': msg('Password reset link asked for'),
  'auth.password.reset_done': msg('Password reset by link'),
  'auth.recovery_codes.regenerate': msg('New recovery codes made'),
  'auth.session.revoke': msg('A device signed out'),
  'auth.session.revoke_others': msg('Other devices signed out'),
  'auth.session.revoke_all': msg('Signed out everywhere by an admin'),
  'auth.logout': msg('Signed out'),
  'auth.token.create': msg('API token created'),
  'auth.token.revoke': msg('API token revoked'),
  'auth.token.revoke_all': msg('Every API token revoked'),
  'auth.token.use': msg('API token used'),
  'auth.invite.accept': msg('Invite accepted'),
  'user.create': msg('Account made by an admin'),
  'user.role': msg('Role changed'),
  'user.risk_policy': msg('Risk settings changed'),
  'user.status': msg('Account enabled or disabled'),
  'user.email': msg('Sign-in email changed'),
  'user.display_name': msg('Name changed'),
  'user.real_money_granted': msg('Real money allowed'),
  'user.real_money_revoked': msg('Real money taken back'),
  'user.language': msg('Console language changed'),
  'user.timezone': msg('Time zone changed'),
  'signup.created': msg('Account created'),
  'signup.email_verified': msg('Email confirmed'),
  'signup.approved': msg('Account approved'),
  'auth.bootstrap': msg('First admin account made'),
  'auth.invite.create': msg('Invite sent'),
  'auth.mfa.locked': msg('Too many wrong codes, codes paused for a while'),
  'auth.token.expire': msg('API token expired'),
  'auth.unlock': msg('Sign-in opened again by an admin'),
  'signup.email_sent': msg('Account email sent'),
  'signup.approval_requested': msg('Approval asked for'),
  'signup.blocked': msg('Sign-up refused'),
  'signup.purged': msg('Unfinished sign-up removed'),
  'signup.replaced': msg('Sign-up started again'),
  'telegram.link_code': msg('Telegram link code made'),
  'telegram.link': msg('Telegram linked'),
  'user.number_locale': msg('Number and date format changed'),
  'user.quotas': msg('Account limits changed'),
  'telegram.unlink': msg('Telegram unlinked'),
};

const BY: Readonly<Record<string, string>> = {
  you: msg('you'),
  'an admin': msg('an admin'),
  'the system': msg('the system'),
  'someone signed out': msg('someone signed out'),
};

/** The server's words for where a row came from (`describe_place`). */
const PLACES: Readonly<Record<string, string>> = {
  'This computer': msg('This computer'),
  Tailscale: msg('Tailscale'),
  'Home network': msg('Home network'),
  Internet: msg('Internet'),
  'Unknown network': msg('Unknown network'),
};

/** "Password changed". A server newer than this console still gets words, never a code. */
export function securityActionLabel(action: string): string {
  return t(ACTIONS[action] ?? msg('A change to your account'));
}

/** "By you · Tailscale · 100.64.1.2". */
export function securityEventMeta(e: Pick<SecurityEventView, 'by' | 'place' | 'ip'>): string {
  const by = t('By {who}', { who: t(BY[e.by] ?? e.by) });
  return [by, e.place ? t(PLACES[e.place] ?? e.place) : '', e.ip].filter(Boolean).join(' · ');
}

/**
 * Profile, Security history (REQ-ACCT-AUD-4): your own sign-ins, devices,
 * second factor, passkey, token and account changes, newest first, 20 at a
 * time. Rows other people caused show "an admin" or "the system", never a
 * name or where they were.
 */
@Component({
  selector: 'app-profile-security-history',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [EmptyState, ErrorState, LoadingState, TranslatePipe],
  templateUrl: './profile-security-history.html',
  styleUrl: './profile-sessions.scss',
})
export class ProfileSecurityHistory {
  private readonly api = inject(AuditService);

  protected readonly formatDateTime = formatDateTime;
  protected readonly label = securityActionLabel;
  protected readonly meta = securityEventMeta;
  protected readonly offset = queryPage('history-page', HISTORY_PAGE);
  protected readonly history = resource({
    params: () => ({ offset: this.offset() }),
    loader: ({ params }) => this.api.mine(HISTORY_PAGE, params.offset),
  });
  protected readonly hasNewer = computed(() => this.offset() > 0);
  protected readonly hasOlder = computed(
    () => this.history.hasValue() && this.offset() + HISTORY_PAGE < this.history.value().total,
  );

  protected newer(): void {
    this.offset.update((o) => Math.max(0, o - HISTORY_PAGE));
  }

  protected older(): void {
    this.offset.update((o) => o + HISTORY_PAGE);
  }
}
