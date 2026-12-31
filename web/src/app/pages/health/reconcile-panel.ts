import { ChangeDetectionStrategy, Component, computed, inject, resource } from '@angular/core';
import { RouterLink } from '@angular/router';

import { LiveService } from '../../api/live.service';
import type { DriftItemView, ReconcileReportView } from '../../api/models';
import {
  formatAgo,
  formatDateTime,
  formatMoney,
  formatNumber,
  formatQuantity,
} from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { autoRefresh } from '../../shared/auto-refresh';
import { keeping } from '../../shared/keep-resource';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { ErrorState } from '../../shared/ui/states';
import { StatusPill, type PillTone } from '../../shared/ui/status-pill';

const KIND_WORDS: Record<string, string> = {
  sod: msg('Start of day'),
  submit: msg('Before submit'),
  eod: msg('End of day'),
  adhoc: msg('By hand'),
};

const ITEM_WORDS: Record<string, string> = {
  position_qty: msg('Position differs'),
  unknown_position: msg('Position Stonks never traded'),
  unknown_order: msg('Order Stonks did not place'),
  missing_order: msg('Order the broker lost'),
  order_state: msg('Order state differs'),
  unknown_execution: msg('Fill with no order'),
  unresolved_order: msg('Order outcome unknown'),
  stuck_order: msg('Order still working after the close'),
  commission_missing: msg('Commission not reported yet'),
  stale_order: msg('Order waiting at the broker'),
  statement_missing_execution: msg('Fill in the statement, not booked'),
  statement_extra_execution: msg('Booked fill missing from the statement'),
  statement_quantity: msg('Fill size differs from the statement'),
  statement_commission: msg('Commission differs from the statement'),
  cash: msg('Cash change not explained'),
  settled_cash: msg('Settled cash change not explained'),
  rules_mismatch: msg('The broker counts your account rules differently'),
};

/** What most likely caused a difference (REQ-EXEC-REC-13). A suggestion, never a verdict. */
const CAUSE_WORDS: Record<string, string> = {
  pending_fill: msg('A fill Stonks has not booked yet'),
  external_trade: msg('A trade made outside Stonks'),
  corporate_action: msg('A stock split or another company event'),
  cash_movement: msg('A deposit, withdrawal, fee or interest'),
  late_report: msg('The broker sends this later'),
};

export interface ReconcileState {
  status: string;
  label: string;
  tone: PillTone;
}

/** How a report's status reads. */
export function reconcileState(r: ReconcileReportView): ReconcileState {
  switch (r.status) {
    case 'clean':
      return { status: 'ok', label: t('Matches'), tone: 'positive' };
    case 'warn':
      return { status: 'warn', label: t('Look at it'), tone: 'warn' };
    case 'drift':
      return { status: 'halted', label: t('Drift, buys halted'), tone: 'negative' };
    case 'outage':
      return { status: 'skipped', label: t('Broker unreachable'), tone: 'warn' };
    default:
      return { status: 'unhealthy', label: t('Broker fault'), tone: 'negative' };
  }
}

export function kindWords(kind: string): string {
  const words = KIND_WORDS[kind];
  return words ? t(words) : kind;
}

export function itemWords(item: DriftItemView): string {
  const words = ITEM_WORDS[item.kind];
  return words ? t(words) : item.kind.replace(/_/g, ' ');
}

export function causeWords(item: DriftItemView): string {
  const words = item.cause ? CAUSE_WORDS[item.cause] : undefined;
  return words ? t(words) : t('Not clear yet');
}

/** One side of a difference: a figure, an order's state, or nothing at all. */
export function sideText(value: DriftItemView['ours']): string {
  if (value == null) return t('None');
  return typeof value === 'number'
    ? formatNumber(value, { digits: Number.isInteger(value) ? 0 : 2 })
    : t(value.replace(/_/g, ' '));
}

