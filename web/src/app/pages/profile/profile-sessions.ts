import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';

import { AuthService } from '../../api/auth.service';
import type { SessionView } from '../../api/models';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatAgo, formatDateTime } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { BusyButton } from '../../shared/ui/busy-button';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';

/** "Firefox on Windows, Tailscale". */
export function sessionWhere(s: Pick<SessionView, 'device' | 'place'>): string {
  return `${s.device}, ${s.place}`;
}

/** "1 browser signed out.", "3 browsers signed out.", "No other browser was signed in." */
export function signedOutText(count: number): string {
  if (count === 0) return t('No other browser was signed in.');
  return count === 1 ? t('1 browser signed out.') : t('{count} browsers signed out.', { count });
}

/**
 * Profile, Signed-in devices (REQ-UX-SEC-3): every browser signed in to
 * this account with where it came from and when it was last used, a Sign
 * out per row and Sign out everywhere else. A security alert links here.
 */
@Component({
  selector: 'app-profile-sessions',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, EmptyState, ErrorState, LoadingState, TranslatePipe],
  templateUrl: './profile-sessions.html',
  styleUrl: './profile-sessions.scss',
})
export class ProfileSessions {
  private readonly api = inject(AuthService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);

  protected readonly formatAgo = formatAgo;
  protected readonly formatDateTime = formatDateTime;
  protected readonly where = sessionWhere;

  protected readonly sessions = resource({ loader: () => this.api.sessions() });
  protected readonly others = computed(() =>
    this.sessions.hasValue() ? this.sessions.value().filter((s) => !s.current) : [],
  );
  /** The row being signed out, or `all`. */
  protected readonly busy = signal<string | null>(null);

  protected async signOut(s: SessionView): Promise<void> {
    const ok = await this.confirm.confirm({
      title: t('Sign out {device}?', { device: s.device }),
      message: t('{where} must sign in again with the password and a code.', {
        where: sessionWhere(s),
      }),
      confirmLabel: t('Sign out'),
      tone: 'danger',
    });
    if (!ok) return;
    this.busy.set(s.id);
    try {
      await this.api.signOutSession(s.id);
      this.sessions.reload();
      this.toasts.success(t('Signed out {device}.', { device: s.device }));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(null);
    }
  }

  protected async signOutOthers(): Promise<void> {
    const n = this.others().length;
    const ok = await this.confirm.confirm({
      title: t('Sign out everywhere else?'),
      message:
        n === 1
          ? t('The other browser must sign in again. This one stays signed in.')
          : t('The {n} other browsers must sign in again. This one stays signed in.', { n }),
      confirmLabel: t('Sign out everywhere else'),
      tone: 'danger',
    });
    if (!ok) return;
    this.busy.set('all');
    try {
      const done = await this.api.signOutOthers();
      this.sessions.reload();
      this.toasts.success(signedOutText(done.signed_out));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(null);
    }
  }
}
