import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { msg, t as tr } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import type { FillView, RiskAdjustmentView, ShadowOutcomeView } from '../../api/models';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { OrdersService } from '../../api/orders.service';
import { TicksService } from '../../api/ticks.service';
import {
  formatDate,
  formatDateTime,
  formatDuration,
  formatPercent,
  formatTime,
} from '../../core/format/format';
import { liveAdjustmentLabel } from '../../shared/live-rules';
import { rowStrategyName } from '../../shared/strategy-names';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { StatTile } from '../../shared/ui/stat-tile';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { SideTag } from '../../shared/ui/side-tag';
import { StatusPill } from '../../shared/ui/status-pill';
import { WhyNotPanel } from '../../shared/ui/why-not-panel';
import { FILL_COLUMNS, fillLinkLabel } from './fills.page';
import { OrdersTable } from './orders-table';
import { TickModeTag } from './tick-mode';
import { humanize, tickNotes, tickOutcome, tickStatusLabel } from './tick-summary';

/** A test book's result in this run, in words: "Updated", "Skipped", "Error". */
export function shadowStatusWord(o: ShadowOutcomeView): string {
  return o.status === 'evaluated' ? tr('Updated') : humanize(o.status);
}

/** Fills shown on a run's page; the fills page has the rest. */
export const TICK_FILLS_LIMIT = 200;

/**
 * One trading run: dry run or its PAPER or LIVE stamp, what it decided
 * (winner or exit), what the risk policy changed, the orders and fills it
 * produced, why each ticker traded or not (F68), and how each paper
 * trading strategy fared.
 */
