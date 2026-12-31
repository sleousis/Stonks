import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  inject,
  input,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';

import { FormFocusService } from '../../core/forms/form-focus.service';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ExecutionService } from '../../api/execution.service';
import { PortfolioService } from '../../api/portfolio.service';
import type {
  AlgoSettingView,
  ParentOrderView,
  PlanLineView,
  PlanRequest,
  RebalancePlanView,
} from '../../api/generated/types.gen';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatMoney, formatQuantity, formatPercent } from '../../core/format/format';
import { errorMessage } from '../../core/http/api-error';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { type TableColumn, DataTable } from '../../shared/ui/data-table/data-table';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PermissionNote } from '../../shared/ui/permission-note';
import { type SegmentOption, Segmented } from '../../shared/ui/segmented';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import { BusyButton } from '../../shared/ui/busy-button';
import { MoveFocus } from '../../shared/ui/move-focus';
import { NoBook, bookState } from '../../shared/ui/no-book';

type Source = 'targets' | 'strategy';
type AlgoChoice = 'plain' | 'adaptive' | 'twap' | 'vwap';

const SOURCES: SegmentOption<Source>[] = [
  { value: 'targets', label: msg('My targets') },
  { value: 'strategy', label: msg('A strategy') },
];

/** One row of the target editor: a ticker and its weight in percent, as typed. */
export interface TargetRow {
  id: number;
  ticker: string;
  weight: string;
}

/**
 * The editor's rows as the API's targets (weights as fractions), or what is
 * wrong. Empty rows are skipped; a ticker may appear once.
 */
export function rowsToTargets(
  rows: readonly Pick<TargetRow, 'ticker' | 'weight'>[],
): { ticker: string; weight: number }[] | string {
  const out: { ticker: string; weight: number }[] = [];
  for (const row of rows) {
    const ticker = row.ticker.trim().toUpperCase();
    const text = row.weight.trim();
    if (!ticker && !text) continue;
    if (!ticker) return t('Pick a ticker for every weight.');
    const weight = Number(text);
    if (!text || !Number.isFinite(weight) || weight < 0 || weight > 100) {
      return t('Give {ticker} a weight from 0 to 100%.', { ticker });
    }
    if (out.some((o) => o.ticker === ticker)) return t('{ticker} is listed twice.', { ticker });
    out.push({ ticker, weight: weight / 100 });
  }
  if (!out.length) return t('Add at least one ticker and its weight.');
  const total = out.reduce((sum, o) => sum + o.weight, 0);
  if (total > 1 + 1e-9) return t('The weights add up to more than 100%.');
  return out;
}

/** The rows of `?targets=VWCE.XETRA:80,EUNA.XETRA:20` (a plan's rebalance opens here). */
export function targetsFromAddress(text: string | null | undefined): Omit<TargetRow, 'id'>[] {
  return (text ?? '')
    .split(',')
    .map((part) => part.trim().split(':'))
    .filter(([ticker, weight]) => ticker && Number(weight) > 0)
    .map(([ticker, weight]) => ({ ticker: ticker.toUpperCase(), weight }));
}

/** "Targets add up to 80%. 20% stays in cash." */
export function totalLine(rows: readonly Pick<TargetRow, 'weight'>[]): string {
  const total = rows.reduce((sum, r) => {
    const w = Number(r.weight);
    return sum + (r.weight.trim() && Number.isFinite(w) ? w : 0);
  }, 0);
  const shown = (v: number) => `${Math.round(v * 10) / 10}%`;
  if (total > 100 + 1e-9) {
    return t('Targets add up to {total}, more than 100%.', { total: shown(total) });
  }
  return t('Targets add up to {total}. {cash} stays in cash.', {
    total: shown(total),
    cash: shown(Math.max(0, 100 - total)),
  });
}

