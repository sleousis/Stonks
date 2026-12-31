import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  linkedSignal,
  model,
  resource,
} from '@angular/core';

import type { PlanLimitCutView, PlanPreviewAsk, PlanSavingView } from '../../api/models';
import { PlansService } from '../../api/plans.service';
import { formatPrice, formatQuantity } from '../../core/format/format';
import { errorMessage } from '../../core/http/api-error';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { BuyCheck } from '../../shared/buy-check/buy-check';
import { PlanFund } from './plan-fund';
import { PlanNext } from './plan-next';
import { PlanOwn } from './plan-own';

/** Wait after the last change before asking. */
export const PREVIEW_DEBOUNCE_MS = 350;

/**
 * What the terms in the form would do, before they are saved: the first
 * date and its list, about how long to save for a share that costs more
 * than the amount (REQ-LEAD-BUY-5), the limits that would cut a buy
 * (REQ-LEAD-BUY-3) and what the person may not buy with real money
 * (REQ-LEAD-COST-5). It keeps the last answer on screen while it asks again.
 */
@Component({
  selector: 'app-plan-preview',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BuyCheck, PlanFund, PlanNext, PlanOwn, TranslatePipe],
  template: `
    @if (shown(); as v) {
      <div class="preview" [attr.aria-busy]="answer.isLoading()">
        <h3>{{ changes() ? ('The next date with this change' | t) : ('The first date' | t) }}</h3>
        @for (p of v.problems; track p) {
          <p class="callout" data-tone="warn" role="note">
            {{ t('Not possible yet: {why}', { why: p }) }}
          </p>
        }
        @if (v.own_plan; as own) {
          <app-plan-own
            [own]="own"
            [acts]="ask()?.acts ?? 'remind'"
            choosing
            [(brokerPlan)]="brokerPlan"
          />
        }
        @if (v.whole_fund; as f) {
          <app-plan-fund [fund]="f" />
        }
        @for (s of v.saving; track s.ticker) {
          <div class="callout saving" role="note">
            <p class="callout-title">{{ savingTitle(s) }}</p>
            <p>
              {{
                alone()
                  ? ('The money for it waits in the plan until then.' | t)
                  : ('The money for it waits in the plan until then. The other tickers are bought meanwhile.'
                    | t)
              }}
            </p>
          </div>
        }
        <app-buy-check
          [answer]="v.buyable ?? null"
          [portfolioId]="ask()?.portfolio_id ?? null"
          [real]="ask()?.acts === 'remind' || ask()?.book === 'broker'"
        />
        @for (c of v.limits; track c.ticker + c.rule) {
          <p class="callout" role="note">{{ cut(c) }}</p>
        }
        @if (v.next; as n) {
          <app-plan-next [next]="n" [currency]="ask()?.currency ?? ''" [first]="!changes()" />
        }
      </div>
    } @else if (failed(); as why) {
      <p class="hint" role="status">
        {{ t('The preview is not ready: {why}', { why }) }}
        <button type="button" class="btn btn-ghost btn-compact" (click)="answer.reload()">
          {{ 'Try again' | t }}
        </button>
      </p>
    } @else if (answer.isLoading()) {
      <p class="hint" role="status">{{ 'Working out the first date…' | t }}</p>
    } @else {
      <p class="hint">
        {{ 'Fill in the steps above to see what the first date would buy.' | t }}
      </p>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .preview {
      display: grid;
      gap: var(--space-3);
      grid-template-columns: minmax(0, 1fr);
    }
    h3 {
      margin: 0;
      font-size: var(--text-md);
    }
    .callout {
      margin: 0;
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    .hint {
      margin: 0;
      color: var(--muted);
      font-size: var(--text-sm);
    }
  `,
})
export class PlanPreview {
  private readonly api = inject(PlansService);

  /** The terms to try, or null while the form is not complete. */
  readonly ask = input.required<PlanPreviewAsk | null>();
  /** The terms change a plan that runs already. */
  readonly changes = input(false);
  /** The broker's own plan does the buying (REQ-LEAD-BUY-9). */
  readonly brokerPlan = model(false);

  protected readonly t = t;
  /** The ask once typing has paused, so each key does not send a request. */
  private readonly settled = linkedSignal<string | null, string | null>({
    source: () => (this.ask() ? 'keep' : null),
    computation: (source, previous) => (source ? (previous?.value ?? null) : null),
  });

  protected readonly answer = resource({
    params: () => this.settled() ?? undefined,
    loader: ({ params }) => this.api.preview(JSON.parse(params) as PlanPreviewAsk),
  });
  /** The last answer, kept while the next one loads. */
  protected readonly shown = linkedSignal<
    { value: Awaited<ReturnType<PlansService['preview']>> | null; loading: boolean; none: boolean },
    Awaited<ReturnType<PlansService['preview']>> | null
  >({
    source: () => ({
      value: this.answer.hasValue() ? this.answer.value() : null,
      loading: this.answer.isLoading(),
      none: this.settled() === null,
    }),
    computation: (now, previous) =>
      now.none ? null : (now.value ?? (now.loading ? (previous?.value ?? null) : null)),
  });
  protected readonly failed = computed(() => {
    const err = this.answer.error();
    return err ? errorMessage(err) : null;
  });

  constructor() {
    effect((onCleanup) => {
      const ask = this.ask();
      if (!ask) return;
      const text = JSON.stringify(ask);
      const timer = setTimeout(() => this.settled.set(text), PREVIEW_DEBOUNCE_MS);
      onCleanup(() => clearTimeout(timer));
    });
  }

  /** The mix is this one ticker, so nothing is bought meanwhile. */
  protected readonly alone = computed(() => {
    const target = this.ask()?.target;
    return target?.kind === 'mix' && Object.keys(target.weights).length === 1;
  });

  /** "One share of X costs 540.00. The plan needs about 3 months of saving first." */
  protected savingTitle(s: PlanSavingView): string {
    const price = formatPrice(s.price, this.ask()?.currency ?? null);
    if (s.far) {
      return t(
        'One share of {ticker} costs {price}. Saving for it with this amount would take decades.',
        { ticker: s.ticker, price },
      );
    }
    return s.months === 1
      ? t('One share of {ticker} costs {price}. The plan saves about 1 month before it buys one.', {
          ticker: s.ticker,
          price,
        })
      : t(
          'One share of {ticker} costs {price}. The plan saves about {n} months before it buys one.',
          { ticker: s.ticker, price, n: s.months },
        );
  }

  protected cut(c: PlanLimitCutView): string {
    return t('A limit of this portfolio cuts {ticker} from {asked} to {allowed} shares: {why}', {
      ticker: c.ticker,
      asked: formatQuantity(c.asked),
      allowed: formatQuantity(c.allowed),
      why: c.reason,
    });
  }
}
