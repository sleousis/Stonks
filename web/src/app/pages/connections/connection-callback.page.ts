import {
  ChangeDetectionStrategy,
  Component,
  OnInit,
  computed,
  inject,
  resource,
} from '@angular/core';
import { ActivatedRoute, RouterLink } from '@angular/router';

import { ConnectionsService } from '../../api/connections.service';
import type { ConnectedAccountView, ConnectionView } from '../../api/models';
import { errorMessage } from '../../core/http/api-error';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { brokerWords } from '../../shared/broker-words';
import { PageHeader } from '../../shared/ui/page-header';
import { EmptyState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { AccountList } from './account-list';
import { CONNECTION_STATUS_LABEL, providerName } from './connection-labels';

interface Finished {
  connection: ConnectionView;
  /** Null when the accounts read failed: the connection itself is made. */
  accounts: ConnectedAccountView[] | null;
  provider: string;
}

/** Thrown when the return address lacks what the callback route needs. */
class IncompleteReturn extends Error {
  constructor() {
    super(t('This return link is missing its details. Start connecting again.'));
  }
}

/**
 * Where a provider's hosted sign-in sends the browser back. Passes the
 * query parameters (`connection_id`, `state` and the provider's `status`)
 * to the callback route once, then shows the connection and its accounts.
 */
@Component({
  selector: 'app-connection-callback-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    PageHeader,
    EmptyState,
    LoadingState,
    StatusPill,
    AccountList,
    RouterLink,
    TranslatePipe,
  ],
  template: `
    <app-page-header
      [title]="'Finishing your connection' | t"
      [description]="'Checking with the broker and reading your accounts.' | t"
    />
    <section class="panel" aria-labelledby="result-title">
      <div class="panel-head">
        <h2 id="result-title">
          @if (result.hasValue()) {
            {{ result.value().provider }}
          } @else {
            {{ 'Connection' | t }}
          }
        </h2>
      </div>
      <div class="panel-body">
        @if (result.error(); as err) {
          <!-- No retry: the provider's state works once, so a new attempt starts over. -->
          <div class="failed callout" data-tone="loss" role="alert">
            <p class="callout-title">{{ 'Could not finish connecting' | t }}</p>
            <p>{{ message(err) }}</p>
          </div>
          <p class="actions">
            <a class="btn btn-primary" routerLink="/connections">{{ 'Back to connections' | t }}</a>
          </p>
        } @else if (!result.hasValue()) {
          <app-loading-state [label]="'Finishing your connection' | t" [rows]="2" />
        } @else {
          @let r = result.value();
          @if (r.connection.status === 'active') {
            <p class="lead">
              <app-status-pill status="active" [label]="statusLabel.active | t" />
              {{ '{name} is connected.' | t: { name: r.provider } }}
            </p>
          } @else {
            <p class="lead" role="alert">
              <app-status-pill
                [status]="r.connection.status"
                [label]="statusLabel[r.connection.status] | t"
              />
              {{
                words(r.connection.last_error) ??
                  ('The connection was not finished at the broker.' | t)
              }}
              {{ 'Start connecting again from the connections page.' | t }}
            </p>
          }
          @if (r.accounts === null) {
            <p class="muted" role="status">
              {{ 'Could not read the accounts just now. Open this connection to see them.' | t }}
            </p>
          } @else if (r.accounts.length === 0) {
            <app-empty-state
              [title]="'No accounts found yet' | t"
              [message]="'Accounts appear after the broker confirms the connection.' | t"
            />
          } @else {
            <app-account-list [accounts]="r.accounts" [portfolios]="portfolios.options()" />
          }
          <p class="actions">
            <a class="btn btn-primary" [routerLink]="['/connections', r.connection.id]">{{
              'Open this connection' | t
            }}</a>
            <a class="btn" routerLink="/connections">{{ 'Back to connections' | t }}</a>
          </p>
        }
      </div>
    </section>
  `,
  styles: `
    .failed {
      overflow-wrap: anywhere;
    }
    .failed p {
      margin: 0;
    }
    .lead {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
      max-width: var(--measure);
      margin: 0 0 var(--space-3);
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      margin: var(--space-4) 0 0;
    }
    @media (max-width: 767.98px) {
      .actions .btn {
        width: 100%;
      }
    }
  `,
})
export class ConnectionCallbackPage implements OnInit {
  private readonly api = inject(ConnectionsService);
  private readonly route = inject(ActivatedRoute);
  protected readonly portfolios = inject(PortfolioContextService);
  protected readonly statusLabel = CONNECTION_STATUS_LABEL;
  protected readonly words = brokerWords;
  protected readonly message = errorMessage;

  private readonly query = computed(() => {
    const q = this.route.snapshot.queryParamMap;
    return { connectionId: q.get('connection_id'), state: q.get('state'), status: q.get('status') };
  });

  /** Runs once: the provider's `state` is single-use. */
  protected readonly result = resource({
    loader: async (): Promise<Finished> => {
      const { connectionId, state, status } = this.query();
      if (!connectionId || !state) throw new IncompleteReturn();
      const connection = await this.api.completePortal({
        connection_id: connectionId,
        state,
        ...(status ? { status } : {}),
      });
      // The connection is made at this point: a failed accounts read must
      // not read as a failed connection (the state cannot be used again).
      const [accounts, providers] = await Promise.all([
        this.api.accounts(connection.id).catch(() => null),
        this.api.providers().catch(() => undefined),
      ]);
      return { connection, accounts, provider: providerName(providers, connection.provider) };
    },
  });

  ngOnInit(): void {
    void this.portfolios.load();
  }
}
