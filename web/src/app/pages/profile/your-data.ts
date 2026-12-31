import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';

import {
  type AccountExport,
  AccountService,
  type DeletionCheck,
  type QuotaUse,
} from '../../api/account.service';
import { PrivateCachesService } from '../../core/pwa/private-caches.service';
import { HARD_NAVIGATE } from '../../core/auth/hard-navigate';
import { SessionService } from '../../core/auth/session.service';
import { ApiError, errorMessage } from '../../core/http/api-error';
import { formatDateTime, formatNumber, formatTime } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { Sheet } from '../../shared/ui/sheet';
import { COPY, deletionBlocked, problemCode } from '../signup/signup-copy';

/** What each quota counts, in the words of the profile page. */
export const QUOTA_LABELS: Readonly<Record<string, string>> = {
  lab_jobs_per_day: msg('Lab runs today'),
  lab_jobs_running: msg('Lab runs at once'),
  vendor_credits_per_day: msg('Data credits today'),
  price_alerts_active: msg('Price alerts'),
  screen_alerts_active: msg('Screen alerts'),
  assistant_messages_per_day: msg('Assistant messages today'),
  data_exports_per_day: msg('Data exports today'),
  portfolios_active: msg('Portfolios'),
  subscriptions_active: msg('Strategy follows on'),
};

/** "3 of 20", "3, no limit", "Not allowed". */
export function quotaText(q: Pick<QuotaUse, 'used' | 'limit'>): string {
  if (q.limit === null) return t('{used}, no limit', { used: q.used });
  if (q.limit === 0) return t('Not allowed');
  return t('{used} of {limit}', { used: q.used, limit: q.limit });
}

/** The quotas as a list, whatever shape the server sends (a list, or `{ items }`). */
export function quotaItems(
  view: QuotaUse[] | { items?: QuotaUse[] } | null | undefined,
): QuotaUse[] {
  if (!view) return [];
  return Array.isArray(view) ? view : (view.items ?? []);
}

const DAY_MS = 24 * 60 * 60 * 1000;

/** The phrase that unlocks deletion (P3). */
export const DELETE_PHRASE = 'DELETE';

/**
 * Profile, Your data (open sign-up, 5.11): the person's quota use, a
 * download of their own data, and deleting the account. Both actions ask
 * for a fresh code from the authenticator app (the session interceptor
 * opens the prompt when the API asks). Deletion is a ticket-style sheet:
 * what goes, what stays and why, the typed phrase, the password, then the
 * code. The data goes 7 days later unless the person signs in.
 */
@Component({
  selector: 'app-your-data',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Sheet, TranslatePipe],
  templateUrl: './your-data.html',
  styleUrl: './your-data.scss',
})
export class YourData {
  private readonly api = inject(AccountService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);
  private readonly hardNavigate = inject(HARD_NAVIGATE);
  private readonly privateCaches = inject(PrivateCachesService);

  protected readonly copy = COPY;
  protected readonly phrase = DELETE_PHRASE;
  protected readonly labels = QUOTA_LABELS;
  protected readonly quotaText = quotaText;
  protected readonly formatDateTime = formatDateTime;

  // Quotas ------------------------------------------------------------------
  protected readonly quotas = resource({ loader: () => this.api.quotas() });
  protected readonly quotaList = computed(() =>
    this.quotas.hasValue() ? quotaItems(this.quotas.value()) : [],
  );
  /** Admins have no limits (8.1). */
  protected readonly exempt = computed(() => this.session.isAdmin());
  /** The export quota, for "One export per day. Next at ...". */
  private readonly exportQuota = computed(() =>
    this.quotaList().find((q) => q.kind === 'data_exports_per_day'),
  );

  // Export --------------------------------------------------------------------
  protected readonly exports = resource({ loader: () => this.api.exports() });
  /** The newest export, the one the section talks about. */
  protected readonly latest = computed<AccountExport | null>(() => {
    if (!this.exports.hasValue()) return null;
    const list = [...this.exports.value()].sort((a, b) => b.created_at.localeCompare(a.created_at));
    return list[0] ?? null;
  });
  protected readonly preparing = computed(() => this.latest()?.status === 'queued');
  protected readonly exportError = signal<string | null>(null);
  protected readonly limitReached = signal<string | null>(null);
  /** "One export per day. Next at 01:00." in local time, for 24 hours after the last one. */
  protected readonly exportBlocked = computed(() => {
    const last = this.latest();
    if (last && last.status !== 'failed') {
      const next = Date.parse(last.created_at) + DAY_MS;
      if (next > Date.now()) return nextExport(new Date(next).toISOString());
    }
    if (this.exempt()) return this.limitReached();
    const q = this.exportQuota();
    if (q && q.limit !== null && q.used >= q.limit) return nextExport(q.resets_at);
    return this.limitReached();
  });
  protected readonly starting = signal(false);

