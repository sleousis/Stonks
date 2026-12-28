import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
  signal,
} from '@angular/core';

import type { PlanDateView, PlanBuyLineView, PlanView } from '../../api/models';
import { type PlanAction, PlansService } from '../../api/plans.service';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatDate, formatMoney, formatPercent, formatPrice } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PageHeader } from '../../shared/ui/page-header';
import { PermissionNote } from '../../shared/ui/permission-note';
import { Segmented, type SegmentOption } from '../../shared/ui/segmented';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import {
  CADENCE_WORDS,
  STATE_WORDS,
  amountLine,
  moneyLine,
  planTitle,
  reasonText,
  targetLine,
} from './plan-text';

type Cadence = 'weekly' | 'monthly' | 'quarterly';

/** A line being marked: which mark, and what the person typed. */
interface Marking {
  date: string;
  ticker: string;
  mark: 'done' | 'changed';
  shares: string;
  price: string;
  fee: string;
}

/**
 * One plan: when the next date is, what it will buy, what it costs, what is
 * carried over and whether the money is paper or real (REQ-LEAD-EASE-2).
 * Pause, resume, skip the next date, change or end it in a tap or two
 * (REQ-LEAD-PLAN-7), and mark each line of a list done, changed or skipped
 * (REQ-LEAD-MSG-1, -2).
 */
