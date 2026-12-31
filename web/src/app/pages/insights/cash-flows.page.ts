import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';

import { CashFlowsService } from '../../api/cash-flows.service';
import { InsightsService } from '../../api/insights.service';
import { TaxService } from '../../api/tax.service';
import type { CashFlowView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatDate, formatMoney, isoDay } from '../../core/format/format';
import { errorMessage } from '../../core/http/api-error';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { FirstView } from '../../shared/first-view';
import { BusyButton } from '../../shared/ui/busy-button';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { ExportButton } from '../../shared/ui/export-button';
import { privateText } from '../../core/privacy/amounts';
import { WriteError } from '../../shared/ui/figure-notes';
import { UnconfirmedCash } from '../../shared/ui/unconfirmed-cash';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { NoBook, bookState } from '../../shared/ui/no-book';
import { PageHeader } from '../../shared/ui/page-header';
import { PermissionNote } from '../../shared/ui/permission-note';
import { Segmented, type SegmentOption } from '../../shared/ui/segmented';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { currencyChoices } from './currencies';
import { InsightsNav } from './insights-nav';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { BookStamp } from '../../shared/ui/book-stamp';

type FlowKind = CashFlowView['kind'];

export const FLOW_KINDS: readonly SegmentOption<FlowKind>[] = [
  { value: 'deposit', label: msg('Deposit') },
  { value: 'withdrawal', label: msg('Withdrawal') },
];

/** A flow as the change it made to the cash: withdrawals negative. */
export function signedAmount(f: Pick<CashFlowView, 'kind' | 'amount'>): number {
  return f.kind === 'withdrawal' ? -f.amount : f.amount;
}

/** "€1,000.00 at 1.25" for a flow paid in another currency, else nothing. */
export function paidText(
  f: Pick<CashFlowView, 'original_amount' | 'original_currency' | 'fx_rate'>,
): string {
  if (f.original_amount == null || !f.original_currency || f.fx_rate == null) return '';
  return t('{amount} at {rate}', {
    amount: formatMoney(f.original_amount, { currency: f.original_currency }),
    rate: rateText(f.fx_rate),
  });
}

/** An exchange rate, up to six decimals, with no trailing zeros. */
function rateText(rate: number): string {
  return String(Number(rate.toFixed(6)));
}

/**
 * Deposits and withdrawals of the picked portfolio as a ledger, and a form
 * to record one (F20: the two returns live on Overview, with one help tip).
 * Returns take them out, so a deposit never shows as profit. Recording one
 * moves a simulated book's cash, so it asks first, as a ticket. A broker
 * book gets its flows from the sync.
 */
