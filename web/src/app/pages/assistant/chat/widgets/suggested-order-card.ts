import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { SuggestedOrder, SuggestedOrderStatus } from '../../../../api/assistant-events';
import {
  formatMoney,
  formatNumber,
  formatPercent,
  formatQuantity,
  personZone,
  wordsLocale,
} from '../../../../core/format/format';
import { BusyButton } from '../../../../shared/ui/busy-button';
import { ModeStamp } from '../../../../shared/ui/mode-stamp';
import { SideTag } from '../../../../shared/ui/side-tag';
import { COPY } from '../copy';
import { dayMonth, shortTime } from '../message-time';
import { TranslatePipe } from '../../../../core/i18n/translate.pipe';
import { msg, t } from '../../../../core/i18n/translate';

const LIVE_STATES: readonly SuggestedOrderStatus[] = ['pending', 'needs_recheck'];

export const STATUS_TEXT: Record<SuggestedOrderStatus, string> = {
  pending: msg('Waiting for review'),
  needs_recheck: msg('Needs a price re-check'),
  approved: msg('Approved'),
  rejected: msg('Rejected'),
  expired: msg('Expired'),
  withdrawn: msg('Withdrawn'),
  voided: msg('Voided'),
  submitted: msg('Submitted to the broker'),
  working: msg('Working at the broker'),
  filled: msg('Filled'),
  cancelled: msg('Cancelled'),
} as Record<SuggestedOrderStatus, string>;

const VOID_REASON: Record<string, string> = {
  split: msg('a stock split'),
  ex_dividend: msg('an ex-dividend date'),
  ticker_change: msg('a ticker change'),
};

/** "PAPER buy 10 AAPL.US", the card's accessible name, stamp first (CHAT-A11Y-16). */
export function orderName(o: SuggestedOrder): string {
  const side = o.side === 'sell' ? msg('sell') : msg('buy');
  return COPY['C-ORD-1'](t(o.stamp), t(side), formatQuantity(o.quantity), o.ticker);
}

/** The approvals deep link for one draft (CHAT-GENUI-1). */
export function approvalsLink(o: SuggestedOrder): { path: string; query: Record<string, string> } {
  return { path: '/approvals', query: { draft: o.draftId } };
}

/**
 * A suggested order as a ticket (CHAT-GENUI-1, 7, 8, 9, 18, 24, CHAT-A11Y-16).
 * No Approve here: the only primary action is Review in Approvals, and
 * Discard has the same size and weight. The stamp is text, PAPER dashed or
 * LIVE solid brass; only a LIVE card gets the brass frame. Expiry is a static
 * clock time, never a countdown.
 */
