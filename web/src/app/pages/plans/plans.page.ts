import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  resource,
  signal,
  untracked,
} from '@angular/core';
import { Router, RouterLink } from '@angular/router';

import type { PlanCreate, PlanView } from '../../api/models';
import { PlansService } from '../../api/plans.service';
import { PortfoliosService } from '../../api/portfolios.service';
import { SubscriptionsService } from '../../api/subscriptions.service';
import { SessionService } from '../../core/auth/session.service';
import { formatDate, isoDay } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PageHeader } from '../../shared/ui/page-header';
import { PermissionNote } from '../../shared/ui/permission-note';
import { Segmented, type SegmentOption } from '../../shared/ui/segmented';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { amountLine, nextLine, planTitle, targetLine } from './plan-text';

type Cadence = 'weekly' | 'monthly' | 'quarterly';
type RunsAs = 'remind' | 'simulated';
type TargetKind = 'mix' | 'strategy';

interface MixRow {
  ticker: string;
  percent: string;
}

/**
 * Regular investing: a set amount into one of your portfolios on a
 * schedule. The list shows each plan's next date and whether its money is
 * paper or real. The form makes a new plan in four steps on one page: how
 * much, when, into what, and how it runs.
 */
@Component({
  selector: 'app-plans-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    GuardedSection,
    RouterLink,
    PageHeader,
    PermissionNote,
    Segmented,
    ModeStamp,
    LoadingState,
    EmptyState,
    ErrorState,
    TranslatePipe,
  ],
  template: `
    <app-page-header
      [title]="'Regular investing' | t"
      [description]="
        'Put a set amount into a portfolio every week, month or quarter. Stonks buys on a simulated portfolio, or sends you a list to buy at your own broker.'
          | t
      "
    />

    <div class="layout">
      <section *appSection class="page-section" aria-labelledby="plans-title">
        <header class="section-head">
          <h2 id="plans-title">{{ 'Your plans' | t }}</h2>
        </header>
        @if (plans.error(); as err) {
          <app-error-state
            [title]="'Could not load your plans' | t"
            [error]="err"
            (retry)="plans.reload()"
          />
        } @else if (!plans.hasValue()) {
          <app-loading-state [label]="'Loading your plans' | t" [rows]="3" />
        } @else if (plans.value().length === 0) {
          <app-empty-state
            [title]="'No plans yet' | t"
            [message]="'Make one with the form. Nothing is bought before its first date.' | t"
          />
        } @else {
          <ul class="plans" role="list">
            @for (p of plans.value(); track p.id) {
              <li class="plan" [class.ended]="p.status === 'ended'">
                <a class="plan-link" [routerLink]="['/plans', p.id]">
                  <span class="plan-name">{{ title(p) }}</span>
                  <app-mode-stamp size="sm" [live]="p.money === 'real'" />
                </a>
                <span class="plan-line num">{{ amount(p) }}</span>
                <span class="plan-line">{{ target(p) }}</span>
                <span class="plan-line muted">{{ next(p) }}</span>
              </li>
            }
          </ul>
        }
      </section>

      <section *appSection class="panel" aria-labelledby="plan-new-title">
        <div class="panel-head">
          <h2 id="plan-new-title">{{ 'New plan' | t }}</h2>
        </div>
        <form class="panel-body form" novalidate (submit)="$event.preventDefault(); save()">
          <fieldset class="step">
            <legend>{{ 'How much' | t }}</legend>
            <div class="form-grid form-grid-2">
              <div class="field">
                <label for="plan-amount">{{ 'Amount each time' | t }}</label>
                <input
                  id="plan-amount"
                  class="input num"
                  type="number"
                  inputmode="decimal"
                  min="0"
                  step="any"
                  [value]="amount_()"
                  [attr.aria-invalid]="!!errors()['amount']"
                  [attr.aria-describedby]="errors()['amount'] ? 'plan-amount-error' : null"
                  (input)="amount_.set($any($event.target).value)"
                />
                @if (errors()['amount']; as e) {
                  <span id="plan-amount-error" class="hint error">{{ e }}</span>
                }
              </div>
              <div class="field">
                <label for="plan-currency">{{ 'Currency' | t }}</label>
                <input
                  id="plan-currency"
                  class="input num"
                  maxlength="3"
                  autocapitalize="characters"
                  [value]="currency()"
                  [attr.aria-invalid]="!!errors()['currency']"
                  [attr.aria-describedby]="errors()['currency'] ? 'plan-currency-error' : null"
                  (input)="currency.set($any($event.target).value.toUpperCase())"
                />
                @if (errors()['currency']; as e) {
                  <span id="plan-currency-error" class="hint error">{{ e }}</span>
                }
              </div>
            </div>
          </fieldset>

          <fieldset class="step">
            <legend>{{ 'When' | t }}</legend>
            <app-segmented [label]="'How often' | t" [options]="cadences" [(value)]="cadence" />
            <div class="field">
              <label for="plan-first">{{ 'First date' | t }}</label>
              <input
                id="plan-first"
                class="input num"
                type="date"
                [min]="today"
                [value]="first()"
                [attr.aria-invalid]="!!errors()['first']"
                [attr.aria-describedby]="errors()['first'] ? 'plan-first-error' : null"
                (input)="first.set($any($event.target).value)"
              />
              @if (errors()['first']; as e) {
                <span id="plan-first-error" class="hint error">{{ e }}</span>
              }
              <span class="hint">{{
                'Later dates keep its day. A month without that day uses its last day, and a closed market moves it to the next open day.'
                  | t
              }}</span>
            </div>
          </fieldset>

          <fieldset class="step">
            <legend>{{ 'Into what' | t }}</legend>
            <div class="field">
              <label for="plan-portfolio">{{ 'Portfolio' | t }}</label>
              <select
                id="plan-portfolio"
                class="input"
                [attr.aria-invalid]="!!errors()['portfolio']"
                [attr.aria-describedby]="errors()['portfolio'] ? 'plan-portfolio-error' : null"
                (change)="pickPortfolio($any($event.target).value)"
              >
                <option value="" [selected]="!portfolio()">{{ 'Pick a portfolio' | t }}</option>
                @for (p of portfolios.value() ?? []; track p.id) {
                  <option [value]="p.id" [selected]="p.id === portfolio()">{{ p.name }}</option>
                }
              </select>
              @if (errors()['portfolio']; as e) {
                <span id="plan-portfolio-error" class="hint error">{{ e }}</span>
              }
            </div>
            <app-segmented [label]="'Buy' | t" [options]="targets" [(value)]="targetKind" />
            @if (targetKind() === 'mix') {
              <div class="mix" role="group" [attr.aria-label]="'Tickers and their shares' | t">
                @for (row of rows(); track $index; let i = $index) {
                  <div class="mix-row">
                    <input
                      class="input"
                      [attr.aria-invalid]="!!errors()['mix'] && !row.ticker.trim() ? true : null"
                      [attr.aria-describedby]="errors()['mix'] ? 'plan-mix-error' : null"
                      [attr.aria-label]="t('Ticker {n}', { n: i + 1 })"
                      placeholder="VWCE.XETRA"
                      autocapitalize="characters"
                      [value]="row.ticker"
                      (input)="setRow(i, 'ticker', $any($event.target).value)"
                    />
                    <input
                      class="input num pct"
                      [attr.aria-invalid]="!!errors()['mix'] && !(+row.percent > 0) ? true : null"
                      [attr.aria-describedby]="errors()['mix'] ? 'plan-mix-error' : null"
                      type="number"
                      inputmode="decimal"
                      min="0"
                      max="100"
                      step="any"
                      [attr.aria-label]="t('Share of ticker {n} in percent', { n: i + 1 })"
                      [value]="row.percent"
                      (input)="setRow(i, 'percent', $any($event.target).value)"
                    />
                    <span class="unit" aria-hidden="true">%</span>
                    @if (rows().length > 1) {
                      <button
                        type="button"
                        class="btn btn-ghost"
                        [attr.aria-label]="t('Remove ticker {n}', { n: i + 1 })"
                        (click)="removeRow(i)"
                      >
                        {{ 'Remove' | t }}
                      </button>
                    }
                  </div>
                }
                <div class="mix-foot">
                  <button type="button" class="btn" (click)="addRow()">
                    {{ 'Add a ticker' | t }}
                  </button>
                  <span class="num total" [class.off]="totalPercent() !== 100"
                    >{{ 'Total' | t }} {{ totalPercent() }}%</span
                  >
                </div>
                @if (errors()['mix']; as e) {
                  <div class="field">
                    <span id="plan-mix-error" class="hint error">{{ e }}</span>
                  </div>
                }
              </div>
            } @else {
              <div class="field">
                <label for="plan-strategy">{{ 'Strategy this portfolio follows' | t }}</label>
                <select
                  id="plan-strategy"
                  class="input"
                  [attr.aria-invalid]="!!errors()['strategy']"
                  [attr.aria-describedby]="errors()['strategy'] ? 'plan-strategy-error' : null"
                  (change)="strategy.set($any($event.target).value)"
                >
                  <option value="" [selected]="!strategy()">{{ 'Pick a strategy' | t }}</option>
                  @for (s of follows(); track s.id) {
                    <option [value]="s.strategy_id" [selected]="s.strategy_id === strategy()">
                      {{ s.strategy_name }}
                    </option>
                  }
                </select>
                <span class="hint">{{
                  'The plan only adds money. The strategy decides what to buy.' | t
                }}</span>
                @if (errors()['strategy']; as e) {
                  <span id="plan-strategy-error" class="hint error">{{ e }}</span>
                }
              </div>
            }
          </fieldset>

          <fieldset class="step">
            <legend>{{ 'How it runs' | t }}</legend>
            <app-segmented [label]="'How it runs' | t" [options]="runs" [(value)]="runsAs" />
            <span class="hint">
              @if (runsAs() === 'remind') {
                {{
                  'On each date you get a list on your channels. You buy at your own broker and mark each line.'
                    | t
                }}
              } @else {
                {{
                  'On each date Stonks puts the amount into the simulated portfolio and buys there. No real money moves.'
                    | t
                }}
              }
            </span>
            <div class="field">
              <label for="plan-name"
                >{{ 'Name' | t }} <span class="muted">{{ '(optional)' | t }}</span></label
              >
              <input
                id="plan-name"
                class="input"
                maxlength="80"
                [value]="name()"
                (input)="name.set($any($event.target).value)"
              />
            </div>
          </fieldset>

          @if (errors()['form']; as e) {
            <p class="hint error" role="alert">{{ e }}</p>
          }
          <div class="actions">
            <button type="submit" class="btn btn-primary" [disabled]="busy() || !canManage()">
              {{ 'Save plan' | t }}
            </button>
            <app-permission-note permission="portfolio.manage" />
          </div>
        </form>
      </section>
    </div>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: grid;
      gap: var(--space-6);
      grid-template-columns: minmax(0, 1fr);
      min-width: 0;
    }
    .layout {
      display: grid;
      gap: var(--section-gap) var(--column-gap);
      min-width: 0;
      @include bp.from-desktop {
        grid-template-columns: minmax(0, 3fr) minmax(0, 2fr);
        align-items: start;
      }
    }
    .plans {
      display: grid;
      margin: 0;
      padding: 0;
      list-style: none;
      border-top: 1px solid var(--rule);
    }
    .plan {
      display: grid;
      gap: var(--space-1);
      padding: var(--space-3) 0;
      border-bottom: 1px solid var(--rule);
      min-width: 0;
    }
    .plan.ended .plan-name,
    .plan.ended .plan-line {
      color: var(--muted);
    }
    .plan-link {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
      min-height: var(--touch-min);
      color: inherit;
      text-decoration: none;
    }
    .plan-link:hover .plan-name {
      text-decoration: underline;
      text-underline-offset: 3px;
    }
    .plan-name {
      font-weight: var(--weight-semibold);
      overflow-wrap: anywhere;
    }
    .plan-line {
      font-size: var(--text-sm);
      color: var(--ink-2);
      overflow-wrap: anywhere;
    }
    .form {
      display: grid;
      gap: var(--space-5);
    }
    .step {
      display: grid;
      gap: var(--space-3);
      margin: 0;
      padding: 0;
      border: 0;
      min-width: 0;
    }
    .step legend {
      padding: 0;
      margin-bottom: var(--space-2);
      font-weight: var(--weight-semibold);
    }
    .mix {
      display: grid;
      gap: var(--space-2);
    }
    .mix-row {
      display: grid;
      grid-template-columns: minmax(0, 1fr) 5.5rem auto auto;
      align-items: center;
      gap: var(--space-2);
    }
    .mix-foot {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-2);
    }
    .unit {
      color: var(--ink-2);
    }
    .total.off {
      color: var(--down);
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
  `,
})
export class PlansPage {
  private readonly api = inject(PlansService);
  private readonly portfoliosApi = inject(PortfoliosService);
  private readonly subscriptionsApi = inject(SubscriptionsService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);
  private readonly router = inject(Router);

