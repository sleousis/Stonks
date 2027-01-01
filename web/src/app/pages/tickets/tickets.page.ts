import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  Injector,
  afterNextRender,
  computed,
  effect,
  inject,
  linkedSignal,
  resource,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { ActivatedRoute, RouterLink } from '@angular/router';

import { TickerName } from '../../shared/ticker/ticker-name';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import type { OrderDraftView } from '../../api/models';
import { OrderDraftsService } from '../../api/order-drafts.service';
import { type TicketView, TicketsService } from '../../api/tickets.service';
import { SessionService } from '../../core/auth/session.service';
import {
  formatDate,
  formatMoney,
  formatNumber,
  formatPrice,
  formatQuantity,
  marketDateTime,
} from '../../core/format/format';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { TicketCountService } from '../../core/tickets/ticket-count.service';
import { autoRefresh } from '../../shared/auto-refresh';
import { liveReads } from '../../shared/live-reads';
import { rowStrategyName } from '../../shared/strategy-names';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { HaltNote } from '../../shared/ui/halt-note';
import { HelpTip } from '../../shared/ui/help-tip';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { PermissionNote } from '../../shared/ui/permission-note';
import { Segmented } from '../../shared/ui/segmented';
import { SideTag } from '../../shared/ui/side-tag';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { type PageTab, PageTabs } from '../../shared/ui/page-tabs';
import { StatusPill } from '../../shared/ui/status-pill';
import { worstLossText } from '../options/option-runs-view';
import { optionsStrategyName } from '../options/options-view';
import { RejectSheet } from './reject-sheet';
import { SharedTickets } from './shared-tickets';
import { SuggestedOrders } from './suggested-orders';
import { TicketActions, type TicketRun, ticketRuns, ticketsWhat } from './ticket-actions';
import {
  HISTORY_RANGES,
  type HistoryRange,
  confirmedWords,
  deciderWords,
  holdWords,
  inRange,
  fromPlan,
  planCostText,
  ticketSourceWords,
  ruleLines,
  destinationWords,
  ticketStatusDetail,
  ticketStatusLook,
} from './ticket-words';
import { priceLimitWords } from '../../shared/order-type';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { haltHolding } from '../../core/halts/halt-view';
import { queryState } from '../../core/router/url-state';
import { BusyButton } from '../../shared/ui/busy-button';
import { MoveFocus } from '../../shared/ui/move-focus';

type View = 'waiting' | 'history';

/** The tickets of one book and one trading run, approved together. */
type Group = TicketRun;

/**
 * Approvals (roadmap 19.8, F9), a tab of Orders at /orders/approvals (F36):
 * the one inbox for orders that wait for the
 * trader. Strategy tickets are the orders a book at a broker decided after
 * the close, as order tickets (side, ticker, quantity, limit, notional, why,
 * the rules that touched it) with Approve and Reject; Approve all takes one
 * code for the whole run. Suggested orders are the assistant's proposals.
 * History lists both and what became of them. Brass means real money.
 * Orders of portfolios shared with the reader are a section of their own,
 * read only, and count nowhere as waiting (REQ-EXEC-TKT-18).
 * The old /tickets and Orders > Drafts addresses redirect here. The Orders
 * page draws the title and the freshness line.
 */