@Component({
  selector: 'app-suggested-order-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, TranslatePipe, RouterLink, ModeStamp, SideTag],
  template: `
    @let o = order();
    <article
      class="ticket"
      [class.live]="o.stamp === 'LIVE'"
      [attr.aria-label]="name()"
      [attr.data-status]="o.status"
      tabindex="-1"
      data-card
    >
      <header class="head">
        <app-mode-stamp [live]="o.stamp === 'LIVE'" />
        <span class="title">{{ head }}</span>
        <span class="status">{{ statusText() }}</span>
      </header>
      <p class="instrument">
        <app-side-tag [side]="o.side" [even]="true" />
        <span class="qty num">{{ qty() }}</span>
        <span class="ticker num">{{ o.ticker }}</span>
        @if (o.instrumentName) {
          <span class="iname">{{ o.instrumentName }}</span>
        }
      </p>
      <dl class="lines">
        <div class="line">
          <dt>{{ 'Order' | t }}</dt>
          <dd class="num">
            {{
              o.orderType === 'limit'
                ? ('Limit {price}' | t: { price: price(o.limit) })
                : ('Market' | t)
            }}
          </dd>
        </div>
        <div class="line">
          <dt>{{ 'Last close' | t }}</dt>
          <dd class="num">
            {{ price(o.lastClose) }}{{ distance() }}
            <span class="age">{{ 'as of {time}' | t: { time: quoteAge() } }}</span>
          </dd>
        </div>
        <div class="line">
          <dt>{{ 'Value' | t }}</dt>
          <dd class="num">{{ notional() }}</dd>
        </div>
        <div class="line">
          <dt>{{ 'Limits' | t }}</dt>
          <dd class="num">{{ caps() }}</dd>
        </div>
        <div class="line">
          <dt>{{ 'Portfolio' | t }}</dt>
          <dd>{{ o.portfolioName }}</dd>
        </div>
        <div class="line">
          <dt>{{ 'Risk checks' | t }}</dt>
          <dd>{{ risk() }}</dd>
        </div>
      </dl>
      @for (c of failedChecks(); track c.name) {
        <p class="warn failed">
          <span class="mark" aria-hidden="true">✕</span>
          <span data-failed-check>{{ c.reason || c.name }}</span>
        </p>
      }
      @if (o.risk.largeOrder && actionable()) {
        <p class="note" data-large-order>
          {{ 'This is a large order. You type its amount when you approve it.' | t }}
        </p>
      }
      @if (o.sources.length) {
        <p class="note sources">
          {{ 'From' | t }}
          @for (id of o.sources; track id) {
            <button type="button" class="ghost src" (click)="source.emit(id)">
              {{ 'step {n}' | t: { n: $index + 1 } }}
            </button>
          }
        </p>
      }
      @if (o.firstExecution; as f) {
        <p class="note">{{ firstExec() }}</p>
      }
      @if (o.haltStatus !== 'none') {
        <p
          [class.warn]="o.haltStatus === 'halted'"
          [class.note]="o.haltStatus !== 'halted'"
          data-halt
        >
          {{ o.haltStatus === 'halted' ? halted : haltUnknown }}
        </p>
      }
      @if (o.sessionWarning) {
        <p class="note">{{ spreads }}</p>
      }
      @if (o.waitingForTradingRun) {
        <p class="note">{{ waitingRun }}</p>
      }
      @if (o.status === 'voided') {
        <p class="warn">{{ voided() }}</p>
      }
      @if (o.replacedByVersion) {
        <p class="note">{{ replaced() }}</p>
      }
      <p class="expiry num">{{ expiry() }}</p>
      @if (o.replacedBy) {
        <p class="note" data-replaced>{{ replacedNote }}</p>
      } @else if (stale()) {
        <p class="note">{{ o.status === 'needs_recheck' ? movedNote : expiredNote }}</p>
        <div class="actions">
          <button
            type="button"
            class="btn"
            [class.span]="o.status !== 'needs_recheck'"
            [appBusy]="busy()"
            (click)="recheck.emit(o.draftId)"
            data-recheck
          >
            {{ recheckWord }}
          </button>
          @if (o.status === 'needs_recheck') {
            <button type="button" class="btn" [appBusy]="busy()" (click)="discard.emit(o.draftId)">
              {{ discardWord }}
            </button>
          }
        </div>
      } @else if (actionable()) {
        <div class="actions">
          <a class="btn" [routerLink]="link().path" [queryParams]="link().query">{{ review }}</a>
          <button type="button" class="btn" [appBusy]="busy()" (click)="discard.emit(o.draftId)">
            {{ discardWord }}
          </button>
        </div>
      } @else {
        <a class="ghost" [routerLink]="link().path" [queryParams]="link().query">{{
          'Open in Approvals' | t
        }}</a>
      }
    </article>
  `,
  styles: `
    :host {
      display: block;
      margin: var(--space-3) 0;
      max-width: 34rem;
    }
    .ticket {
      padding: var(--space-4);
      border: 1px dashed var(--rule-control);
      border-radius: var(--r-sheet);
      background: var(--sunk);
      min-width: 0;
      /* The global .ticket is a grid: one column that may shrink, so long
         lines wrap inside the card on a phone instead of running past it. */
      grid-template-columns: minmax(0, 1fr);
    }
    .ticket.live {
      border: 2px solid var(--brass-fill);
    }
    .ticket:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    .head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
      padding-bottom: var(--space-2);
      border-bottom: 1px dashed var(--rule-control);
    }
    .title {
      font-weight: var(--weight-title);
    }
    .status {
      margin-left: auto;
      color: var(--ink-2);
      font-size: var(--text-xs);
    }
    .instrument {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: var(--space-2);
      margin: var(--space-3) 0 var(--space-2);
      font-size: var(--text-title);
    }
    .iname {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .num {
      font-family: var(--font-mono);
      font-variant-numeric: tabular-nums;
    }
    .lines {
      margin: 0;
    }
    .line {
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      gap: var(--space-1) var(--space-3);
      padding: var(--space-1) 0;
      font-size: var(--text-sm);
    }
    dt {
      color: var(--ink-2);
    }
    dd {
      margin: 0;
      text-align: right;
      overflow-wrap: anywhere;
      /* Wraps on a phone, though .num keeps figures on one line elsewhere. */
      white-space: normal;
    }
    .age {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .note,
    .warn,
    .expiry {
      margin: var(--space-2) 0 0;
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    .note,
    .expiry {
      color: var(--ink-2);
    }
    .warn {
      color: var(--down);
      font-weight: var(--weight-label);
    }
    /* A mark and an edge as well as red, so forced colours keep a failed check (CHAT-A11Y-17). */
    .failed {
      display: flex;
      gap: var(--space-1);
      padding-left: var(--space-2);
      border-left: 3px solid var(--down);
    }
    .actions {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: var(--space-2);
      margin-top: var(--space-3);
    }
    .btn {
      display: inline-grid;
      place-items: center;
      min-height: var(--control-h, 36px);
      padding: 0 var(--space-3);
      border: 1px solid var(--rule);
      border-radius: var(--r-ctl);
      background: var(--raise);
      color: var(--ink);
      font: inherit;
      font-size: var(--text-sm);
      font-weight: var(--weight-label);
      text-align: center;
      text-decoration: none;
      cursor: pointer;
    }
    .btn:hover:not(:disabled) {
      border-color: var(--rule-control);
    }
    .btn.span {
      grid-column: 1 / -1;
    }
    .btn:disabled {
      opacity: 0.5;
      border-style: dashed;
    }
    .src {
      margin-top: 0;
    }
    .ghost {
      display: inline-flex;
      align-items: center;
      min-height: 32px;
      margin-top: var(--space-2);
      padding: 0 var(--space-2);
      border: 0;
      background: transparent;
      color: var(--accent);
      font: inherit;
      font-size: var(--text-sm);
      cursor: pointer;
    }
    .btn:focus-visible,
    .ghost:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    @media (pointer: coarse) {
      .btn,
      .ghost {
        min-height: var(--touch-min);
      }
    }
  `,
})
export class SuggestedOrderCard {
  readonly order = input.required<SuggestedOrder>();
  readonly now = input(0);
  readonly timeZone = input(personZone());
  readonly busy = input(false);
  readonly discard = output<string>();
  /** Show the tool step a figure came from (CHAT-GENUI-9). */
  readonly source = output<string>();
  /** Draft it again at a fresh quote (CHAT-GENUI-10). */
  readonly recheck = output<string>();

