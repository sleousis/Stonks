import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  afterRenderEffect,
  computed,
  inject,
  input,
  linkedSignal,
  numberAttribute,
  resource,
  signal,
  viewChild,
} from '@angular/core';
import { Router } from '@angular/router';

import type { PlanCreate } from '../../api/models';
import { PlansService } from '../../api/plans.service';
import { PortfoliosService } from '../../api/portfolios.service';
import { SessionService } from '../../core/auth/session.service';
import { formatDate, formatMoney, isoDay } from '../../core/format/format';
import { errorMessage } from '../../core/http/api-error';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { PageHeader } from '../../shared/ui/page-header';
import { PermissionNote } from '../../shared/ui/permission-note';
import { Segmented, type SegmentOption } from '../../shared/ui/segmented';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import { CADENCE_WORDS } from './plan-text';

type Cadence = PlanCreate['cadence'];

/** The four screens, in order (REQ-LEAD-EASE-1). */
const STEPS = [msg('How much'), msg('When'), msg('Into what'), msg('Check')] as const;
const CHECK = STEPS.length;
/** Amounts one tap away. Any other amount is typed. */
const AMOUNTS = ['50', '100', '200', '500'];
/** The server's cap on the tickers of one mix. */
export const MOST_TICKERS = 20;

/**
 * A regular investing plan in four short screens, made for a phone: how
 * much, when, into what, check (REQ-LEAD-EASE-1). Every screen opens with an
 * answer already chosen where there is a sensible one, so a monthly plan
 * takes at most 12 taps. The step lives in the address, so Back goes one
 * screen back. The plan sends a list on each date and shares the money
 * equally. The form on Regular investing has every other choice.
 */
