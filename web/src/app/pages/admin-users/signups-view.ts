import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';

import { type SignupUserView, UsersService } from '../../api/users.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { ApiError } from '../../core/http/api-error';
import { formatAgo, formatCountry, formatDateTime } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { BusyButton } from '../../shared/ui/busy-button';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { PendingSignups } from '../../shell/pending-signups';
import { COPY } from '../signup/signup-copy';

/** Pending approvals first, then newest first (5.12). */
export function signupOrder(list: readonly SignupUserView[]): SignupUserView[] {
  const pending = (u: SignupUserView) => (u.approval === 'pending' ? 0 : 1);
  return [...list].sort(
    (a, b) => pending(a) - pending(b) || (b.created_at ?? '').localeCompare(a.created_at ?? ''),
  );
}

/** Where an account stands, in one short phrase and a pill tone. */
export function signupState(u: SignupUserView): {
  label: string;
  status: 'ok' | 'warn' | 'disabled' | 'pending';
} {
  if (u.status !== 'active') return { label: msg('Disabled'), status: 'disabled' };
  if (u.approval === 'pending') return { label: COPY.A1.pending, status: 'warn' };
  if (!u.email_verified_at) return { label: msg('Email not confirmed'), status: 'pending' };
  return { label: msg('Active'), status: 'ok' };
}

/**
 * People, New sign-ups (open sign-up, 5.12): self-service accounts, those
 * waiting for approval on top. Approve and Delete need a fresh code; the
 * session interceptor asks when the API says so. Delete removes a pending
 * account, and erases an active one the same way Delete my account does.
 */
@Component({
  selector: 'app-signups-view',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, StatusPill, EmptyState, ErrorState, LoadingState, TranslatePipe],
  templateUrl: './signups-view.html',
  styleUrl: './signups-view.scss',
})
export class SignupsView {
  private readonly api = inject(UsersService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly pending = inject(PendingSignups);

  protected readonly copy = COPY;
  protected readonly formatAgo = formatAgo;
  protected readonly formatCountry = formatCountry;
  protected readonly formatDateTime = formatDateTime;
  protected readonly state = signupState;

  protected readonly list = resource({ loader: () => this.api.signups() });
  protected readonly rows = computed(() =>
    this.list.hasValue() ? signupOrder(this.list.value()) : [],
  );
  protected readonly waiting = computed(
    () => this.rows().filter((u) => u.approval === 'pending' && u.status === 'active').length,
  );
  protected readonly busy = signal<string | null>(null);
  /** Rows that left the list after an action, with a line in their place. */
  protected readonly gone = signal<Readonly<Record<string, string>>>({});

  protected async approve(u: SignupUserView): Promise<void> {
    await this.act(u, async () => {
      await this.api.approve(u.id);
      this.toasts.success(t('Approved {name}. They can sign in now.', { name: u.display_name }));
    });
  }

  protected async disable(u: SignupUserView): Promise<void> {
    const ok = await this.confirm.confirm({
      title: t('Disable {name}?', { name: u.display_name }),
      message: t('They are signed out and cannot sign in until an admin enables them.'),
      confirmLabel: t(COPY.A1.disable),
      tone: 'danger',
    });
    if (!ok) return;
    await this.act(u, async () => {
      await this.api.update(u.id, { status: 'disabled' });
      this.toasts.success(t('Disabled {name}.', { name: u.display_name }));
    });
  }

  /** Never used and still waiting: removed outright (the server's purge rule). */
  private unused(u: SignupUserView): boolean {
    return !u.last_login_at && (u.approval === 'pending' || !u.email_verified_at);
  }

  /**
   * A waiting account can be removed at once; one someone used is disabled
   * first, then deleted with the typed word (REQ-ACCT-ID-12).
   */
  protected canDelete(u: SignupUserView): boolean {
    return this.unused(u) || u.status !== 'active';
  }

  protected async remove(u: SignupUserView): Promise<void> {
    const pending = this.unused(u);
    const reason = await this.confirm.confirmWithReason({
      title: t('Delete {name}?', { name: u.display_name }),
      message: pending
        ? t('The account is removed. They can sign up again with the same email.')
        : t(
            'Their email, name, password, follows, alerts, connections and notes are erased. Their orders and fills, alert feed and the security log are kept without their name. This cannot be undone.',
          ),
      confirmLabel: t(COPY.A1.delete),
      tone: 'danger',
      ...(pending ? {} : { typedConfirmation: 'DELETE' }),
      reason: { label: t('Reason'), hint: t('Kept in the audit log.') },
    });
    if (reason === null) return;
    await this.act(u, async () => {
      await this.api.remove(u.id, reason.trim());
      this.toasts.success(t('Deleted {name}.', { name: u.display_name }));
    });
  }

  private async act(u: SignupUserView, action: () => Promise<void>): Promise<void> {
    if (this.busy()) return;
    this.busy.set(u.id);
    try {
      await action();
      this.list.reload();
      void this.pending.refresh();
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) {
        // Deleted meanwhile: say so where the row was (section 9).
        this.gone.update((g) => ({ ...g, [u.id]: msg('This account no longer exists.') }));
        this.list.reload();
        void this.pending.refresh();
      }
      // Anything else: the error interceptor already showed the API's message.
    } finally {
      this.busy.set(null);
    }
  }

  protected goneEntries(): [string, string][] {
    return Object.entries(this.gone());
  }
}
