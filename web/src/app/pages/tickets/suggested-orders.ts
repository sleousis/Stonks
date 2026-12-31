import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
  viewChild,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { TickerName } from '../../shared/ticker/ticker-name';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import type { OrderDraftView } from '../../api/models';
import { OrderDraftsService } from '../../api/order-drafts.service';
import { SessionService } from '../../core/auth/session.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ConfirmService, type TicketLine } from '../../core/confirm/confirm.service';
import { LargeOrderService } from '../../core/confirm/large-order.service';
import {
  formatAgo,
  formatDateTime,
  formatMoney,
  formatPrice,
  formatQuantity,
  formatTime,
} from '../../core/format/format';
import { haltBlockedText } from '../../core/halts/halt-view';
import { ApiError, errorMessage } from '../../core/http/api-error';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { brokerClause } from '../../shared/broker-words';
import { BusyButton } from '../../shared/ui/busy-button';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { SideTag } from '../../shared/ui/side-tag';
import { StatusChangeDialog } from '../../shared/ui/status-change-dialog';
import { StatusPill, type PillTone } from '../../shared/ui/status-pill';
import { costsLine } from '../../shared/ui/order-costs';
import { refusalOf } from '../orders/order-refusal';
import { TaxPreviewPanel, type TaxQuestion } from '../orders/tax-preview';
import { plainValue } from '../../core/http/open-enum';

type DraftStatus = OrderDraftView['status'];

const STATUS: Record<DraftStatus, { label: string; tone: PillTone }> = {
  pending: { label: msg('Waiting for you'), tone: 'progress' },
  placed: { label: msg('Placed'), tone: 'positive' },
  rejected: { label: msg('Rejected'), tone: 'negative' },
  expired: { label: msg('Expired'), tone: 'neutral' },
  cancelled: { label: msg('Cancelled'), tone: 'neutral' },
  withdrawn: { label: msg('Withdrawn'), tone: 'neutral' },
  voided: { label: msg('Voided'), tone: 'neutral' },
  needs_recheck: { label: msg('Needs a price re-check'), tone: 'warn' },
};

const SOURCES: Record<OrderDraftView['source'], string> = {
  assistant: msg('the assistant'),
  console: msg('you, in the console'),
  mcp: msg('an agent tool'),
};

/** A suggested order's status in trader words, with its pill tone. */
export function draftStatus(status: DraftStatus): { label: string; tone: PillTone } {
  const known = STATUS[status];
  return known
    ? { ...known, label: t(known.label) }
    : { label: plainValue(status), tone: 'neutral' };
}

/** Who suggested the order, in lower case to sit inside a sentence. */
export function draftSource(source: OrderDraftView['source']): string {
  return SOURCES[source] ? t(SOURCES[source]) : source;
}

/**
 * The line under the order that names its real source (flow 2): "Suggested
 * by the assistant", "Suggested by an agent tool", or "Added by you" for an
 * order the person drafted in the console.
 */
export function draftSourceLine(source: OrderDraftView['source']): string {
  return source === 'console'
    ? t('Added by you')
    : t('Suggested by {source}', { source: draftSource(source) });
}

/**
 * Where an assistant suggestion came from (CHAT-GENUI-11, R2.2): the quoted
 * message and its time, the chat message to open, and whether the chat was
 * deleted. Optional fields on the draft view; older drafts have none.
 */
export interface DraftOrigin {
  quote: string | null;
  at: string | null;
  messageId: number | null;
  deleted: boolean;
}

export function draftOrigin(d: OrderDraftView): DraftOrigin {
  const x = d as OrderDraftView & {
    user_quote?: string | null;
    user_message_at?: string | null;
    message_id?: number | null;
    conversation_deleted?: boolean | null;
  };
  return {
    quote: x.user_quote?.trim() || null,
    at: x.user_message_at ?? null,
    messageId: x.message_id ?? null,
    deleted: !!x.conversation_deleted || (d.source === 'assistant' && !d.conversation_id),
  };
}