@Component({
  selector: 'app-tickets-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    TickerName,
    GuardedSection,
    TranslatePipe,
    PageTabs,
    HaltNote,
    RouterLink,
    Segmented,
    SideTag,
    ModeStamp,
    StatusPill,
    HelpTip,
    PermissionNote,
    DataTable,
    TableCell,
    EmptyState,
    ErrorState,
    LoadingState,
    RejectSheet,
    SharedTickets,
    SuggestedOrders,
  ],
  template: `
    <app-page-tabs
      #tabBar
      variant="sub"
      idPrefix="approvals"
      [label]="'Approvals views' | t"
      [tabs]="tabs()"
      [selected]="view()"
      (selectedChange)="pickView($event)"
    />

    <div
      class="view"
      role="tabpanel"
      [id]="tabBar.panelId(view())"
      [attr.aria-labelledby]="tabBar.tabId(view())"
    >
      <!-- A read that failed never looks like "nothing waits for you". -->
      @if (drafts.error(); as err) {
        <app-error-state
          [title]="'Could not load your suggested orders' | t"
          [error]="err"
          (retry)="drafts.reload()"
        />
      }
      @if (list.error(); as err) {
        <app-error-state
          [title]="'Could not load your tickets' | t"
          [error]="err"
          (retry)="list.reload()"
        />
      } @else if (!list.hasValue()) {
        <app-loading-state [label]="'Loading your tickets' | t" [rows]="3" />
      } @else if (notFound()) {
        <app-empty-state
          [title]="'No access' | t"
          [message]="'This is not there any more, or it belongs to someone else.' | t"
        >
          <a routerLink="/orders/approvals" class="btn">{{ 'See your approvals' | t }}</a>
        </app-empty-state>
      } @else if (view() === 'waiting') {
        @if (waitingCount() === 0) {
          @if (drafts.hasValue()) {
            <app-empty-state
              tone="good"
              [title]="'Nothing waits for you' | t"
              [message]="
                'Orders appear here after a trading run when a strategy you follow uses Approve each trade, and when the assistant suggests an order.'
                  | t
              "
            >
              <a routerLink="/" class="btn">{{ 'Back to Today' | t }}</a>
            </app-empty-state>
          } @else if (!drafts.error()) {
            <app-loading-state [label]="'Loading your suggested orders' | t" [rows]="3" />
          }
        } @else {
          <p class="standfirst lead">
            {{
              waitingCount() === 1
                ? ('1 order waits for you.' | t)
                : ('{n} orders wait for you.' | t: { n: waitingCount() })
            }}
            @if (asksForCode()) {
              {{ 'Approving asks for a code from your authenticator app.' | t }}
            }
            <app-help-tip term="Approve each trade" />
          </p>
          @if (groups().length) {
            <section
              *appSection
              class="page-section source-group"
              aria-labelledby="from-strategies"
            >
              <header class="section-head">
                <h2 id="from-strategies">
                  {{ source(waiting()) }}
                  <span class="count num">{{ waiting().length }}</span>
                </h2>
                @if (someSent()) {
                  <span class="head-note">{{
                    'What you approve is sent shortly before the next open.' | t
                  }}</span>
                }
              </header>
              @for (group of groups(); track group.key) {
                <section class="run" [attr.aria-labelledby]="'run-' + group.key">
                  <div class="run-head">
                    <div class="run-title">
                      <h3 [id]="'run-' + group.key">
                        {{ group.portfolioName }}
                        <app-mode-stamp size="sm" [live]="group.live" [stage]="group.stage" />
                      </h3>
                      <p class="meta">
                        <span>{{ 'Decided {day}' | t: { day: date(group.asOf) } }}</span>
                        <span
                          >{{ 'Send by' | t }}
                          <span class="num-text">{{
                            sendBy(group.expiresAt, group.tickets[0].exchange_time_zone)
                          }}</span>{{ '. Tickets not approved by then expire.' | t }}</span
                        >
                        @if (group.tickets[0].sends_to === 'broker_paper') {
                          <span>{{ "Goes to your broker's paper account" | t }}</span>
                        }
                      </p>
                      @if (group.tickets[0].sends_to === 'none') {
                        <p class="hold callout" data-tone="warn">
                          {{ destination(group.tickets[0]) }}
                        </p>
                      }
                    </div>
                    @if (group.tickets.length > 1 && canApprove()) {
                      <button
                        type="button"
                        class="btn btn-compact"
                        [class.btn-live]="group.live"
                        [class.btn-primary]="!group.live"
                        [disabled]="!canApprove()"
                        [appBusy]="busyGroup() === group.key"
                        (click)="approveAll(group)"
                      >
                        {{ 'Approve all {n}' | t: { n: group.tickets.length } }}
                      </button>
                    }
                  </div>
                  <app-halt-note [portfolioId]="group.portfolioId" approvals />
                  <div class="inbox-head" aria-hidden="true">
                    <span>{{ 'Order' | t }}</span>
                    <span class="end">{{ 'Price' | t }}</span>
                    <span class="end">{{ 'About' | t }}</span>
                    <span></span>
                  </div>
                  <ul class="tickets">
                    @for (t of group.tickets; track t.id) {
                      <li>
                        <article
                          class="ticket"
                          [class.live]="group.live"
                          [class.linked]="t.id === linkedId()"
                          [attr.aria-current]="t.id === linkedId() ? 'true' : null"
                          [attr.aria-labelledby]="'ticket-' + t.id"
                        >
                          <div class="order">
                            <p class="order-line">
                              <app-side-tag [side]="t.side" />
                              <span class="ticket-kind" [id]="'ticket-' + t.id">
                                <span class="verb">{{
                                  t.side === 'buy' ? ('Buy' | t) : ('Sell' | t)
                                }}</span>
                                <span class="num">{{ qty(t.quantity) }}</span>
                                <strong class="ticker">{{ t.ticker }}</strong>
                              </span>
                              <app-mode-stamp
                                class="row-stamp"
                                size="sm"
                                [live]="group.live"
                                [stage]="group.stage"
                              />
                            </p>
                            <app-ticker-name class="instrument" [ticker]="t.ticker" />
                            <p class="meta">
                              @if (t.strategy_id) {
                                <span>{{
                                  'Suggested by {source}' | t: { source: strategyName(t) }
                                }}</span>
                              } @else if (t.option_strategy) {
                                <span>{{
                                  'Suggested by {source}'
                                    | t: { source: optionsStrategyName(t.option_strategy) }
                                }}</span>
                              }
                              <span
                                >{{ 'Decided at' | t }}
                                <span class="num">{{ price(t.reference_price, t) }}</span></span
                              >
                              @if (scoreText(t); as s) {
                                <span
                                  >{{ 'Signal score' | t }} <span class="num">{{ s }}</span>
                                  <app-help-tip term="Signal score"
                                /></span>
                              }
                              @if (commission(t); as fee) {
                                <span
                                  >{{ 'Commission' | t }}
                                  <span class="num">{{ money(fee, t) }}</span></span
                                >
                              }
                            </p>
                            @if (worstLoss(t); as text) {
                              <p class="worst" data-testid="worst-loss">
                                {{ 'The whole position can lose up to' | t }}
                                <span class="num-text">{{ text }}</span>
                              </p>
                            }
                            @if (planCost(t); as cost) {
                              <p class="plan-cost" [class.warn]="t.plan_cost?.warn">{{ cost }}</p>
                            }
                            @if (hold(t); as why) {
                              @if (t.hold === 'runaway') {
                                <p class="hold alarm callout" data-tone="warn">{{ why }}</p>
                              } @else {
                                <p class="hold">{{ why }}</p>
                              }
                            }
                            @if (rules(t); as lines) {
                              @if (lines.length) {
                                <details class="rules">
                                  <summary>
                                    <span class="disclosure-chev" aria-hidden="true"></span>
                                    {{
                                      lines.length === 1
                                        ? ('Checked by 1 rule' | t)
                                        : ('Checked by {n} rules' | t: { n: lines.length })
                                    }}
                                  </summary>
                                  <ul>
                                    @for (line of lines; track $index) {
                                      <li>{{ line }}</li>
                                    }
                                  </ul>
                                </details>
                              }
                            }
                          </div>
                          <p class="price">
                            <span class="cell-label">{{ 'Price' | t }}</span>
                            @if (t.asked_limit_price; as limit) {
                              {{ 'Limit' | t }}
                              <span class="num">{{ price(limit, t) }}</span>
                            } @else {
                              {{ 'At the open' | t }}
                              @if (worst(t); as w) {
                                <span class="worst">{{ w }}</span>
                              }
                            }
                          </p>
                          <p class="about num" [class.brass]="group.live">
                            <span class="cell-label">{{ 'About' | t }}</span>
                            {{ money(t.notional, t) }}
                          </p>
                          <div class="actions">
                            <!-- REQ-EXEC-TKT-18: a viewer reads tickets but gets no decision controls. -->
                            @if (canReject()) {
                              <button
                                type="button"
                                class="btn btn-compact"
                                [appBusy]="busy().has(t.id)"
                                (click)="reject(t)"
                              >
                                {{ 'Reject' | t }}
                              </button>
                            }
                            @if (canApprove()) {
                              <button
                                type="button"
                                class="btn btn-compact"
                                [appBusy]="busy().has(t.id)"
                                (click)="approve(group, [t])"
                              >
                                {{ 'Approve' | t }}
                              </button>
                            }
                          </div>
                        </article>
                      </li>
                    }
                  </ul>
                </section>
              }
            </section>
          }
          @if (pendingDrafts().length) {
            <section *appSection class="page-section source-group" aria-labelledby="suggested">
              <header class="section-head">
                <h2 id="suggested">
                  {{ 'Suggested orders' | t }}
                  <span class="count num">{{ pendingDrafts().length }}</span>
                </h2>
              </header>
              <p class="head-note">
                {{
                  'Orders the assistant proposed. Approving places one through every check, like an order you place by hand.'
                    | t
                }}
              </p>
              <app-suggested-orders [drafts]="pendingDrafts()" (changed)="draftDecided()" />
            </section>
          }
          <app-permission-note permission="orders.approve" />
        }
      } @else {
        <section *appSection class="page-section source-group" aria-labelledby="history-strategies">
          <header class="section-head">
            <h2 id="history-strategies">{{ source(history()) }}</h2>
          </header>
          @if (only()) {
            <p class="linked-note">
              {{ 'This is the order from your notification.' | t }}
              <button type="button" class="btn btn-compact" (click)="only.set(null)">
                {{ 'Show all tickets' | t }}
              </button>
            </p>
          }
          @if (history().length === 0) {
            <app-empty-state
              [title]="'No tickets yet' | t"
              [message]="
                'Every order a strategy you follow with Approve each trade decides is kept here, with what became of it.'
                  | t
              "
            />
          } @else {
            @if (!only()) {
              <div class="history-range">
                <app-segmented
                  [label]="'Decided in the last' | t"
                  [options]="ranges"
                  [(value)]="historyRange"
                />
              </div>
            }
            <div>
              <app-data-table
                urlKey="tickets"
                [caption]="'Your order tickets, newest first' | t"
                [rows]="historyRows()"
                [columns]="columns"
                [rowKey]="key"
                [empty]="{
                  title: 'No tickets in this range' | t,
                  message: 'Pick a longer range to see older ones.' | t,
                }"
              >
                <ng-template appCell="ticker" [appCellOf]="historyRows()" let-t>
                  <span class="order-cell"
                    ><app-side-tag [side]="t.side" />
                    <span class="ticker">{{ t.ticker }}</span></span
                  >
                </ng-template>
                <ng-template appCell="status" [appCellOf]="historyRows()" let-t>
                  @let l = look(t.status, held(t));
                  <app-status-pill
                    [status]="t.status"
                    [label]="l.label"
                    [tone]="l.tone"
                    [form]="l.form"
                  />
                </ng-template>
              </app-data-table>
            </div>
          }
        </section>
        @if (pastDrafts().length) {
          <section
            *appSection
            class="page-section source-group"
            aria-labelledby="history-suggested"
          >
            <header class="section-head">
              <h2 id="history-suggested">{{ 'Suggested orders' | t }}</h2>
            </header>
            <app-suggested-orders [drafts]="pastDrafts()" (changed)="drafts.reload()" />
          </section>
        }
      }
      @if (sharedRows().length) {
        <app-shared-tickets *appSection [tickets]="sharedRows()" />
      }
    </div>
    <app-reject-sheet />
  `,
  styles: `
    @use 'breakpoints' as bp;

    :host {
      display: block;
      min-width: 0;
    }
    .view {
      display: grid;
      gap: var(--section-gap);
      min-width: 0;
    }
    .lead {
      max-width: 68ch;
    }
    .lead app-help-tip {
      display: inline-block;
      vertical-align: middle;
    }
    .source-group {
      display: grid;
      gap: 0;
      min-width: 0;
    }
    .head-note {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    p.head-note {
      padding-top: var(--space-3);
    }
    /* A run: its portfolio, the deadline and Approve all, then the rows. */
    .run {
      min-width: 0;
    }
    .run-head {
      display: grid;
      grid-template-columns: minmax(0, 1fr) auto;
      align-items: center;
      gap: var(--space-2) var(--space-3);
      padding: var(--space-4) 0 var(--space-3);
    }
    .run-title h3 {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
      font-size: var(--text-body);
      font-weight: var(--weight-semibold);
      overflow-wrap: anywhere;
    }
    .meta {
      display: flex;
      flex-wrap: wrap;
      gap: 2px var(--space-3);
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .run-title .meta {
      margin-top: 2px;
    }
    /* The inbox: a header row, then one row per ticket with 1px rules. */
    /* Fixed tracks, so the header row and every ticket row share columns. */
    .inbox-head,
    .ticket {
      display: grid;
      grid-template-columns: minmax(0, 1fr) 9rem 8rem 11rem;
      gap: var(--space-3);
      align-items: start;
    }
    .inbox-head {
      align-items: center;
      height: 36px;
      border-bottom: 1px solid var(--rule);
      color: var(--muted);
      font-size: var(--text-xs);
      font-weight: var(--weight-medium);
    }
    .end {
      text-align: right;
    }
    .tickets {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    /* A row, not a box: override the global ticket look. */
    .tickets .ticket {
      position: static;
      padding: 14px 0;
      border: 0;
      border-bottom: 1px solid var(--rule);
      border-radius: 0;
      background: none;
      transition: background-color var(--dur-fast) var(--ease-out);
    }
    .tickets .ticket:hover {
      background: var(--sunk);
    }
    /* The ticket a notification opened. */
    .tickets .ticket.linked {
      box-shadow: inset 3px 0 0 var(--accent);
      padding-left: var(--space-3);
    }
    .history-range {
      padding: var(--space-3) 0;
    }
    .linked-note {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-3);
      padding: var(--space-3) 0;
    }
    .order {
      display: grid;
      gap: var(--space-1);
      min-width: 0;
    }
    .order-line {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
    .ticket-kind {
      display: inline-flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: var(--space-1) var(--space-2);
      font-size: var(--text-body);
      min-width: 0;
      overflow-wrap: anywhere;
    }
    .ticket-kind strong {
      font-weight: var(--weight-bold);
    }
    .verb {
      color: var(--ink-2);
    }
    .price,
    .about {
      padding-top: 1px;
      font-size: var(--text-md);
      text-align: right;
      white-space: normal;
    }
    .about {
      font-weight: var(--weight-semibold);
    }
    .cell-label {
      display: none;
    }
    /* What the whole option order can lose, known before entry. */
    .worst {
      margin: 0;
      font-size: var(--text-sm);
      font-weight: var(--weight-medium);
    }
    .plan-cost {
      max-width: 68ch;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .plan-cost.warn {
      color: var(--warn);
    }
    .hold {
      max-width: 68ch;
      color: var(--ink-2);
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    .run-title .callout {
      margin-top: var(--space-2);
    }
    .rules summary {
      display: inline-flex;
      align-items: center;
      gap: var(--space-1);
      min-height: 28px;

      @include bp.coarse {
        min-height: var(--touch-min);
      }
      @include bp.phone {
        min-height: var(--touch-min);
      }
      color: var(--ink-2);
      font-size: var(--text-sm);
      cursor: pointer;
      list-style: none;
    }
    .rules summary::-webkit-details-marker {
      display: none;
    }
    .rules ul {
      margin: 0 0 var(--space-2);
      padding-left: var(--space-5);
      color: var(--ink-2);
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    .actions {
      display: flex;
      gap: var(--space-1);
      justify-content: flex-end;
    }
    /* Touch screens: the money actions get a full touch target at any width. */
    @include bp.coarse {
      .run-head .btn,
      .actions .btn {
        min-height: var(--touch-min);
      }
    }
    .order-cell {
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
    }
    /* Tablet: price and about stack in one column. */
    @include bp.below-desktop {
      .inbox-head,
      .ticket {
        grid-template-columns: minmax(0, 1fr) 8rem 11rem;
      }
      .inbox-head > :nth-child(2) {
        display: none;
      }
      /* The order spans both lines, so the price sits right under the amount. */
      .tickets .ticket {
        grid-template-rows: auto 1fr;
        row-gap: 2px;
      }
      .order {
        grid-row: 1 / span 2;
      }
      .price .worst {
        display: block;
      }
      .price {
        grid-column: 2;
        grid-row: 2;
        padding-top: 0;
        color: var(--muted);
        font-size: var(--text-sm);
      }
      .about {
        grid-column: 2;
        grid-row: 1;
      }
      .actions {
        grid-column: 3;
        grid-row: 1 / span 2;
      }
    }
    /* Phones: list items. Name and meta on the left, about on the right,
       the actions on their own line. */
    @include bp.phone {
      .inbox-head {
        display: none;
      }
      .run-head {
        grid-template-columns: minmax(0, 1fr);
      }
      .run-head .btn {
        grid-column: 1 / -1;
        width: 100%;
        min-height: var(--touch-min);
      }
      .tickets .ticket {
        grid-template-columns: minmax(0, 1fr) auto;
        grid-template-rows: none;
        row-gap: var(--space-2);
      }
      .order {
        grid-column: 1 / -1;
        grid-row: 1;
      }
      .row-stamp {
        display: none;
      }
      .about {
        grid-column: 2;
        grid-row: 2;
        font-size: var(--text-lead);
      }
      .price {
        grid-column: 1;
        grid-row: 2;
        text-align: left;
      }
      .actions {
        grid-column: 1 / -1;
        grid-row: 3;
        display: grid;
        grid-template-columns: 1fr 1fr;
      }
      .actions .btn {
        min-height: var(--touch-min);
      }
    }
  `,
})
export class TicketsPage {
  private readonly moveFocus = inject(MoveFocus);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly api = inject(TicketsService);
  private readonly actions = inject(TicketActions);
  private readonly session = inject(SessionService);
  private readonly halts = inject(HaltStateService);
  private readonly portfolios = inject(PortfolioContextService);
  private readonly rejectSheet = viewChild.required(RejectSheet);
  private readonly ticketCount = inject(TicketCountService);