/** Plain words for why a line has no trade. */
/** "Buy 5", "Sell 2.5", or why the line trades nothing. */
export function tradeText(l: Pick<PlanLineView, 'side' | 'quantity' | 'skipped'>): string {
  if (!l.side) return skipText(l.skipped);
  const side = l.side.toLowerCase();
  const quantity = formatQuantity(l.quantity);
  if (side === 'buy') return t('Buy {quantity}', { quantity });
  if (side === 'sell') return t('Sell {quantity}', { quantity });
  return `${side.charAt(0).toUpperCase() + side.slice(1)} ${quantity}`;
}

export function skipText(reason: string | null | undefined): string {
  switch (reason) {
    case 'no_price':
      return t('No price');
    case 'below_min_trade':
      return t('Below the smallest trade');
    case 'below_one_share':
      return t('Less than one share');
    case 'no_cash':
      return t('Not enough cash');
    default:
      return '';
  }
}

/** A short line naming how an algo setting works the orders. */
export function algoText(s: Pick<AlgoSettingView, 'algo' | 'params'> | null | undefined): string {
  if (!s) return t('Plain limit orders');
  const p = s.params as Record<string, unknown>;
  if (s.algo === 'adaptive') {
    const priority = String(p['priority'] ?? 'normal');
    const word =
      priority === 'patient' || priority === 'normal' || priority === 'urgent'
        ? t(priority.charAt(0).toUpperCase() + priority.slice(1)).toLowerCase()
        : priority;
    return t('Adaptive, {priority}', { priority: word });
  }
  const start = Number(p['start_minutes'] ?? 0);
  const end = p['end_minutes'];
  const window =
    end == null
      ? t('from {start} min after the open to the close', { start })
      : t('{start} to {end} min after the open', { start, end: String(end) });
  return `${s.algo.toUpperCase()}, ${window}`;
}

/**
 * The rebalancing planner: the trades that move a portfolio to target
 * weights, with costs, turnover and a tax preview, before anything is
 * sent. Writing the plan makes order tickets that wait on Approvals for a
 * fresh code. The second panel sets how the portfolio's orders are worked
 * (plain, Adaptive, TWAP or VWAP) and lists the parent orders Stonks slices.
 */
