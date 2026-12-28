import {
  ChangeDetectionStrategy,
  Component,
  booleanAttribute,
  computed,
  input,
  model,
} from '@angular/core';

import type { PlanOwnPlanView } from '../../api/models';
import { formatDate, formatMoney, formatPercent } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { CADENCE_WORDS, type PlanActs } from './plan-text';

/**
 * The broker's own recurring plan (REQ-LEAD-BUY-9): said first when it is
 * the better choice, with the amounts to type at the broker. A person sets
 * it up there by hand. Stonks lists the same dates, fills them in from the
 * synced trades and never sends an order for it.
 */
@Component({
  selector: 'app-plan-own',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    @let o = own();
    <p class="first">
      @if (o.running) {
        {{
          t(
            "{broker}'s own plan buys this. Stonks lists each date, fills it in from your synced trades and sends no order.",
            { broker: o.broker }
          )
        }}
      } @else if (o.better) {
        <strong>{{ t("{broker}'s own plan fits this better.", { broker: o.broker }) }}</strong>
        {{ why() }}
      } @else {
        {{ why() }}
      }
    </p>
    <details [open]="o.better && !o.running">
      <summary>
        <span class="disclosure-chev" aria-hidden="true"></span>
        {{ 'How to set it up at your broker' | t }}
      </summary>
      <ol>
        <li>
          {{
            t(
              'Sign in at {broker} and look for its plan for recurring investments. It is open to clients of {clients}.',
              { broker: o.broker, clients: o.clients_of }
            )
          }}
        </li>
        <li>
          {{
            t('Enter these amounts, {cadence}, from {date}:', {
              cadence: cadence(),
              date: date(o.first_date),
            })
          }}
          <ul class="amounts" role="list">
            @for (line of o.lines; track line.ticker) {
              <li>
                <span class="ticker">{{ line.ticker }}</span>
                <span class="num">{{ cash(line.amount) }}</span>
                @if (line.below_minimum) {
                  <span class="warn">{{
                    t('Below {least}, the smallest amount it takes.', { least: least() })
                  }}</span>
                }
              </li>
            }
          </ul>
        </li>
        <li>{{ 'Tell Stonks here that it buys this plan, so nothing is bought twice.' | t }}</li>
      </ol>
    </details>
    @if (choosing()) {
      @if (acts() === 'remind') {
        <label class="pick">
          <input
            type="checkbox"
            [checked]="brokerPlan()"
            (change)="brokerPlan.set($any($event.target).checked)"
          />
          <span>{{
            t("{broker}'s own plan buys this. Stonks sends no order.", { broker: o.broker })
          }}</span>
        </label>
      } @else {
        <p>{{ 'Pick Remind me above to use it.' | t }}</p>
      }
    }
  `,
  styles: `
    :host {
      display: grid;
      gap: var(--space-2);
      grid-template-columns: minmax(0, 1fr);
      min-width: 0;
      max-width: 70ch;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    p {
      margin: 0;
    }
    strong {
      color: var(--ink);
      font-weight: var(--weight-semibold);
    }
    summary {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      min-height: var(--touch-min);
      color: var(--ink);
      cursor: pointer;
    }
    ol {
      display: grid;
      gap: var(--space-3);
      margin: 0;
      padding-left: var(--space-5);
    }
    .amounts {
      display: grid;
      margin: var(--space-2) 0 0;
      padding: 0;
      list-style: none;
    }
    .amounts li {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-1) var(--space-4);
      padding: var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
    }
    .amounts .ticker {
      flex: 1 1 7rem;
      color: var(--ink);
    }
    .amounts .num {
      color: var(--ink);
    }
    .amounts .warn {
      flex-basis: 100%;
      color: var(--warn);
    }
    .pick {
      display: flex;
      align-items: center;
      gap: var(--space-3);
      min-height: var(--touch-min);
      color: var(--ink);
      cursor: pointer;
    }
    .pick input {
      flex: none;
      width: 18px;
      height: 18px;
      margin: 0;
      accent-color: var(--accent);
    }
  `,
})
export class PlanOwn {
  readonly own = input.required<PlanOwnPlanView>();
  readonly acts = input<PlanActs>('remind');
  /** In a form: the person can say that the broker's plan buys this. */
  readonly choosing = input(false, { transform: booleanAttribute });
  readonly brokerPlan = model(false);

  protected readonly t = t;
  protected readonly date = (d: string) => formatDate(d);
  protected readonly cash = (v: number) => formatMoney(v, { currency: this.own().currency });
  protected readonly cadence = computed(() =>
    t(CADENCE_WORDS[this.own().cadence]).toLocaleLowerCase(),
  );
  protected readonly least = computed(() =>
    formatMoney(this.own().min_amount, { currency: this.own().min_currency }),
  );

  /** What it can do that Stonks cannot, and the money whole shares leave waiting. */
  protected readonly why = computed(() => {
    const o = this.own();
    const what = t(
      '{broker} has its own plan that buys parts of a share. Stonks can send whole shares only there.',
      { broker: o.broker },
    );
    return o.idle_share
      ? `${what} ${t('With whole shares about {share} of each amount would wait.', {
          share: formatPercent(o.idle_share, { digits: 0 }),
        })}`
      : what;
  });
}