  private readonly draftsApi = inject(OrderDraftsService);

  protected readonly views: readonly { value: View; label: string }[] = [
    { value: 'waiting', label: msg('Waiting for you') },
    { value: 'history', label: msg('History') },
  ];
  /** The ticket a notification links to (`?ticket=`, REQ-ADV-OPTLIVE-18). */
  private readonly params = toSignal(inject(ActivatedRoute).queryParamMap);
  protected readonly linkedId = computed(() => this.params()?.get('ticket') ?? null);
  /** A decided ticket is in History: the link opens it there, on its own. */
  protected readonly only = signal<string | null>(null);
  private openedId: string | null = null;
  private readonly injector = inject(Injector);
  private readonly openLinked = effect(() => {
    const id = this.linkedId();
    // Once per link: a later decision or refresh never moves the page.
    if (!id || id === this.openedId || !this.list.hasValue()) return;
    this.openedId = id;
    const found = untracked(this.items).find((t) => t.id === id);
    if (!found) return;
    if (found.status === 'awaiting_approval') {
      afterNextRender(
        () => document.getElementById(`ticket-${id}`)?.scrollIntoView?.({ block: 'center' }),
        { injector: this.injector },
      );
    } else {
      this.only.set(id);
      this.view.set('history');
    }
  });
  /** The tab, kept in the address (`?view=history`, REQ-UX-NAV-12). */
  protected readonly view = queryState<View>('view', 'waiting', ['waiting', 'history']);
  /** The tab bar, with the count of orders waiting beside its tab. */
  protected readonly tabs = computed<PageTab[]>(() =>
    this.views.map((v) => ({
      id: v.value,
      label: t(v.label),
      badge: v.value === 'waiting' ? this.waitingCount() : null,
    })),
  );
  /** Approving needs a signed-in browser with a fresh code. */
  protected readonly canApprove = computed(() => this.session.can('orders.approve'));
  protected readonly canReject = computed(() => this.session.can('portfolio.trade'));
  /** Approving will ask for a code: the second factor is not fresh (flow 2). */
  protected readonly asksForCode = computed(() => this.session.me()?.mfa_fresh === false);
  /** Tickets with a decision in flight. */
  protected readonly busy = signal<ReadonlySet<string>>(new Set());
  protected readonly busyGroup = signal<string | null>(null);