  protected readonly head = COPY['C-ORD-head'];
  protected readonly review = COPY['C-ORD-2-review'];
  protected readonly discardWord = COPY['C-ORD-2-discard'];
  protected readonly recheckWord = COPY['C-ORD-4-button'];
  protected readonly movedNote = t('The price moved since this suggestion.');
  protected readonly expiredNote = t('This suggestion expired. Re-check it for a fresh price.');
  protected readonly replacedNote = t('Checked again at a fresh price: see the new card below.');
  protected readonly halted = COPY['C-ORD-20-halted'];
  protected readonly haltUnknown = COPY['C-ORD-20-unknown'];
  protected readonly spreads = COPY['C-ORD-21'];
  protected readonly waitingRun = COPY['C-ORD-15'];

  protected readonly name = computed(() => orderName(this.order()));
  protected readonly link = computed(() => approvalsLink(this.order()));
  protected readonly qty = computed(() => formatNumber(this.order().quantity));
  protected readonly expired = computed(
    () =>
      this.order().status === 'expired' || (this.now() > 0 && this.now() > this.order().expiresAt),
  );
  protected readonly actionable = computed(
    () => LIVE_STATES.includes(this.order().status) && !this.expired(),
  );
  /** Past its expiry or its price band: the primary action is Re-check price (CHAT-GENUI-10). */
  protected readonly stale = computed(() => {
    const s = this.order().status;
    return s === 'needs_recheck' || (this.expired() && (s === 'pending' || s === 'expired'));
  });
  protected readonly statusText = computed(() =>
    t(
      this.expired()
        ? STATUS_TEXT.expired
        : (STATUS_TEXT[this.order().status] ?? this.order().status),
    ),
  );

