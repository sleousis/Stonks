import { ChangeDetectionStrategy, Component, computed, inject, resource } from '@angular/core';
import { RouterLink } from '@angular/router';

import { LiveService } from '../../api/live.service';
import type { GatewayView, OrderEfficiencyView, PortfolioBrokerView } from '../../api/models';
import { formatAgo, formatDateTime, formatNumber } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { autoRefresh } from '../../shared/auto-refresh';
import { keeping } from '../../shared/keep-resource';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { strategyDisplayName } from '../../shared/strategy-names';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill, type PillTone } from '../../shared/ui/status-pill';

/** A real fault the broker health check found, in plain words. */
const FAULT_WORDS: Record<string, string> = {
  login_refused: msg('The broker refused the login'),
  wrong_account: msg('Logged in to the wrong account'),
  competing_session: msg('Another session is logged in to this account'),
};

export interface GatewayState {
  status: string;
  label: string;
  tone: PillTone;
}

/** Connected, down, or not checked yet. */
export function gatewayState(g: GatewayView): GatewayState {
  if (!g.checked) return { status: 'queued', label: t('Not checked yet'), tone: 'neutral' };
  if (g.connected) return { status: 'ok', label: t('Connected'), tone: 'positive' };
  return { status: 'unhealthy', label: t('Down'), tone: 'negative' };
}

export function faultWords(fault: string | null | undefined): string | null {
  if (!fault) return null;
  const words = FAULT_WORDS[fault];
  return words ? t(words) : fault.replace(/_/g, ' ');
}

/** Yes, no or not known: what the last check found of the login. */
export function factText(value: boolean | null | undefined): string {
  return value == null ? t('Not known') : value ? t('Yes') : t('No');
}

/** "Broker connected" or "Broker unavailable since T", all a trader needs (REQ-EXEC-OPS-8). */
export function bookText(b: PortfolioBrokerView): {
  label: string;
  status: string;
  tone: PillTone;
} {
  if (b.status === 'connected') {
    return { label: t('Broker connected'), status: 'ok', tone: 'positive' };
  }
  if (b.status === 'not_checked') {
    return { label: t('Not checked yet'), status: 'queued', tone: 'neutral' };
  }
  const label = b.unavailable_since
    ? t('Broker unavailable since {when}', { when: formatDateTime(b.unavailable_since) })
    : t('Broker unavailable');
  return { label, status: 'unhealthy', tone: 'negative' };
}

/** "3 hours ago, 27 Sep 14:00" or "Never". */
export function whenText(at: string | null | undefined): string {
  return at ? `${formatAgo(at)}, ${formatDateTime(at)}` : t('Never');
}

/** Today's order messages for each filled order, next to the broker's limit. */
export function efficiencyText(e: OrderEfficiencyView): string {
  if (e.submitted + e.cancelled === 0) return t('None sent');
  return t('{ratio}, limit {limit}', {
    ratio: formatNumber(e.ratio, { digits: 1 }),
    limit: formatNumber(e.limit, { digits: 0 }),
  });
}

/** What to do about a ratio near or past the limit, or null while it is fine. */
export function efficiencyWarning(e: OrderEfficiencyView): string | null {
  if (e.status === 'over') {
    return t(
      'Too many order messages for the orders filled today. The broker may restrict the account. Change or cancel fewer orders.',
    );
  }
  if (e.status === 'near') {
    return t(
      "Order messages are close to the broker's limit for the orders filled today. Change or cancel fewer orders.",
    );
  }
  return null;
}

/**
 * Health: your own portfolios that trade through a gateway, with the broker
 * connected or unavailable since when. Admins also get each IB Gateway the
 * broker health check watches (REQ-EXEC-OPS-8): connected or down, logged
 * in, on the right account, the last good check, the next weekly login, how long it has been down, the fault, today's
 * order messages against the broker's limit (REQ-EXEC-BRK-16), and
 * the auto strategies it paused on your portfolios. Resuming auto needs a
 * fresh code, from the strategy's page.
 */