@Component({
  selector: 'app-tick-detail-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    GuardedSection,
    TranslatePipe,
    RouterLink,
    DataTable,
    TableCell,
    StatTile,
    StatusPill,
    SideTag,
    OrdersTable,
    TickModeTag,
    WhyNotPanel,
    LoadingState,
    EmptyState,
    ErrorState,
  ],
  template: `
    <a class="back-link" routerLink="/orders/ticks">
      <svg
        viewBox="0 0 12 12"
        fill="none"
        stroke="currentColor"
        stroke-width="1.6"
        aria-hidden="true"
      >
        <path d="M7.5 3 4.5 6l3 3" />
      </svg>
      {{ 'All trading runs' | t }}
    </a>

    @if (tick.error(); as err) {
      <app-error-state
        item
        [title]="'Could not load this trading run' | t"
        [error]="err"
        (retry)="tick.reload()"
      />
    } @else if (!tick.hasValue()) {
      <app-loading-state [label]="'Loading the trading run' | t" [rows]="6" />
    } @else {
      @let t = tick.value();
      @let s = t.summary;
      <div class="detail-head">
        <h2>{{ heading() }}</h2>
        <app-status-pill [status]="t.status" [label]="statusLabel(t.status)" />
        <app-tick-mode [summary]="s" />
        <span class="run-id muted">
          {{ 'Ran' | t }} <span class="num-text">{{ dateTime(t.started_at) }}</span>
          <details class="run-ref">
            <summary>{{ 'Reference for support' | t }}</summary>
            <span class="mono">{{ t.id }}</span>
          </details>
        </span>
      </div>

      <section *appSection class="tiles tile-grid" [attr.aria-label]="'Trading run summary' | t">
        <app-stat-tile
          [label]="'Started' | t"
          [value]="date(t.started_at)"
          [detail]="startedDetail()"
        />
        <app-stat-tile [label]="'Orders placed' | t" [value]="count(s?.orders_placed)" />
        <app-stat-tile [label]="'Fills' | t" [value]="count(s?.fills)" />
        <app-stat-tile
          [label]="outcome().kind === 'exit' ? ('Exit strategy' | t) : ('Winner' | t)"
          [value]="outcomeValue()"
          [detail]="outcomeDetail()"
          [featured]="outcome().kind === 'winner' || outcome().kind === 'exit'"
        />
        <app-stat-tile
          [label]="'Risk adjustments' | t"
          [value]="count(risks().length)"
          [detail]="shadowCount()"
        />
      </section>

      <div class="page-grid">
        <section *appSection class="panel span-12" aria-labelledby="decision-title">
          <div class="panel-head">
            <h2 id="decision-title">{{ 'Decision' | t }}</h2>
          </div>
          @if (s?.error) {
            <p class="alert-line callout" data-tone="loss" role="alert">
              <strong>{{ s?.error_type ?? ('Error' | t) }}:</strong> {{ s?.error }}
            </p>
          }
          @for (note of notes(); track note) {
            <p class="alert-line callout" data-tone="warn">{{ note }}</p>
          }
          <dl class="facts">
            <div>
              <dt>
                {{
                  outcome().kind === 'exit' ? ('Exited positions of' | t) : ('Winning strategy' | t)
                }}
              </dt>
              <dd>
                @if (outcome().strategyId; as id) {
                  <a class="cell-link" routerLink="/strategies/{{ id }}">{{
                    outcome().strategyName
                  }}</a>
                } @else {
                  {{ outcome().text }}
                }
              </dd>
            </div>
            <div>
              <dt>{{ 'Expected return' | t }}</dt>
              <dd class="num">{{ expectedReturn() }}</dd>
            </div>
            @if (s?.reason) {
              <div>
                <dt>{{ 'Reason' | t }}</dt>
                <dd>{{ humanize(s!.reason!) }}</dd>
              </div>
            }
            <div>
              <dt>{{ 'Finished' | t }}</dt>
              <dd class="num">{{ dateTime(t.finished_at) }}</dd>
            </div>
          </dl>
        </section>

        <section *appSection class="panel panel-flush span-12" aria-labelledby="risk-title">
          <div class="panel-head">
            <h2 id="risk-title">{{ 'Risk adjustments' | t }}</h2>
          </div>
          @if (risks().length === 0) {
            <app-empty-state
              [title]="'No adjustments' | t"
              [message]="'The risk policy let every order through as the strategy asked.' | t"
            />
          } @else {
            <app-data-table
              urlKey="risk"
              [caption]="'Orders the risk policy clipped or blocked' | t"
              [rows]="risks()"
              [columns]="riskColumns"
              [rowKey]="riskKey"
              [pageSize]="0"
            >
              <ng-template appCell="side" [appCellOf]="risks()" let-r>
                <app-side-tag [side]="r.side" />
              </ng-template>
            </app-data-table>
          }
        </section>

        <section *appSection class="panel panel-flush span-12" aria-labelledby="tick-orders-title">
          <div class="panel-head">
            <h2 id="tick-orders-title">{{ 'Orders' | t }}</h2>
            <span class="count num">{{ t.orders.length }}</span>
          </div>
          @if (t.orders.length === 0) {
            <app-empty-state
              [title]="'No orders' | t"
              [message]="'Dry runs and runs without a winner place no orders.' | t"
            />
          } @else {
            <app-orders-table
              [caption]="'Orders this trading run placed' | t"
              [rows]="t.orders"
              [pageSize]="25"
              [linkTicks]="false"
            />
          }
        </section>

        <!-- Why each ticker traded or not, on this run (F68). -->
        <app-why-not-panel class="span-12" [tickId]="t.id" />

        <section *appSection class="panel panel-flush span-6" aria-labelledby="tick-fills-title">
          <div class="panel-head">
            <h2 id="tick-fills-title">{{ 'Fills' | t }}</h2>
            @if (fillsCapped(); as cap) {
              <a class="cell-link" routerLink="/orders/fills" [queryParams]="{ tick: t.id }"
                ><span class="num-text">{{
                  '{shown} of {total}' | t: { shown: cap.shown, total: cap.total }
                }}</span
                >{{ ', see all fills' | t }}</a
              >
            }
          </div>
          @if (fills.error(); as err) {
            <app-error-state
              [title]="'Could not load fills' | t"
              [error]="err"
              (retry)="fills.reload()"
            />
          } @else if (!fills.hasValue()) {
            <app-loading-state [label]="'Loading fills' | t" [rows]="3" />
          } @else if (fills.value().items.length === 0) {
            <app-empty-state
              [title]="'No fills' | t"
              [message]="'Nothing was filled on this run.' | t"
            />
          } @else {
            <app-data-table
              urlKey="fills"
              [caption]="'Fills for this trading run' | t"
              [rows]="fills.value().items"
              [columns]="fillColumns"
              [rowKey]="fillKey"
              [pageSize]="25"
            >
              <ng-template appCell="side" [appCellOf]="fills.value().items" let-f>
                <app-side-tag [side]="f.side" />
              </ng-template>
              <ng-template appCell="ticker" [appCellOf]="fills.value().items" let-f>
                <a
                  class="cell-link ticker"
                  [routerLink]="['/orders', f.order_client_id]"
                  [attr.aria-label]="fillLinkLabel(f)"
                  >{{ f.ticker }}</a
                >
              </ng-template>
            </app-data-table>
          }
        </section>

        <section *appSection class="panel panel-flush span-6" aria-labelledby="shadow-title">
          <div class="panel-head">
            <h2 id="shadow-title">{{ 'Test books' | t }}</h2>
            <a class="cell-link" routerLink="/shadow">{{ 'Open trial results' | t }}</a>
          </div>
          @if (s?.shadow_error) {
            <p class="alert-line callout" data-tone="loss" role="alert">
              {{ 'The test books could not be updated:' | t }} {{ s?.shadow_error }}
            </p>
          }
          @if (shadows().length === 0) {
            <app-empty-state
              [title]="'No test books updated' | t"
              [message]="noShadowMessage | t"
            />
          } @else {
            <app-data-table
              urlKey="books"
              [caption]="'How each test book did' | t"
              [rows]="shadows()"
              [columns]="shadowColumns"
              [rowKey]="shadowKey"
              [pageSize]="0"
            >
              <ng-template appCell="status" [appCellOf]="shadows()" let-o>
                <app-status-pill [status]="o.status" [label]="shadowStatus(o)" />
              </ng-template>
            </app-data-table>
          }
        </section>
      </div>
    }
  `,
  styleUrl: './orders-views.scss',
  styles: `
    .run-id {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: var(--space-1) var(--space-3);
      flex-basis: 100%;
      font-size: var(--text-xs);
      overflow-wrap: anywhere;
    }
    .run-ref summary {
      display: inline-flex;
      align-items: center;
      min-height: 24px;
      cursor: pointer;

      @media (pointer: coarse) {
        min-height: var(--touch-min);
      }
    }
    /* Its closed height is the summary's, so it stays in the row of facts. */
    .run-ref .mono {
      overflow-wrap: anywhere;
    }
  `,
})
export class TickDetailPage {
  private readonly ticksApi = inject(TicksService);
  private readonly ordersApi = inject(OrdersService);
  private readonly portfolioCtx = inject(PortfolioContextService);