  protected price(v: number | null): string {
    return formatMoney(v, { currency: this.order().instrumentCurrency });
  }
  protected readonly distance = computed(() => {
    const d = this.order().distancePct;
    return d === null
      ? ''
      : ` (${t('limit {pct}', { pct: formatPercent(d / 100, { signed: true }) })})`;
  });
  protected readonly quoteAge = computed(() =>
    dayMonth(this.order().quoteAsOf, this.timeZone(), wordsLocale(), true),
  );
  protected readonly notional = computed(() => {
    const o = this.order();
    const own = formatMoney(o.notional, { currency: o.instrumentCurrency });
    if (o.convertedNotional === null || o.baseCurrency === o.instrumentCurrency) return own;
    return `${own} (${formatMoney(o.convertedNotional, { currency: o.baseCurrency })}${o.fxRateDate ? `, FX ${o.fxRateDate}` : ''})`;
  });
  protected readonly caps = computed(() => {
    const o = this.order();
    return t('max {max} per order, {left} left today', {
      max: formatMoney(o.maxOrderNotional, { currency: o.capCurrency }),
      left: formatMoney(o.remainingDayNotional, { currency: o.capCurrency }),
    });
  });
  protected readonly failedChecks = computed(() => this.order().risk.checks.filter((c) => !c.ok));
  protected readonly risk = computed(() => {
    const r = this.order().risk;
    if (r.passed) return t('Passed ({n})', { n: r.checks.length });
    const failed = r.checks.filter((c) => !c.ok);
    return t('Failed: {reason}', { reason: failed.map((c) => c.reason || c.name).join(', ') });
  });
  protected readonly firstExec = computed(() => {
    const f = this.order().firstExecution;
    if (!f) return '';
    const [date, time] = f.exchangeTime.split(/[T ]/);
    return COPY['C-ORD-3'](
      date ?? f.exchangeTime,
      (time ?? '').slice(0, 5),
      f.localTime,
      f.extendedHours,
    );
  });
  protected readonly voided = computed(() =>
    COPY['C-ORD-14'](t(VOID_REASON[this.order().voidReason ?? ''] ?? msg('a corporate action'))),
  );
  protected readonly replaced = computed(() =>
    COPY['C-ORD-12'](this.order().replacedByVersion ?? 0),
  );
  protected readonly expiry = computed(() => {
    const o = this.order();
    const hhmm = shortTime(o.expiresAt, this.timeZone());
    if (this.expired()) return COPY['C-ORD-4'](hhmm);
    if (o.submitWindowOpensAt)
      return COPY['C-ORD-22'](
        dayMonth(o.submitWindowOpensAt, this.timeZone(), wordsLocale(), true),
        hhmm,
      );
    return COPY['C-ORD-17'](hhmm);
  });
}
