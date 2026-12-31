import {
  ChangeDetectionStrategy,
  Component,
  OnInit,
  computed,
  inject,
  input,
  resource,
  signal,
} from '@angular/core';
import { Router } from '@angular/router';

import { ConnectionsService } from '../../api/connections.service';
import type { SyncResultView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { type ConfirmOptions, ConfirmService } from '../../core/confirm/confirm.service';
import { translatedWithNextStep } from '../../core/http/next-step';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService, liveIn } from '../../core/portfolio/portfolio-context.service';
import { FirstView } from '../../shared/first-view';
import { brokerWords } from '../../shared/broker-words';
import { AgoPipe, DateTimePipe } from '../../shared/format.pipes';
import { BusyButton } from '../../shared/ui/busy-button';
import { BrokerSyncNote } from '../../shared/ui/broker-sync-note';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PageHeader } from '../../shared/ui/page-header';
import { PermissionNote } from '../../shared/ui/permission-note';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { AccountList, type LinkChoice } from './account-list';
import { ExchangePanel } from './exchange-panel';
import {
  CONNECTION_STATUS_LABEL,
  SYNC_STATUS_LABEL,
  providerName,
  withTestLabels,
} from './connection-labels';
import { SYNC_STATE_LABEL, SYNC_STATE_STATUS, syncOf } from './sync-age';

const READS = msg(
  "Stonks reads this broker's positions, cash and activity into the portfolios you link.",
);

/**
 * One broker connection: its accounts and the portfolios they feed, Link,
 * Sync now (with what the sync found) and Disconnect.
 */
@Component({
  selector: 'app-connection-detail-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    FirstView,
    GuardedSection,
    PageHeader,
    PermissionNote,
    BrokerSyncNote,
    EmptyState,
    ErrorState,
    LoadingState,
    StatusPill,
    AccountList,
    ExchangePanel,
    AgoPipe,
    DateTimePipe,
    TranslatePipe,
  ],
  templateUrl: './connection-detail.page.html',
  styleUrl: './connection-detail.page.scss',
})
export class ConnectionDetailPage implements OnInit {
  readonly id = input.required<string>();

