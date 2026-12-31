import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  output,
  signal,
} from '@angular/core';

import { ConnectionsService } from '../../api/connections.service';
import type { ConnectionView, ExchangeStateView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { CheckList } from '../../shared/ui/check-list';
import { PermissionNote } from '../../shared/ui/permission-note';
import { WITHDRAWAL_OFF, exchangeChecks, exchangeStop } from './exchange-view';

/**
 * The two checks behind a crypto exchange connection (REQ-LEAD-COIN-7 to
 * -9): the key cannot move money out, and the company is on the EU list
 * of licensed crypto firms. When one of them stops orders, this says which orders and what
 * to do at the exchange.
 */
@Component({
  selector: 'app-exchange-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [CheckList, PermissionNote, TranslatePipe],
  template: `
    @let s = exchange();
    <div class="section-head">
      <h2 id="exchange-title">{{ 'Safety checks' | t }}</h2>
    </div>
    <div class="section-body stack">
      @if (stop(); as text) {
        <p class="callout" data-tone="loss" role="alert">{{ text }}</p>
      }
      <app-check-list [label]="'Safety checks' | t" [items]="checks()" />
      @if (s.history_permission; as permission) {
        <p class="callout" data-tone="warn" role="status">
          {{
            'Stonks cannot see deposits, withdrawals or coins you buy yourself. Turn on "{permission}" for the key at {name}, then choose Check again.'
              | t: { permission, name: name() }
          }}
        </p>
      }
      <p class="hint">
        {{
          'Stonks also asks {name} several times a day and before it sends orders.'
            | t: { name: name() }
        }}
      </p>
      <div class="actions">
        @if (canManage()) {
          <button
            type="button"
            class="btn"
            [disabled]="!!busy()"
            [attr.aria-busy]="busy() === 'check'"
            (click)="check()"
          >
            {{ busy() === 'check' ? ('Checking…' | t) : ('Check again' | t) }}
          </button>
          @if (s.needs_confirmation) {
            <button
              type="button"
              class="btn btn-primary"
              [disabled]="!!busy()"
              [attr.aria-busy]="busy() === 'confirm'"
              (click)="confirmOff()"
            >
              {{ 'Confirm that withdrawal is off' | t }}
            </button>
          }
        }
        <a class="text-link" [href]="s.keys_url" target="_blank" rel="noopener noreferrer"
          >{{ 'Open your keys at {name}' | t: { name: name() }
          }}<span class="visually-hidden"> {{ '(opens in a new tab)' | t }}</span></a
        >
      </div>
      <app-permission-note permission="connection.manage" />
    </div>
  `,
  styles: `
    .stack {
      display: grid;
      grid-template-columns: minmax(0, 1fr);
      gap: var(--space-3);
    }
    p {
      max-width: 68ch;
      margin: 0;
    }
    .hint {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-4);
    }
  `,
})
export class ExchangePanel {
  private readonly api = inject(ConnectionsService);
  private readonly confirm = inject(ConfirmService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);

  readonly connectionId = input.required<string>();
  readonly name = input.required<string>();
  readonly exchange = input.required<ExchangeStateView>();
  /** The connection after a check or a confirmation. */
  readonly changed = output<ConnectionView>();

  protected readonly canManage = computed(() => this.session.can('connection.manage'));
  protected readonly checks = computed(() => exchangeChecks(this.exchange(), this.name()));
  protected readonly stop = computed(() => exchangeStop(this.exchange()));
  protected readonly busy = signal<'check' | 'confirm' | null>(null);

  protected async check(): Promise<void> {
    if (this.busy()) return;
    this.busy.set('check');
    try {
      const now = await this.api.checkKey(this.connectionId());
      this.changed.emit(now);
      if (now.exchange?.stopped === 'none')
        this.toasts.success(t('Checked. Nothing stops your orders here.'));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(null);
    }
  }

  protected async confirmOff(): Promise<void> {
    if (this.busy()) return;
    const name = this.name();
    const ok = await this.confirm.confirm({
      title: t('Is withdrawal off for your key at {name}?', { name }),
      message: t(
        'Open the key at {name} and look at its permissions. If it can withdraw, anyone who gets the key can take your coins.',
        { name },
      ),
      confirmLabel: t('Confirm'),
      typedConfirmation: WITHDRAWAL_OFF,
    });
    if (!ok) return;
    this.busy.set('confirm');
    try {
      this.changed.emit(
        await this.api.confirmWithdrawalOff(this.connectionId(), { statement: WITHDRAWAL_OFF }),
      );
      this.toasts.success(t('Saved. Withdrawal is off for this key.'));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(null);
    }
  }
}