@Component({
  selector: 'app-cash-flows-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    FirstView,
    GuardedSection,
    BookStamp,
    TranslatePipe,
    ExportButton,
    PageHeader,
    InsightsNav,
    NoBook,
    DataTable,
    TableCell,
    Segmented,
    PermissionNote,
    LoadingState,
    EmptyState,
    ErrorState,
    WriteError,
    UnconfirmedCash,
  ],
  template: `
    <app-page-header
      [title]="'Cash flows' | t"
      [description]="
        first.ready()
          ? standfirst()
          : ('Money you put in or took out. Returns leave it out, so a deposit is never profit.'
            | t)
      "
    >
      <!-- There from the start: coming late it would push the tabs down. -->
      @if (book() === 'ready' || book() === 'pending') {
        <app-export-button
          actions
          kind="cash-flows"
          [label]="'Cash flows CSV' | t"
          [ghost]="true"
        />
      }
      <app-book-stamp stamp />
    </app-page-header>
    <app-insights-nav />

    <app-first-view
      #first
      [label]="'Loading cash flows' | t"
      [reads]="[flows, insights]"
      [pending]="book() === 'pending'"
    >
      @if (book() === 'none' || book() === 'failed') {
        <app-no-book
          [state]="book()"
          importCsv
          [message]="'Deposits and withdrawals show here once you have a portfolio.' | t"
        />
      } @else {
        <div class="cols">
          <section *appSection class="page-section section-flush" aria-labelledby="flows-title">
            <div class="section-head">
              <h2 id="flows-title">{{ 'Deposits and withdrawals' | t }}</h2>
            </div>
            <div class="section-body">
              @if (insights.hasValue()) {
                <app-unconfirmed-cash
                  class="unconfirmed"
                  [moves]="insights.value().unconfirmed_inflows ?? []"
                  [currency]="currency()"
                />
              }
              @if (flows.error(); as err) {
                <app-error-state
                  [title]="'Could not load the cash flows' | t"
                  [error]="err"
                  (retry)="flows.reload()"
                />
              } @else if (!flows.hasValue()) {
                <app-loading-state [label]="'Loading cash flows' | t" [rows]="4" />
              } @else if (flows.value().length === 0) {
                <app-empty-state
                  [title]="'No deposits or withdrawals yet' | t"
                  [message]="
                    'Record one here when you add or take out money, so your returns stay right.'
                      | t
                  "
                />
              } @else {
                <app-write-error [message]="reverseFailed()" />
                <app-data-table
                  urlKey="flows"
                  [caption]="'Deposits and withdrawals, newest first' | t"
                  [rows]="newestFirst()"
                  [columns]="columns"
                  [rowKey]="flowKey"
                >
                  <ng-template appCell="correct" [appCellOf]="newestFirst()" let-flow>
                    @if (canReverse(flow)) {
                      <button
                        type="button"
                        class="btn btn-tertiary"
                        [appBusy]="busy()"
                        [attr.aria-label]="reverseLabel(flow)"
                        (click)="reverse(flow)"
                      >
                        {{ 'Correct' | t }}
                      </button>
                    } @else {
                      <span class="muted">{{ correctionText(flow) }}</span>
                    }
                  </ng-template>
                </app-data-table>
              }
            </div>
          </section>

          <section *appSection class="page-section" aria-labelledby="record-title">
            <div class="section-head">
              <h2 id="record-title">{{ 'Record a deposit or withdrawal' | t }}</h2>
            </div>
            <div class="section-body">
              @if (isBroker()) {
                <p class="muted">
                  {{
                    "This portfolio is at a broker, so its deposits and withdrawals come in with each broker sync or from the broker's statement file. Nobody types them here."
                      | t
                  }}
                </p>
              } @else if (!canManage()) {
                <app-permission-note permission="portfolio.manage" />
              } @else {
                <form class="form-grid" (submit)="$event.preventDefault(); record()" novalidate>
                  @if (insights.error(); as err) {
                    <app-error-state
                      [title]="'Could not load the cash of this portfolio' | t"
                      [error]="err"
                      (retry)="insights.reload()"
                    />
                  }
                  <app-segmented [label]="'Kind' | t" [options]="kinds" [(value)]="kind" />
                  <div class="field">
                    <label for="flow-amount">{{
                      'Amount ({currency})' | t: { currency: paidIn() }
                    }}</label>
                    <input
                      id="flow-amount"
                      class="input num"
                      type="number"
                      inputmode="decimal"
                      min="0.01"
                      step="0.01"
                      [disabled]="!canManage()"
                      [attr.aria-invalid]="amountError() ? true : null"
                      [attr.aria-describedby]="amountError() ? 'flow-amount-error' : null"
                      [value]="amount()"
                      (input)="amount.set($any($event.target).value)"
                    />
                    @if (amountError(); as e) {
                      <span id="flow-amount-error" class="error">{{ e }}</span>
                    } @else if (kind() === 'withdrawal' && !foreign() && cashText()) {
                      <span class="hint">{{
                        'At most {amount}, the cash in this portfolio.'
                          | t: { amount: cashText() ?? '' }
                      }}</span>
                    }
                  </div>
                  <div class="field">
                    <label for="flow-currency">{{ 'Currency' | t }}</label>
                    <select
                      id="flow-currency"
                      class="input"
                      [disabled]="!canManage()"
                      [attr.aria-describedby]="foreign() ? 'flow-currency-hint' : null"
                      (change)="paidIn.set($any($event.target).value)"
                    >
                      @for (c of currencies(); track c.code) {
                        <option [value]="c.code" [selected]="c.code === paidIn()">
                          {{ c.code }} {{ c.name | t }}
                        </option>
                      }
                    </select>
                    @if (foreign()) {
                      <span id="flow-currency-hint" class="hint">{{
                        'Converted to {currency} at the stored rate of that day. The rate is kept with the entry.'
                          | t: { currency: currency() }
                      }}</span>
                    }
                  </div>
                  <div class="field">
                    <label for="flow-date">{{ 'Date' | t }}</label>
                    <input
                      id="flow-date"
                      class="input num"
                      type="date"
                      [max]="today"
                      [disabled]="!canManage()"
                      aria-describedby="flow-date-hint"
                      [value]="day()"
                      (input)="day.set($any($event.target).value)"
                    />
                    <span id="flow-date-hint" class="hint">{{
                      'Not before the last trading run, and not in the future. Nothing can be recorded while a trading run is running.'
                        | t
                    }}</span>
                  </div>
                  <div class="field">
                    <label for="flow-note">{{ 'Note (optional)' | t }}</label>
                    <input
                      id="flow-note"
                      class="input"
                      maxlength="200"
                      autocomplete="off"
                      [disabled]="!canManage()"
                      [value]="note()"
                      (input)="note.set($any($event.target).value)"
                    />
                  </div>
                  <div class="actions">
                    <button
                      type="submit"
                      class="btn btn-primary"
                      [disabled]="!canManage()"
                      [appBusy]="busy()"
                    >
                      {{
                        kind() === 'deposit' ? ('Record deposit' | t) : ('Record withdrawal' | t)
                      }}
                    </button>
                    <app-permission-note permission="portfolio.manage" />
                  </div>
                  <app-write-error [message]="failed()" />
                </form>
              }
            </div>
          </section>
        </div>
      }
    </app-first-view>
  `,
  styles: `
    .actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
  `,
})
export class CashFlowsPage {
  private readonly api = inject(CashFlowsService);
  private readonly insightsApi = inject(InsightsService);
  private readonly tax = inject(TaxService);
  private readonly ctx = inject(PortfolioContextService);
  private readonly session = inject(SessionService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);