@Component({
  selector: 'app-plan-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    GuardedSection,
    PageHeader,
    PermissionNote,
    ModeStamp,
    Segmented,
    LoadingState,
    ErrorState,
    TranslatePipe,
  ],
  template: `
    @if (plan.error(); as err) {
      <app-page-header
        [title]="'Plan' | t"
        [description]="'A set amount into one of your portfolios on a schedule.' | t"
        backPath="/plans"
        [backLabel]="'Your plans' | t"
      />
      <app-error-state
        [title]="'Could not load the plan' | t"
        [error]="err"
        (retry)="plan.reload()"
      />
    } @else if (!plan.hasValue()) {
      <app-page-header
        [title]="'Plan' | t"
        [description]="'A set amount into one of your portfolios on a schedule.' | t"
        backPath="/plans"
        [backLabel]="'Your plans' | t"
      />
      <app-loading-state [label]="'Loading the plan' | t" [rows]="4" />
    } @else {
      @let p = plan.value();
      <app-page-header
        [title]="title(p)"
        [description]="amount(p) + '. ' + target(p) + '.'"
        backPath="/plans"
        [backLabel]="'Your plans' | t"
      />

      <section *appSection class="page-section next" aria-labelledby="next-title">
        <header class="section-head">
          <h2 id="next-title">{{ 'Next date' | t }}</h2>
          <app-mode-stamp [live]="p.money === 'real'" />
        </header>
        <div class="section-body">
          <p class="money">{{ money(p) }}</p>
          @if (p.status !== 'active') {
            <p class="state">
              {{
                p.status === 'paused'
                  ? ('This plan is paused. Nothing is bought until you resume it.' | t)
                  : ('This plan has ended.' | t)
              }}
            </p>
          }
          @if (p.next; as n) {
            <dl class="facts">
              <div>
                <dt>{{ 'When' | t }}</dt>
                <dd class="num">
                  {{ date(n.due_date) }}
                  @if (n.trade_date !== n.due_date) {
                    <span class="muted">{{
                      t('worked on {date}, the next open day', { date: date(n.trade_date) })
                    }}</span>
                  }
                  @if (n.skipped) {
                    <span class="muted">{{ 'You skipped this date.' | t }}</span>
                  }
                </dd>
              </div>
              <div>
                <dt>{{ 'What it costs' | t }}</dt>
                <dd class="num">
                  {{ cash(n.amount, p) }}
                  @if (n.estimated_fees !== null && n.estimated_fees !== undefined) {
                    <span class="muted">{{
                      t('plus about {fees} in fees ({share} of the amount)', {
                        fees: cash(n.estimated_fees, p),
                        share: pct(n.fee_share),
                      })
                    }}</span>
                  }
                  @if (n.fee_warning) {
                    <span class="warn" role="note">{{
                      'Fees are above 1% of the amount. Fewer tickers or a larger amount would cost less.'
                        | t
                    }}</span>
                  }
                </dd>
              </div>
              <div>
                <dt>{{ 'Carried over' | t }}</dt>
                <dd class="num">
                  {{ cash(n.carried, p) }}
                  <span class="muted">{{
                    'Money earlier dates did not spend. It is added to this date.' | t
                  }}</span>
                </dd>
              </div>
            </dl>
            @if (n.lines?.length) {
              <h3 class="sub">{{ 'What it will buy' | t }}</h3>
              <table class="lines">
                <caption class="visually-hidden">
                  {{
                    'What the next date will buy' | t
                  }}
                </caption>
                <thead>
                  <tr>
                    <th scope="col">{{ 'Ticker' | t }}</th>
                    <th scope="col" class="num">{{ 'Quantity' | t }}</th>
                    <th scope="col" class="num">{{ 'Price' | t }}</th>
                  </tr>
                </thead>
                <tbody>
                  @for (line of n.lines ?? []; track line.ticker) {
                    <tr>
                      <th scope="row">{{ line.ticker }}</th>
                      <td class="num">
                        @if (line.shares > 0) {
                          {{ shares(line.shares) }}
                        } @else {
                          <span class="muted words">{{ reason(line.reason) }}</span>
                        }
                      </td>
                      <td class="num">
                        {{ price(line.price, p) }}
                        @if (line.price_date) {
                          <span class="muted">{{
                            t('on {date}', { date: date(line.price_date) })
                          }}</span>
                        }
                      </td>
                    </tr>
                  }
                </tbody>
              </table>
              <p class="hint">
                {{ 'Worked out with the last prices. The real list is made on the date.' | t }}
              </p>
            }
          }
        </div>
      </section>

      @if (p.status !== 'ended') {
        <section *appSection class="page-section" aria-labelledby="actions-title">
          <header class="section-head">
            <h2 id="actions-title">{{ 'Change the plan' | t }}</h2>
          </header>
          <div class="section-body">
            <div class="actions">
              @if (p.status === 'active') {
                <button
                  type="button"
                  class="btn"
                  [disabled]="busy() || !canManage()"
                  (click)="act(p, 'pause')"
                >
                  {{ 'Pause' | t }}
                </button>
                <button
                  type="button"
                  class="btn"
                  [disabled]="busy() || !canManage() || !p.next || p.next.skipped"
                  (click)="act(p, 'skip')"
                >
                  {{ 'Skip the next date' | t }}
                </button>
              } @else {
                <button
                  type="button"
                  class="btn btn-primary"
                  [disabled]="busy() || !canManage()"
                  (click)="act(p, 'resume')"
                >
                  {{ 'Resume' | t }}
                </button>
              }
              <button
                type="button"
                class="btn"
                [disabled]="busy() || !canManage()"
                (click)="startChange(p)"
              >
                {{ 'Change amount or timing' | t }}
              </button>
              <button
                type="button"
                class="btn btn-danger"
                [disabled]="busy() || !canManage()"
                (click)="act(p, 'end')"
              >
                {{ 'End' | t }}
              </button>
              <app-permission-note permission="portfolio.manage" />
            </div>
            @if (changing()) {
              <form class="change" novalidate (submit)="$event.preventDefault(); saveChange(p)">
                <div class="field">
                  <label for="plan-change-amount">{{
                    t('Amount each time, in {currency}', { currency: p.terms.currency })
                  }}</label>
                  <input
                    id="plan-change-amount"
                    class="input num"
                    type="number"
                    inputmode="decimal"
                    min="0"
                    step="any"
                    [value]="newAmount()"
                    (input)="newAmount.set($any($event.target).value)"
                  />
                </div>
                <app-segmented
                  [label]="'How often' | t"
                  [options]="cadences"
                  [(value)]="newCadence"
                />
                <p class="hint">
                  {{
                    'The change starts with the next date. Dates already worked keep what they were.'
                      | t
                  }}
                </p>
                <div class="actions">
                  <button type="button" class="btn" (click)="changing.set(false)">
                    {{ 'Cancel' | t }}
                  </button>
                  <button type="submit" class="btn btn-primary" [disabled]="busy()">
                    {{ 'Save the change' | t }}
                  </button>
                </div>
              </form>
            }
          </div>
        </section>
      }

      <section *appSection class="page-section" aria-labelledby="dates-title">
        <header class="section-head">
          <h2 id="dates-title">{{ 'Dates so far' | t }}</h2>
        </header>
        <div class="section-body">
          @if (dates.error(); as err) {
            <app-error-state
              [title]="'Could not load the dates' | t"
              [error]="err"
              (retry)="dates.reload()"
            />
          } @else if (!dates.hasValue()) {
            <app-loading-state [label]="'Loading the dates' | t" [rows]="2" />
          } @else if (dates.value().length === 0) {
            <p class="muted">{{ 'No date has come yet.' | t }}</p>
          } @else {
            <ol class="dates" role="list">
              @for (d of dates.value(); track d.due_date) {
                <li class="date" [attr.data-state]="d.state">
                  <div class="date-head">
                    <span class="num date-day">{{ date(d.due_date) }}</span>
                    <span class="date-state">{{ stateWord(d) }}</span>
                    @if (d.late_days) {
                      <span class="muted">{{ late(d.late_days ?? 0) }}</span>
                    }
                  </div>
                  @if (d.reason) {
                    <p class="reason">{{ reason(d.reason) }}</p>
                  }
                  @if (d.state === 'missed' && p.status !== 'ended') {
                    <button
                      type="button"
                      class="btn"
                      [disabled]="busy() || !canManage()"
                      (click)="catchUp(p, d)"
                    >
                      {{ 'Buy this date after all' | t }}
                    </button>
                  }
                  @if (d.lines?.length) {
                    <ul class="date-lines" role="list">
                      @for (line of d.lines ?? []; track line.ticker) {
                        <li class="line">
                          <span class="line-ticker">{{ line.ticker }}</span>
                          <span class="num">{{ lineText(line, p) }}</span>
                          @if (line.entered_by_you) {
                            <span class="entered">{{ 'Entered by you' | t }}</span>
                          }
                          @if (line.status === 'open' && p.money === 'real') {
                            <span class="line-actions">
                              <button
                                type="button"
                                class="btn btn-compact"
                                [disabled]="busy() || !canManage()"
                                (click)="startMark(d, line, 'done')"
                              >
                                {{ 'Done' | t }}
                              </button>
                              <button
                                type="button"
                                class="btn btn-compact"
                                [disabled]="busy() || !canManage()"
                                (click)="startMark(d, line, 'changed')"
                              >
                                {{ 'Changed' | t }}
                              </button>
                              <button
                                type="button"
                                class="btn btn-compact"
                                [disabled]="busy() || !canManage()"
                                (click)="skipLine(p, d, line)"
                              >
                                {{ 'Skipped' | t }}
                              </button>
                            </span>
                          }
                          @if (marking(); as m) {
                            @if (m.date === d.due_date && m.ticker === line.ticker) {
                              <form
                                class="mark"
                                novalidate
                                (submit)="$event.preventDefault(); saveMark(p)"
                              >
                                @if (m.mark === 'changed') {
                                  <div class="field">
                                    <label [for]="'mark-shares-' + line.ticker">{{
                                      'Shares you bought' | t
                                    }}</label>
                                    <input
                                      [id]="'mark-shares-' + line.ticker"
                                      class="input num"
                                      type="number"
                                      inputmode="decimal"
                                      min="0"
                                      step="any"
                                      [value]="m.shares"
                                      (input)="patchMark('shares', $any($event.target).value)"
                                    />
                                  </div>
                                }
                                <div class="field">
                                  <label [for]="'mark-price-' + line.ticker">{{
                                    'Price you paid' | t
                                  }}</label>
                                  <input
                                    [id]="'mark-price-' + line.ticker"
                                    class="input num"
                                    type="number"
                                    inputmode="decimal"
                                    min="0"
                                    step="any"
                                    [value]="m.price"
                                    (input)="patchMark('price', $any($event.target).value)"
                                  />
                                </div>
                                <div class="field">
                                  <label [for]="'mark-fee-' + line.ticker"
                                    >{{ 'Fee' | t }}
                                    <span class="muted">{{ '(optional)' | t }}</span></label
                                  >
                                  <input
                                    [id]="'mark-fee-' + line.ticker"
                                    class="input num"
                                    type="number"
                                    inputmode="decimal"
                                    min="0"
                                    step="any"
                                    [value]="m.fee"
                                    (input)="patchMark('fee', $any($event.target).value)"
                                  />
                                </div>
                                @if (markError(); as e) {
                                  <span class="hint error">{{ e }}</span>
                                }
                                <div class="actions">
                                  <button type="button" class="btn" (click)="marking.set(null)">
                                    {{ 'Cancel' | t }}
                                  </button>
                                  <button type="submit" class="btn btn-primary" [disabled]="busy()">
                                    {{ 'Save' | t }}
                                  </button>
                                </div>
                              </form>
                            }
                          }
                        </li>
                      }
                    </ul>
                  }
                  @if (d.carried_out !== null && d.carried_out !== undefined) {
                    <p class="hint num">
                      {{
                        t('Carried to the next date: {amount}', { amount: cash(d.carried_out, p) })
                      }}
                    </p>
                  }
                </li>
              }
            </ol>
          }
        </div>
      </section>
    }
  `,
  styles: `
    :host {
      display: grid;
      gap: var(--space-6);
      grid-template-columns: minmax(0, 1fr);
      min-width: 0;
    }
    .section-head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-3);
    }
    .money,
    .state {
      margin: 0;
      max-width: 70ch;
      color: var(--ink-2);
    }
    .facts {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(min(15rem, 100%), 1fr));
      gap: var(--space-4) var(--space-6);
      margin: var(--space-4) 0 0;
    }
    .facts > div {
      display: grid;
      align-content: start;
      gap: var(--space-1);
    }
    .facts dt {
      font-size: var(--text-sm);
      color: var(--muted);
    }
    .facts dd {
      display: grid;
      gap: var(--space-1);
      margin: 0;
      font-size: var(--text-lg);
    }
    .facts dd .muted,
    .facts dd .warn {
      font-family: var(--font-sans);
      font-size: var(--text-sm);
    }
    /* A figure stays on one line, a sentence beside it wraps. */
    .facts dd,
    .lines td .muted,
    .line > .num,
    .hint.num {
      white-space: normal;
    }
    .lines td:last-child .muted {
      white-space: nowrap;
    }
    .lines + .hint {
      margin-top: var(--space-2);
    }
    .warn {
      color: var(--warn);
    }
    .sub {
      margin: var(--space-6) 0 var(--space-2);
      font-size: var(--text-md);
    }
    .lines {
      width: 100%;
      border-collapse: collapse;
    }
    .lines th,
    .lines td {
      padding: var(--space-2) var(--space-2) var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
      text-align: left;
      vertical-align: top;
    }
    .lines .num {
      text-align: right;
    }
    .lines td .muted {
      display: block;
      font-size: var(--text-xs);
    }
    .words {
      font-family: var(--font-sans);
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
    .change,
    .mark {
      display: grid;
      gap: var(--space-3);
      margin-top: var(--space-4);
      max-width: 32rem;
    }
    .dates,
    .date-lines {
      display: grid;
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .date {
      display: grid;
      gap: var(--space-2);
      padding: var(--space-4) 0;
      border-bottom: 1px solid var(--rule);
    }
    .date:first-child {
      padding-top: 0;
    }
    .date > .btn {
      justify-self: start;
    }
    .date-head {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: var(--space-3);
    }
    .date-day {
      font-weight: var(--weight-semibold);
    }
    .date[data-state='missed'] .date-state {
      color: var(--warn);
    }
    /* The server stores a reason as part of a sentence. */
    .reason::first-letter {
      text-transform: uppercase;
    }
    .reason {
      margin: 0;
      max-width: 70ch;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .line {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-3);
      padding: var(--space-2) 0;
    }
    .line-ticker {
      min-width: 7rem;
      font-weight: var(--weight-medium);
    }
    .entered {
      padding: 1px var(--space-2);
      border: 1px solid var(--rule-strong);
      border-radius: var(--r-tag);
      font-size: var(--text-xs);
      color: var(--ink-2);
    }
    .line-actions {
      display: inline-flex;
      flex-wrap: wrap;
      gap: var(--space-2);
    }
    .line .mark {
      flex-basis: 100%;
    }
  `,
})
export class PlanPage {
  private readonly api = inject(PlansService);
  private readonly session = inject(SessionService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);