  // Delete ----------------------------------------------------------------------
  protected readonly deleting = signal(false);
  protected readonly typed = signal('');
  protected readonly removing = signal(false);
  protected readonly blockers = signal<string[]>([]);
  protected readonly deleteError = signal<string | null>(null);
  protected readonly password = signal('');
  /** Positions a deletion leaves alone: "These stay at your broker account". */
  protected readonly staying = signal<DeletionCheck['stays_at_broker']>([]);
  protected readonly formatNumber = formatNumber;
  protected readonly canDelete = computed(
    () =>
      this.typed() === DELETE_PHRASE &&
      this.password() !== '' &&
      this.blockers().length === 0 &&
      !this.removing(),
  );

  private poll: ReturnType<typeof setInterval> | null = null;

  constructor() {
    inject(DestroyRef).onDestroy(() => this.stopPolling());
  }

  protected async startExport(): Promise<void> {
    if (this.starting() || this.preparing()) return;
    this.starting.set(true);
    this.exportError.set(null);
    try {
      await this.api.startExport();
      this.exports.reload();
      this.quotas.reload();
      this.watch();
      this.toasts.success(t('Preparing your file. It shows here when it is ready.'));
    } catch (err) {
      if (err instanceof ApiError && err.status === 429) {
        this.limitReached.set(nextExport(resetsAt(err)));
      } else if (problemCode(err) !== 'step_up_required') {
        // A closed code prompt says nothing; anything else says what went wrong.
        this.exportError.set(errorMessage(err));
      }
    } finally {
      this.starting.set(false);
    }
  }

  protected downloadUrl(e: AccountExport): string {
    return this.api.downloadUrl(e.id);
  }

  protected expired(e: AccountExport): boolean {
    return e.status === 'expired' || (!!e.expires_at && Date.parse(e.expires_at) <= Date.now());
  }

  /** Open the sheet and ask what blocks deletion now, so the button can stay off (D21, D22). */
  protected async openDelete(): Promise<void> {
    this.typed.set('');
    this.password.set('');
    this.staying.set([]);
    this.deleteError.set(null);
    this.blockers.set([]);
    this.deleting.set(true);
    await this.check();
  }

  private async check(): Promise<void> {
    try {
      const check = await this.api.deletionCheck();
      this.blockers.set(blockerLines(check));
      this.staying.set(check.stays_at_broker);
    } catch {
      // The server checks again on delete and says why it refused.
    }
  }

  protected closeDelete(): void {
    if (this.removing()) return;
    this.password.set('');
    this.deleting.set(false);
  }

  protected async deleteAccount(): Promise<void> {
    if (!this.canDelete()) return;
    this.removing.set(true);
    this.deleteError.set(null);
    try {
      await this.api.deleteAccount(this.password());
      this.deleting.set(false);
      // The session is gone on the server: a full load, so nothing of this person stays.
      await this.privateCaches.clear();
      this.hardNavigate('/landing?deleted=1');
    } catch (err) {
      const code = problemCode(err);
      if (code === 'last_admin') this.blockers.set([COPY.D22]);
      else if (code === 'live_portfolio') await this.check();
      // A closed code prompt: the person knows, so no message on top.
      else if (code !== 'step_up_required') this.deleteError.set(errorMessage(err));
    } finally {
      this.removing.set(false);
    }
  }

  /** Re-read the export while it is being prepared, every 3 s. */
  private watch(): void {
    this.stopPolling();
    this.poll = setInterval(() => {
      this.exports.reload();
      if (!this.preparing() && this.exports.hasValue()) this.stopPolling();
    }, 3000);
  }

  private stopPolling(): void {
    if (this.poll !== null) clearInterval(this.poll);
    this.poll = null;
  }
}

/** "One export per day. Next at 01:00." from the next UTC midnight, in local time. */
export function nextExport(resetsAt: string | null): string {
  const at = resetsAt ?? nextUtcMidnight();
  return t('One export per day. Next at {time}.', { time: formatTime(at) });
}

function nextUtcMidnight(): string {
  const now = new Date();
  return new Date(
    Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() + 1),
  ).toISOString();
}

/** The reset time a quota refusal names, if any. */
function resetsAt(err: ApiError): string | null {
  const errors = err.problem['errors'];
  const first = Array.isArray(errors) ? (errors[0] as { resets_at?: unknown }) : null;
  return typeof first?.resets_at === 'string' ? first.resets_at : null;
}

/** One sentence per thing that blocks deletion (D21, D22). */
export function blockerLines(check: DeletionCheck): string[] {
  const lines: string[] = check.last_admin ? [COPY.D22] : [];
  for (const p of check.portfolios) {
    lines.push(deletionBlocked(p.name, p.stage.replace(/_/g, ' ')));
  }
  return lines;
}