@Component({
  selector: 'app-plan-setup-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    PageHeader,
    PermissionNote,
    Segmented,
    LoadingState,
    ErrorState,
    TickerInput,
    TranslatePipe,
  ],
  template: `
    <app-page-header
      [title]="'New plan' | t"
      [description]="'Four short steps. Nothing is bought before the first date.' | t"
      backPath="/plans"
      [backLabel]="'Regular investing' | t"
    />

    @if (portfolios.error(); as err) {
      <app-error-state
        [title]="'Could not load your portfolios' | t"
        [error]="err"
        (retry)="portfolios.reload()"
      />
    } @else if (!portfolios.hasValue()) {
      <app-loading-state [label]="'Loading your portfolios' | t" [rows]="3" />
    } @else {
      <form novalidate (submit)="$event.preventDefault(); forward()">
        <header class="step-head">
          <h2 #heading tabindex="-1">{{ steps[at() - 1] | t }}</h2>
          <span class="muted num-text">{{
            'Step {n} of {total}' | t: { n: at(), total: steps.length }
          }}</span>
        </header>

        @switch (at()) {
          @case (1) {
            <div class="field">
              <label for="setup-amount">{{ 'Amount each time' | t }}</label>
              <div class="money">
                <input
                  id="setup-amount"
                  class="input num"
                  type="number"
                  inputmode="decimal"
                  min="0"
                  step="any"
                  [value]="amount()"
                  [attr.aria-invalid]="!!error()"
                  [attr.aria-describedby]="error() ? 'setup-error' : null"
                  (input)="amount.set($any($event.target).value)"
                />
                <span class="num">{{ currency() }}</span>
              </div>
            </div>
            <div class="amounts" role="group" [attr.aria-label]="'Common amounts' | t">
              @for (a of amounts; track a) {
                <button
                  type="button"
                  class="btn num"
                  [attr.aria-pressed]="amount() === a"
                  (click)="amount.set(a)"
                >
                  {{ money(a) }}
                </button>
              }
            </div>
          }
          @case (2) {
            <app-segmented [label]="'How often' | t" [options]="cadences" [(value)]="cadence" />
            <div class="field">
              <label for="setup-first">{{ 'First date' | t }}</label>
              <input
                id="setup-first"
                class="input num"
                type="date"
                [min]="today"
                [value]="first()"
                [attr.aria-invalid]="!!error()"
                [attr.aria-describedby]="error() ? 'setup-error' : 'setup-first-hint'"
                (input)="first.set($any($event.target).value)"
              />
              <span id="setup-first-hint" class="hint">{{
                'Later dates keep its day. A month without that day uses its last day, and a closed market moves it to the next open day.'
                  | t
              }}</span>
            </div>
          }
          @case (3) {
            <app-ticker-input
              idPrefix="setup"
              [label]="'What to buy' | t"
              [tickers]="tickers()"
              [max]="most"
              [allowSave]="false"
              [hint]="'With more than one, the money is shared equally.' | t"
              (tickersChange)="tickers.set($event)"
              (unresolvedChange)="unresolved.set($event)"
            />
            <div class="field">
              <label for="setup-portfolio">{{ 'Portfolio' | t }}</label>
              <select
                id="setup-portfolio"
                class="input"
                (change)="portfolio.set($any($event.target).value)"
              >
                <option value="" [selected]="!portfolio()">{{ 'Pick a portfolio' | t }}</option>
                @for (p of portfolios.value(); track p.id) {
                  <option [value]="p.id" [selected]="p.id === portfolio()">{{ p.name }}</option>
                }
              </select>
            </div>
          }
          @default {
            <dl class="summary">
              <div>
                <dt>{{ 'How much' | t }}</dt>
                <dd class="num-text">{{ money(amount()) }}</dd>
              </div>
              <div>
                <dt>{{ 'When' | t }}</dt>
                <dd class="num-text">{{ whenLine() }}</dd>
              </div>
              <div>
                <dt>{{ 'Into what' | t }}</dt>
                <dd class="num-text">{{ mixLine() }}</dd>
              </div>
              <div>
                <dt>{{ 'Portfolio' | t }}</dt>
                <dd>{{ portfolioName() }}</dd>
              </div>
            </dl>
            <p class="note">
              {{
                'On each date Stonks sends you a list, and you buy at your own broker with your own money. Stonks never moves it.'
                  | t
              }}
            </p>
          }
        }

        @if (error(); as e) {
          <p id="setup-error" class="callout" data-tone="error" role="alert">{{ e }}</p>
        }
        <div class="actions">
          @if (at() > 1) {
            <button type="button" class="btn" (click)="go(at() - 1)">{{ 'Back' | t }}</button>
          }
          <button
            type="submit"
            class="btn btn-primary"
            [disabled]="busy() || (at() === last && !canManage())"
          >
            {{ (at() === last ? 'Save plan' : 'Next') | t }}
          </button>
        </div>
        <app-permission-note permission="portfolio.manage" />
      </form>
    }
  `,
  styles: `
    :host {
      display: grid;
      gap: var(--space-6);
      grid-template-columns: minmax(0, 1fr);
      min-width: 0;
      max-width: 34rem;
    }
    form {
      display: grid;
      grid-template-columns: minmax(0, 1fr);
      gap: var(--space-5);
      min-width: 0;
    }
    .step-head {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      justify-content: space-between;
      gap: var(--space-2);
      padding-bottom: var(--space-2);
      border-bottom: 2px solid var(--rule-strong);
    }
    .step-head h2 {
      margin: 0;
    }
    .step-head h2:focus {
      outline: none;
    }
    .money {
      display: grid;
      grid-template-columns: minmax(0, 1fr) auto;
      align-items: center;
      gap: var(--space-2);
    }
    .amounts {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: var(--space-2);
    }
    .amounts .btn {
      min-height: var(--touch-min);
      padding-inline: var(--space-1);
    }
    .amounts .btn[aria-pressed='true'] {
      background: var(--accent-soft);
      border-color: var(--accent);
    }
    .summary {
      display: grid;
      margin: 0;
    }
    .summary div {
      display: grid;
      grid-template-columns: minmax(6rem, 1fr) minmax(0, 2fr);
      gap: var(--space-3);
      padding: var(--space-3) 0;
      border-bottom: 1px solid var(--rule);
    }
    .summary dt {
      color: var(--ink-2);
    }
    .summary dd {
      margin: 0;
      overflow-wrap: anywhere;
    }
    .note,
    .callout {
      margin: 0;
    }
    .actions {
      display: flex;
      gap: var(--space-2);
    }
    .actions .btn {
      min-height: var(--touch-min);
    }
    .actions .btn-primary {
      flex: 1;
    }
  `,
})
export class PlanSetupPage {
  private readonly api = inject(PlansService);
  private readonly portfoliosApi = inject(PortfoliosService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);
  private readonly router = inject(Router);

  /** The screen in the address (`?step=2`). */
  readonly step = input(1, { transform: (v: unknown) => numberAttribute(v, 1) });

