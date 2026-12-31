import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  output,
  signal,
} from '@angular/core';

import type { PlanPreviewAsk, PlanTerms, PlanView } from '../../api/models';
import { PlansService } from '../../api/plans.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { errorMessage } from '../../core/http/api-error';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { BusyButton } from '../../shared/ui/busy-button';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { Segmented, type SegmentOption } from '../../shared/ui/segmented';
import { PlanActsPicker } from './plan-acts';
import { PlanPreview } from './plan-preview';
import {
  type PlanActs,
  actsLabel,
  amountLine,
  bandPoints,
  draftChanges,
  targetLine,
  whereLabel,
} from './plan-text';
import { type MixRow, PlanWeights, mixRows, readMix } from './plan-weights';

type Cadence = PlanTerms['cadence'];
type Where = 'paper' | 'broker';

/**
 * Change a plan from its next date: the amount, the rhythm, the mix, how it
 * acts, where it buys and when it suggests a rebalance (REQ-LEAD-PLAN-3, -7,
 * -11, REQ-LEAD-BUY-6). Real money can be picked only once every step on the way
 * there is done, and the server asks for a fresh code when more real money
 * is at stake.
 */
@Component({
  selector: 'app-plan-change',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    ModeStamp,
    PlanActsPicker,
    PlanPreview,
    PlanWeights,
    Segmented,
    TranslatePipe,
  ],
  template: `
    <form class="change" novalidate (submit)="$event.preventDefault(); save()">
      <div class="fields">
        <div class="field">
          <label for="plan-change-amount">{{
            t('Amount each time, in {currency}', { currency: plan().terms.currency })
          }}</label>
          <input
            id="plan-change-amount"
            class="input num"
            type="number"
            inputmode="decimal"
            min="0"
            step="any"
            [value]="amount()"
            [attr.aria-invalid]="!!error()"
            [attr.aria-describedby]="error() ? 'plan-change-error' : null"
            (input)="amount.set($any($event.target).value)"
          />
        </div>
        <app-segmented [label]="'How often' | t" [options]="cadences" [(value)]="cadence" />
        @if (mix()) {
          <fieldset class="weights">
            <legend>{{ 'The mix' | t }}</legend>
            <app-plan-weights [(rows)]="rows" [error]="mixError()" idPrefix="plan-change" />
          </fieldset>
        }
        <app-plan-acts name="plan-change-acts" [(value)]="acts" />
        @if (acts() !== 'remind' && canPickBroker()) {
          <fieldset class="where" [class.real]="where() === 'broker'">
            <legend>{{ 'Where it buys' | t }}</legend>
            <app-segmented [label]="'Where it buys' | t" [options]="places" [(value)]="where" />
            <app-mode-stamp [live]="where() === 'broker' && live()" />
            <span class="hint">{{
              where() === 'paper'
                ? ('The plan buys with pretend money in the paper account beside this portfolio.'
                  | t)
                : live()
                  ? ('The plan sends orders to your broker with real money. Stonks asks for a fresh code before it saves this.'
                    | t)
                  : ("The plan sends orders to your broker's paper account. No real money moves."
                    | t)
            }}</span>
          </fieldset>
        }
        @if (mix()) {
          <div class="field band">
            <label for="plan-change-band">{{
              'Suggest a rebalance when a ticker is off by' | t
            }}</label>
            <span class="with-unit">
              <input
                id="plan-change-band"
                class="input num"
                type="number"
                inputmode="decimal"
                min="1"
                max="100"
                step="any"
                [value]="band()"
                (input)="band.set($any($event.target).value)"
              />
              <span class="unit">{{ 'percentage points' | t }}</span>
            </span>
          </div>
        }
        <p class="hint">
          {{
            'The change starts with the next date. Dates already worked keep what they were.' | t
          }}
        </p>
        @if (error(); as e) {
          <p id="plan-change-error" class="callout" data-tone="error" role="alert">{{ e }}</p>
        }
        <div class="actions">
          <button
            type="submit"
            class="btn btn-primary"
            [class.btn-live]="where() === 'broker' && acts() !== 'remind' && live()"
            [appBusy]="busy()"
          >
            {{ 'Save the change' | t }}
          </button>
          <button type="button" class="btn" (click)="closed.emit()">
            {{ 'Cancel' | t }}
          </button>
        </div>
      </div>
      <app-plan-preview [ask]="ask()" [changes]="true" [(brokerPlan)]="brokerPlan" />
    </form>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
      min-width: 0;
    }
    .change {
      display: grid;
      gap: var(--space-6) var(--column-gap);
      grid-template-columns: minmax(0, 1fr);
      margin-top: var(--space-4);
      @include bp.from-desktop {
        grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
        align-items: start;
      }
    }
    .fields {
      display: grid;
      gap: var(--space-4);
      grid-template-columns: minmax(0, 1fr);
      max-width: 36rem;
    }
    .where {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-3);
      min-width: 0;
      margin: 0;
      padding: 0;
      border: 0;
    }
    .weights {
      min-width: 0;
      margin: 0;
      padding: 0;
      border: 0;
    }
    .weights legend,
    .where legend {
      margin-bottom: var(--space-2);
      padding: 0;
      color: var(--ink-2);
      font-size: var(--text-compact);
      font-weight: var(--weight-label);
    }
    .hint {
      margin: 0;
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .where .hint {
      flex-basis: 100%;
    }
    .with-unit {
      display: flex;
      align-items: center;
      gap: var(--space-2);
    }
    .with-unit .input {
      width: 6rem;
    }
    .unit {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .callout {
      margin: 0;
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
    }
  `,
})
export class PlanChange {
  private readonly api = inject(PlansService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);