  protected readonly t = t;
  protected readonly today = isoDay();

  readonly plans = resource({ loader: () => this.api.list() });
  readonly portfolios = resource({ loader: () => this.portfoliosApi.list() });
  readonly subscriptions = resource({ loader: () => this.subscriptionsApi.list() });

  readonly cadences: readonly SegmentOption<Cadence>[] = [
    { value: 'weekly', label: msg('Weekly') },
    { value: 'monthly', label: msg('Monthly') },
    { value: 'quarterly', label: msg('Quarterly') },
  ];
  readonly targets: readonly SegmentOption<TargetKind>[] = [
    { value: 'mix', label: msg('A fixed mix') },
    { value: 'strategy', label: msg('A strategy you follow') },
  ];
  readonly runs: readonly SegmentOption<RunsAs>[] = [
    { value: 'remind', label: msg('Send me a list') },
    { value: 'simulated', label: msg('On a simulated portfolio') },
  ];

  readonly amount_ = signal('200');
  readonly currency = signal('EUR');
  readonly cadence = signal<Cadence>('monthly');
  readonly first = signal(isoDay());
  readonly portfolio = signal('');
  readonly targetKind = signal<TargetKind>('mix');
  readonly rows = signal<MixRow[]>([{ ticker: '', percent: '100' }]);
  readonly strategy = signal('');
  readonly runsAs = signal<RunsAs>('remind');
  readonly name = signal('');
  readonly busy = signal(false);
  readonly errors = signal<Record<string, string>>({});