  /** The plan id, from the route. */
  readonly id = input.required<string>();

  protected readonly t = t;

  readonly plan = resource({
    params: () => this.id(),
    loader: ({ params }) => this.api.get(params),
  });
  readonly dates = resource({
    params: () => this.id(),
    loader: ({ params }) => this.api.dates(params),
  });

  readonly cadences: readonly SegmentOption<Cadence>[] = [
    { value: 'weekly', label: msg('Weekly') },
    { value: 'monthly', label: msg('Monthly') },
    { value: 'quarterly', label: msg('Quarterly') },
  ];

  readonly busy = signal(false);
  readonly changing = signal(false);
  readonly newAmount = signal('');
  readonly newCadence = signal<Cadence>('monthly');
  readonly marking = signal<Marking | null>(null);
  readonly markError = signal<string | null>(null);
  readonly canManage = computed(() => this.session.can('portfolio.manage'));

  title = (p: PlanView) => planTitle(p);
  amount = (p: PlanView) => amountLine(p.terms);
  target = (p: PlanView) => targetLine(p.terms);
  money = (p: PlanView) => moneyLine(p);
  date = (d: string) => formatDate(d);
  cash = (value: number, p: PlanView) => formatMoney(value, { currency: p.terms.currency });
  price = (value: number | null | undefined, p: PlanView) => formatPrice(value, p.terms.currency);
  pct = (value: number | null | undefined) => formatPercent(value ?? null);
  stateWord = (d: PlanDateView) => t(STATE_WORDS[d.state]);
  shares = (n: number) => (n === 1 ? t('1 share') : t('{n} shares', { n }));
  late = (n: number) => (n === 1 ? t('1 trading day late') : t('{n} trading days late', { n }));