  protected readonly list = resource({ loader: () => this.api.listWithShared() });
  /** Suggested orders (every status): pending ones wait here, the rest are history. */
  protected readonly drafts = resource({ loader: () => this.draftsApi.list() });
  protected readonly auto = autoRefresh(() => [this.list, this.drafts]);
  private readonly draftItems = computed<OrderDraftView[]>(() =>
    this.drafts.hasValue() ? this.drafts.value() : [],
  );
  protected readonly pendingDrafts = computed(() =>
    this.draftItems().filter((d) => d.status === 'pending'),
  );
  protected readonly pastDrafts = computed(() =>
    this.draftItems().filter((d) => d.status !== 'pending'),
  );
  /** The list as shown, updated in place from each decision's response. */
  private readonly all = linkedSignal(() => (this.list.hasValue() ? this.list.value() : []));
  /** Your own tickets. The ones shared with you never count as waiting. */
  private readonly items = computed(() => this.all().filter((t) => !t.shared_by));
  /** Shared with you: the open ones beside what waits, the rest in History. */
  protected readonly sharedRows = computed(() => {
    const open = this.view() === 'waiting';
    return this.all().filter((t) => !!t.shared_by && (t.status === 'awaiting_approval') === open);
  });

  protected readonly waiting = computed(() =>
    this.items().filter((t) => t.status === 'awaiting_approval'),
  );
  protected readonly history = computed(() =>
    this.items().filter((t) => t.status !== 'awaiting_approval'),
  );
  protected readonly historyRows = computed(() => {
    const id = this.only();
    if (id) return this.history().filter((t) => t.id === id);
    const range = this.historyRange();
    return this.history().filter((t) => inRange(t, range));
  });
  protected readonly ranges = HISTORY_RANGES;
  /** Every ticket is kept, so the whole history shows until the trader narrows it (REQ-UX-AUDIT-3). */
  /** History's range, kept in the address (`?range=90`, REQ-UX-NAV-12). */
  protected readonly historyRange = queryState<HistoryRange>('range', 'all', [
    'all',
    '30',
    '90',
    '365',
  ]);
  /** The link names a ticket that is not among yours (REQ-UX-NAV-13). */
  protected readonly notFound = computed(() => {
    const id = this.linkedId();
    return !!id && this.list.hasValue() && !this.items().some((t) => t.id === id);
  });
  /** Strategy tickets and suggested orders that wait, together (F9). */
  protected readonly waitingCount = computed(
    () => this.waiting().length + this.pendingDrafts().length,
  );
  /** The nav badge follows what this page shows (22.10), once both reads have answered. */
  private readonly badge = effect(() => {
    if (this.list.hasValue() && this.drafts.hasValue()) {
      this.ticketCount.set(this.waiting().length, this.pendingDrafts().length);
    }
  });
  /** The rail says PAPER or LIVE from the portfolio list, so a stale one is read again. */
  private readonly stamps = effect(() => this.portfolios.checkStamps(this.waiting()));
  protected readonly groups = computed<Group[]>(() =>
    ticketRuns(this.waiting(), this.portfolios.options()),
  );
  /** At least one waiting run has a broker to go to. */
  protected readonly someSent = computed(() =>
    this.groups().some((g) => g.tickets[0].sends_to !== 'none'),
  );

