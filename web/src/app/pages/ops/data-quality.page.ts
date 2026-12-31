import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { queryPage } from '../../core/router/url-state';
import type { StatementFlagView } from '../../api/models';
import { OperationsService } from '../../api/operations.service';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { UpdatedAgo, autoRefresh } from '../../shared/auto-refresh';
import { FirstView } from '../../shared/first-view';
import { BusyButton } from '../../shared/ui/busy-button';
import { keepRows, loadedAt } from '../../shared/ui/data-table/keep-latest';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { PageHeader } from '../../shared/ui/page-header';
import { humanize } from '../../shared/ui/param-form/param-spec';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import { DataTabs } from '../data/data-tabs';
import { QualityDaysPanel } from '../data/quality-days-panel';
import { SetAsidePanel } from '../data/set-aside-panel';

export const FLAGS_PAGE_SIZE = 50;
type SeverityFilter = '' | StatementFlagView['severity'];

/**
 * Statement audit flags: periods whose income statement, balance sheet or
 * cash flow failed a check (totals that do not add up, impossible values).
 * The lab preflight warns when a run's universe has `error` flags. The shown
 * page stays while the next loads, and the list reloads every minute.
 * Prices the checks set aside follow in their own list (REQ-DATA-QUAL-11).
 */
