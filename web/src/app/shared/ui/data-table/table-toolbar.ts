import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';

import { formatNumber } from '../../../core/format/format';

export interface FacetOption {
  value: string;
  label: string;
  count: number;
}

export interface FacetGroup {
  key: string;
  label: string;
  options: readonly FacetOption[];
  /** The chosen value, or '' for All. */
  selected: string;
}

/**
 * The filter bar over a long table: a search field, one row of pills per
 * facet with "All" first, and "Showing 12 of 3,214" in a polite live
 * region. Used inside app-data-table, never alone.
 */
@Component({
  selector: 'app-table-toolbar',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="toolbar">
      @if (search()) {
        <label class="search">
          <span class="visually-hidden">Filter {{ caption() }}</span>
          <input
            class="input"
            type="search"
            [value]="query()"
            [attr.placeholder]="'Filter ' + caption().toLowerCase()"
            autocomplete="off"
            spellcheck="false"
            (input)="queryChange.emit($any($event.target).value)"
            (keydown.escape)="queryChange.emit('')"
          />
        </label>
      }
      @for (facet of facets(); track facet.key) {
        <div class="facet filter-pills" role="group" [attr.aria-label]="facet.label">
          <span class="facet-label" aria-hidden="true">{{ facet.label }}</span>
          <button
            type="button"
            class="filter-pill"
            [attr.aria-pressed]="facet.selected === ''"
            (click)="facetChange.emit({ key: facet.key, value: '' })"
          >
            All
          </button>
          @for (opt of facet.options; track opt.value) {
            <button
              type="button"
              class="filter-pill"
              [attr.aria-pressed]="facet.selected === opt.value"
              (click)="facetChange.emit({ key: facet.key, value: opt.value })"
            >
              {{ opt.label }} <span class="count">{{ opt.count }}</span>
            </button>
          }
        </div>
      }
      <p class="shown" aria-live="polite">{{ shownText() }}</p>
    </div>
  `,
  styleUrl: './table-toolbar.scss',
})
export class TableToolbar {
  readonly caption = input.required<string>();
  readonly search = input(true);
  readonly query = input('');
  readonly facets = input<readonly FacetGroup[]>([]);
  readonly shown = input.required<number>();
  readonly total = input.required<number>();
  readonly queryChange = output<string>();
  readonly facetChange = output<{ key: string; value: string }>();

  protected readonly shownText = computed(() => {
    const shown = this.shown();
    const total = this.total();
    if (shown === total) return `${formatNumber(total, { digits: 0 })} rows`;
    return `Showing ${formatNumber(shown, { digits: 0 })} of ${formatNumber(total, { digits: 0 })}`;
  });
}
