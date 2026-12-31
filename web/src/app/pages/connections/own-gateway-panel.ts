import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  output,
  resource,
  signal,
} from '@angular/core';

import { ConnectionsService } from '../../api/connections.service';
import type { IbkrGatewayChoice } from '../../api/models';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { BusyButton } from '../../shared/ui/busy-button';
import { ModeStamp } from '../../shared/ui/mode-stamp';

/**
 * Your own Interactive Brokers login (REQ-EXEC-CONN-10): take one of the
 * gateways an admin prepared and name your account. The login itself is
 * typed on the server, never here. Hidden while there is none to take and
 * you have none.
 */
@Component({
  selector: 'app-own-gateway-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, ModeStamp, TranslatePipe],
  template: `
    @if (shown()) {
      <div class="own">
        <h3>{{ 'Your own Interactive Brokers login' | t }}</h3>
        @for (g of mine(); track g.name) {
          <div class="mine">
            <p>
              <app-mode-stamp size="sm" [live]="g.mode === 'live'" />
              <strong>{{ g.name }}</strong>
              <span class="muted">{{
                'for account {account}' | t: { account: g.account_mask ?? '' }
              }}</span>
            </p>
            <button
              type="button"
              class="btn btn-compact btn-ghost"
              [appBusy]="busy()"
              [attr.aria-label]="'Give up gateway {name}' | t: { name: g.name }"
              (click)="release(g)"
            >
              {{ 'Give up' | t }}
            </button>
          </div>
          <p class="hint">
            {{
              'Next, type your login on the server with your admin. Stonks never asks for it here. Then pick {name} when you connect.'
                | t: { name: g.name }
            }}
          </p>
        }
        @if (free().length) {
          <p class="muted">
            {{
              'Take a gateway of your own to trade with your own account. It serves only your portfolios.'
                | t
            }}
          </p>
          <form
            class="claim"
            novalidate
            (submit)="$event.preventDefault(); claim()"
            autocomplete="off"
          >
            <div class="field">
              <label for="own-gateway">{{ 'Gateway' | t }}</label>
              <select
                id="own-gateway"
                class="input"
                (change)="picked.set($any($event.target).value)"
              >
                @for (g of free(); track g.name) {
                  <option [value]="g.name" [selected]="g.name === choice()?.name">
                    {{ g.name }} ({{ g.mode === 'live' ? ('real money' | t) : ('paper' | t) }})
                  </option>
                }
              </select>
            </div>
            <div class="field">
              <label for="own-account">{{ 'Your account number' | t }}</label>
              <input
                id="own-account"
                class="input"
                spellcheck="false"
                maxlength="16"
                [value]="account()"
                [attr.aria-invalid]="missing() ? true : null"
                aria-describedby="own-account-hint"
                (input)="account.set($any($event.target).value)"
              />
              <p id="own-account-hint" [class.error]="missing()" class="hint">
                {{
                  choice()?.mode === 'live'
                    ? ('It starts with U, like U1234567.' | t)
                    : ('A paper account starts with DU, like DU1234567.' | t)
                }}
              </p>
            </div>
            <button type="submit" class="btn" [appBusy]="busy()">
              {{ 'Take this gateway' | t }}
            </button>
          </form>
        }
      </div>
    }
  `,
  styles: `
    .own {
      display: grid;
      gap: var(--space-3);
      padding: var(--space-4) 0;
    }
    h3 {
      font-size: var(--text-body);
      font-weight: var(--weight-semibold);
    }
    p {
      margin: 0;
    }
    .mine,
    .mine p {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-3);
    }
    .mine {
      justify-content: space-between;
    }
    .claim {
      display: flex;
      flex-wrap: wrap;
      align-items: flex-start;
      gap: var(--space-3) var(--space-4);
    }
    .claim .field {
      flex: 1 1 14rem;
    }
    .claim .btn {
      align-self: center;
    }
  `,
})
export class OwnGatewayPanel {
  private readonly api = inject(ConnectionsService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);

  /** The list of gateways you may connect to changed. */
  readonly changed = output<void>();

  private readonly gateways = resource({ loader: () => this.api.gateways() });
  private readonly all = computed(() => (this.gateways.hasValue() ? this.gateways.value() : []));
  protected readonly mine = computed(() => this.all().filter((g) => g.yours));
  protected readonly free = computed(() => this.all().filter((g) => !g.yours));
  protected readonly shown = computed(() => this.all().length > 0);

  protected readonly picked = signal<string | null>(null);
  protected readonly choice = computed(
    () => this.free().find((g) => g.name === this.picked()) ?? this.free()[0] ?? null,
  );
  protected readonly account = signal('');
  protected readonly missing = signal(false);
  protected readonly busy = signal(false);

  async claim(): Promise<void> {
    const gateway = this.choice();
    const account = this.account().trim();
    this.missing.set(!account);
    if (!gateway || !account || this.busy()) return;
    const ok = await this.confirm.confirm({
      title: t('Take gateway {name}?', { name: gateway.name }),
      message: t(
        'It serves only account {account} and your own portfolios. Nothing is traded until you connect it and allow orders.',
        { account },
      ),
      confirmLabel: t('Take this gateway'),
    });
    if (!ok) return;
    await this.run(async () => {
      await this.api.claimGateway({ gateway: gateway.name, account_id: account });
      this.account.set('');
      this.toasts.success(t('Gateway {name} is yours.', { name: gateway.name }));
    });
  }

  async release(gateway: IbkrGatewayChoice): Promise<void> {
    const ok = await this.confirm.confirm({
      title: t('Give up gateway {name}?', { name: gateway.name }),
      message: t(
        'It stops serving you. Ask your admin to clear your login from the server. Nobody can take it before that.',
      ),
      confirmLabel: t('Give up'),
      tone: 'danger',
    });
    if (!ok) return;
    await this.run(async () => {
      await this.api.releaseGateway(gateway.name);
      this.toasts.success(t('You gave up gateway {name}.', { name: gateway.name }));
    });
  }

  private async run(action: () => Promise<void>): Promise<void> {
    this.busy.set(true);
    try {
      await action();
      this.gateways.reload();
      this.changed.emit();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }
}