  readonly canManage = computed(() => this.session.can('portfolio.manage'));
  readonly totalPercent = computed(
    () => Math.round(this.rows().reduce((sum, r) => sum + (Number(r.percent) || 0), 0) * 100) / 100,
  );
  /** The strategies the chosen portfolio follows. */
  readonly follows = computed(() =>
    (this.subscriptions.hasValue() ? this.subscriptions.value() : []).filter(
      (s) => s.enabled && s.portfolio_id === this.portfolio(),
    ),
  );

  title = (p: PlanView) => planTitle(p);
  amount = (p: PlanView) => amountLine(p.terms);
  target = (p: PlanView) => targetLine(p.terms);
  next = (p: PlanView) => nextLine(p);

  constructor() {
    // With one portfolio there is nothing to pick.
    effect(() => {
      const all = this.portfolios.hasValue() ? this.portfolios.value() : [];
      if (all.length === 1) untracked(() => !this.portfolio() && this.pickPortfolio(all[0].id));
    });
  }

  pickPortfolio(id: string): void {
    this.portfolio.set(id);
    const found = (this.portfolios.value() ?? []).find((p) => p.id === id);
    if (found) this.currency.set(found.base_currency.toUpperCase());
  }

  setRow(i: number, key: keyof MixRow, value: string): void {
    this.rows.update((rows) => rows.map((r, j) => (j === i ? { ...r, [key]: value } : r)));
  }