  protected readonly book = computed(() => bookState(this.ctx, { needsList: true }));
  private readonly portfolio = computed(() =>
    this.book() === 'ready' ? this.ctx.current() : null,
  );
  protected readonly isBroker = computed(() => this.portfolio()?.kind === 'broker');
  protected readonly currency = computed(() => this.portfolio()?.base_currency ?? 'USD');
  protected readonly canManage = computed(() => this.session.can('portfolio.manage'));

  protected readonly flows = resource({
    params: () => {
      const p = this.portfolio();
      return p ? { id: p.id } : undefined;
    },
    loader: ({ params }) => this.api.list(params.id),
  });
  protected readonly insights = resource({
    params: () => (this.portfolio() ? { portfolio: this.ctx.selectedId() } : undefined),
    loader: () => this.insightsApi.get(),
  });

  protected readonly newestFirst = computed(() =>
    this.flows.hasValue() ? [...this.flows.value()].reverse() : [],
  );

  protected readonly netFlows = computed(() =>
    this.insights.hasValue()
      ? formatMoney(this.insights.value().net_flows ?? 0, {
          signed: true,
          currency: this.insights.value().currency,
        })
      : '–',
  );

  /** "4 deposits and withdrawals, 9,000 in net. Returns leave them out." */
  protected readonly standfirst = computed(() => {
    const fallback = t(
      'Money you put in or took out. Returns leave it out, so a deposit is never profit.',
    );
    if (!this.flows.hasValue() || !this.insights.hasValue() || !this.flows.value().length) {
      return fallback;
    }
    const n = this.flows.value().length;
    const net = this.netFlows();
    return n === 1
      ? t(
          '1 deposit or withdrawal, {net} in net. Returns leave them out, so a deposit is never profit.',
          { net },
        )
      : t(
          '{n} deposits and withdrawals, {net} in net. Returns leave them out, so a deposit is never profit.',
          { n, net },
        );
  });