  /** Why nothing was bought, in the console language. */
  reason(text: string | null | undefined): string {
    return text ? reasonText(text) : '';
  }

  lineText(line: PlanBuyLineView, p: PlanView): string {
    if (line.entered_by_you) {
      return t('{n} at {price}', {
        n: line.entered_shares ?? 0,
        price: this.price(line.entered_price, p),
      });
    }
    if (line.status === 'ordered') {
      return t('{n} bought at {price}', {
        n: line.filled_shares ?? 0,
        price: this.price(line.fill_price, p),
      });
    }
    if (line.status === 'refused') return line.note ?? t('Refused');
    if (line.status === 'skipped') return this.reason(line.reason) || t('Skipped');
    const at = this.price(line.price, p);
    return line.shares === 1
      ? t('about 1 share at {price}', { price: at })
      : t('about {n} shares at {price}', { n: line.shares, price: at });
  }

  private static readonly ASK: Record<
    PlanAction,
    { title: string; message: string; verb: string }
  > = {
    pause: {
      title: msg('Pause this plan?'),
      message: msg(
        'Nothing is bought while it is paused. Dates that pass are skipped, never bought later.',
      ),
      verb: msg('Pause'),
    },
    resume: {
      title: msg('Resume this plan?'),
      message: msg('It goes on from its next date.'),
      verb: msg('Resume'),
    },
    skip: {
      title: msg('Skip the next date?'),
      message: msg('Only the next date is skipped. The plan goes on after it.'),
      verb: msg('Skip it'),
    },
    end: {
      title: msg('End this plan?'),
      message: msg(
        'It stops for good. What it bought stays in the portfolio, and its dates stay here.',
      ),
      verb: msg('End the plan'),
    },
  };