  /** Route param. */
  readonly id = input.required<string>();

  protected readonly tick = resource({
    params: () => ({ id: this.id() }),
    loader: ({ params }) => this.ticksApi.get(params.id),
  });
  protected readonly fills = resource({
    params: () => ({
      tick_id: this.id(),
      limit: TICK_FILLS_LIMIT,
      ...this.portfolioCtx.query(),
    }),
    loader: ({ params }) => this.ordersApi.fills(params),
  });
  /** The run's total fill count when this page shows only the first ones. */
  protected readonly fillsCapped = computed(() => {
    if (!this.fills.hasValue()) return null;
    const page = this.fills.value();
    return page.total > page.items.length ? { shown: page.items.length, total: page.total } : null;
  });

  private readonly summary = computed(() =>
    this.tick.hasValue() ? this.tick.value().summary : null,
  );
  protected readonly risks = computed(() => this.summary()?.risk_adjustments ?? []);
  protected readonly shadows = computed(() => this.summary()?.shadow ?? []);
  protected readonly outcome = computed(() => tickOutcome(this.summary()));
  protected readonly notes = computed(() => tickNotes(this.summary()));
  protected readonly took = computed(() =>
    this.tick.hasValue()
      ? formatDuration(this.tick.value().started_at, this.tick.value().finished_at)
      : '–',
  );
  /** The start time and how long the run took, under the start date. */
  protected readonly startedDetail = computed(() => {
    if (!this.tick.hasValue()) return null;
    const time = formatTime(this.tick.value().started_at);
    // Mid-sentence: "took under 1 s", never "took Under 1 s".
    const took = this.took();
    return tr('{time}, took {took}', {
      time,
      took: `${took.charAt(0).toLowerCase()}${took.slice(1)}`,
    });
  });
  /** The winner's name, or the words for why there is none (never a bare dash). */
  protected readonly outcomeValue = computed(() => {
    const o = this.outcome();
    if (o.strategyName) return o.strategyName;
    return o.text === '–' ? tr('No winner') : o.text;
  });
  protected readonly expectedReturn = computed(() =>
    formatPercent(this.summary()?.winner_expected_return, { signed: true }),
  );
  protected readonly outcomeDetail = computed(() => {
    const o = this.outcome();
    if (o.kind === 'exit') return tr('No candidate qualified');
    if (o.kind === 'winner') return tr('Expected {value}', { value: this.expectedReturn() });
    return null;
  });
  protected readonly shadowCount = computed(() => {
    const n = this.shadows().length;
    if (!n) return null;
    return n === 1 ? tr('1 test book updated') : tr('{n} test books updated', { n });
  });