  protected readonly steps = STEPS;
  protected readonly last = CHECK;
  protected readonly amounts = AMOUNTS;
  protected readonly most = MOST_TICKERS;
  protected readonly today = isoDay();
  protected readonly cadences: readonly SegmentOption<Cadence>[] = [
    { value: 'weekly', label: msg('Weekly') },
    { value: 'monthly', label: msg('Monthly') },
    { value: 'quarterly', label: msg('Quarterly') },
  ];

  readonly portfolios = resource({ loader: () => this.portfoliosApi.list() });

  readonly amount = signal('100');
  readonly cadence = signal<Cadence>('monthly');
  readonly first = signal(isoDay());
  readonly tickers = signal<string[]>([]);
  readonly unresolved = signal<string[]>([]);
  /** The default portfolio, or the only one, until another is picked. */
  readonly portfolio = linkedSignal(() => {
    const list = this.portfolios.hasValue() ? this.portfolios.value() : [];
    return (list.find((p) => p.is_default) ?? (list.length === 1 ? list[0] : undefined))?.id ?? '';
  });
  readonly busy = signal(false);

  /** The screen shown: never past one that still needs an answer. */
  readonly at = computed(() => {
    const asked = Math.min(Math.max(1, Math.trunc(this.step())), CHECK);
    for (let n = 1; n < asked; n++) if (this.problem(n)) return n;
    return asked;
  });
  /** What the last tap on Next or Save found wrong. Gone on another screen. */
  readonly error = linkedSignal<number, string | null>({
    source: this.at,
    computation: () => null,
  });

  readonly canManage = computed(() => this.session.can('portfolio.manage'));
  private readonly picked = computed(() =>
    this.portfolios.hasValue()
      ? this.portfolios.value().find((p) => p.id === this.portfolio())
      : undefined,
  );
  readonly currency = computed(() => (this.picked()?.base_currency ?? 'EUR').toUpperCase());
  protected readonly portfolioName = computed(() => this.picked()?.name ?? '');
  protected readonly whenLine = computed(() =>
    t('{often}, from {date}', {
      often: t(CADENCE_WORDS[this.cadence()]),
      date: formatDate(this.first()),
    }),
  );
  protected readonly mixLine = computed(() => {
    const n = this.tickers().length;
    if (n < 2) return this.tickers().join('');
    return t('{tickers}, in equal parts', { tickers: this.tickers().join(', ') });
  });

  private readonly heading = viewChild<ElementRef<HTMLElement>>('heading');
  private shown = 0;

  constructor() {
    // A new screen says its name to a screen reader and starts at the top.
    afterRenderEffect(() => {
      const at = this.at();
      const heading = this.heading()?.nativeElement;
      if (!heading) return;
      if (this.shown && this.shown !== at) heading.focus();
      this.shown = at;
    });
  }

  protected money(amount: string): string {
    return formatMoney(Number(amount), {
      currency: this.currency(),
      digits: Number.isInteger(Number(amount)) ? 0 : 2,
    });
  }

  /** What screen `n` still needs, in words. */
  private problem(n: number): string | null {
    if (n === 1 && !(Number(this.amount()) > 0)) return t('Type an amount above zero.');
    if (n === 2 && !this.first()) return t('Pick the first date.');
    if (n === 3) {
      if (this.unresolved().length) return t('Fix or remove the codes that match nothing.');
      if (!this.tickers().length) return t('Pick what the plan buys.');
      if (!this.portfolio()) return t('Pick the portfolio the money goes into.');
    }
    return null;
  }

  async go(step: number): Promise<void> {
    await this.router.navigate(['/plans/new'], { queryParams: { step } });
  }

  async forward(): Promise<void> {
    const problem = this.problem(this.at());
    this.error.set(problem);
    if (problem) return;
    if (this.at() < CHECK) return this.go(this.at() + 1);
    await this.save();
  }

  private async save(): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    const tickers = this.tickers();
    try {
      const plan = await this.api.create({
        name: null,
        amount: Number(this.amount()),
        currency: this.currency(),
        cadence: this.cadence(),
        first_date: this.first(),
        target: {
          kind: 'mix',
          weights: Object.fromEntries(tickers.map((ticker) => [ticker, 1 / tickers.length])),
        },
        portfolio_id: this.portfolio(),
      });
      this.toasts.success(
        t('Plan saved. Its first date is {date}.', {
          date: formatDate(plan.next?.due_date ?? this.first()),
        }),
      );
      await this.router.navigate(['/plans', plan.id]);
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.busy.set(false);
    }
  }
}