  async act(p: PlanView, action: PlanAction): Promise<void> {
    const ask = PlanPage.ASK[action];
    const yes = await this.confirm.confirm({
      title: t(ask.title),
      message: t(ask.message),
      confirmLabel: t(ask.verb),
      tone: action === 'end' ? 'danger' : 'default',
    });
    if (!yes) return;
    await this.run(async () => {
      this.plan.set(await this.api.act(p.id, action));
      this.dates.reload();
    });
  }

  startChange(p: PlanView): void {
    this.newAmount.set(String(p.terms.amount));
    this.newCadence.set(p.terms.cadence);
    this.changing.set(true);
  }

  async saveChange(p: PlanView): Promise<void> {
    const amount = Number(this.newAmount());
    if (!(amount > 0)) {
      this.toasts.error(t('Type an amount above zero.'));
      return;
    }
    const yes = await this.confirm.confirm({
      title: t('Save the change?'),
      message: t('From the next date the plan puts in {amount} {cadence}.', {
        amount: formatMoney(amount, { currency: p.terms.currency }),
        cadence: t(CADENCE_WORDS[this.newCadence()]).toLocaleLowerCase(),
      }),
      confirmLabel: t('Save the change'),
    });
    if (!yes) return;
    await this.run(async () => {
      const { name, currency, first_date, target, runs_as } = p.terms;
      this.plan.set(
        await this.api.change(p.id, {
          name,
          currency,
          first_date,
          target,
          runs_as,
          amount,
          cadence: this.newCadence(),
        }),
      );
      this.changing.set(false);
    });
  }