  /** "Trading run for 2026-12-02": the trading day it was for, not the time it ran. */
  protected readonly heading = computed(() => {
    if (!this.tick.hasValue()) return tr('Trading run');
    const t = this.tick.value();
    return t.as_of
      ? tr('Trading run for {day}', { day: formatDate(t.as_of) })
      : tr('Trading run of {time}', { time: formatDateTime(t.started_at) });
  });
  protected readonly dateTime = formatDateTime;
  protected readonly date = formatDate;
  protected readonly statusLabel = tickStatusLabel;
  protected readonly humanize = humanize;
  protected count(n: number | null | undefined): string {
    return n == null ? '–' : String(n);
  }

  protected readonly riskColumns: TableColumn<RiskAdjustmentView>[] = [
    { key: 'ticker', label: msg('Ticker'), mobile: 'title', priority: 1 },
    { key: 'side', label: msg('Side'), hoist: 'never' },
    {
      key: 'rule',
      label: msg('Rule'),
      priority: 1,
      value: (r) => liveAdjustmentLabel(r.rule) ?? humanize(r.rule),
    },
    { key: 'original_quantity', label: msg('Asked'), format: 'quantity' },
    { key: 'adjusted_quantity', label: msg('Allowed'), format: 'quantity', mobile: 'figure' },
    // REQ-EXEC-SAFE-15: the limit the rule enforced and the value it saw.
    { key: 'limit', label: msg('Limit'), format: 'number', priority: 3 },
    { key: 'observed', label: msg('Measured'), format: 'number', priority: 3 },
    // The rule's own sentence: long text, in the row detail.
    { key: 'reason', label: msg('Why'), priority: 3, group: msg('Why') },
  ];
  protected readonly riskKey = (r: RiskAdjustmentView) => `${r.ticker}|${r.side}|${r.rule}`;

  protected readonly fillColumns: TableColumn<FillView>[] = FILL_COLUMNS;
  protected readonly fillLinkLabel = fillLinkLabel;
  protected readonly fillKey = (f: FillView) => String(f.id);

  protected readonly shadowStatus = shadowStatusWord;
  protected readonly noShadowMessage = msg(
    "Each strategy's test book is updated after real trading runs, not dry runs.",
  );
  protected readonly shadowColumns: TableColumn<ShadowOutcomeView>[] = [
    {
      key: 'strategy_id',
      label: msg('Strategy'),
      mobile: 'title',
      priority: 1,
      value: (o) => rowStrategyName(o),
    },
    {
      key: 'total_value',
      label: msg('Value'),
      format: 'money',
      currency: (o) => o.currency,
      mobile: 'figure',
      hoist: 'never',
    },
    // "Updated" on every row shows once above the table.
    { key: 'status', label: msg('Status'), mobile: 'inline', value: shadowStatusWord },
    { key: 'decisions', label: msg('Decisions'), format: 'integer', measure: true },
    { key: 'fills', label: msg('Fills'), format: 'integer', measure: true },
    // Why a strategy could not be checked: long text, in the row detail.
    { key: 'error', label: msg('Problem'), priority: 3, group: msg('Problem') },
  ];
  protected readonly shadowKey = (o: ShadowOutcomeView) => o.strategy_id;
}