@Component({
  selector: 'app-rebalance-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    NoBook,
    BusyButton,
    GuardedSection,
    TranslatePipe,
    FormsModule,
    RouterLink,
    Segmented,
    DataTable,
    PermissionNote,
    TickerInput,
    LoadingState,
    EmptyState,
    ErrorState,
  ],
  template: `
    @if (book() === 'none' || book() === 'failed') {
      <app-no-book class="wide" [state]="book()" />
    } @else {
      <section *appSection class="panel plan" aria-labelledby="plan-title">
        <div class="panel-head">
          <h2 id="plan-title">{{ 'Plan' | t }}</h2>
          <app-segmented [label]="'Plan towards' | t" [options]="sources" [(value)]="source" />
        </div>
        <form class="body form-grid form-grid-2" (submit)="$event.preventDefault(); preview()">
          @if (source() === 'targets') {
            <!-- One row per ticker: the ticker field and its weight (F71). -->
            <fieldset class="wide targets">
              <legend>{{ 'Target weights' | t }}</legend>
              <ol class="target-rows">
                @for (row of rows(); track row.id; let i = $index) {
                  <li class="target-row">
                    <app-ticker-input
                      [label]="'Ticker {n}' | t: { n: i + 1 }"
                      [idPrefix]="'rb-ticker-' + row.id"
                      [single]="true"
                      [tickers]="row.ticker ? [row.ticker] : []"
                      (tickersChange)="setRow(row.id, { ticker: $event[0] ?? '' })"
                    />
                    <div class="field weight">
                      <label [for]="'rb-weight-' + row.id">{{
                        'Weight {n}' | t: { n: i + 1 }
                      }}</label>
                      <span class="with-unit">
                        <input
                          class="input num"
                          type="number"
                          inputmode="decimal"
                          min="0"
                          max="100"
                          step="any"
                          placeholder="0"
                          [id]="'rb-weight-' + row.id"
                          [value]="row.weight"
                          (input)="setRow(row.id, { weight: $any($event.target).value })"
                        />
                        <span class="unit" aria-hidden="true">%</span>
                      </span>
                    </div>
                    <button
                      type="button"
                      class="btn btn-ghost btn-icon remove"
                      [attr.aria-label]="'Remove row {n}' | t: { n: i + 1 }"
                      [disabled]="rows().length === 1"
                      (click)="removeRow(row.id)"
                    >
                      <svg
                        viewBox="0 0 12 12"
                        fill="none"
                        stroke="currentColor"
                        stroke-width="1.6"
                        aria-hidden="true"
                      >
                        <path d="M3 3l6 6M9 3l-6 6" />
                      </svg>
                    </button>
                  </li>
                }
              </ol>
              <p class="total num" aria-live="polite">{{ total() }}</p>
              <div class="row-tools">
                <button type="button" id="rb-add" class="btn btn-compact" (click)="addRow()">
                  {{ 'Add a ticker' | t }}
                </button>
                <button
                  type="button"
                  class="btn btn-ghost btn-compact"
                  [appBusy]="holdingsBusy()"
                  (click)="fromHoldings()"
                >
                  {{ 'Start from my holdings' | t }}
                </button>
              </div>
            </fieldset>
          } @else {
            <div class="field wide">
              <label for="rb-strategy">{{ 'Strategy id' | t }}</label>
              <input
                id="rb-strategy"
                class="input"
                name="strategy"
                autocomplete="off"
                [(ngModel)]="strategyId"
              />
              <small class="hint">{{
                'The latest weights of its test book are the targets.' | t
              }}</small>
            </div>
          }
          <div class="field">
            <label for="rb-min">{{ 'Smallest trade' | t }}</label>
            <input
              id="rb-min"
              class="input num"
              type="number"
              min="0"
              name="min"
              [(ngModel)]="minTrade"
            />
          </div>
          <details class="wide tax" [open]="shortRate !== null || longRate !== null">
            <summary>
              <span class="disclosure-chev" aria-hidden="true"></span
              >{{ 'Tax rates for the estimate' | t }}
            </summary>
            <p class="hint">
              {{ 'Optional. Leave them empty to plan without a tax estimate.' | t }}
            </p>
            <div class="form-grid form-grid-2">
              <div class="field">
                <label for="rb-short">{{ 'Tax on short-term gains (%)' | t }}</label>
                <input
                  id="rb-short"
                  class="input num"
                  type="number"
                  min="0"
                  max="100"
                  name="short"
                  [(ngModel)]="shortRate"
                />
              </div>
              <div class="field">
                <label for="rb-long">{{ 'Tax on long-term gains (%)' | t }}</label>
                <input
                  id="rb-long"
                  class="input num"
                  type="number"
                  min="0"
                  max="100"
                  name="long"
                  [(ngModel)]="longRate"
                />
              </div>
            </div>
          </details>
          <div class="actions wide">
            <button
              type="submit"
              class="btn btn-primary"
              [disabled]="!portfolioId()"
              [appBusy]="busy()"
            >
              {{ 'Preview trades' | t }}
            </button>
          </div>
        </form>
        @if (problem(); as p) {
          <p class="failure callout" data-tone="loss" id="rb-problem" role="alert">{{ p }}</p>
        }
        @if (plan(); as pl) {
          <div class="summary" aria-live="polite">
            <p>
              <span class="muted">{{ 'Value' | t }}</span> <b class="num">{{ money(pl.equity) }}</b>
            </p>
            <p>
              <span class="muted">{{ 'Turnover' | t }}</span>
              <b class="num">{{ pct(pl.turnover) }}</b>
            </p>
            <p>
              <span class="muted">{{ 'Costs' | t }}</span>
              <b class="num">{{ money(pl.total_cost) }}</b>
            </p>
            <p>
              <span class="muted">{{ 'Cash after' | t }}</span>
              <b class="num">{{ money(pl.cash_after) }}</b>
            </p>
            @if (pl.tax_total !== null) {
              <p>
                <span class="muted">{{ 'Estimated tax' | t }}</span>
                <b class="num">{{ money(pl.tax_total) }}</b>
              </p>
            }
          </div>
          @if (pl.algo) {
            <p class="note">{{ 'Worked with {algo}.' | t: { algo: algoLine(pl.algo) } }}</p>
          }
          @for (n of pl.notes; track n) {
            <p class="note">{{ n }}</p>
          }
          <app-data-table
            urlKey="trades"
            [caption]="'Planned trades' | t"
            [rows]="pl.lines"
            [columns]="columns"
            [rowKey]="lineKey"
            [emptyMessage]="'Nothing to trade: the book is already within its targets.' | t"
          />
          <div class="actions body">
            <input
              class="input reason"
              [attr.aria-label]="'Why you rebalance' | t"
              aria-required="true"
              [placeholder]="'Why you rebalance (needed)' | t"
              name="reason"
              [(ngModel)]="reason"
            />
            <button
              type="button"
              class="btn btn-primary"
              [appBusy]="busy()"
              [disabled]="trades().length === 0 || !canTrade() || reason.trim().length < 3"
              (click)="write()"
            >
              {{
                trades().length === 1
                  ? ('Write 1 ticket' | t)
                  : ('Write {n} tickets' | t: { n: trades().length })
              }}
            </button>
          </div>
          <p class="note">
            {{ 'Tickets wait on' | t }} <a routerLink="/orders/approvals">{{ 'Approvals' | t }}</a>
            {{ 'for your code before they are sent.' | t }}
          </p>
          <div class="note-row"><app-permission-note permission="portfolio.trade" /></div>
        }
      </section>

      <section *appSection class="panel algo" aria-labelledby="algo-title">
        <div class="panel-head">
          <h2 id="algo-title">{{ 'How orders are worked' | t }}</h2>
        </div>
        @if (settings.error(); as err) {
          <app-error-state
            [title]="'Could not load the setting' | t"
            [error]="err"
            (retry)="settings.reload()"
          />
        } @else if (!settings.hasValue()) {
          <app-loading-state [label]="'Loading the setting' | t" [rows]="1" />
        } @else {
          <p class="body">
            {{ 'Now:' | t }} <b>{{ algoLine(ownSetting()) }}</b>
          </p>
          <form class="body form-grid form-grid-2" (submit)="$event.preventDefault(); saveAlgo()">
            <div class="field">
              <label for="rb-algo">{{ 'Algo' | t }}</label>
              <select id="rb-algo" class="input" name="algo" [(ngModel)]="algo">
                <option value="plain">{{ 'Plain limit orders' | t }}</option>
                <option value="adaptive">{{ 'Adaptive (IBKR)' | t }}</option>
                <option value="twap">{{ 'TWAP' | t }}</option>
                <option value="vwap">{{ 'VWAP' | t }}</option>
              </select>
            </div>
            @if (algo() === 'adaptive') {
              <div class="field">
                <label for="rb-priority">{{ 'Priority' | t }}</label>
                <select id="rb-priority" class="input" name="priority" [(ngModel)]="priority">
                  <option value="patient">{{ 'Patient' | t }}</option>
                  <option value="normal">{{ 'Normal' | t }}</option>
                  <option value="urgent">{{ 'Urgent' | t }}</option>
                </select>
              </div>
            } @else if (algo() !== 'plain') {
              <div class="field">
                <label for="rb-end">{{ 'Minutes after the open to finish' | t }}</label>
                <input
                  id="rb-end"
                  class="input num"
                  type="number"
                  min="1"
                  name="end"
                  [(ngModel)]="endMinutes"
                />
              </div>
            }
            <div class="actions wide">
              <button
                type="submit"
                class="btn btn-primary"
                [disabled]="!canManage()"
                [appBusy]="busy()"
              >
                {{ 'Save' | t }}
              </button>
            </div>
          </form>
          <p class="note">
            {{
              'This setting is for the whole portfolio, not only this plan. IBKR runs these itself. At other brokers Stonks sends TWAP and VWAP in smaller parts through the window, and Adaptive goes out as a plain order.'
                | t
            }}
          </p>
          <div class="note-row"><app-permission-note permission="portfolio.manage" /></div>
        }
        @if (parents.hasValue() && parents.value().items.length > 0) {
          <h3 class="body">{{ 'Orders sent in parts' | t }}</h3>
          <ul class="parents body">
            @for (p of parents.value().items; track p.client_id) {
              <li>
                {{ p.side }} {{ num(p.quantity) }} {{ p.ticker }} {{ 'by' | t }}
                {{ p.algo.toUpperCase() }}: {{ '{n} filled' | t: { n: num(p.filled) } }},
                {{ p.state }}
                @if (stoppedByHalt(p)) {
                  <span class="stopped"
                    >, {{ 'stopped by halt' | t }},
                    {{ '{n} not filled' | t: { n: num(p.unfilled ?? 0) } }}</span
                  >
                }
              </li>
            }
          </ul>
        } @else if (parents.hasValue()) {
          <app-empty-state
            [title]="'No orders sent in parts' | t"
            [message]="
              'A large order Stonks sends in smaller parts through the day shows here.' | t
            "
          />
        }
      </section>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    /* The plan leads; how orders are worked sits beside it from desktop. */
    :host {
      display: grid;
      grid-template-columns: minmax(0, 1fr);
      gap: var(--section-gap) var(--column-gap);
      align-items: start;
      min-width: 0;

      @include bp.from-desktop {
        grid-template-columns: minmax(0, 1fr) 380px;
      }
    }
    /* Both heads take the segmented control's height, so the two rules line up. */
    .panel-head {
      min-height: calc(var(--control-h) + var(--space-3) + 2px);
    }
    /* Content lines up with the section rule: no inset. */
    .body {
      padding: var(--space-4) 0 0;
    }
    form.body {
      max-width: none;
    }
    .wide {
      grid-column: 1 / -1;
    }
    /* The target editor: ticker, weight and remove on one line per row. */
    .targets {
      display: grid;
      grid-template-columns: minmax(0, 1fr);
      gap: var(--space-3);
      min-width: 0;
      margin: 0;
      padding: 0;
      border: 0;
    }
    .targets legend {
      margin-bottom: var(--space-2);
      color: var(--ink-2);
      font-size: var(--text-sm);
      font-weight: var(--weight-label);
    }
    .target-rows {
      display: grid;
      grid-template-columns: minmax(0, 1fr);
      gap: var(--space-3);
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .target-row {
      display: grid;
      grid-template-columns: minmax(0, 1fr) 7.5rem auto;
      align-items: end;
      gap: var(--space-3);
    }
    /* At 320px (a zoomed page too) the ticker takes its own line. */
    @media (max-width: 359.98px) {
      .target-row {
        grid-template-columns: minmax(0, 1fr) auto;
      }
      .target-row > :first-child {
        grid-column: 1 / -1;
      }
    }
    .with-unit {
      display: flex;
      align-items: center;
      gap: var(--space-2);
    }
    .with-unit .input {
      min-width: 0;
    }
    .unit {
      color: var(--muted);
      font-family: var(--font-mono);
    }
    .remove {
      min-width: var(--touch-min);
      min-height: var(--input-h);
    }
    .remove svg {
      width: 12px;
      height: 12px;
    }
    .total {
      white-space: normal;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .row-tools {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
    }
    .tax summary {
      display: inline-flex;
      align-items: center;
      gap: var(--space-1);
      min-height: var(--touch-min);
      color: var(--ink-2);
      font-size: var(--text-sm);
      cursor: pointer;
      list-style: none;
    }
    .tax summary::-webkit-details-marker {
      display: none;
    }
    .tax .hint {
      margin-bottom: var(--space-3);
    }
    .algo form.body {
      grid-template-columns: minmax(0, 1fr);
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      justify-content: flex-start;
      align-items: center;
    }
    .actions .btn {
      min-height: var(--touch-min);
    }
    .reason {
      flex: 1 1 240px;
      min-height: var(--touch-min);
    }
    /* The plan's figures: one quiet strip, label over value. */
    .summary {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-3) var(--space-6);
      margin-top: var(--space-5);
      padding: var(--space-3) 0;
      border-block: 1px solid var(--rule);
    }
    .summary p {
      display: grid;
      gap: var(--space-1);
    }
    .summary .muted {
      font-size: var(--text-xs);
    }
    .summary b {
      font-weight: var(--weight-semibold);
    }
    .note {
      max-width: var(--measure);
      padding: var(--space-3) 0 0;
      font-size: var(--text-sm);
      color: var(--ink-2);
      overflow-wrap: anywhere;
    }
    .summary + .note,
    .summary + app-data-table {
      margin-top: var(--space-3);
    }
    .failure {
      margin: var(--space-4) 0 0;
      overflow-wrap: anywhere;
    }
    h3.body {
      padding-top: var(--space-6);
      color: var(--ink-2);
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
    }
    .note-row {
      padding: var(--space-3) 0 0;
    }
    .note-row:empty {
      display: none;
    }
    .parents {
      margin: 0;
      padding-left: var(--space-6);
    }
    .algo app-empty-state {
      display: block;
      margin-top: var(--space-6);
    }
    @include bp.phone {
      .summary {
        display: grid;
        grid-template-columns: repeat(2, minmax(0, 1fr));
        gap: var(--space-3);
      }
      .actions .btn {
        flex: 1 1 100%;
      }
    }
  `,
})
export class RebalancePage {
  private readonly api = inject(ExecutionService);
  private readonly portfolioApi = inject(PortfolioService);
  private readonly ctx = inject(PortfolioContextService);
  private readonly session = inject(SessionService);
  private readonly confirmer = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly formFocus = inject(FormFocusService);
  private readonly moveFocus = inject(MoveFocus);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);

  protected readonly sources = SOURCES;
  protected readonly source = signal<Source>('targets');
  private nextRow = 1;
  /** Targets from the address, when a plan's suggested rebalance opens here (REQ-LEAD-BUY-6). */
  readonly targets = input<string>();
  protected readonly rows = linkedSignal<TargetRow[]>(() => {
    const given = targetsFromAddress(this.targets());
    return given.length
      ? given.map((row) => ({ ...row, id: this.nextRow++ }))
      : [{ id: 0, ticker: '', weight: '' }];
  });
  protected readonly total = computed(() => totalLine(this.rows()));
  protected readonly holdingsBusy = signal(false);
  protected strategyId = '';
  protected minTrade = 0;
  protected shortRate: number | null = null;
  protected longRate: number | null = null;
  protected reason = '';

  protected readonly busy = signal(false);
  protected readonly problem = signal<string | null>(null);
  /** The request the shown plan was made from; Write tickets sends only this. */
  private planned: PlanRequest | null = null;
  /** Without a portfolio there is nothing to plan, and the reads below never start. */
  protected readonly book = computed(() => bookState(this.ctx, { needsList: true }));
  protected readonly portfolioId = computed(() => this.ctx.current()?.id ?? null);
  /** The plan on screen. Another portfolio picked: it goes at once (REQ-UX-SHELL-14). */
  protected readonly plan = linkedSignal<string | null, RebalancePlanView | null>({
    source: () => this.portfolioId(),
    computation: () => null,
  });
  protected readonly canTrade = computed(() => this.session.can('portfolio.trade'));
  protected readonly canManage = computed(() => this.session.can('portfolio.manage'));
  protected readonly trades = computed(() => (this.plan()?.lines ?? []).filter((l) => l.side));

  protected readonly settings = resource({
    params: () => this.portfolioId() ?? undefined,
    loader: ({ params }) => this.api.settings(params),
  });
  protected readonly parents = resource({
    params: () => this.portfolioId() ?? undefined,
    loader: ({ params }) => this.api.parents(params),
  });
  protected readonly ownSetting = computed(
    () =>
      (this.settings.hasValue() ? this.settings.value() : undefined)?.items.find(
        (s) => !s.strategy_id,
      ) ?? null,
  );
  /** The form starts from the stored setting, so Save on an untouched form keeps it. */
  protected readonly algo = linkedSignal<AlgoChoice>(
    () => (this.ownSetting()?.algo as AlgoChoice | undefined) ?? 'plain',
  );
  protected readonly priority = linkedSignal(() =>
    String(this.ownSetting()?.params?.['priority'] ?? 'normal'),
  );
  protected readonly endMinutes = linkedSignal<number | null>(() => {
    const end = this.ownSetting()?.params?.['end_minutes'];
    return typeof end === 'number' ? end : null;
  });

  private readonly currency = computed(() => this.ctx.current()?.base_currency ?? null);
  protected readonly money = (v: number | null | undefined) =>
    formatMoney(v, { currency: this.currency() });
  protected readonly pct = (v: number | null | undefined) => formatPercent(v);
  protected readonly num = formatQuantity;
  /** A halt stopped the parent: what it filled stays, the rest is not sent (REQ-EXEC-ALGO-10). */
  protected readonly stoppedByHalt = (p: ParentOrderView) =>
    (p.state_reason ?? '').startsWith('stopped by halt');
  protected readonly algoLine = (s: { name?: string; algo?: string; params?: unknown } | null) =>
    s
      ? algoText({ algo: (s.algo ?? s.name) as string, params: (s.params ?? {}) as never })
      : algoText(null);
  protected readonly lineKey = (l: PlanLineView) => l.ticker;

  protected readonly columns: TableColumn<PlanLineView>[] = [
    {
      key: 'ticker',
      label: msg('Ticker'),
      mobile: 'title',
      help: false,
      priority: 1,
      hoist: 'never',
    },
    {
      key: 'trade',
      label: msg('Trade'),
      priority: 1,
      hoist: 'never',
      mobile: 'figure',
      value: (l) => tradeText(l),
      help: false,
    },
    { key: 'current_weight', label: msg('Now'), format: 'percent', help: false },
    { key: 'target_weight', label: msg('Target'), format: 'percent', help: false },
    {
      key: 'value',
      label: msg('Value'),
      format: 'money',
      currency: (l) => l.currency,
      help: false,
    },
    {
      key: 'cost',
      label: msg('Cost'),
      format: 'money',
      currency: (l) => l.currency,
      help: false,
    },
    { key: 'weight_after', label: msg('After'), format: 'percent', help: false },
    {
      key: 'tax',
      label: msg('Gain'),
      value: (l) => l.tax?.gain ?? null,
      format: 'signedMoney',
      tone: true,
      currency: () => this.currency(),
      help: false,
    },
  ];

  private request(): PlanRequest | string {
    const portfolio = this.portfolioId();
    if (!portfolio) return t('Pick a portfolio first.');
    const base = {
      portfolio_id: portfolio,
      min_trade_value: Number(this.minTrade) || 0,
      short_term_rate: this.shortRate == null ? null : Number(this.shortRate) / 100,
      long_term_rate: this.longRate == null ? null : Number(this.longRate) / 100,
    };
    if (this.source() === 'strategy') {
      if (!this.strategyId.trim()) return t('Name the strategy.');
      return { ...base, source: 'strategy', strategy_id: this.strategyId.trim() };
    }
    const targets = rowsToTargets(this.rows());
    if (typeof targets === 'string') return targets;
    return { ...base, source: 'targets', targets };
  }

  /** The id of the first field the form's own check stops at. */
  private failingField(): string {
    if (this.source() === 'strategy') return 'rb-strategy';
    const rows = this.rows();
    // The first row that fails together with the rows above it.
    const at = rows.findIndex((_, i) => typeof rowsToTargets(rows.slice(0, i + 1)) === 'string');
    const row = rows[Math.max(at, 0)];
    const twice = rows.slice(0, at).some((r) => r.ticker === row.ticker);
    return !row.ticker.trim() || twice ? `rb-ticker-${row.id}-input` : `rb-weight-${row.id}`;
  }

  protected setRow(id: number, change: Partial<Omit<TargetRow, 'id'>>): void {
    this.rows.update((rows) => rows.map((r) => (r.id === id ? { ...r, ...change } : r)));
  }

  protected addRow(): void {
    this.rows.update((rows) => [...rows, { id: this.nextRow++, ticker: '', weight: '' }]);
  }

  protected removeRow(id: number): void {
    this.rows.update((rows) => (rows.length > 1 ? rows.filter((r) => r.id !== id) : rows));
    this.moveFocus.to(() => this.host.nativeElement.querySelector<HTMLElement>('#rb-add'));
  }

  /** The rows from what the portfolio holds now, at today's weights. */
  protected async fromHoldings(): Promise<void> {
    this.holdingsBusy.set(true);
    try {
      const view = await this.portfolioApi.get();
      const worth = (p: { market_value_base?: number | null; market_value: number | null }) =>
        p.market_value_base ?? p.market_value ?? 0;
      const total = view.cash + view.positions.reduce((sum, p) => sum + worth(p), 0);
      const held = view.positions.filter((p) => p.quantity > 0 && worth(p) > 0);
      if (!held.length || total <= 0) {
        this.problem.set(t('This portfolio holds nothing yet. Add the tickers you want.'));
        return;
      }
      this.problem.set(null);
      this.rows.set(
        held.map((p) => ({
          id: this.nextRow++,
          ticker: p.ticker,
          weight: String(Math.round((worth(p) / total) * 1000) / 10),
        })),
      );
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.holdingsBusy.set(false);
    }
  }

  protected async preview(): Promise<void> {
    const body = this.request();
    if (typeof body === 'string') {
      this.problem.set(body);
      this.formFocus.fail(this.failingField(), 'rb-problem');
      return;
    }
    this.busy.set(true);
    this.problem.set(null);
    try {
      this.plan.set(await this.api.plan(body));
      this.planned = body;
    } catch (err) {
      this.plan.set(null);
      this.planned = null;
      this.problem.set(errorMessage(err));
    } finally {
      this.busy.set(false);
    }
  }

  protected async write(): Promise<void> {
    const body = this.request();
    const pl = this.plan();
    if (typeof body === 'string' || !pl) return;
    // The form or the portfolio changed since the preview: the plan on screen
    // no longer says what would be written.
    if (JSON.stringify(body) !== JSON.stringify(this.planned)) {
      this.plan.set(null);
      this.planned = null;
      this.problem.set(t('The form changed since the preview. Preview the plan again.'));
      return;
    }
    const ok = await this.confirmer.confirm({
      title:
        this.trades().length === 1
          ? t('Write 1 order ticket?')
          : t('Write {n} order tickets?', { n: this.trades().length }),
      message: t('Each ticket waits on Approvals for your code. Nothing is sent before that.'),
      confirmLabel: t('Write tickets'),
      ticket: {
        live: this.ctx.live(),
        lines: [
          { label: t('Turnover'), value: formatPercent(pl.turnover) },
          { label: t('Costs'), value: this.money(pl.total_cost) },
        ],
      },
    });
    if (!ok) return;
    this.busy.set(true);
    try {
      const done = await this.api.confirm({ ...body, reason: this.reason.trim() });
      this.toasts.success(
        done.written
          ? done.written === 1
            ? t('Wrote 1 ticket. Approve it on Approvals.')
            : t('Wrote {n} tickets. Approve them on Approvals.', { n: done.written })
          : t('These tickets were written before.'),
      );
    } catch (err) {
      this.problem.set(errorMessage(err));
    } finally {
      this.busy.set(false);
    }
  }

  protected async saveAlgo(): Promise<void> {
    const portfolio = this.portfolioId();
    if (!portfolio) return;
    this.busy.set(true);
    try {
      const algo = this.algo();
      const end = this.endMinutes();
      if (algo === 'plain') {
        await this.api.clearAlgo(portfolio);
      } else {
        const params: Record<string, unknown> =
          algo === 'adaptive'
            ? { priority: this.priority() }
            : end
              ? { end_minutes: Number(end) }
              : {};
        await this.api.setAlgo(portfolio, { algo, params });
      }
      this.toasts.success(t('Saved how orders are worked.'));
      this.settings.reload();
    } catch (err) {
      this.problem.set(errorMessage(err));
    } finally {
      this.busy.set(false);
    }
  }
}