  /** The cash a withdrawal may take, from the latest insights. */
  private readonly cash = computed(() => {
    if (!this.insights.hasValue()) return null;
    return this.insights.value().allocation.asset_class.find((c) => c.key === 'cash')?.value ?? 0;
  });
  protected readonly cashText = computed(() => {
    const cash = this.cash();
    return cash == null ? null : formatMoney(cash, { currency: this.currency() });
  });

  protected readonly kinds = FLOW_KINDS;
  protected readonly kind = signal<FlowKind>('deposit');
  protected readonly amount = signal('');
  /** The currency the money was paid in: the portfolio's own unless picked. */
  protected readonly paidIn = linkedSignal(() => this.currency());
  protected readonly currencies = computed(() => currencyChoices(this.currency()));
  protected readonly foreign = computed(() => this.paidIn() !== this.currency());
  protected readonly day = signal('');
  protected readonly note = signal('');
  protected readonly amountError = signal<string | null>(null);
  protected readonly busy = signal(false);
  /** Why the last record or correction failed, beside its own control (REQ-BOOKS-ST-5). */
  protected readonly failed = signal<string | null>(null);
  protected readonly reverseFailed = signal<string | null>(null);
  protected readonly today = isoDay();

  protected readonly columns: TableColumn<CashFlowView>[] = [
    {
      key: 'flow_date',
      label: msg('Date'),
      format: 'date',
      mobile: 'title',
      priority: 1,
      hoist: 'never',
    },
    {
      key: 'amount',
      label: msg('Amount'),
      format: 'signedMoney',
      tone: true,
      mobile: 'figure',
      priority: 1,
      hoist: 'never',
      value: signedAmount,
      currency: (f) => f.currency,
    },
    {
      // What was paid in another currency, and the rate used (REQ-BOOKS-CF-8).
      key: 'original_amount',
      label: msg('Paid'),
      priority: 3,
      value: paidText,
    },
    {
      key: 'kind',
      label: msg('Kind'),
      facet: true,
      value: (f) => (f.kind === 'deposit' ? t('Deposit') : t('Withdrawal')),
    },
    {
      key: 'source',
      label: msg('From'),
      value: (f) =>
        f.source === 'broker'
          ? t('Broker sync')
          : f.source === 'plan'
            ? t('Your regular plan')
            : t('Recorded here'),
    },
    {
      key: 'correct',
      label: msg('Correction'),
      sortable: false,
      hoist: 'never',
      value: (f) => this.correctionText(f) || (this.canReverse(f) ? t('Correct') : ''),
    },
    // A note can run long: it sits in the row detail.
    {
      key: 'note',
      label: msg('Note'),
      priority: 3,
      group: msg('Note'),
      value: (f) => privateText(f.note ?? ''),
    },
  ];
  protected readonly flowKey = (f: CashFlowView) =>
    f.id != null ? `r${f.id}` : `b${f.flow_date}${f.kind}${f.amount}`;

  /** A recorded flow (typed or made by a plan) not corrected yet; a broker's come from the sync. */
  protected readonly canReverse = (f: CashFlowView) =>
    f.id != null &&
    f.source !== 'broker' &&
    f.reverses_id == null &&
    f.reversed_by == null &&
    !this.isBroker() &&
    this.canManage();
  protected readonly correctionText = (f: CashFlowView) =>
    f.reversed_by != null
      ? t('Corrected')
      : f.reverses_id != null
        ? t('Takes back the entry of {day}', { day: this.reversedDay(f.reverses_id) })
        : '';
  private reversedDay(id: number): string {
    const first = this.newestFirst().find((x) => x.id === id);
    return first ? formatDate(first.flow_date) : '–';
  }
  protected readonly reverseLabel = (f: CashFlowView) =>
    t('Correct the entry of {amount} on {day}', {
      amount: formatMoney(f.amount, { currency: this.currency() }),
      day: formatDate(f.flow_date),
    });

