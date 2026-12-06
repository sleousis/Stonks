import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { LeaderboardRow } from '../../../api/models';
import { rowStrategyName, strategyKindName } from '../../../shared/strategy-names';
import { DataTable, TableCell, type TableColumn } from '../../../shared/ui/data-table/data-table';
import { StatusPill } from '../../../shared/ui/status-pill';
import type { Decision } from '../decision';
import { DecisionPill } from '../decision-pill';

/** A leaderboard row with its one decision. */
export interface ReviewRow extends LeaderboardRow {
  decision: Decision;
}

/**
 * The To review list: the whole row opens the strategy's Review tab, with a
 * chevron as on Strategies (F117). One decision pill and its evidence line
 * per row (F14).
 */
@Component({
  selector: 'app-review-table',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, DataTable, TableCell, DecisionPill, StatusPill],
  template: `
    <app-data-table
      class="review-table"
      [caption]="caption()"
      [rows]="rows()"
      [columns]="columns"
      [rowKey]="rowKey"
      [pageSize]="25"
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
        <app-decision-pill [decision]="r.decision" evidence />
        @if (r.review_due) {
          <app-status-pill status="warn" label="Review due" />
        }
      </ng-template>
      <ng-template appCell="open" [appCellOf]="rows()" let-r>
        <svg
          class="chev"
          viewBox="0 0 16 16"
          fill="none"
          stroke="currentColor"
          stroke-width="1.6"
          stroke-linecap="round"
          stroke-linejoin="round"
          aria-hidden="true"
        >
          <path d="m6 3.5 4.5 4.5L6 12.5" />
        </svg>
      </ng-template>
    </app-data-table>
  `,
  styleUrl: './review-table.scss',
})
export class ReviewTable {
  readonly rows = input.required<readonly ReviewRow[]>();
  readonly caption = input.required<string>();

  protected readonly columns: TableColumn<ReviewRow>[] = [
    { key: 'strategy_id', label: 'Strategy', mobile: 'title', sortable: false, help: false },
    {
      key: 'decision',
      label: 'Status',
      value: (r) => r.decision.label,
      sortable: false,
      mobile: 'inline',
      help: false,
    },
    {
      key: 'return',
      label: 'Trial return',
      value: (r) => (r.paper.days > 0 ? r.paper.total_return : null),
      format: 'signedPercent',
      tone: true,
      mobile: 'figure',
    },
    { key: 'open', label: 'Open', sortable: false, mobile: 'hide', help: false },
  ];
  protected readonly rowKey = (r: ReviewRow) => r.strategy_id;
  protected readonly name = (r: LeaderboardRow) => rowStrategyName(r) ?? r.strategy_id;
  protected readonly kind = strategyKindName;
}