  protected readonly columns: readonly TableColumn<TicketView>[] = [
    { key: 'ticker', label: msg('Order'), mobile: 'title', priority: 1, hoist: 'never' },
    {
      key: 'status',
      label: msg('Status'),
      priority: 1,
      hoist: 'never',
      facet: true,
      mobile: 'inline',
      value: (t) => ticketStatusLook(t.status, this.held(t)).label,
    },
    {
      key: 'detail',
      label: msg('What happened'),
      priority: 1,
      mobile: 'inline',
      value: (t) => ticketStatusDetail(t, this.halts.active(), this.meId()) ?? '',
    },
    {
      key: 'notional',
      label: msg('About'),
      format: 'money',
      mobile: 'figure',
      currency: (t) => t.currency,
    },
    { key: 'quantity', label: msg('Quantity'), format: 'quantity' },
    { key: 'portfolio_name', label: msg('Portfolio') },
    {
      key: 'decided_by',
      label: msg('Decided by'),
      value: (row) => deciderWords(row.decided_by, row.decided_source),
    },
    // Your own decision: when, how it was confirmed, and why (REQ-UX-AUDIT-3).
    { key: 'decided_at', label: msg('Decided'), format: 'datetime', mobile: 'inline' },
    {
      key: 'decided_with',
      label: msg('Confirmed'),
      value: (row) => confirmedWords(row) ?? '',
    },
    {
      key: 'decision_reason',
      label: msg('Your reason'),
      value: (row) => row.decision_reason ?? '',
      wrap: true,
    },
    { key: 'as_of', label: msg('Trading day'), format: 'date' },
  ];
  protected readonly key = (t: TicketView) => t.id;
  protected readonly look = ticketStatusLook;
  protected readonly destination = (t: TicketView) => destinationWords(t);
  /** The worst price the order may trade at, set by the price band and not by a person. */
  protected readonly worst = priceLimitWords;
  /** An approved ticket an active halt holds back (REQ-EXEC-TKT-15). */
  protected readonly planCost = planCostText;
  protected readonly held = (t: TicketView) =>
    t.status === 'approved' && !!haltHolding(this.halts.active(), t, this.meId());
  private readonly meId = () => this.session.me()?.user_id ?? null;
  protected readonly hold = (t: TicketView) => holdWords(t.hold, fromPlan(t));
  protected readonly source = ticketSourceWords;
  protected readonly rules = ruleLines;
  protected readonly strategyName = (t: TicketView) => rowStrategyName(t);
  /** Money in the currency the ticket's instrument trades in. */
  protected readonly money = (v: number | null | undefined, t: Pick<TicketView, 'currency'>) =>
    formatMoney(v, { currency: t.currency });
  protected readonly price = (v: number | null | undefined, t: Pick<TicketView, 'currency'>) =>
    formatPrice(v, t.currency);
  protected readonly qty = formatQuantity;
  protected readonly date = formatDate;
  protected readonly sendBy = marketDateTime;