/** C-ORD-18 when the quote is known, else the plain source line. */
export function assistantSourceLine(d: OrderDraftView): string {
  const o = draftOrigin(d);
  if (d.source !== 'assistant' || !o.quote) return draftSourceLine(d.source);
  const quote = o.quote.length > 140 ? `${o.quote.slice(0, 139)}…` : o.quote;
  const at = o.at ?? d.created_at;
  return t('Suggested by the assistant from your message at {time}: "{quote}"', {
    time: formatTime(at),
    quote,
  });
}

/** The corporate actions that void a suggestion (CHAT-MKT-4), in words. */
const VOIDED_BY: Record<string, string> = {
  split: msg('a stock split'),
  ex_dividend: msg('an ex-dividend date'),
  ticker_change: msg('a ticker change'),
};

/**
 * The refusals special to a suggestion: the price moved since it was
 * suggested (C-ORD-13) or a corporate action voided it (C-ORD-14). Null for
 * anything else.
 */
export function draftRefusalText(err: unknown): { text: string; recheck: boolean } | null {
  if (!(err instanceof ApiError)) return null;
  if (err.code === 'price_moved') {
    const pct = Number(err.problem['moved_pct']);
    const n = Number.isFinite(pct) ? Math.abs(pct).toFixed(1) : null;
    return {
      text: n
        ? t('The price moved {pct}% since this was suggested.', { pct: n })
        : t('The price moved since this was suggested.'),
      recheck: true,
    };
  }
  if (err.code === 'draft_voided') {
    const raw = err.problem['voided_reason'];
    const why = typeof raw === 'string' ? t(VOIDED_BY[raw] ?? raw) : t('a corporate action');
    return { text: t('Voided: {why} since this was suggested.', { why }), recheck: false };
  }
  if (err.code === 'session_closed') {
    return {
      text: t('A market close passed since this was suggested. Check the price again.'),
      recheck: true,
    };
  }
  if (err.code === 'instrument_halted') {
    return {
      text: t('Trading in this instrument is halted. Approve it when trading resumes.'),
      recheck: false,
    };
  }
  if (err.code === 'tick_running') {
    return {
      text: t("Waiting for today's trading run to finish. Approve it when the run ends."),
      recheck: false,
    };
  }
  if (err.code === 'window_closed') {
    const at = err.problem['opens_at'];
    return {
      text:
        typeof at === 'string'
          ? t('The submit window opens {when}. The suggestion waits until then.', {
              when: formatDateTime(at),
            })
          : t('The submit window is closed. The suggestion waits until it opens.'),
      recheck: false,
    };
  }
  return null;
}

/**
 * Suggested orders (F9): orders the assistant or an agent tool proposed,
 * shown in the one Approvals inbox next to the strategy tickets. Nothing
 * trades until the person approves one here: approving asks for a fresh
 * code, shows the order ticket, then places it as a manual order through
 * every halt and risk rule. A refused order shows the reason on its card.
 * The page owns the list; `changed` asks it to read the list again.
 */