@Component({
  selector: 'app-gateway-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    RefreshNote,
    RouterLink,
    ModeStamp,
    StatusPill,
    EmptyState,
    ErrorState,
    LoadingState,
    TranslatePipe,
  ],
  template: `
    <section class="panel" aria-labelledby="gateways-title">
      <div class="panel-head">
        <h2 id="gateways-title">{{ title() }}</h2>
        @if (downCount(); as n) {
          <span class="down num-text">{{ '{n} down' | t: { n } }}</span>
        }
      </div>
      @if (auto.stale()) {
        <app-refresh-note [at]="auto.updatedAt()" (retry)="auto.refresh()" />
      }
      @if (gateways.error(); as err) {
        <app-error-state
          [title]="'Could not load the broker gateways' | t"
          [error]="err"
          (retry)="gateways.reload()"
        />
      } @else if (!gateways.hasValue()) {
        <app-loading-state [label]="'Loading broker gateways' | t" [rows]="2" />
      } @else if (gateways.value().gateways.length === 0 && !gateways.value().portfolios?.length) {
        <app-empty-state
          compact
          [title]="'No broker gateway' | t"
          [message]="
            gateways.value().configured
              ? ('None of your portfolios trades through a gateway.' | t)
              : ('Trading at Interactive Brokers runs through a gateway. None is set up, so every portfolio trades on paper.'
                | t)
          "
        />
      } @else {
        @if (gateways.value().portfolios?.length) {
          <ul class="books">
            @for (b of gateways.value().portfolios; track b.portfolio_id) {
              <li>
                <app-mode-stamp size="sm" [live]="b.mode === 'live'" />
                <strong>{{ b.portfolio_name }}</strong>
                <app-status-pill
                  [status]="book(b).status"
                  [label]="book(b).label"
                  [tone]="book(b).tone"
                />
                @if (b.status === 'unavailable') {
                  <p class="hint">
                    {{
                      'No orders go out through it while it is down, and a missed day is never sent late.'
                        | t
                    }}
                    @for (p of b.paused_books; track p.subscription_id) {
                      <a class="text-link" [routerLink]="['/strategies', p.strategy_id]">{{
                        'Auto paused: {name}' | t: { name: name(p.strategy_id) }
                      }}</a>
                    }
                  </p>
                }
              </li>
            }
          </ul>
        }
        <ul class="gateways">
          @for (g of gateways.value().gateways; track g.gateway) {
            <li class="gateway" [attr.data-state]="state(g).status">
              <div class="gateway-head">
                <h3>{{ g.gateway }}</h3>
                <app-mode-stamp [live]="g.mode === 'live'" />
                <app-status-pill
                  [status]="state(g).status"
                  [label]="state(g).label"
                  [tone]="state(g).tone"
                />
              </div>
              <dl class="facts">
                <div>
                  <dt>{{ 'Logged in' | t }}</dt>
                  <dd data-testid="logged-in">{{ fact(g.logged_in) }}</dd>
                </div>
                <div>
                  <dt>{{ 'Right account' | t }}</dt>
                  <dd data-testid="account-matches">{{ fact(g.account_matches) }}</dd>
                </div>
                <div>
                  <dt>{{ 'Next weekly login' | t }}</dt>
                  <dd class="num" data-testid="next-login">{{ day(g.next_reauth_at) }}</dd>
                </div>
                <div>
                  <dt>{{ 'Last good check' | t }}</dt>
                  <dd class="num">{{ when(g.last_ok_at) }}</dd>
                </div>
                <div>
                  <dt>{{ 'Last check' | t }}</dt>
                  <dd class="num">{{ when(g.last_check_at) }}</dd>
                </div>
                @if (!g.connected && g.down_since) {
                  <div>
                    <dt>{{ 'Down since' | t }}</dt>
                    <dd class="num">{{ when(g.down_since) }}</dd>
                  </div>
                  <div>
                    <dt>{{ 'Failed checks in a row' | t }}</dt>
                    <dd class="num">{{ g.consecutive_failures }}</dd>
                  </div>
                }
                <div>
                  <dt>{{ 'Order messages per filled order today' | t }}</dt>
                  <dd class="num" data-testid="order-efficiency">
                    {{ efficiency(g.order_efficiency) }}
                  </dd>
                </div>
                <div>
                  <dt>{{ 'Your portfolios on it' | t }}</dt>
                  <dd>
                    {{ g.your_portfolios.length ? g.your_portfolios.join(', ') : ('None' | t) }}
                  </dd>
                </div>
              </dl>
              @if (!g.connected && g.checked) {
                <p class="problem callout" data-tone="loss" role="note">
                  @if (fault(g.fault); as f) {
                    <strong>{{ f }}.</strong>
                  }
                  {{ g.detail ? (g.detail | t) : ('No detail recorded.' | t) }}
                  {{
                    'No orders go out through it while it is down, and a missed day is never sent late.'
                      | t
                  }}
                </p>
              }
              @if (efficiencyWarning(g.order_efficiency); as w) {
                <p class="busy callout" data-tone="warn" role="note">{{ w }}</p>
              }
              @if (g.paused_books.length || g.paused_elsewhere) {
                <div class="paused">
                  <h4>{{ 'Auto paused' | t }}</h4>
                  @if (g.paused_at) {
                    <p class="muted">{{ 'Paused {when}.' | t: { when: when(g.paused_at) } }}</p>
                  }
                  @if (g.paused_books.length) {
                    <ul>
                      @for (b of g.paused_books; track b.subscription_id) {
                        <li>
                          <a class="cell-link" [routerLink]="['/strategies', b.strategy_id]">{{
                            name(b.strategy_id)
                          }}</a>
                          <span class="muted">
                            {{ 'in {portfolio}' | t: { portfolio: b.portfolio_name } }}</span
                          >
                        </li>
                      }
                    </ul>
                    <p class="hint">
                      {{
                        "Auto stays paused when the gateway comes back. Turn it on again from the strategy's page, with a fresh code."
                          | t
                      }}
                    </p>
                  }
                  @if (g.paused_elsewhere) {
                    <p class="muted num-text">
                      {{ "{n} more in other people's portfolios." | t: { n: g.paused_elsewhere } }}
                    </p>
                  }
                </div>
              }
            </li>
          }
        </ul>
      }
    </section>
  `,
  styles: `
    @use 'breakpoints' as bp;
    .down {
      color: var(--down);
      font-weight: var(--weight-semibold);
    }
    .books {
      display: grid;
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .books li {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-3);
      padding: var(--space-3) 0;
      border-bottom: 1px solid var(--rule);
    }
    .books p {
      flex-basis: 100%;
      margin: 0;
    }
    .gateways {
      display: grid;
      gap: var(--space-3);
      margin: 0;
      padding: 0;
      list-style: none;
    }
    /* Each gateway is a row on a hairline; the status pill carries the state. */
    .gateway {
      display: grid;
      gap: var(--space-3);
      min-width: 0;
      padding: var(--space-4) 0;
      border-bottom: 1px solid var(--rule);
    }
    .gateway[data-state='unhealthy'] {
      padding-inline: var(--space-4);
      background: var(--down-soft);
    }
    .gateway-head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-3);
    }
    h3 {
      font-size: var(--text-body);
      font-weight: var(--weight-semibold);
      overflow-wrap: anywhere;
    }
    h4 {
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
      color: var(--ink-2);
    }
    .facts {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(11rem, 1fr));
      gap: var(--space-2) var(--space-4);
      margin: 0;
    }
    dt {
      font-size: var(--text-xs);
      color: var(--muted);
    }
    dd {
      margin: 2px 0 0;
      font-weight: var(--weight-medium);
      overflow-wrap: anywhere;
    }
    .problem {
      overflow-wrap: anywhere;
    }
    .paused {
      display: grid;
      gap: var(--space-2);
    }
    .paused ul {
      display: grid;
      gap: var(--space-1);
      margin: 0;
      padding-left: var(--space-4);
    }
    .paused li {
      min-height: var(--touch-min);
      display: list-item;
      line-height: var(--touch-min);
    }
    @include bp.from-tablet {
      .paused li {
        min-height: 0;
        line-height: inherit;
      }
    }
  `,
})
export class GatewayPanel {
  private readonly live = inject(LiveService);

  protected readonly gateways = keeping(resource({ loader: () => this.live.gateways() }));
  /** The broker health check runs every few minutes: read along with it. */
  protected readonly auto = autoRefresh(() => [this.gateways]);

  /** Admins count gateways. Everyone else has one link per portfolio. */
  protected readonly downCount = computed(() => {
    if (!this.gateways.hasValue()) return 0;
    const { gateways, portfolios } = this.gateways.value();
    return gateways.length
      ? gateways.filter((g) => g.checked && !g.connected).length
      : (portfolios ?? []).filter((p) => p.status === 'unavailable').length;
  });
  protected readonly title = computed(() =>
    this.gateways.hasValue() && !this.gateways.value().gateways.length
      ? t('Your broker link')
      : t('Broker gateways'),
  );

  protected readonly state = gatewayState;
  protected readonly fault = faultWords;
  protected readonly when = whenText;
  protected readonly fact = factText;
  protected readonly book = bookText;
  protected readonly day = (at: string) => formatDateTime(at);
  protected readonly efficiency = efficiencyText;
  protected readonly efficiencyWarning = efficiencyWarning;
  protected readonly name = (id: string) => strategyDisplayName(id);

  reload(): void {
    this.auto.refresh();
  }
}