  protected readonly optionsStrategyName = optionsStrategyName;
  /** The most an options strategy's order can lose, in euro (REQ-LEAD-OPT-3). */
  protected worstLoss(t: TicketView): string | null {
    const w = t.worst_loss;
    return w ? worstLossText({ max_loss_eur: w.eur, covered_by: w.covered_by }) : null;
  }

  constructor() {
    // An order decided on another device or at the command line leaves this list within
    // seconds, like the badge beside it (REQ-QUAL-LIFT-5).
    liveReads('tickets', () => [this.list]);
    liveReads('drafts', () => [this.drafts]);
  }

  /** The broker's commission estimate from its what-if preview, when it gave one. */
  protected commission(t: TicketView): number | null {
    const value = t.what_if ? t.what_if['commission'] : null;
    return typeof value === 'number' ? value : null;
  }

  /** The strategy's score for the ticker when it decided, two decimals. */
  protected scoreText(t: TicketView): string | null {
    const value = t.reason['score'];
    return typeof value === 'number' ? formatNumber(value, { digits: 2 }) : null;
  }

  /** A tab picked in the tab bar (arrow keys included, the WAI-ARIA tabs pattern). */
  protected pickView(value: string | null): void {
    if (value === 'waiting' || value === 'history') this.view.set(value);
  }