@Component({
  selector: 'app-suggested-orders',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    TickerName,
    TranslatePipe,
    RouterLink,
    SideTag,
    ModeStamp,
    StatusPill,
    StatusChangeDialog,
    TaxPreviewPanel,
  ],
  template: `
    <ul class="tickets">
      @for (d of drafts(); track d.id) {
        <li>
          <article class="ticket" [class.live]="d.live" [attr.aria-labelledby]="'draft-' + d.id">
            <p class="ticket-head">
              <app-side-tag [side]="d.side" />
              <span class="ticket-kind" [id]="'draft-' + d.id">
                <span class="verb">{{ d.side === 'buy' ? ('Buy' | t) : ('Sell' | t) }}</span>
                <span class="num">{{ num(d.quantity) }}</span>
                <strong class="ticker">{{ d.ticker }}</strong>
              </span>
              <app-mode-stamp [live]="d.live" />
            </p>
            <app-ticker-name class="instrument" [ticker]="d.ticker" />
            <p class="source">{{ sourceOf(d) }}</p>
            @if (d.source === 'assistant') {
              @if (originOf(d); as o) {
                @if (o.deleted) {
                  <p class="chat-link muted">{{ 'Conversation deleted' | t }}</p>
                } @else {
                  <a
                    class="chat-link"
                    [routerLink]="['/assistant', d.conversation_id]"
                    [queryParams]="o.messageId ? { m: o.messageId } : {}"
                    >{{ 'Open the chat' | t
                    }}<span class="visually-hidden"> {{ 'this order came from' | t }}</span></a
                  >
                }
              }
            }
            <dl class="ticket-lines">
              @for (line of lines(d); track line.label) {
                <div>
                  <dt>{{ line.label | t }}</dt>
                  <dd class="num">{{ line.value }}</dd>
                </div>
              }
            </dl>
            <p class="why">
              <span class="muted">{{ 'Why:' | t }}</span> {{ d.reason }}
            </p>
            @if (d.status === 'pending') {
              <app-tax-preview [question]="taxOf(d)" />
            }
            <p class="meta">
              <app-status-pill
                [status]="d.status"
                [label]="statusOf(d).label"
                [tone]="statusOf(d).tone"
              />
              <span class="muted">
                {{ ago(d.created_at) }}.
                @if (d.status === 'pending' && d.held_by_halt) {
                  {{ heldText(d) }}
                } @else if (d.status === 'pending') {
                  {{ 'Expires {when}.' | t: { when: when(d.expires_at) } }}
                } @else if (d.decision_note) {
                  {{ d.decision_note }}
                }
              </span>
            </p>
            @if (problems()[d.id]; as p) {
              <p class="failure callout" data-tone="loss" role="alert">
                {{ p }}
                @if (recheck()[d.id]) {
                  <button type="button" class="btn btn-compact" (click)="recheckPrice(d)">
                    {{ 'Re-check price' | t }}
                  </button>
                }
              </p>
            }
            @if (d.client_id) {
              <a class="btn btn-ghost" [routerLink]="['/orders', d.client_id]">{{
                'Open the order' | t
              }}</a>
            }
            @if (d.status === 'pending') {
              <div class="actions">
                <button
                  type="button"
                  class="btn"
                  [disabled]="!canReject()"
                  [appBusy]="busy() === d.id"
                  (click)="reject(d)"
                >
                  {{ 'Reject' | t
                  }}<span class="visually-hidden">
                    {{ 'the suggested order for {ticker}' | t: { ticker: d.ticker } }}</span
                  >
                </button>
                <button
                  type="button"
                  class="btn"
                  [disabled]="!canApprove() || !!d.held_by_halt"
                  [appBusy]="busy() === d.id"
                  (click)="approve(d)"
                >
                  {{ 'Approve' | t
                  }}<span class="visually-hidden">
                    {{ 'the suggested order for {ticker}' | t: { ticker: d.ticker } }}</span
                  >
                </button>
              </div>
            }
          </article>
        </li>
      }
    </ul>
    <app-status-change-dialog />
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
      min-width: 0;
    }
    .tickets {
      display: grid;
      grid-template-columns: minmax(0, 1fr);
      gap: var(--space-4);
      margin: 0;
      padding: 0;
      list-style: none;

      @include bp.phone {
        gap: var(--space-3);
      }

      @include bp.from-tablet {
        grid-template-columns: repeat(auto-fill, minmax(18rem, 1fr));
      }
    }
    .tickets > li {
      display: grid;
    }
    /* A column, so the Reject and Approve row sits at the foot of every
       ticket in a grid row. */
    .tickets .ticket {
      display: flex;
      flex-direction: column;
    }
    .ticket-kind {
      display: inline-flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: var(--space-1) var(--space-2);
      color: var(--ink);
      font-size: var(--text-md);
      min-width: 0;
      overflow-wrap: anywhere;
    }
    .source {
      color: var(--ink-2);
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    .chat-link {
      display: inline-flex;
      align-items: center;
      min-height: var(--touch-min);
      font-size: var(--text-sm);
    }
    .why {
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    .meta {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
      font-size: var(--text-sm);
    }
    .actions {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: var(--space-2);
      margin-top: auto;
      padding-top: var(--space-3);
      border-top: 1px dashed var(--rule-control);
    }
    .ticket > .btn-ghost {
      align-self: flex-start;
    }
    .actions .btn {
      min-height: var(--touch-min);
      justify-content: center;
    }
    .failure {
      overflow-wrap: anywhere;
    }
  `,
})
export class SuggestedOrders {
  private readonly api = inject(OrderDraftsService);
  private readonly ctx = inject(PortfolioContextService);