  readonly plan = input.required<PlanView>();
  readonly changed = output<PlanView>();
  readonly closed = output<void>();

  protected readonly t = t;
  protected readonly cadences: readonly SegmentOption<Cadence>[] = [
    { value: 'weekly', label: msg('Weekly') },
    { value: 'monthly', label: msg('Monthly') },
    { value: 'quarterly', label: msg('Quarterly') },
  ];
  protected readonly places: readonly SegmentOption<Where>[] = [
    { value: 'paper', label: msg('On paper') },
    { value: 'broker', label: msg('At my broker') },
  ];

  protected readonly amount = linkedSignal(() => String(this.plan().terms.amount));
  protected readonly cadence = linkedSignal<Cadence>(() => this.plan().terms.cadence);
  protected readonly acts = linkedSignal<PlanActs>(() => this.plan().terms.acts ?? 'remind');
  protected readonly where = linkedSignal<Where>(() => this.plan().terms.book ?? 'paper');
  protected readonly band = linkedSignal(() => String(bandPoints(this.plan().terms)));
  protected readonly brokerPlan = linkedSignal(() => this.plan().terms.broker_plan ?? false);
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);

  protected readonly mix = computed(() => this.plan().terms.target.kind === 'mix');
  /** The mix as it is saved, and as it is typed here. */
  private readonly savedRows = computed(() => {
    const target = this.plan().terms.target;
    return target.kind === 'mix' ? mixRows(target.weights) : [];
  });
  protected readonly rows = linkedSignal<MixRow[]>(() => this.savedRows());
  /** What was typed, or null while the mix is the saved one: it is sent as it was. */
  private readonly typedMix = computed(() =>
    JSON.stringify(this.rows()) === JSON.stringify(this.savedRows()) ? null : readMix(this.rows()),
  );
  private readonly mixProblem = computed(() => this.typedMix()?.error ?? null);
  /** Told once a save was tried, not while the shares are half typed. */
  private readonly tried = signal(false);
  protected readonly mixError = computed(() => (this.tried() ? this.mixProblem() : null));
  /** The broker is offered once nothing is missing on the way to it, or while it is in use. */
  protected readonly canPickBroker = computed(() => {
    const p = this.plan();
    return p.terms.book === 'broker' || (!!p.broker && p.broker.missing.length === 0);
  });
  /** The portfolio's stage already trades real money (else broker paper). */
  protected readonly live = computed(() => this.plan().broker?.live ?? false);

  /** The new terms, or null while a field is wrong. */
  protected readonly terms = computed<PlanTerms | null>(() => {
    const now = this.plan().terms;
    const amount = Number(this.amount());
    const band = Number(this.band());
    if (!(amount > 0) || !(band > 0 && band <= 100) || this.mixProblem()) return null;
    const acts = this.acts();
    return {
      ...now,
      amount,
      cadence: this.cadence(),
      target: this.typedMix() ? { kind: 'mix', weights: this.typedMix()!.weights } : now.target,
      acts,
      book: acts === 'remind' ? 'paper' : this.where(),
      drift_band: band / 100,
      broker_plan: acts === 'remind' && this.mix() && this.brokerPlan(),
    };
  });
  protected readonly ask = computed<PlanPreviewAsk | null>(() => {
    const terms = this.terms();
    const p = this.plan();
    return terms && { ...terms, portfolio_id: p.portfolio_id, plan_id: p.id };
  });

  protected async save(): Promise<void> {
    if (this.busy()) return;
    this.tried.set(true);
    const terms = this.terms();
    if (!terms) {
      const band = Number(this.band());
      this.error.set(
        !(Number(this.amount()) > 0)
          ? t('Type an amount above zero.')
          : !(band > 0 && band <= 100)
            ? t('Type a gap between 0 and 100 percentage points.')
            : null, // the mix says its own problem beside its rows
      );
      return;
    }
    this.error.set(null);
    const p = this.plan();
    const changes = draftChanges(p.terms, {
      id: '',
      plan_id: p.id,
      action: 'change',
      terms,
      status: 'open',
      created_by: 'you',
      created_at: '',
    });
    const yes = await this.confirm.confirm({
      title: t('Save the change?'),
      message: changes.join('. ') + '. ' + t('It starts with the next date.'),
      confirmLabel: t('Save the change'),
      ticket: {
        kind: t('Plan'),
        live: this.live() && terms.book === 'broker',
        orders: terms.book === 'broker',
        lines: [
          { label: t('Amount and timing'), value: amountLine(terms) },
          { label: t('Buys'), value: targetLine(terms) },
          { label: t('Acts'), value: actsLabel(terms) },
          { label: t('Where it buys'), value: whereLabel(terms) },
        ],
      },
    });
    if (!yes) return;
    this.busy.set(true);
    try {
      this.changed.emit(await this.api.change(p.id, terms));
      this.toasts.success(t('Saved. It starts with the next date.'));
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.busy.set(false);
    }
  }
}