/** The broker's number less Stonks', signed, and what it is worth. */
export function differenceText(item: DriftItemView): string | null {
  if (item.difference == null) return null;
  const amount = sideText(item.difference);
  const signed = item.difference > 0 ? `+${amount}` : amount;
  if (item.value == null || CASH_KINDS.has(item.kind)) return signed;
  const worth = item.currency
    ? formatMoney(item.value, { currency: item.currency })
    : formatNumber(item.value, { digits: 2 });
  return t('{difference}, worth {value}', { difference: signed, value: worth });
}

/** Money already: the difference is its own value. */
const CASH_KINDS = new Set(['cash', 'settled_cash', 'rules_mismatch', 'statement_commission']);

/**
 * Health: the latest checks of your live portfolios against their broker.
 * The broker is the source of truth. A difference in Stonks' own positions
 * or orders halts new buys and pauses auto. Your own trades in the same
 * account are shown apart and never count. Hidden while there is no report.
 */
@Component({
  selector: 'app-reconcile-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RefreshNote, RouterLink, StatusPill, ErrorState, TranslatePipe],
  template: `
    @if (reports.error(); as err) {
      <section class="panel" aria-labelledby="reconcile-title">
        <div class="panel-head">
          <h2 id="reconcile-title">{{ 'Broker reconciliation' | t }}</h2>
        </div>
        <app-error-state
          [title]="'Could not load the reconcile reports' | t"
          [error]="err"
          (retry)="reports.reload()"
        />
      </section>
    } @else if (reports.hasValue() && reports.value().length) {
      <section class="panel" aria-labelledby="reconcile-title">
        <div class="panel-head">
          <h2 id="reconcile-title">{{ 'Broker reconciliation' | t }}</h2>
          @if (driftCount(); as n) {
            <span class="drift num-text">{{ '{n} with drift' | t: { n } }}</span>
          }
        </div>
        @if (auto.stale()) {
          <app-refresh-note [at]="auto.updatedAt()" (retry)="auto.refresh()" />
        }
        <ul class="reports">
          @for (r of reports.value(); track r.id) {
            <li class="report" [attr.data-state]="state(r).status">
              <div class="report-head">
                <h3>{{ kind(r.kind) }}</h3>
                <span class="muted">{{ portfolios.nameOf(r.portfolio_id) }}</span>
                <app-status-pill
                  [status]="state(r).status"
                  [label]="state(r).label"
                  [tone]="state(r).tone"
                />
                <span class="muted num when">{{ when(r.taken_at) }}</span>
              </div>
              @if (r.detail) {
                <p class="problem callout" data-tone="loss" role="note">{{ r.detail | t }}</p>
              }
              @if (r.items.length) {
                <ul class="items">
                  @for (i of r.items; track i.kind + i.key) {
                    <li [class.material]="i.material">
                      <strong>{{ item(i) }}</strong>
                      <span class="key">{{ i.key }}</span>
                      <dl class="sides">
                        <div>
                          <dt>{{ 'Stonks expects' | t }}</dt>
                          <dd class="num">{{ side(i.ours) }}</dd>
                        </div>
                        <div>
                          <dt>{{ 'The broker has' | t }}</dt>
                          <dd class="num">{{ side(i.broker) }}</dd>
                        </div>
                        @if (difference(i); as d) {
                          <div>
                            <dt>{{ 'Difference' | t }}</dt>
                            <dd class="num">{{ d }}</dd>
                          </div>
                        }
                        <div>
                          <dt>{{ 'Likely cause' | t }}</dt>
                          <dd>{{ cause(i) }}</dd>
                        </div>
                      </dl>
                      <span class="muted">{{ i.detail }}</span>
                    </li>
                  }
                </ul>
              }
              @if (r.items.length) {
                <a class="text-link" routerLink="/help/runbooks" fragment="drift">{{
                  'How to settle a difference' | t
                }}</a>
              }
              @if (r.halt_id) {
                <p class="hint">
                  {{
                    'Halt #{id} stops new buys. Fix the cause, then clear the halt with a reason. Auto stays paused until you turn it on again.'
                      | t: { id: r.halt_id }
                  }}
                </p>
              }
              @if (parts(r); as list) {
                @if (list.length) {
                  <div class="parts">
                    <p>{{ 'Sell this part at your broker' | t }}</p>
                    <ul role="list">
                      @for (p of list; track p.ticker) {
                        <li>
                          <span class="ticker">{{ p.ticker }}</span>
                          <span class="num">{{ p.part }}</span>
                        </li>
                      }
                    </ul>
                    <p class="muted">
                      {{
                        "Your broker's API sells whole shares only. These parts are yours, and never a difference."
                          | t
                      }}
                    </p>
                  </div>
                }
              }
              @if (externalCount(r); as n) {
                <p class="muted num-text">
                  {{ '{n} of your own holdings or orders in the account, kept apart.' | t: { n } }}
                </p>
              }
            </li>
          }
        </ul>
      </section>
    }
  `,
  styles: `
    .drift {
      color: var(--down);
      font-weight: var(--weight-semibold);
    }
    .reports {
      display: grid;
      margin: 0;
      padding: 0;
      list-style: none;
    }
    /* Each report is a row on a hairline; its status pill carries the state. */
    .report {
      display: grid;
      gap: var(--space-2);
      min-width: 0;
      padding: var(--space-4) 0;
      border-bottom: 1px solid var(--rule);
    }
    .report[data-state='halted'],
    .report[data-state='unhealthy'] {
      padding-inline: var(--space-4);
      background: var(--down-soft);
    }
    .report-head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-3);
    }
    h3 {
      font-size: var(--text-body);
      font-weight: var(--weight-semibold);
    }
    .when {
      color: var(--muted);
      font-family: var(--font-mono);
      font-size: var(--text-xs);
    }
    .when {
      margin-left: auto;
    }
    .items {
      display: grid;
      gap: var(--space-1);
      margin: 0;
      padding-left: var(--space-4);
    }
    .items li {
      overflow-wrap: anywhere;
    }
    .items li.material strong {
      color: var(--down);
    }
    .sides {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(9rem, 1fr));
      gap: var(--space-1) var(--space-4);
      margin: var(--space-1) 0;
    }
    .sides dt {
      font-size: var(--text-xs);
      color: var(--muted);
    }
    .sides dd {
      margin: 0;
      overflow-wrap: anywhere;
    }
    .key {
      margin: 0 var(--space-2);
      font-family: var(--font-mono);
    }
    .parts p {
      margin: 0;
    }
    .parts ul {
      display: grid;
      gap: var(--space-1);
      max-width: 22rem;
      margin: var(--space-1) 0;
      padding: 0;
      list-style: none;
    }
    .parts li {
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      gap: var(--space-1) var(--space-4);
    }
    .problem {
      overflow-wrap: anywhere;
    }
  `,
})
export class ReconcilePanel {
  private readonly live = inject(LiveService);
  protected readonly portfolios = inject(PortfolioContextService);

  protected readonly reports = keeping(resource({ loader: () => this.live.reconcileReports() }));
  protected readonly auto = autoRefresh(() => [this.reports]);

  protected readonly driftCount = computed(() =>
    this.reports.hasValue() ? this.reports.value().filter((r) => r.status === 'drift').length : 0,
  );

  protected readonly state = reconcileState;
  protected readonly kind = kindWords;
  protected readonly item = itemWords;
  protected readonly side = sideText;
  protected readonly difference = differenceText;
  protected readonly cause = causeWords;
  protected readonly when = (at: string) => `${formatAgo(at)}, ${formatDateTime(at)}`;
  /** Parts below one share only the broker can sell (REQ-LEAD-BUY-10). */
  protected readonly parts = (r: ReconcileReportView) =>
    Object.entries(r.external.fractions ?? {}).map(([ticker, part]) => ({
      ticker,
      part: formatQuantity(part),
    }));
  protected readonly externalCount = (r: ReconcileReportView) =>
    Object.keys(r.external.positions).length + r.external.orders.length;

  reload(): void {
    this.auto.refresh();
  }
}