  addRow(): void {
    this.rows.update((rows) => [...rows, { ticker: '', percent: '' }]);
  }

  removeRow(i: number): void {
    this.rows.update((rows) => rows.filter((_, j) => j !== i));
  }

  /** The request, or null with the problems shown next to their fields. */
  private body(): PlanCreate | null {
    const errors: Record<string, string> = {};
    const amount = Number(this.amount_());
    if (!(amount > 0)) errors['amount'] = t('Type an amount above zero.');
    if (!/^[A-Z]{3}$/.test(this.currency().trim().toUpperCase())) {
      errors['currency'] = t('Type a currency code, like EUR.');
    }
    if (!this.first()) errors['first'] = t('Pick the first date.');
    if (!this.portfolio()) errors['portfolio'] = t('Pick the portfolio the money goes into.');
    else this.portfolioErrors(errors);
    let target: PlanCreate['target'];
    if (this.targetKind() === 'mix') {
      const weights: Record<string, number> = {};
      const problems = new Set<string>();
      for (const row of this.rows()) {
        const ticker = row.ticker.trim().toUpperCase();
        const percent = Number(row.percent);
        if (!ticker) problems.add(t('Type a ticker in each row, like VWCE.XETRA.'));
        else if (ticker in weights) problems.add(t('{ticker} is there twice.', { ticker }));
        if (!(percent > 0)) problems.add(t('Give each ticker a share above 0%.'));
        weights[ticker] = percent / 100;
      }
      if (this.totalPercent() !== 100) problems.add(t('The shares must add up to 100%.'));
      if (problems.size) errors['mix'] = [...problems].join(' ');
      target = { kind: 'mix', weights };
    } else {
      const follow = this.follows().find((s) => s.strategy_id === this.strategy());
      if (!follow) errors['strategy'] = t('Pick a strategy this portfolio follows.');
      else if (this.runsAs() === 'simulated' && follow.mode === 'notify') {
        errors['strategy'] = t(
          'You follow this strategy for alerts only, so it buys nothing here. Pick Send me a list below, or let it trade on paper first.',
        );
      }
      target = { kind: 'strategy', strategy_id: this.strategy() };
    }
    this.errors.set(errors);
    if (Object.keys(errors).length) return null;
    return {
      name: this.name().trim() || null,
      amount,
      currency: this.currency().trim().toUpperCase(),
      cadence: this.cadence(),
      first_date: this.first(),
      target,
      runs_as: this.runsAs(),
      portfolio_id: this.portfolio(),
    };
  }