  private readonly api = inject(ConnectionsService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly router = inject(Router);
  protected readonly session = inject(SessionService);
  protected readonly portfolios = inject(PortfolioContextService);

  protected readonly providers = resource({
    loader: async () => withTestLabels(await this.api.providers()),
  });
  protected readonly connection = resource({
    params: () => ({ id: this.id() }),
    loader: ({ params }) => this.api.get(params.id),
  });
  protected readonly accounts = resource({
    params: () => ({ id: this.id() }),
    loader: ({ params }) => this.api.accounts(params.id),
  });

  protected readonly name = computed(() => {
    if (!this.connection.hasValue()) return t('Broker connection');
    const providers = this.providers.hasValue() ? this.providers.value() : undefined;
    return providerName(providers, this.connection.value().provider);
  });

  /** What Stonks does with this broker: reads only, or also trades when allowed (F53). */
  protected readonly description = computed(() => {
    if (!this.connection.hasValue() || !this.providers.hasValue()) return t(READS);
    const name = this.connection.value().provider;
    const provider = this.providers.value().find((p) => p.name === name);
    if (!provider?.can_trade) return `${t(READS)} ${t('It never places an order there.')}`;
    return `${t(READS)} ${t(
      "It places orders there only for Approve each trade and Automatic follows, and for orders you place or approve, at the linked portfolio's stage.",
    )}`;
  });

  protected readonly statusLabel = CONNECTION_STATUS_LABEL;
  protected readonly syncLabel = SYNC_STATUS_LABEL;
  protected readonly stateLabel = SYNC_STATE_LABEL;
  protected readonly stateStatus = SYNC_STATE_STATUS;
  protected readonly syncOf = syncOf;
  /** What the broker answered, in the console language. */
  protected readonly words = brokerWords;
  protected readonly canLink = computed(() => this.session.can('portfolio.manage'));
  protected readonly canManage = computed(() => this.session.can('connection.manage'));

  protected readonly syncing = signal(false);
  protected readonly syncResult = signal<SyncResultView | null>(null);
  protected readonly linkingId = signal<string | null>(null);
  protected readonly disconnecting = signal(false);

  ngOnInit(): void {
    void this.portfolios.load();
  }

  protected portfolioName(id: string): string {
    return this.portfolios.options().find((p) => p.id === id)?.name ?? t('a portfolio');
  }

  async link(choice: LinkChoice): Promise<void> {
    const target = choice.portfolioId
      ? this.portfolioName(choice.portfolioId)
      : t('a new portfolio');
    const ok = await this.confirm.confirm({
      title: t('Link {account}?', { account: choice.account.name }),
      message: t('Each sync copies its positions and cash into {target}. Nothing is traded.', {
        target,
      }),
      confirmLabel: t('Link'),
    });
    if (!ok) return;
    this.linkingId.set(choice.account.external_account_id);
    try {
      await this.api.link(this.id(), {
        external_account_id: choice.account.external_account_id,
        portfolio_id: choice.portfolioId,
      });
      this.toasts.success(
        t('Linked {account} to {target}.', { account: choice.account.name, target }),
      );
      this.accounts.reload();
      void this.portfolios.load(true);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.linkingId.set(null);
    }
  }

  async sync(): Promise<void> {
    if (this.syncing()) return;
    const name = this.name();
    const ok = await this.confirm.confirm({
      title: t('Sync {name} now?', { name }),
      message: t('Reads positions, cash and activity from the broker into the linked portfolios.'),
      confirmLabel: t('Sync now'),
    });
    if (!ok) return;
    this.syncing.set(true);
    try {
      const result = await this.api.sync(this.id());
      this.syncResult.set(result);
      if (result.status === 'error') {
        this.toasts.error(
          translatedWithNextStep(
            result.error ?? msg('The broker did not answer.'),
            t('Try again in a minute.'),
          ),
          t('Could not sync {name}', { name }),
        );
      } else {
        this.toasts.success(t('Synced {name}.', { name }));
      }
      this.connection.reload();
      this.accounts.reload();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.syncing.set(false);
    }
  }

  /**
   * Disconnecting archives the linked portfolios, so it reads as a ticket:
   * each linked account and the portfolio it feeds, LIVE when any of them
   * trades real money, and the provider's name typed to confirm.
   */
  private disconnectTicket(name: string): ConfirmOptions {
    if (!this.accounts.hasValue()) {
      // The accounts did not load: the links are not known, so never say
      // none is archived, and ask as for real money.
      return {
        title: t('Disconnect {name}?', { name }),
        message: t(
          'Stonks stops reading from {name}. The linked accounts could not be read, and every portfolio linked to {name} is archived. Your account at {name} is not touched. You may be asked for a fresh code.',
          { name },
        ),
        confirmLabel: t('Disconnect {name}', { name }),
        tone: 'danger',
        typedConfirmation: name,
        ticket: {
          live: true,
          lines: [{ label: t('Linked portfolios'), value: t('Not known') }],
        },
      };
    }
    const accounts = this.accounts.value();
    const linked = accounts.filter((a) => !!a.portfolio_id);
    const books = linked.map((a) => ({
      account: a.name,
      portfolio: this.portfolios.options().find((p) => p.id === a.portfolio_id),
      // A linked portfolio the list cannot speak for never reads as paper.
      realMoney: liveIn(this.portfolios.options(), a.portfolio_id) ?? true,
    }));
    const live = books.some((b) => b.realMoney);
    const kind = (real: boolean) => (real ? t('live') : t('paper'));
    const names = [...new Set(books.map((b) => b.portfolio?.name ?? t('a portfolio')))];
    const archived = names.length
      ? names.length === 1
        ? t('It archives the portfolio {names}.', { names: names.join(', ') })
        : t('It archives the portfolios {names}.', { names: names.join(', ') })
      : t('No portfolio is linked, so none is archived.');
    return {
      title: t('Disconnect {name}?', { name }),
      message: t(
        'Stonks stops reading from {name}. {archived} Your account at {name} is not touched. You may be asked for a fresh code.',
        { name, archived },
      ),
      confirmLabel: t('Disconnect {name}', { name }),
      tone: 'danger',
      typedConfirmation: name,
      ticket: {
        live,
        lines: books.length
          ? books.map((b) => ({
              label: b.account,
              value: b.portfolio ? `${b.portfolio.name} (${kind(b.realMoney)})` : t('A portfolio'),
            }))
          : [{ label: t('Linked portfolios'), value: t('None') }],
      },
    };
  }

  async disconnect(): Promise<void> {
    if (this.disconnecting()) return;
    const name = this.name();
    const ok = await this.confirm.confirm(this.disconnectTicket(name));
    if (!ok) return;
    this.disconnecting.set(true);
    try {
      // A stale second factor comes back as 403 step_up_required: the session
      // interceptor prompts for a code and retries once.
      const result = await this.api.remove(this.id());
      this.toasts.success(t('Disconnected {name}.', { name }));
      if (result.remote_removed === false) {
        this.toasts.info(
          t(
            '{name} did not confirm the removal on its side. You can revoke access in your {name} account.',
            { name },
          ),
        );
      }
      await this.router.navigate(['/connections']);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.disconnecting.set(false);
    }
  }
}
