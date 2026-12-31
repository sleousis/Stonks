import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  output,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { ConnectionsService } from '../../api/connections.service';
import type { BrokerSyncView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { formatDateTime } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { brokerWords } from '../broker-words';
import { PermissionNote } from './permission-note';
import { AsOf } from './states';

/**
 * Says when the figures read from a broker are old (REQ-EXEC-CONN-12): the
 * reason, the next automatic try and a button to try now. Shows nothing
 * while the connection is in sync, so any page that shows a portfolio can
 * hold it. The server decides the state (`connections/sync_state.py`).
 *
 *   <app-broker-sync-note [sync]="portfolio.broker_sync" (synced)="reload()" />
 */
@Component({
  selector: 'app-broker-sync-note',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [AsOf, PermissionNote, RouterLink, TranslatePipe],
  template: `
    @if (words(); as w) {
      <div
        class="callout note"
        [attr.data-tone]="sync()?.state === 'error' ? 'loss' : 'warn'"
        role="status"
      >
        <p>
          @if (sync()?.last_sync_at; as at) {
            <app-as-of [day]="at" time [stale]="true" [why]="w.why" />
          } @else {
            {{ 'The broker figures were never read.' | t }} {{ w.why }}
          }
          {{ w.next }}
        </p>
        <div class="note-actions">
          @if (session.can('portfolio.manage')) {
            <button
              type="button"
              class="btn btn-compact"
              [disabled]="busy()"
              [attr.aria-busy]="busy()"
              (click)="retry()"
            >
              {{ busy() ? ('Syncing…' | t) : ('Try again now' | t) }}
            </button>
          } @else {
            <app-permission-note permission="portfolio.manage" [action]="retryAction" />
          }
          @if (link()) {
            <a class="text-link" [routerLink]="['/connections', sync()?.connection_id]">{{
              'Open the connection' | t
            }}</a>
          }
        </div>
      </div>
    }
  `,
  styles: `
    .note {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-2) var(--space-4);
    }
    .note p {
      flex: 1 1 18rem;
      margin: 0;
      overflow-wrap: anywhere;
    }
    .note-actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-3);
    }
  `,
})
export class BrokerSyncNote {
  readonly sync = input.required<BrokerSyncView | null | undefined>();
  /** A link to the connection, off where the page already is about it. */
  readonly link = input(true);
  /** A retry finished, whatever it found: read the page again. */
  readonly synced = output<void>();

  private readonly api = inject(ConnectionsService);
  private readonly toasts = inject(ToastService);
  protected readonly session = inject(SessionService);
  protected readonly busy = signal(false);
  protected readonly retryAction = msg('Try again now');

  protected readonly words = computed(() => {
    const s = this.sync();
    return s ? syncNoteWords(s) : null;
  });

  protected async retry(): Promise<void> {
    const s = this.sync();
    if (!s || this.busy()) return;
    this.busy.set(true);
    try {
      const result = await this.api.sync(s.connection_id);
      if (result.status === 'ok') this.toasts.success(t('The broker figures are up to date.'));
      else this.toasts.error(brokerWords(result.error) ?? t('The broker did not answer.'));
      this.synced.emit();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }
}

/** Why a connection's figures are old and when it is tried next, or null while they are fresh. */
export function syncNoteWords(s: BrokerSyncView): { why: string; next: string } | null {
  if (s.state !== 'stale' && s.state !== 'error') return null;
  const why =
    s.state === 'stale'
      ? t('Newer broker figures are overdue.')
      : s.reason
        ? t('The last sync did not work: {reason}', {
            reason: endSentence(brokerWords(s.reason) ?? ''),
          })
        : t('The last sync did not work.');
  const next = s.next_sync_at
    ? t('Stonks tries again at {when}.', { when: formatDateTime(s.next_sync_at) })
    : t('Stonks does not try again on its own.');
  return { why, next };
}

function endSentence(text: string): string {
  return /[.!?]$/.test(text) ? text : `${text}.`;
}