  /**
   * What the picked portfolio cannot do, with the server's own rules
   * (`app/plans.py`), so every problem shows at once and not one per try.
   */
  private portfolioErrors(errors: Record<string, string>): void {
    const id = this.portfolio();
    const book = this.portfolios.hasValue()
      ? this.portfolios.value().find((p) => p.id === id)
      : undefined;
    if (book && this.runsAs() === 'simulated') {
      if (book.kind === 'broker') {
        errors['portfolio'] = t(
          'This portfolio trades at a broker, so a plan here can only send you a list. Pick Send me a list below.',
        );
      }
      const base = book.base_currency.toUpperCase();
      if (!errors['currency'] && this.currency().trim().toUpperCase() !== base) {
        errors['currency'] = t('A plan on this portfolio runs in {currency}.', { currency: base });
      }
    }
    if (this.targetKind() !== 'mix' || errors['portfolio']) return;
    if (this.follows().some((s) => s.mode !== 'notify')) {
      errors['portfolio'] = t(
        'This portfolio follows a strategy that trades, so a fixed mix cannot run it too. Pick another portfolio, or buy the strategy you follow.',
      );
    } else if (
      (this.plans.hasValue() ? this.plans.value() : []).some(
        (p) => p.portfolio_id === id && p.status !== 'ended' && p.terms.target.kind === 'mix',
      )
    ) {
      errors['portfolio'] = t(
        'Another fixed mix plan already runs this portfolio. Change that plan, or pick another portfolio.',
      );
    }
  }

  async save(): Promise<void> {
    const body = this.body();
    if (!body || this.busy()) return;
    this.busy.set(true);
    try {
      const plan = await this.api.create(body);
      this.toasts.success(
        t('Plan saved. Its first date is {date}.', {
          date: formatDate(plan.next?.due_date ?? body.first_date),
        }),
      );
      await this.router.navigate(['/plans', plan.id]);
    } catch (e) {
      this.errors.set({
        form:
          e instanceof Error
            ? e.message
            : t('The plan could not be saved. Check the form and try again.'),
      });
    } finally {
      this.busy.set(false);
    }
  }
}
