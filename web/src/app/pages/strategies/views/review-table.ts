import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { LeaderboardRow } from '../../../api/models';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { explainsNoReturn, quotable } from '../../../shared/strategy-figures';
import { rowStrategyName, strategyKindName } from '../../../shared/strategy-names';
import {
  DataTable,
  type SortState,
  TableCell,
  type TableColumn,
} from '../../../shared/ui/data-table/data-table';
import { StrategyReturn } from '../../../shared/ui/figures-note';
import { StatusPill } from '../../../shared/ui/status-pill';
import { DECISION_ORDER, type Decision } from '../decision';
import { DecisionPill } from '../decision-pill';

/** A leaderboard row with its one decision. */
export interface ReviewRow extends LeaderboardRow {
  decision: Decision;
}

/**
 * The To review list: the whole row opens the strategy's Review tab
 * (F117). One decision pill per row (F14), and the evidence behind it as
 * its own sortable columns: trial days, tests passed, trial return.
 */
@Component({
  selector: 'app-review-table',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    RouterLink,
    DataTable,
    TableCell,
    DecisionPill,
    StatusPill,
    StrategyReturn,
    TranslatePipe,
  ],
  template: `
    <app-data-table
      class="review-table"
      [caption]="caption()"
      [rows]="rows()"
      [columns]="columns"
      [rowKey]="rowKey"
      [pageSize]="25"
      [initialSort]="initialSort()"
      [empty]="emptyState"
    >
      <ng-template appCell="strategy_id" [appCellOf]="rows()" let-r>
        <span class="name-cell">
          <a
            class="row-link table-link"
            [routerLink]="['/strategies', r.strategy_id]"
            [queryParams]="{ tab: 'review' }"
            >{{ name(r) }}</a
          >
          <span class="meta">{{ kind(r.class_path) }}</span>
        </span>
      </ng-template>
      <ng-template appCell="decision" [appCellOf]="rows()" let-r>
        <app-decision-pill [decision]="r.decision" />
        @if (r.review_due) {
          <app-status-pill status="warn" [label]="'Review due' | t" />
        }
      </ng-template>
      <ng-template appCell="return" [appCellOf]="rows()" let-r>
        <app-strategy-return [value]="r.paper.total_return" [figures]="r.figures" />
      </ng-template>
    </app-data-table>
  `,
  styleUrl: './review-table.scss',
})
export class ReviewTable {
  readonly rows = input.required<readonly ReviewRow[]>();
  readonly caption = input.required<string>();

  /** Lists in their given order (ready first) unless a header is picked. */
  readonly initialSort = input<SortState | null>(null);

  protected readonly columns: TableColumn<ReviewRow>[] = [
    {
      key: 'strategy_id',
      label: msg('Strategy'),
      value: (r) => this.name(r),
      mobile: 'title',
      help: false,
    },
    {
      key: 'decision',
      label: msg('Status'),
      value: (r) => DECISION_ORDER[r.decision.id],
      // Every strategy needing more data is news, not a repeat.
      hoist: 'never',
      mobile: 'inline',
      help: false,
    },
    {
      key: 'days',
      label: msg('Trial days'),
      value: (r) => r.paper.days,
      format: 'integer',
      hoist: 'never',
      help: 'Trial days',
    },
    {
      key: 'tests',
      label: msg('Tests passed'),
      value: (r) => (r.survival_total > 0 ? r.survival_passed / r.survival_total : null),
      display: (r) =>
        t('{passed} of {total}', { passed: r.survival_passed, total: r.survival_total }),
      format: 'number',
      hoist: 'never',
      help: false,
    },
    {
      key: 'return',
      label: msg('Trial return'),
      value: (r) => (r.paper.days > 0 && quotable(r.figures) ? r.paper.total_return : null),
      keepEmpty: (r) => explainsNoReturn(r.figures),
      format: 'signedPercent',
      digits: 2,
      hoist: 'never',
      mobile: 'figure',
    },
  ];
  protected readonly rowKey = (r: ReviewRow) => r.strategy_id;
  protected get emptyState(): { title: string; message: string } {
    return { title: t('Nothing here'), message: t('No strategy is in this list.') };
  }
  protected readonly name = (r: LeaderboardRow) => rowStrategyName(r) ?? r.strategy_id;
  protected readonly kind = strategyKindName;
}