@Component({
  selector: 'app-data-quality-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    FirstView,
    BusyButton,
    PageHeader,
    DataTable,
    TableCell,
    StatusPill,
    LoadingState,
    EmptyState,
    ErrorState,
    RefreshNote,
    RouterLink,
    UpdatedAgo,
    TickerInput,
    DataTabs,
    QualityDaysPanel,
    SetAsidePanel,
    TranslatePipe,
  ],
  template: `
    <app-page-header
      [title]="'Data quality' | t"
      [description]="first.ready() ? standfirst() : waiting()"
    >
      <app-updated-ago [at]="auto.updatedAt()" />
    </app-page-header>
    <app-data-tabs />
    <app-first-view #first [label]="'Loading statement flags' | t" [reads]="[flags]">
      <section class="page-section" aria-labelledby="flags-title">
        <div class="section-head">
          <h2 id="flags-title">
            {{ 'Statement flags' | t }}
            @if (shown(); as p) {
              <span class="count num">{{ p.total }}</span>
            }
          </h2>
        </div>
        <!-- Filters only once there is something to filter; each applies at once (F89). -->
        @if (filtered() || (shown()?.total ?? 0) > 0) {
          <div class="filters" role="group" [attr.aria-label]="'Filter the flags' | t">
            <app-ticker-input
              [label]="'Ticker' | t"
              idPrefix="flag-ticker"
              [single]="true"
              [allowSave]="false"
              [tickers]="ticker() ? [ticker()] : []"
              (tickersChange)="apply($event[0] ?? '')"
            />
            <div class="field">
              <label for="flag-severity">{{ 'Severity' | t }}</label>
              <select
                id="flag-severity"
                class="input"
                [value]="severity()"
                (change)="setSeverity($any($event.target).value)"
              >
                <option value="">{{ 'All' | t }}</option>
                <option value="error">{{ 'Errors' | t }}</option>
                <option value="warning">{{ 'Warnings' | t }}</option>
              </select>
            </div>
            @if (filtered()) {
              <div class="actions">
                <button type="button" class="btn btn-ghost" (click)="reset()">
                  {{ 'Show all' | t }}
                </button>
              </div>
            }
          </div>
        }
        @if ((shown()?.total ?? 0) > 0 || reviewed()) {
          <label class="check">
            <input
              type="checkbox"
              id="flag-reviewed"
              [checked]="reviewed()"
              (change)="showReviewed($any($event.target).checked)"
            />
            <span>{{ 'Also show reviewed flags' | t }}</span>
          </label>
        }

        @let page = shown();
        @if (page && flags.error()) {
          <app-refresh-note [at]="readAt()" (retry)="flags.reload()" />
        }
        @if (page ? null : flags.error(); as err) {
          <app-error-state
            [title]="'Could not load flags' | t"
            [error]="err"
            (retry)="flags.reload()"
          />
        } @else if (!page) {
          <app-loading-state [label]="'Loading statement flags' | t" [rows]="5" />
        } @else if (page.items.length === 0) {
          @if (filtered()) {
            <app-empty-state
              [title]="'No flags match' | t"
              [message]="'Try another ticker or severity.' | t"
            />
          } @else {
            <app-empty-state
              tone="good"
              [title]="'No statement flags' | t"
              [message]="
                'Company reports are checked each time their figures are updated. Periods whose figures do not add up show here. To check a ticker, update its company reports on the Data page. That needs a data plan with company reports.'
                  | t
              "
            >
              <a class="btn" routerLink="/data">{{ 'Open data' | t }}</a>
              @if (!reviewed()) {
                <button type="button" class="btn btn-ghost" (click)="showReviewed(true)">
                  {{ 'Show reviewed flags' | t }}
                </button>
              }
            </app-empty-state>
          }
        } @else {
          <app-data-table
            [caption]="'Flagged statement periods' | t"
            [rows]="page.items"
            [columns]="columns()"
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
                [label]="f.severity === 'error' ? ('Error' | t) : ('Warning' | t)"
              />
              @if (f.reviewed_at) {
                <span class="seen">{{ 'Reviewed' | t }}</span>
              }
            </ng-template>
            @if (session.isAdmin()) {
              <ng-template appCell="actions" [appCellOf]="page.items" let-f>
                @if (!f.reviewed_at) {
                  <button
                    type="button"
                    class="btn btn-compact"
                    [appBusy]="busy()"
                    [attr.aria-label]="
                      'Mark reviewed: {check} of {ticker}'
                        | t: { check: checkName(f), ticker: f.ticker }
                    "
                    (click)="review(f)"
                  >
                    {{ 'Mark reviewed' | t }}
                  </button>
                }
              </ng-template>
            }
          </app-data-table>
        }
      </section>

      <app-quality-days-panel />
      <app-set-aside-panel />
    </app-first-view>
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
    .check {
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
      min-height: var(--touch-min);
    }
    .seen {
      display: block;
      margin-top: var(--space-1);
      color: var(--muted);
      font-size: var(--text-xs);
    }
    @include bp.phone {
      .btn-compact {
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
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  protected readonly session = inject(SessionService);

  protected readonly pageSize = FLAGS_PAGE_SIZE;
  protected readonly ticker = signal('');
  protected readonly severity = signal<SeverityFilter>('');
  /** Also the flags an admin marked as reviewed (REQ-DATA-QUAL-17). */
  protected readonly reviewed = signal(false);
  protected readonly busy = signal(false);
  protected readonly offset = queryPage('page', FLAGS_PAGE_SIZE);
  protected readonly filtered = computed(() => !!this.ticker() || !!this.severity());

  protected readonly flags = resource({
    params: () => ({
      ticker: this.ticker() || null,
      severity: this.severity() || null,
      include_reviewed: this.reviewed() || undefined,
      limit: FLAGS_PAGE_SIZE,
      offset: this.offset(),
    }),
    loader: ({ params }) => this.ops.statementFlags(params),
  });
  /** The last loaded page stays on screen while the next one loads. */
  protected readonly shown = keepRows(this.flags, () =>
    [this.ticker(), this.severity(), this.reviewed()].join('|'),
  );
  protected readonly readAt = loadedAt(this.flags);
  protected readonly auto = autoRefresh(() => [this.flags]);

  /** One sentence from the list: how many periods failed a check. */
  /** The standfirst before the flags are read. */
  protected readonly waiting = computed(
    () =>
      `${t('Company reports whose figures do not add up.')} ${t('Lab runs warn when their tickers have errors here.')}`,
  );
  protected readonly standfirst = computed(() => {
    const page = this.shown();
    const words = t('Lab runs warn when their tickers have errors here.');
    if (!page) return this.waiting();
    if (page.total === 0) {
      return this.filtered()
        ? t('No company report in this filter has figures that do not add up.')
        : t('No company report we hold needs a look.');
    }
    const n = page.total;
    const one = n === 1;
    const lead = this.filtered()
      ? one
        ? t('1 report period has figures that do not add up in this filter.')
        : t('{n} report periods have figures that do not add up in this filter.', { n })
      : one
        ? t('1 report period has figures that do not add up.')
        : t('{n} report periods have figures that do not add up.', { n });
    return `${lead} ${words}`;
  });

  protected readonly flagKey = (f: StatementFlagView) =>
    `${f.ticker}|${f.period_end}|${f.frequency}|${f.check_id}`;

  protected readonly checkName = (f: StatementFlagView) => t(humanize(f.check_id));

  protected readonly columns = computed<TableColumn<StatementFlagView>[]>(() =>
    this.session.isAdmin()
      ? [
          ...this.facts,
          { key: 'actions', label: msg('Actions'), sortable: false, value: () => null },
        ]
      : this.facts,
  );
  private readonly facts: TableColumn<StatementFlagView>[] = [
    { key: 'ticker', label: msg('Ticker'), mobile: 'title' },
    { key: 'check_id', label: msg('Check'), value: (f) => this.checkName(f), priority: 1 },
    {
      key: 'severity',
      label: msg('Severity'),
      value: (f) => (f.severity === 'error' ? t('Error') : t('Warning')),
      mobile: 'inline',
    },
    { key: 'period_end', label: msg('Period end'), format: 'date', mobile: 'figure' },
    { key: 'frequency', label: msg('Frequency'), value: (f) => t(humanize(f.frequency)) },
    { key: 'detail', label: msg('Detail'), priority: 3, group: msg('What does not add up') },
    {
      key: 'flagged_at',
      label: msg('Flagged'),
      format: 'datetime',
      priority: 3,
      group: msg('When'),
    },
    {
      key: 'reviewed_at',
      label: msg('Reviewed'),
      format: 'datetime',
      missing: msg('Not yet'),
      priority: 3,
      group: msg('Review'),
    },
    {
      key: 'review_reason',
      label: msg('Why it can stay'),
      missing: msg('Not reviewed'),
      priority: 3,
      group: msg('Review'),
    },
  ];

  protected apply(ticker: string): void {
    this.ticker.set(ticker.trim().toUpperCase());
    this.offset.set(0);
  }

  protected setSeverity(value: SeverityFilter): void {
    this.severity.set(value);
    this.offset.set(0);
  }

  protected showReviewed(on: boolean): void {
    this.reviewed.set(on);
    this.offset.set(0);
  }

  /** Admins: the flag leaves the list until its figures change. */
  protected async review(f: StatementFlagView): Promise<void> {
    if (this.busy()) return;
    const reason = await this.confirm.confirmWithReason({
      title: t('Mark this flag as reviewed?'),
      message: t(
        '{check} of {ticker}, {period}. It leaves the list for everyone until its figures change. Lab runs still warn about errors.',
        { check: this.checkName(f), ticker: f.ticker, period: f.period_end },
      ),
      confirmLabel: t('Mark reviewed'),
    });
    if (reason === null) return;
    this.busy.set(true);
    try {
      await this.ops.reviewStatementFlag({
        ticker: f.ticker,
        period_end: f.period_end,
        frequency: f.frequency,
        check_id: f.check_id,
        reason,
      });
      this.toasts.success(t('Marked as reviewed.'));
      this.flags.reload();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }

  protected reset(): void {
    this.ticker.set('');
    this.severity.set('');
    this.offset.set(0);
  }
}
