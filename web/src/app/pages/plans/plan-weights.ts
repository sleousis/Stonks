import { ChangeDetectionStrategy, Component, computed, input, model } from '@angular/core';

import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';

/** One ticker of a mix as it is typed. */
export interface MixRow {
  id: number;
  ticker: string;
  percent: string;
}

/** The rows of a saved mix: 0.6 is "60". */
export function mixRows(weights: Record<string, number>): MixRow[] {
  return Object.entries(weights).map(([ticker, weight], id) => ({
    id,
    ticker,
    percent: String(Math.round(weight * 1e6) / 1e4),
  }));
}

export function totalPercent(rows: readonly MixRow[]): number {
  return Math.round(rows.reduce((sum, r) => sum + (Number(r.percent) || 0), 0) * 100) / 100;
}

/** The shares as the API takes them, with every problem to show, or null. */
export function readMix(rows: readonly MixRow[]): {
  weights: Record<string, number>;
  error: string | null;
} {
  const weights: Record<string, number> = {};
  const problems = new Set<string>();
  for (const row of rows) {
    const percent = Number(row.percent);
    if (!row.ticker) problems.add(t('Pick a ticker in each row, like VWCE.XETRA.'));
    else if (row.ticker in weights) {
      problems.add(t('{ticker} is listed twice.', { ticker: row.ticker }));
    } else weights[row.ticker] = percent / 100;
    if (!(percent > 0)) problems.add(t('Give each ticker a share above 0%.'));
  }
  if (totalPercent(rows) !== 100) problems.add(t('The shares must add up to 100%.'));
  return { weights, error: problems.size ? [...problems].join(' ') : null };
}

/**
 * The tickers of a fixed mix and their shares, one per row with the total
 * under them. The new plan form and Change how it works use the same one.
 */
@Component({
  selector: 'app-plan-weights',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TickerInput, TranslatePipe],
  template: `
    <div class="mix" role="group" [attr.aria-label]="'Tickers and their shares' | t">
      @for (row of rows(); track row.id; let i = $index) {
        <div class="mix-row">
          <app-ticker-input
            [label]="'Ticker {n}' | t: { n: i + 1 }"
            [idPrefix]="idPrefix() + '-ticker-' + row.id"
            [single]="true"
            [tickers]="row.ticker ? [row.ticker] : []"
            (tickersChange)="set(row.id, 'ticker', $event[0] ?? '')"
          />
          <div class="field pct">
            <label [for]="idPrefix() + '-share-' + row.id">{{ 'Share of the mix' | t }}</label>
            <span class="with-unit">
              <input
                [id]="idPrefix() + '-share-' + row.id"
                class="input num"
                type="number"
                inputmode="decimal"
                min="0"
                max="100"
                step="any"
                [value]="row.percent"
                [attr.aria-invalid]="!!error() && (total() !== 100 || !(+row.percent > 0))"
                [attr.aria-describedby]="error() ? idPrefix() + '-mix-error' : null"
                (input)="set(row.id, 'percent', $any($event.target).value)"
              />
              <span class="unit" aria-hidden="true">%</span>
            </span>
          </div>
          @if (rows().length > 1) {
            <button
              type="button"
              class="btn btn-ghost btn-icon"
              [attr.aria-label]="t('Remove ticker {n}', { n: i + 1 })"
              (click)="remove(row.id)"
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
        <button type="button" class="btn btn-compact" (click)="add()">
          {{ 'Add a ticker' | t }}
        </button>
        <span class="num total" [class.off]="total() !== 100"
          >{{ 'Total' | t }} {{ total() }}%</span
        >
      </div>
      @if (error(); as e) {
        <div class="field">
          <span [id]="idPrefix() + '-mix-error'" class="hint error" role="alert">{{ e }}</span>
        </div>
      }
    </div>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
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
  `,
})
export class PlanWeights {
  readonly rows = model.required<MixRow[]>();
  readonly error = input<string | null>(null);
  /** Before each field's id, unique on the page. */
  readonly idPrefix = input('plan');

  protected readonly t = t;
  protected readonly total = computed(() => totalPercent(this.rows()));

  protected set(id: number, key: 'ticker' | 'percent', value: string): void {
    this.rows.update((rows) => rows.map((r) => (r.id === id ? { ...r, [key]: value } : r)));
  }

  protected add(): void {
    this.rows.update((rows) => [
      ...rows,
      { id: Math.max(-1, ...rows.map((r) => r.id)) + 1, ticker: '', percent: '' },
    ]);
  }

  protected remove(id: number): void {
    this.rows.update((rows) => rows.filter((r) => r.id !== id));
  }
}