  protected async approve(group: Group, tickets: readonly TicketView[]): Promise<void> {
    const ids = tickets.map((t) => t.id);
    if (ids.some((id) => this.busy().has(id))) return;
    // Busy from the first click: a second one while the code check runs sends nothing.
    this.mark(ids, true);
    try {
      const done = await this.actions.approve(tickets, group.portfolioName);
      // Expired or decided elsewhere: read the list again.
      if (done === null) this.list.reload();
      else if (done !== 'declined') this.replace(done);
    } finally {
      this.mark(ids, false);
    }
  }

  /** One ticket for the whole run, then one code (roadmap 19.8). */
  protected async approveAll(group: Group): Promise<void> {
    const ids = group.tickets.map((t) => t.id);
    if (this.busyGroup() || ids.some((id) => this.busy().has(id))) return;
    this.busyGroup.set(group.key);
    this.mark(ids, true);
    try {
      const done = await this.actions.approveRun(group);
      if (done === null) this.list.reload();
      else if (done !== 'declined') this.replace(done);
    } finally {
      this.mark(ids, false);
      this.busyGroup.set(null);
    }
  }

  protected async reject(ticket: TicketView): Promise<void> {
    const what = ticketsWhat([ticket], '');
    const reason = await this.rejectSheet().open(what, ticket.live);
    if (reason === null) return;
    this.mark([ticket.id], true);
    try {
      const done = await this.actions.reject(ticket, reason);
      if (done) this.replace([done]);
      else this.list.reload();
    } finally {
      this.mark([ticket.id], false);
    }
  }