  /** Why Approve is off, in the words every blocked action uses (REQ-UX-STATE-4). */
  protected heldText(d: OrderDraftView): string {
    const name = this.ctx.options().find((p) => p.id === d.portfolio_id)?.name;
    const stopped = haltBlockedText({ halt: 'all' }, name ?? t('this portfolio'));
    return `${stopped} ${t('It comes back when you resume.')}`;
  }
  private readonly session = inject(SessionService);
  private readonly stepUp = inject(StepUpService);
  private readonly confirm = inject(ConfirmService);
  private readonly largeOrders = inject(LargeOrderService);
  private readonly toasts = inject(ToastService);
  private readonly dialog = viewChild.required(StatusChangeDialog);

  /** The suggested orders to show, newest first. */
  readonly drafts = input.required<readonly OrderDraftView[]>();
  /** An order was approved or rejected: read the list again. */
  readonly changed = output<void>();

  constructor() {
    // The rail says PAPER or LIVE from the portfolio list, so a stale one is read again.
    effect(() => this.ctx.checkStamps(this.drafts()));
  }

  protected readonly busy = signal<string | null>(null);
  /** The last failure per suggested order, shown on its card. */
  protected readonly problems = signal<Record<string, string>>({});
  protected readonly canApprove = computed(() => this.session.can('orders.approve'));
  protected readonly canReject = computed(() => this.session.can('portfolio.trade'));

  protected readonly num = formatQuantity;

  /** The tax preview of a draft, asked before you approve it (roadmap 23.5). */
  protected taxOf(d: OrderDraftView): TaxQuestion {
    return {
      ticker: d.ticker,
      side: d.side,
      quantity: d.quantity,
      price: d.limit_price,
      portfolioId: d.portfolio_id,
    };
  }
  protected readonly ago = (v: string) => capitalise(formatAgo(v));
  protected readonly when = (v: string) => formatDateTime(v);
  protected readonly statusOf = (d: OrderDraftView) => draftStatus(d.status);
  protected readonly sourceOf = (d: OrderDraftView) => assistantSourceLine(d);
  protected readonly originOf = (d: OrderDraftView) => draftOrigin(d);
  /** Drafts refused because the price moved: they offer Re-check price (C-ORD-13). */
  protected readonly recheck = signal<Record<string, boolean>>({});

  protected recheckPrice(d: OrderDraftView): void {
    this.setProblem(d.id, null);
    this.recheck.update((all) => ({ ...all, [d.id]: false }));
    this.changed.emit();
  }

  private portfolioName(d: OrderDraftView): string {
    return this.ctx.options().find((p) => p.id === d.portfolio_id)?.name ?? t('Your portfolio');
  }

  protected lines(d: OrderDraftView): TicketLine[] {
    const { currency } = d;
    return [
      { label: t('Portfolio'), value: this.portfolioName(d) },
      {
        label: t('Type'),
        value:
          d.order_type === 'limit'
            ? t('Limit at {price}', { price: formatPrice(d.limit_price, currency) })
            : t('Market'),
      },
      { label: t('Last close'), value: formatPrice(d.reference_price, currency) },
      { label: t('About'), value: formatMoney(d.notional, { currency }) },
      costsLine(d.estimated_costs?.total ?? null, currency, d.estimated_costs?.taxes),
    ];
  }

