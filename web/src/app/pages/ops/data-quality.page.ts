import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { StatementFlagView } from '../../api/models';
import { OperationsService } from '../../api/operations.service';
import { UpdatedAgo, autoRefresh } from '../../shared/auto-refresh';
import { keepLatest } from '../../shared/ui/data-table/keep-latest';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { PageHeader } from '../../shared/ui/page-header';
import { humanize } from '../../shared/ui/param-form/param-spec';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import { DataTabs } from '../data/data-tabs';

export const FLAGS_PAGE_SIZE = 50;
type SeverityFilter = '' | StatementFlagView['severity'];

/**
 * Statement audit flags: periods whose income statement, balance sheet or
 * cash flow failed a check (totals that do not add up, impossible values).
 * The lab preflight warns when a run's universe has `error` flags. The shown
 * page stays while the next loads, and the list reloads every minute.
 */
@Component({
  selector: 'app-data-quality-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    PageHeader,
    DataTable,
    TableCell,
    StatusPill,
    LoadingState,
    EmptyState,
    ErrorState,
    RouterLink,
    UpdatedAgo,
    TickerInput,
    DataTabs,
  ],
  template: `
    <app-page-header title="Data quality" [description]="standfirst()">
      <app-updated-ago [at]="auto.updatedAt()" />
    </app-page-header>
    <app-data-tabs />

    <section class="page-section" aria-labelledby="flags-title">
      <div class="section-head">
        <h2 id="flags-title">
          Statement flags
          @if (shown(); as p) {
            <span class="count num">{{ p.total }}</span>
          }
        </h2>
      </div>
      <!-- Filters only once there is something to filter; each applies at once (F89). -->
      @if (filtered() || (shown()?.total ?? 0) > 0) {
        <div class="filters" role="group" aria-label="Filter the flags">
          <app-ticker-input
            label="Ticker"
            idPrefix="flag-ticker"
            [single]="true"
            [allowSave]="false"
            [tickers]="ticker() ? [ticker()] : []"
            (tickersChange)="apply($event[0] ?? '')"
          />
          <div class="field">
            <label for="flag-severity">Severity</label>
            <select
              id="flag-severity"
              class="input"
              [value]="severity()"
              (change)="setSeverity($any($event.target).value)"
            >
              <option value="">All</option>
              <option value="error">Errors</option>
              <option value="warning">Warnings</option>
            </select>
          </div>
          @if (filtered()) {
            <div class="actions">
              <button type="button" class="btn btn-ghost" (click)="reset()">Show all</button>
            </div>
          }
        </div>
      }

      @let page = shown();
      @if (flags.error(); as err) {
        <app-error-state title="Could not load flags" [error]="err" (retry)="flags.reload()" />
      } @else if (!page) {
        <app-loading-state label="Loading statement flags" [rows]="5" />
      } @else if (page.items.length === 0) {
        @if (filtered()) {
          <app-empty-state title="No flags match" message="Try another ticker or severity." />
        } @else {
          <app-empty-state
            tone="good"
            title="No statement flags"
            message="Company reports are checked each time their figures are updated. Periods whose figures do not add up show here. To check a ticker, update its company reports on the Data page. That needs a data plan with company reports."
          >
            <a class="btn" routerLink="/data">Open data</a>
          </app-empty-state>
        }
      } @else {
        <app-data-table
          caption="Flagged statement periods"
          [rows]="page.items"
          [columns]="columns"
          [rowKey]="flagKey"
          [total]="page.total"
          [offset]="page.offset"
          [busy]="flags.isLoading()"
          [pageSize]="pageSize"
          (pageChange)="offset.set($event.offset)"
        >
          <ng-template appCell="ticker" [appCellOf]="page.items" let-f>
            <a
              class="ticker cell-link"
              routerLink="/data"
              [queryParams]="{ instrument: f.ticker }"
              >{{ f.ticker }}</a
            >
          </ng-template>
          <ng-template appCell="severity" [appCellOf]="page.items" let-f>
            <app-status-pill
              [status]="f.severity"
              [label]="f.severity === 'error' ? 'Error' : 'Warning'"
            />
          </ng-template>
        </app-data-table>
      }
    </section>
  `,
  styles: `
    @use 'breakpoints' as bp;
    .filters {
      display: grid;
      gap: var(--space-3);
      align-items: end;
      padding: var(--space-4) 0;
      @include bp.from-tablet {
        grid-template-columns: minmax(0, 20rem) minmax(0, 11rem) auto;
      }
    }
    .cell-link {
      font-family: var(--font-sans);
      font-weight: var(--weight-bold);
    }
    @include bp.phone {
      .cell-link {
        display: inline-flex;
        align-items: center;
        min-height: var(--touch-min);
      }
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      @include bp.phone {
        .btn {
          flex: 1;
        }
      }
    }
  `,
})
export class DataQualityPage {
  private readonly ops = inject(OperationsService);

  protected readonly pageSize = FLAGS_PAGE_SIZE;
  protected readonly ticker = signal('');
  protected readonly severity = signal<SeverityFilter>('');
  protected readonly offset = signal(0);
  protected readonly filtered = computed(() => !!this.ticker() || !!this.severity());

  protected readonly flags = resource({
    params: () => ({
      ticker: this.ticker() || null,
      severity: this.severity() || null,
      limit: FLAGS_PAGE_SIZE,
      offset: this.offset(),
    }),
    loader: ({ params }) => this.ops.statementFlags(params),
  });
  /** The last loaded page stays on screen while the next one loads. */
  protected readonly shown = keepLatest(this.flags);
  protected readonly auto = autoRefresh(() => [this.flags]);

  /** One sentence from the list: how many periods failed a check. */
  protected readonly standfirst = computed(() => {
    const page = this.shown();
    const words = 'Lab runs warn when their tickers have errors here.';
    if (!page) return `Company reports whose figures do not add up. ${words}`;
    if (page.total === 0) {
      return this.filtered()
        ? 'No company report in this filter has figures that do not add up.'
        : 'Every company report we hold adds up.';
    }
    const n = page.total === 1 ? '1 report period has' : `${page.total} report periods have`;
    return `${n} figures that do not add up${this.filtered() ? ' in this filter' : ''}. ${words}`;
  });

  protected readonly flagKey = (f: StatementFlagView) =>
    `${f.ticker}|${f.period_end}|${f.frequency}|${f.check_id}`;

  protected readonly columns: TableColumn<StatementFlagView>[] = [
    { key: 'ticker', label: 'Ticker', mobile: 'title' },
    { key: 'check_id', label: 'Check', value: (f) => humanize(f.check_id), priority: 1 },
    {
      key: 'severity',
      label: 'Severity',
      value: (f) => (f.severity === 'error' ? 'Error' : 'Warning'),
      mobile: 'inline',
    },
    { key: 'period_end', label: 'Period end', format: 'date', mobile: 'figure' },
    { key: 'frequency', label: 'Frequency', value: (f) => humanize(f.frequency) },
    { key: 'detail', label: 'Detail', priority: 3, group: 'What does not add up' },
    { key: 'flagged_at', label: 'Flagged', format: 'datetime', priority: 3, group: 'When' },
  ];

  protected apply(ticker: string): void {
    this.ticker.set(ticker.trim().toUpperCase());
    this.offset.set(0);
  }

  protected setSeverity(value: SeverityFilter): void {
    this.severity.set(value);
    this.offset.set(0);
  }

  protected reset(): void {
    this.ticker.set('');
    this.severity.set('');
    this.offset.set(0);
  }
}