  async catchUp(p: PlanView, d: PlanDateView): Promise<void> {
    const yes = await this.confirm.confirm({
      title: t('Buy the date of {date}?', { date: formatDate(d.due_date) }),
      message: t("It is worked once, with today's prices, and adds to what the plan holds."),
      confirmLabel: t('Buy this date'),
    });
    if (!yes) return;
    await this.run(async () => {
      await this.api.catchUp(p.id, d.due_date);
      this.plan.reload();
      this.dates.reload();
    });
  }

  startMark(d: PlanDateView, line: PlanBuyLineView, mark: 'done' | 'changed'): void {
    this.markError.set(null);
    this.marking.set({
      date: d.due_date,
      ticker: line.ticker,
      mark,
      shares: String(line.shares),
      price: line.price != null ? String(line.price) : '',
      fee: '',
    });
  }

  patchMark(key: 'shares' | 'price' | 'fee', value: string): void {
    this.marking.update((m) => (m ? { ...m, [key]: value } : m));
  }

  async saveMark(p: PlanView): Promise<void> {
    const m = this.marking();
    if (!m) return;
    const price = Number(m.price);
    const shares = Number(m.shares);
    if (!(price > 0)) {
      this.markError.set(t('Type the price you paid.'));
      return;
    }
    if (m.mark === 'changed' && !(shares > 0)) {
      this.markError.set(t('Type how many shares you bought.'));
      return;
    }
    await this.run(async () => {
      await this.api.mark(p.id, m.date, m.ticker, {
        mark: m.mark,
        price,
        shares: m.mark === 'changed' ? shares : null,
        fee: m.fee ? Number(m.fee) : null,
        currency: p.terms.currency,
      });
      this.marking.set(null);
      this.plan.reload();
      this.dates.reload();
    });
  }

  async skipLine(p: PlanView, d: PlanDateView, line: PlanBuyLineView): Promise<void> {
    await this.run(async () => {
      await this.api.mark(p.id, d.due_date, line.ticker, { mark: 'skipped' });
      this.plan.reload();
      this.dates.reload();
    });
  }

  private async run(work: () => Promise<void>): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    try {
      await work();
    } catch (e) {
      this.toasts.error(e instanceof Error ? e.message : t('That did not work. Try again.'));
    } finally {
      this.busy.set(false);
    }
  }
}