  private setProblem(id: string, text: string | null): void {
    this.problems.update((all) => {
      const next = { ...all };
      if (text) next[id] = text;
      else delete next[id];
      return next;
    });
  }

  protected async approve(d: OrderDraftView): Promise<void> {
    // The server's own stamp, which says real money when it cannot tell. The
    // portfolio list may be from before a stage change, or not loaded.
    const live = d.live;
    const ok = await this.stepUp.ensure(t('Approve the order for {ticker}.', { ticker: d.ticker }));
    if (!ok) return;
    const confirmed = await this.confirm.confirm({
      title:
        d.side === 'buy'
          ? t('Buy {quantity} {ticker}?', {
              quantity: formatQuantity(d.quantity),
              ticker: d.ticker,
            })
          : t('Sell {quantity} {ticker}?', {
              quantity: formatQuantity(d.quantity),
              ticker: d.ticker,
            }),
      message: live
        ? t('Approving places this order at your broker with real money, through every check.')
        : t(
            'Approving places this order in your paper portfolio, through every check. No real money moves.',
          ),
      confirmLabel: t('Approve and place'),
      tone: live ? 'danger' : 'default',
      typedConfirmation: live ? d.ticker : undefined,
      ticket: {
        side: d.side,
        live,
        lines: [{ label: t('Quantity'), value: formatQuantity(d.quantity) }, ...this.lines(d)],
      },
    });
    if (!confirmed) return;
    this.busy.set(d.id);
    this.setProblem(d.id, null);
    try {
      const approved = await this.largeOrders.send((confirmAmount) =>
        this.api.approve(d.id, confirmAmount),
      );
      if (!approved) return; // stopped at the large order: the suggestion keeps waiting
      const { order } = approved;
      if (order.status === 'rejected') {
        // Approved, but the order did not trade (cash, a broker rejection).
        this.setProblem(
          d.id,
          t('Not placed: {reason}.', {
            reason: brokerClause(order.reason) ?? t('the order was rejected'),
          }),
        );
        return;
      }
      this.toasts.success(
        order.status === 'filled'
          ? t('Placed and filled: {side} {quantity} {ticker}.', {
              side: order.side,
              quantity: formatQuantity(order.quantity),
              ticker: order.ticker,
            })
          : t('Placed the order for {quantity} {ticker}.', {
              quantity: formatQuantity(order.quantity),
              ticker: order.ticker,
            }),
      );
    } catch (err) {
      const special = draftRefusalText(err);
      const refused = refusalOf(err);
      if (special) {
        this.setProblem(d.id, special.text);
        this.recheck.update((all) => ({ ...all, [d.id]: special.recheck }));
      } else if (refused) {
        this.setProblem(d.id, `${t('Not placed:')} ${refused.message}`);
      } else if (!(err instanceof ApiError && err.code === 'step_up_required')) {
        this.setProblem(d.id, errorMessage(err));
      }
    } finally {
      this.busy.set(null);
      this.changed.emit();
    }
  }

  protected async reject(d: OrderDraftView): Promise<void> {
    const body = await this.dialog().open({
      title: t('Reject the suggested order for {ticker}?', { ticker: d.ticker }),
      message: t('Nothing is placed. The assistant sees that you said no.'),
      confirmLabel: t('Reject'),
      tone: d.live ? 'danger' : 'default',
      minReason: 0,
      reasonHint: t('Optional. Kept with the suggested order.'),
    });
    if (!body) return;
    this.busy.set(d.id);
    try {
      await this.api.reject(d.id, body.reason || undefined);
      this.toasts.success(t('Rejected the suggested order for {ticker}.', { ticker: d.ticker }));
      this.changed.emit();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(null);
    }
  }
}

function capitalise(text: string): string {
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : text;
}