  /** Take back a flow recorded by mistake with a linked entry (REQ-BOOKS-CF-7). */
  protected async reverse(f: CashFlowView): Promise<void> {
    const p = this.portfolio();
    if (!p || f.id == null || this.busy()) return;
    const money = formatMoney(f.amount, { currency: this.currency() });
    const ok = await this.confirm.confirm({
      title:
        f.kind === 'deposit'
          ? t('Take back the deposit of {amount}?', { amount: money })
          : t('Take back the withdrawal of {amount}?', { amount: money }),
      message: t(
        'A linked entry dated today undoes it. The first entry stays in the list, and this cannot be undone.',
      ),
      confirmLabel: t('Record the correction'),
      ticket: {
        kind: t('Correction'),
        live: this.ctx.live(),
        lines: [
          { label: t('Portfolio'), value: p.name },
          { label: t('Amount'), value: money },
          { label: t('Recorded for'), value: formatDate(f.flow_date) },
        ],
      },
    });
    if (!ok) return;
    this.reverseFailed.set(null);
    this.busy.set(true);
    try {
      await this.api.reverse(p.id, f.id, null);
      this.toasts.success(t('Corrected the entry of {amount}.', { amount: money }));
      this.flows.reload();
      this.insights.reload();
    } catch (err) {
      this.reverseFailed.set(errorMessage(err));
    } finally {
      this.busy.set(false);
    }
  }

  protected async record(): Promise<void> {
    const p = this.portfolio();
    if (!p || this.busy()) return;
    const amount = Number(String(this.amount()).trim());
    if (!String(this.amount()).trim() || !Number.isFinite(amount) || amount <= 0) {
      this.amountError.set(t('Enter an amount above 0.'));
      return;
    }
    const kind = this.kind();
    const cash = this.cash();
    const foreign = this.foreign();
    if (kind === 'withdrawal' && !foreign && cash != null && amount > cash + 1e-9) {
      this.amountError.set(
        t('You can withdraw at most {amount}, the cash in it.', { amount: this.cashText() ?? '' }),
      );
      return;
    }
    this.amountError.set(null);
    const currency = this.paidIn();
    const money = formatMoney(amount, { currency });
    const day = this.day() || this.today;
    let converted: { label: string; value: string }[] = [];
    if (foreign) {
      const rate = await this.rate(currency, day);
      if (rate == null) {
        this.amountError.set(
          t('No exchange rate from {from} to {to} is stored for that day. Record it in {to}.', {
            from: currency,
            to: this.currency(),
          }),
        );
        return;
      }
      converted = [
        { label: t('Exchange rate'), value: rateText(rate) },
        {
          label: t('In {currency}', { currency: this.currency() }),
          value: formatMoney(amount * rate, { currency: this.currency() }),
        },
      ];
    }
    const ok = await this.confirm.confirm({
      title:
        kind === 'deposit'
          ? t('Record a deposit of {amount}?', { amount: money })
          : t('Record a withdrawal of {amount}?', { amount: money }),
      message:
        kind === 'deposit'
          ? t('The cash of this paper portfolio goes up by this amount.')
          : t('The cash of this paper portfolio goes down by this amount.'),
      confirmLabel: kind === 'deposit' ? t('Record deposit') : t('Record withdrawal'),
      ticket: {
        kind: kind === 'deposit' ? t('Deposit') : t('Withdrawal'),
        live: this.ctx.live(),
        lines: [
          { label: t('Portfolio'), value: p.name },
          { label: t('Amount'), value: money },
          ...converted,
          { label: t('Date'), value: formatDate(day) },
        ],
      },
    });
    if (!ok) return;
    this.failed.set(null);
    this.busy.set(true);
    try {
      await this.api.record(p.id, {
        kind,
        amount,
        ...(foreign ? { currency } : {}),
        flow_date: this.day() || null,
        note: this.note().trim() || null,
      });
      this.toasts.success(
        kind === 'deposit'
          ? t('Recorded the deposit of {amount}.', { amount: money })
          : t('Recorded the withdrawal of {amount}.', { amount: money }),
      );
      this.amount.set('');
      this.note.set('');
      this.day.set('');
      this.flows.reload();
      this.insights.reload();
    } catch (err) {
      this.failed.set(errorMessage(err));
    } finally {
      this.busy.set(false);
    }
  }

  /** The rate the server will use, or null when none is stored. */
  private async rate(from: string, day: string): Promise<number | null> {
    try {
      return (await this.tax.fxRate(from, this.currency(), day)).rate;
    } catch {
      return null;
    }
  }
}
