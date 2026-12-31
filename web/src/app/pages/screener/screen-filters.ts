import { ChangeDetectionStrategy, Component, computed, input, model } from '@angular/core';

import type { MetricView } from '../../api/models';
import {
  type FilterRow,
  type ScreenRange,
  MAX_FILTERS,
  NEEDS_PLAN,
  filterRow,
  rangeText,
} from './screen-form';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/**
 * The metric filter builder: one row per bound (a metric, at least, at
 * most), grouped by price, fundamentals and calendar, with Add and Remove. The
 * screener and the rule universe form both use it, so a rule reads like a
 * screen. Percent metrics are typed in percent; `screen-form.ts` turns the
 * rows into a spec.
 */
@Component({
  selector: 'app-screen-filters',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    @if (filters().length === 0) {
      <p class="hint">{{ 'No filters yet. Add one to keep only what passes it.' | t }}</p>
    }
    <ul class="filters" [attr.aria-label]="'Metric filters' | t">
      @for (f of filters(); track f.key; let i = $index) {
        <li class="filter">
          <div class="field metric">
            <label [for]="idPrefix() + '-f-metric-' + f.key">{{
              'Metric {n}' | t: { n: i + 1 }
            }}</label>
            <select
              class="input"
              [id]="idPrefix() + '-f-metric-' + f.key"
              [attr.aria-describedby]="idPrefix() + '-f-hint-' + f.key"
              (change)="edit(f.key, { metric: $any($event.target).value })"
            >
              <option value="" [selected]="!f.metric">{{ 'Pick a metric' | t }}</option>
              <optgroup [label]="'Price' | t">
                @for (m of priceMetrics(); track m.id) {
                  <option [value]="m.id" [selected]="f.metric === m.id">{{ m.label | t }}</option>
                }
              </optgroup>
              <optgroup [label]="'Fundamentals' | t">
                @for (m of fundamentalMetrics(); track m.id) {
                  <option
                    [value]="m.id"
                    [selected]="f.metric === m.id"
                    [disabled]="fundamentalsMissing() && f.metric !== m.id"
                  >
                    {{ m.label | t }}{{ fundamentalsMissing() ? (needsPlan | t) : '' }}
                  </option>
                }
              </optgroup>
              @if (calendarMetrics().length) {
                <optgroup [label]="'Calendar' | t">
                  @for (m of calendarMetrics(); track m.id) {
                    <option [value]="m.id" [selected]="f.metric === m.id">{{ m.label | t }}</option>
                  }
                </optgroup>
              }
            </select>
            <span class="hint" [id]="idPrefix() + '-f-hint-' + f.key"
              >{{ metric(f.metric)?.description ?? '' | t }} {{ unitHint(f.metric) }}
              @if (range(f.metric); as r) {
                <span class="range">{{ r }}</span>
              }
            </span>
          </div>
          <div class="field bound">
            <label [for]="idPrefix() + '-f-min-' + f.key">{{ 'At least' | t }}</label>
            <input
              class="input num"
              type="number"
              inputmode="decimal"
              step="any"
              [id]="idPrefix() + '-f-min-' + f.key"
              [value]="f.min"
              (input)="edit(f.key, { min: $any($event.target).value })"
            />
          </div>
          <div class="field bound">
            <label [for]="idPrefix() + '-f-max-' + f.key">{{ 'At most' | t }}</label>
            <input
              class="input num"
              type="number"
              inputmode="decimal"
              step="any"
              [id]="idPrefix() + '-f-max-' + f.key"
              [value]="f.max"
              (input)="edit(f.key, { max: $any($event.target).value })"
            />
          </div>
          <button
            type="button"
            class="btn btn-ghost btn-compact remove"
            [attr.aria-label]="'Remove filter {n}' | t: { n: i + 1 }"
            (click)="remove(f.key)"
          >
            {{ 'Remove' | t }}
          </button>
        </li>
      }
    </ul>
    <div>
      <button type="button" class="btn" [disabled]="filters().length >= maxFilters" (click)="add()">
        {{ 'Add a filter' | t }}
      </button>
    </div>
  `,
  styles: `
    /* Filter rows on hairlines. In a narrow column (the screener's 320px
       builder) the metric takes the row and the bounds share the next. */
    :host {
      display: grid;
      gap: var(--space-3);
      min-width: 0;
      container-type: inline-size;
    }

    .hint {
      color: var(--muted);
      font-size: var(--text-sm);
    }

    /* The figures to type between, on their own line. */
    .range {
      display: block;
      margin-top: var(--space-1);
      color: var(--ink-2);
      font-variant-numeric: tabular-nums;
    }

    .filters {
      margin: 0;
      padding: 0;
      list-style: none;
    }

    .filters:not(:empty) {
      border-top: 1px solid var(--rule);
    }

    .filter {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: var(--space-2) var(--space-3);
      padding: var(--space-3) 0;
      border-bottom: 1px solid var(--rule);

      .metric {
        grid-column: 1 / -1;
      }

      .remove {
        grid-column: 1 / -1;
        justify-self: start;
      }
    }

    @container (min-width: 560px) {
      .filter {
        grid-template-columns: minmax(0, 2fr) minmax(0, 1fr) minmax(0, 1fr) auto;
        align-items: start;

        .metric {
          grid-column: auto;
        }

        .remove {
          grid-column: auto;
          margin-top: 1.6rem;
        }
      }
    }
  `,
})
export class ScreenFilters {
  /** The metrics to pick from (`GET /api/screener/metrics`). */
  readonly metrics = input<readonly MetricView[]>([]);
  /** Prefix for element ids, so two builders can share a page. */
  readonly idPrefix = input('sc');
  readonly filters = model<FilterRow[]>([]);
  /** No fundamentals stored: their metrics match nothing, so they are greyed out. */
  readonly fundamentalsMissing = input(false);
  /** Each metric's range among the names the screen starts from, when known. */
  readonly ranges = input<ReadonlyMap<string, ScreenRange>>(new Map());

  protected readonly maxFilters = MAX_FILTERS;
  protected readonly needsPlan = NEEDS_PLAN;
  protected readonly priceMetrics = computed(() =>
    this.metrics().filter((m) => m.group === 'price'),
  );
  protected readonly fundamentalMetrics = computed(() =>
    this.metrics().filter((m) => m.group === 'fundamental'),
  );
  protected readonly calendarMetrics = computed(() =>
    this.metrics().filter((m) => m.group === 'calendar'),
  );

  protected add(): void {
    this.filters.set([...this.filters(), filterRow()]);
  }

  protected edit(key: number, change: Partial<FilterRow>): void {
    this.filters.set(this.filters().map((f) => (f.key === key ? { ...f, ...change } : f)));
  }

  protected remove(key: number): void {
    this.filters.set(this.filters().filter((f) => f.key !== key));
  }

  protected metric(id: string): MetricView | undefined {
    return this.metrics().find((m) => m.id === id);
  }

  protected range(id: string): string {
    const range = this.ranges().get(id);
    const unit = this.metric(id)?.unit;
    return range && unit ? rangeText(range, unit) : '';
  }

  protected unitHint(id: string): string {
    const unit = this.metric(id)?.unit;
    if (unit === 'percent') return t('In percent: 8 means 8%.');
    if (unit === 'money') return t('In the instrument’s currency.');
    return '';
  }
}
