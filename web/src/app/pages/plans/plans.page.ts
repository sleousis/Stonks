import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';
import { Router, RouterLink } from '@angular/router';

import type { PlanCreate, PlanPreviewAsk, PlanView } from '../../api/models';
import { PlansService } from '../../api/plans.service';
import { PortfoliosService } from '../../api/portfolios.service';
import { SubscriptionsService } from '../../api/subscriptions.service';
import { SessionService } from '../../core/auth/session.service';
import { formatDate, isoDay } from '../../core/format/format';
import { errorMessage } from '../../core/http/api-error';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PageHeader } from '../../shared/ui/page-header';
import { PermissionNote } from '../../shared/ui/permission-note';
import { Segmented, type SegmentOption } from '../../shared/ui/segmented';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import { PlanActsPicker } from './plan-acts';
import { PlanPreview } from './plan-preview';
import {
  type PlanActs,
  amountLine,
  nextLine,
  planTitle,
  stampStage,
  targetLine,
} from './plan-text';

type Cadence = 'weekly' | 'monthly' | 'quarterly';
type TargetKind = 'mix' | 'strategy';

interface MixRow {
  id: number;
  ticker: string;
  percent: string;
}

/**
 * Regular investing: a set amount into one of your portfolios on a
 * schedule. The list shows each plan's next date and whether its money is
 * paper or real. The form makes a new plan in four steps on one page: how
 * much, when, into what, and what happens on a date. Beside it the preview
 * says what the first date would buy, how long a dear share needs saving
 * for and what the person may not buy, before anything is saved
 * (REQ-LEAD-BUY-5, REQ-LEAD-COST-5).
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
    PlanActsPicker,
    PlanPreview,
    TickerInput,
    TranslatePipe,
  ],
  template: `
    <app-page-header
      [title]="'Regular investing' | t"
      [description]="
        'Put a set amount into a portfolio every week, month or quarter. Stonks reminds you, asks you first or buys by itself.'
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
                  <app-mode-stamp size="sm" [live]="p.money === 'real'" [stage]="stage(p)" />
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
                  (input)="currency.set($any($event.target).value.toUpperCase())"
                />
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
                (input)="first.set($any($event.target).value)"
              />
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
                (change)="pickPortfolio($any($event.target).value)"
              >
                <option value="" [selected]="!portfolio()">{{ 'Pick a portfolio' | t }}</option>
                @for (p of portfolios.value() ?? []; track p.id) {
                  <option [value]="p.id" [selected]="p.id === portfolio()">{{ p.name }}</option>
                }
              </select>
              @if (errors()['portfolio']; as e) {
                <span class="hint error">{{ e }}</span>
              }
            </div>
            <app-segmented [label]="'Buy' | t" [options]="targets" [(value)]="targetKind" />
            @if (targetKind() === 'mix') {
              <div class="mix" role="group" [attr.aria-label]="'Tickers and their shares' | t">
                @for (row of rows(); track row.id; let i = $index) {
                  <div class="mix-row">
                    <app-ticker-input
                      [label]="'Ticker {n}' | t: { n: i + 1 }"
                      [idPrefix]="'plan-ticker-' + row.id"
                      [single]="true"
                      [tickers]="row.ticker ? [row.ticker] : []"
                      (tickersChange)="setRow(row.id, 'ticker', $event[0] ?? '')"
                    />
                    <div class="field pct">
                      <label [for]="'plan-share-' + row.id">{{ 'Share of the mix' | t }}</label>
                      <span class="with-unit">
                        <input
                          [id]="'plan-share-' + row.id"
                          class="input num"
                          type="number"
                          inputmode="decimal"
                          min="0"
                          max="100"
                          step="any"
                          [value]="row.percent"
                          (input)="setRow(row.id, 'percent', $any($event.target).value)"
                        />
                        <span class="unit" aria-hidden="true">%</span>
                      </span>
                    </div>
                    @if (rows().length > 1) {
                      <button
                        type="button"
                        class="btn btn-ghost btn-icon"
                        [attr.aria-label]="t('Remove ticker {n}', { n: i + 1 })"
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
                    }
                  </div>
                }
                <div class="mix-foot">
                  <button type="button" class="btn btn-compact" (click)="addRow()">
                    {{ 'Add a ticker' | t }}
                  </button>
                  <span class="num total" [class.off]="totalPercent() !== 100"
                    >{{ 'Total' | t }} {{ totalPercent() }}%</span
                  >
                </div>
                @if (errors()['mix']; as e) {
                  <span class="hint error">{{ e }}</span>
                }
              </div>
            } @else {
              <div class="field">
                <label for="plan-strategy">{{ 'Strategy this portfolio follows' | t }}</label>
                <select
                  id="plan-strategy"
                  class="input"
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
                  <span class="hint error">{{ e }}</span>
                }
              </div>
            }
          </fieldset>

          <fieldset class="step">
            <legend>{{ 'What happens on a date' | t }}</legend>
            <app-plan-acts name="plan-acts" [(value)]="acts" />
            <span class="hint">
              @if (acts() === 'remind') {
                {{ 'Real money: you buy with your own money. Stonks never moves it.' | t }}
              } @else if (atBroker()) {
                {{
                  'It starts on paper, beside your broker portfolio. After its paper days, the steps on Going live and your account checks you can let it buy with real money. Nobody has to approve that but you.'
                    | t
                }}
              } @else {
                {{
                  'On a simulated portfolio: the money and the buys are pretend. No real money moves.'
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

          <app-plan-preview class="check" [ask]="ask()" />

          @if (errors()['form']; as e) {
            <p class="callout" data-tone="error" role="alert">{{ e }}</p>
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
      grid-template-columns: minmax(0, 1fr) 7rem auto;
      align-items: end;
      gap: var(--space-2) var(--space-3);
    }
    .with-unit {
      display: flex;
      align-items: center;
      gap: var(--space-2);
    }
    .check {
      padding-top: var(--space-4);
      border-top: 2px solid var(--rule-strong);
    }
    .callout {
      margin: 0;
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

  readonly amount_ = signal('200');
  readonly currency = signal('EUR');
  readonly cadence = signal<Cadence>('monthly');
  readonly first = signal(isoDay());
  readonly portfolio = signal('');
  readonly targetKind = signal<TargetKind>('mix');
  private nextRow = 1;
  readonly rows = signal<MixRow[]>([{ id: 0, ticker: '', percent: '100' }]);
  readonly strategy = signal('');
  readonly acts = signal<PlanActs>('remind');
  readonly name = signal('');
  readonly busy = signal(false);
  readonly errors = signal<Record<string, string>>({});

  readonly canManage = computed(() => this.session.can('portfolio.manage'));
  readonly totalPercent = computed(
    () => Math.round(this.rows().reduce((sum, r) => sum + (Number(r.percent) || 0), 0) * 100) / 100,
  );
  /** The strategies the chosen portfolio follows. */
  readonly follows = computed(() =>
    (this.subscriptions.value() ?? []).filter(
      (s) => s.enabled && s.portfolio_id === this.portfolio(),
    ),
  );

  /** The chosen portfolio trades at a broker: a plan there starts on paper. */
  readonly atBroker = computed(
    () => (this.portfolios.value() ?? []).find((p) => p.id === this.portfolio())?.kind === 'broker',
  );
  /** What the preview tries: the form's terms once they are complete. */
  readonly ask = computed<PlanPreviewAsk | null>(() => {
    const { body, errors } = this.read();
    return Object.keys(errors).length ? null : body;
  });

  title = (p: PlanView) => planTitle(p);
  amount = (p: PlanView) => amountLine(p.terms);
  target = (p: PlanView) => targetLine(p.terms);
  next = (p: PlanView) => nextLine(p);
  stage = (p: PlanView) => stampStage(p);

  pickPortfolio(id: string): void {
    this.portfolio.set(id);
    const found = (this.portfolios.value() ?? []).find((p) => p.id === id);
    if (found) this.currency.set(found.base_currency.toUpperCase());
  }

  setRow(id: number, key: 'ticker' | 'percent', value: string): void {
    this.rows.update((rows) => rows.map((r) => (r.id === id ? { ...r, [key]: value } : r)));
  }

  addRow(): void {
    this.rows.update((rows) => [...rows, { id: this.nextRow++, ticker: '', percent: '' }]);
  }

  removeRow(id: number): void {
    this.rows.update((rows) => rows.filter((r) => r.id !== id));
  }

  /** The request in the form, with the problems to show next to their fields. */
  private read(): { body: PlanCreate; errors: Record<string, string> } {
    const errors: Record<string, string> = {};
    const amount = Number(this.amount_());
    if (!(amount > 0)) errors['amount'] = t('Type an amount above zero.');
    if (!this.portfolio()) errors['portfolio'] = t('Pick the portfolio the money goes into.');
    let target: PlanCreate['target'];
    if (this.targetKind() === 'mix') {
      const weights: Record<string, number> = {};
      if (this.totalPercent() !== 100) errors['mix'] = t('The shares must add up to 100%.');
      for (const row of this.rows()) {
        const percent = Number(row.percent);
        if (!row.ticker || !(percent > 0)) {
          errors['mix'] = t('Give each ticker a share above 0%.');
        } else if (weights[row.ticker]) {
          errors['mix'] = t('{ticker} is listed twice.', { ticker: row.ticker });
        } else {
          weights[row.ticker] = percent / 100;
        }
      }
      target = { kind: 'mix', weights };
    } else {
      if (!this.strategy()) errors['strategy'] = t('Pick a strategy this portfolio follows.');
      target = { kind: 'strategy', strategy_id: this.strategy() };
    }
    return {
      errors,
      body: {
        name: this.name().trim() || null,
        amount,
        currency: this.currency().trim().toUpperCase(),
        cadence: this.cadence(),
        first_date: this.first(),
        target,
        acts: this.acts(),
        portfolio_id: this.portfolio(),
      },
    };
  }

  async save(): Promise<void> {
    const { body, errors } = this.read();
    this.errors.set(errors);
    if (Object.keys(errors).length || this.busy()) return;
    this.busy.set(true);
    try {
      const plan = await this.api.create(body);
      this.toasts.success(
        t('Plan saved. Its first date is {date}.', { date: formatDate(plan.next?.due_date) }),
      );
      await this.router.navigate(['/plans', plan.id]);
    } catch (e) {
      this.errors.set({ form: errorMessage(e) });
    } finally {
      this.busy.set(false);
    }
  }
}
