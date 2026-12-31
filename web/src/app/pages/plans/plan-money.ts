import { ChangeDetectionStrategy, Component, computed, input, linkedSignal } from '@angular/core';

import type { PlanView } from '../../api/models';
import { formatDate, formatMoney, formatPercent } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/** The dates shown before "Show all". */
const RECENT = 6;

/**
 * Where a plan's money went, to the cent (REQ-LEAD-BUY-4), and what each
 * date cost beside what it was expected to cost, with the whole cost so far
 * as a share of the money put in (REQ-LEAD-COST-4).
 */
@Component({
  selector: 'app-plan-money',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    @if (plan().totals; as s) {
      <dl class="sums">
        <div class="whole">
          <dt>{{ 'Put in' | t }}</dt>
          <dd class="num">{{ cash(s.deposited) }}</dd>
        </div>
        <div>
          <dt>{{ 'Invested' | t }}</dt>
          <dd class="num">{{ cash(s.invested) }}</dd>
        </div>
        <div>
          <dt>{{ 'Fees' | t }}</dt>
          <dd class="num">{{ cash(s.fees) }}</dd>
        </div>
        @if (s.waiting) {
          <div>
            <dt>{{ 'Waits for a buy' | t }}</dt>
            <dd class="num">{{ cash(s.waiting) }}</dd>
          </div>
        }
        <div>
          <dt>{{ 'Carried over' | t }}</dt>
          <dd class="num">{{ cash(s.carried) }}</dd>
        </div>
      </dl>
      <p class="note">
        {{ 'The other amounts add up to the money put in, to the cent.' | t }}
      </p>
    }
    @if (plan().cost; as c) {
      <p class="so-far">
        {{ costLine() }}
        @if (c.conversion_unknown) {
          <span class="warn" role="note">{{
            'Your broker did not report what changing money cost on some dates, so the real cost can be higher.'
              | t
          }}</span>
        }
      </p>
      <table class="costs">
        <caption class="visually-hidden">
          {{
            'Planned and real cost of each date, newest first' | t
          }}
        </caption>
        <thead>
          <tr>
            <th scope="col">{{ 'Date' | t }}</th>
            <th scope="col" class="num">{{ 'Planned cost' | t }}</th>
            <th scope="col" class="num">{{ 'Real cost' | t }}</th>
          </tr>
        </thead>
        <tbody>
          @for (d of dates(); track d.due_date) {
            <tr>
              <th scope="row" class="num">{{ date(d.due_date) }}</th>
              <td class="num">
                @if (d.planned === null) {
                  <span class="words">{{ 'Not kept' | t }}</span>
                } @else {
                  {{ cash(d.planned) }}
                }
              </td>
              <td class="num">
                {{ cash(d.real) }}
                @if (d.conversion_unknown) {
                  <span class="words">{{ 'without changing money' | t }}</span>
                }
              </td>
            </tr>
          }
        </tbody>
      </table>
      @if (c.dates.length > recent && !all()) {
        <button type="button" class="btn btn-compact" (click)="all.set(true)">
          {{ t('Show all {n} dates', { n: c.dates.length }) }}
        </button>
      }
    }
  `,
  styles: `
    :host {
      display: grid;
      gap: var(--space-3);
      grid-template-columns: minmax(0, 1fr);
      min-width: 0;
      max-width: 44rem;
    }
    dl {
      display: grid;
      margin: 0;
    }
    dl > div {
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      gap: var(--space-1) var(--space-4);
      padding: var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
    }
    .whole {
      border-bottom-color: var(--rule-strong);
      font-weight: var(--weight-semibold);
    }
    dt {
      color: var(--ink-2);
    }
    .whole dt {
      color: var(--ink);
    }
    dd {
      margin: 0;
    }
    .note,
    .so-far {
      margin: 0;
      max-width: 70ch;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .so-far {
      margin-top: var(--space-3);
      color: var(--ink);
      font-size: var(--text-body);
    }
    .warn {
      display: block;
      color: var(--warn);
      font-size: var(--text-sm);
    }
    .costs {
      width: 100%;
      border-collapse: collapse;
    }
    th,
    td {
      padding: var(--space-2) var(--space-2) var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
      text-align: left;
      vertical-align: top;
      font-weight: var(--weight-regular);
    }
    thead th {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    /* Column names wrap, so a long one never pushes the page sideways. */
    thead .num {
      font-family: var(--font-sans);
      white-space: normal;
    }
    td.num,
    thead .num {
      text-align: right;
    }
    tr > :last-child {
      padding-right: 0;
    }
    .words {
      display: block;
      color: var(--muted);
      font-family: var(--font-sans);
      font-size: var(--text-xs);
      white-space: normal;
    }
    .btn {
      justify-self: start;
    }
  `,
})
export class PlanMoney {
  readonly plan = input.required<PlanView>();

  protected readonly t = t;
  protected readonly recent = RECENT;
  /** Another plan starts short again. */
  protected readonly all = linkedSignal({ source: () => this.plan().id, computation: () => false });
  protected readonly dates = computed(() => {
    const newest = [...(this.plan().cost?.dates ?? [])].reverse();
    return this.all() ? newest : newest.slice(0, RECENT);
  });
  protected readonly cash = (v: number) => formatMoney(v, { currency: this.plan().terms.currency });
  protected readonly date = (d: string) => formatDate(d);

  /** "Costs so far: €4.20, 0.70% of all money put in." */
  protected readonly costLine = computed(() => {
    const c = this.plan().cost;
    if (!c) return '';
    return c.share === null
      ? t('Costs so far: {cost}.', { cost: this.cash(c.cost) })
      : t('Costs so far: {cost}, {share} of all money put in.', {
          cost: this.cash(c.cost),
          share: formatPercent(c.share),
        });
  });
}
