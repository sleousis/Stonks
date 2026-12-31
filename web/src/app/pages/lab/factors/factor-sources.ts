import {
  ChangeDetectionStrategy,
  Component,
  inject,
  input,
  linkedSignal,
  signal,
} from '@angular/core';

import { FactorsService } from '../../../api/factors.service';
import type { FactorSourcesView, ValueSourceView } from '../../../api/models';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { BusyButton } from '../../../shared/ui/busy-button';
import { DataTable, type TableColumn } from '../../../shared/ui/data-table/data-table';
import { ErrorState } from '../../../shared/ui/states';

// The same words as the evidence section of lab results.
const STATEMENT = {
  income_statement: msg('income statement'),
  balance_sheet: msg('balance sheet'),
  cash_flow_statement: msg('cash flow statement'),
} as Record<string, string>;

export const GRADE = {
  as_filed: msg('read from the filing'),
  seen_live: msg('kept at filing'),
  loaded_later: msg('loaded later'),
  date_assumed: msg('date assumed'),
} as Record<string, string>;

/** A table cell starts with a capital, in either language. */
function cap(text: string): string {
  return text.charAt(0).toLocaleUpperCase() + text.slice(1);
}

/** A line item's stored name in everyday words ("net_income" reads "net income"). */
export function itemName(item: string): string {
  return item.replace(/_/g, ' ');
}

/**
 * Where the statement figures behind one name's factor value came from
 * (REQ-LEAD-HIST-12): each figure from the SEC filing itself, or from the
 * data vendor where the SEC data has none, with how sure the date is.
 */
@Component({
  selector: 'app-factor-sources',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, DataTable, ErrorState, TranslatePipe],
  template: `
    <details class="sources">
      <summary>{{ 'Where the figures come from' | t }}</summary>
      <div class="body">
        <p class="muted small">
          {{
            'Each figure comes from the filing the company made with the SEC where there is one, and from the data vendor where there is not.'
              | t
          }}
        </p>
        <form class="row" novalidate (submit)="$event.preventDefault(); show()">
          <div class="field">
            <label for="fs-ticker">{{ 'Name' | t }}</label>
            <select
              id="fs-ticker"
              class="input"
              [value]="ticker()"
              (change)="ticker.set($any($event.target).value)"
            >
              @for (name of tickers(); track name) {
                <option [value]="name">{{ name }}</option>
              }
            </select>
          </div>
          <button class="btn" type="submit" [disabled]="!ticker()" [appBusy]="loading()">
            {{ loading() ? ('Loading sources' | t) : ('Show sources' | t) }}
          </button>
        </form>
        @if (error(); as err) {
          <app-error-state
            [title]="'Could not load the sources' | t"
            [error]="err"
            (retry)="show()"
          />
        } @else if (view(); as v) {
          @if (v.sources.length === 0) {
            <p class="muted small" role="status">
              {{
                'No statement figures for {name} on {date}.' | t: { name: v.ticker, date: v.as_of }
              }}
            </p>
          } @else {
            <app-data-table
              [caption]="'Sources for {name} on {date}' | t: { name: v.ticker, date: v.as_of }"
              [rows]="v.sources"
              [columns]="columns"
              [rowKey]="key"
              [pageSize]="25"
            />
          }
        }
      </div>
    </details>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    summary {
      cursor: pointer;
      font-weight: 600;
      min-height: 44px;
      display: flex;
      align-items: center;
    }
    .body {
      display: grid;
      gap: var(--space-3);
      padding-block-start: var(--space-2);
      min-width: 0;
    }
    .row {
      display: flex;
      flex-wrap: wrap;
      align-items: flex-end;
      gap: var(--space-3);
    }
    .small {
      margin: 0;
      font-size: var(--text-sm);
      max-width: var(--measure);
    }
  `,
})
export class FactorSources {
  private readonly factors = inject(FactorsService);

  readonly factor = input.required<string>();
  readonly asOf = input.required<string>();
  /** The names that had a value, best first; the first is picked. */
  readonly tickers = input.required<readonly string[]>();

  protected readonly ticker = linkedSignal(() => this.tickers()[0] ?? '');
  protected readonly loading = signal(false);
  protected readonly error = signal<unknown>(null);
  protected readonly view = signal<FactorSourcesView | null>(null);

  protected readonly key = (s: ValueSourceView) =>
    `${s.statement}|${s.period_end}|${s.frequency}|${s.line_item}`;
  protected readonly columns: TableColumn<ValueSourceView>[] = [
    {
      key: 'line_item',
      label: msg('Figure'),
      mobile: 'title',
      help: false,
      value: (s) => itemName(s.line_item),
    },
    {
      key: 'statement',
      label: msg('Statement'),
      help: false,
      facet: true,
      value: (s) => cap(t(STATEMENT[s.statement] ?? s.statement)),
    },
    { key: 'period_end', label: msg('Period end'), format: 'date', help: false },
    {
      key: 'frequency',
      label: msg('Period'),
      help: false,
      value: (s) => (s.frequency === 'Q' ? t('Quarter') : t('Year')),
    },
    {
      key: 'source',
      label: msg('Source'),
      help: false,
      facet: true,
      value: (s) => (s.source === 'sec' ? t('SEC filing') : t('Data vendor')),
    },
    {
      key: 'accession_number',
      label: msg('Filing'),
      help: false,
      ticker: true,
      missing: () => t('Vendor'),
    },
    { key: 'filing_date', label: msg('Filed'), format: 'date', help: false },
    {
      key: 'grade',
      label: msg('How sure'),
      help: false,
      facet: true,
      value: (s) => (s.grade ? cap(t(GRADE[s.grade] ?? s.grade)) : null),
      missing: () => t('Not graded'),
    },
  ];

  async show(): Promise<void> {
    const ticker = this.ticker();
    if (!ticker) return;
    this.loading.set(true);
    this.error.set(null);
    try {
      this.view.set(
        await this.factors.sources({ factor: this.factor(), ticker, as_of: this.asOf() }),
      );
    } catch (err) {
      this.view.set(null);
      this.error.set(err);
    } finally {
      this.loading.set(false);
    }
  }
}