  private replace(updated: readonly TicketView[]): void {
    const byId = new Map(updated.map((t) => [t.id, t]));
    this.all.update((list) => list.map((t) => byId.get(t.id) ?? t));
    // The decided orders leave the list with their buttons. The focus goes to
    // the list's title, never to the next order's buttons: a second Enter
    // must not decide that one (WCAG 2.4.3).
    this.focusTitle('.view h2, .view .title');
  }

  /** A suggested order was decided: it leaves once the list is read again. */
  protected draftDecided(): void {
    this.drafts.reload();
    const read = effect(
      () => {
        if (this.drafts.isLoading()) return;
        read.destroy();
        this.focusTitle('#suggested', '.view h2, .view .title');
      },
      { injector: this.injector },
    );
  }

  /** The first of these that is on the page takes the focus, if it was lost. */
  private focusTitle(...selectors: string[]): void {
    const host = this.host.nativeElement;
    this.moveFocus.to(() => {
      for (const selector of selectors) {
        const title = host.querySelector<HTMLElement>(selector);
        if (title) return title;
      }
      return null;
    });
  }

  private mark(ids: readonly string[], on: boolean): void {
    this.busy.update((current) => {
      const next = new Set(current);
      for (const id of ids) {
        if (on) next.add(id);
        else next.delete(id);
      }
      return next;
    });
  }
}
