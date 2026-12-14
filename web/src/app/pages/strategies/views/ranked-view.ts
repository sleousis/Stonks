import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  output,
  resource,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import type { GetLeaderboardData, LeaderboardRow, StrategyStatus } from '../../../api/models';
import { StrategiesService } from '../../../api/strategies.service';
import { formatDate } from '../../../core/format/format';
import { UpdatedAgo, autoRefresh } from '../../../shared/auto-refresh';
import { STATUS_WORDS } from '../../../shared/governance-labels';
import { rowStrategyName, strategyKindName } from '../../../shared/strategy-names';
import { DataTable, TableCell, type TableColumn } from '../../../shared/ui/data-table/data-table';
import { EmptyState, ErrorState, LoadingState } from '../../../shared/ui/states';
import { DECISION_ORDER, type Decision, decisionOf } from '../decision';
import { DecisionPill } from '../decision-pill';

type SortKey = NonNullable<NonNullable<GetLeaderboardData['query']>['sort']>;

export const SORTS: readonly { id: SortKey; label: string }[] = [
  { id: 'sharpe', label: msg('Risk-adjusted (Sharpe)') },
  { id: 'return', label: msg('Total return') },
  { id: 'drawdown', label: msg('Smallest drop') },
  { id: 'trades', label: msg('Most trades') },
];

/** On trial, Approved or Retired: the status in the words people read. */
export function stageLabel(row: Pick<LeaderboardRow, 'status'>): string {
  const known = STATUS_WORDS[row.status as StrategyStatus];
  return known ? t(known) : row.status;
}

/** "Passed", "Failed" or "Not checked" for the approval check (vocabulary status words). */
export function goliveLabel(passed: boolean | null | undefined): string {
  if (passed === true) return t('Passed');
  if (passed === false) return t('Failed');
  return t('Not checked');
}

/** A leaderboard row's one decision and its evidence (F14). */
export function rowDecision(r: LeaderboardRow): Decision {
  return decisionOf({
    status: r.status,
    golive_passed: r.golive_passed,
    survival_passed: r.survival_passed,
    survival_total: r.survival_total,
    days: r.paper.days,
    total_return: r.paper.total_return,
  });
}

/** A rank means something only once the strategy has a trial result (F2). */
export function hasTrialResult(r: LeaderboardRow): boolean {
  return r.paper.days > 0;
}

/** "3 ranked by their trial result, 2 with no trial days yet." */
export function rankedStandfirst(rows: readonly LeaderboardRow[]): string {
  if (!rows.length) return t('No strategies to rank yet.');
  const ranked = rows.filter(hasTrialResult).length;
  const waiting = rows.length - ranked;
  if (!ranked) return t('No strategy has a trial result yet, so nothing is ranked.');
  return waiting
    ? t('{ranked} ranked by their trial result, {waiting} with no trial days yet.', {
        ranked,
        waiting,
      })
    : t('{ranked} ranked by their trial result.', { ranked });
}

/**
 * Strategies > Ranked (F2): every strategy side by side, ranked by its
 * trial result on its own test book, with one decision each. A rank shows
 * only once a strategy has trial days. Each row opens the strategy page,
 * where one strategy is judged in full.
 */
@Component({
  selector: 'app-ranked-view',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TranslatePipe,
    RouterLink,
    DataTable,
    TableCell,
    DecisionPill,
    UpdatedAgo,
    LoadingState,
    EmptyState,
    ErrorState,
  ],
  template: `
    <div class="toolbar">
      <label class="field-inline rank-by">
        <span class="field-label">{{ 'Rank by' | t }}</span>
        <select class="input" (change)="sort.set($any($event.target).value)">
          @for (s of sorts; track s.id) {
            <option [value]="s.id" [selected]="sort() === s.id">{{ s.label | t }}</option>
          }
        </select>
      </label>
      <label class="field-inline">
        <input
          type="checkbox"
          class="check"
          [checked]="retired()"
          (change)="retired.set(!retired())"
        />
        <span>{{ 'Show retired' | t }}</span>
      </label>
      <app-updated-ago class="updated" [at]="auto.updatedAt()" />
    </div>

    <section class="board" aria-labelledby="board-title">
      <h2 id="board-title" class="visually-hidden">{{ 'Ranking' | t }}</h2>
      @if (board.error(); as err) {
        <app-error-state
          [title]="'Could not load the ranking' | t"
          [error]="err"
          (retry)="board.reload()"
        />
      } @else if (!board.hasValue()) {
        <app-loading-state [label]="'Loading the ranking' | t" [rows]="5" />
      } @else if (rows().length === 0) {
        <app-empty-state
          [title]="'No strategies yet' | t"
          [message]="
            'Strategies show here once they pass their tests in the lab and go on trial.' | t
          "
        >
          <a routerLink="/lab" class="btn">{{ 'Test in the lab' | t }}</a>
        </app-empty-state>
      } @else {
        @if (asOf(); as d) {
          <p class="as-of">
            {{ 'Trial results up to' | t }} <span class="num">{{ d }}</span>{{
              ", paper money on each strategy's own test book." | t
            }}
          </p>
        }
        <app-data-table
          class="ranked-table"
          [caption]="'Strategies ranked by trial result' | t"
          [rows]="rows()"
          [columns]="columns"
          [rowKey]="rowKey"
          [pageSize]="25"
        >
          <ng-template appCell="strategy_id" [appCellOf]="rows()" let-r>
            <a [routerLink]="['/strategies', r.strategy_id]" class="name">
              <span class="num rank" [attr.aria-label]="rankLabel(r)">{{
                ranked(r) ? r.rank : ''
              }}</span>
              <span class="id">{{ name(r) }}</span>
              <span class="cls">{{ kind(r.class_path) }}</span>
            </a>
          </ng-template>
          <ng-template appCell="decision" [appCellOf]="rows()" let-r>
            <app-decision-pill [decision]="decision(r)" />
          </ng-template>
        </app-data-table>
      }
    </section>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: grid;
      gap: var(--space-4);
      min-width: 0;
    }
    .toolbar {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-5);
    }
    .updated {
      margin-left: auto;
    }
    /* Label and control on one line: the label never wraps. */
    .field-inline {
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
      min-height: var(--control-h);
      font-size: var(--text-sm);
      font-weight: var(--weight-medium);
      white-space: nowrap;
    }
    .field-label {
      flex: none;
    }
    .field-inline select {
      width: auto;
      max-width: 16rem;
    }
    .as-of {
      margin: 0 0 var(--space-2);
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .name {
      display: inline-grid;
      grid-template-columns: 1.5rem minmax(0, 1fr);
      column-gap: var(--space-2);
      align-items: baseline;
      align-content: center;
      color: var(--ink);
      text-decoration: none;
    }
    .name:hover .id,
    .name:focus-visible .id {
      text-decoration: underline;
      text-underline-offset: 3px;
    }
    .rank {
      grid-row: span 2;
      color: var(--muted);
    }
    .id {
      font-weight: var(--weight-semibold);
      overflow-wrap: anywhere;
    }
    .cls {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    /* Narrower than its columns (tablets, small laptops): Days on trial,
       Trades and Tests passed go; the strategy page shows them. Phones keep the card list. */
    .board {
      container: board / inline-size;
      min-width: 0;
    }
    @include bp.from-tablet {
      @container board (max-width: 60rem) {
        :host ::ng-deep app-data-table tr > :nth-child(n + 7) {
          display: none;
        }
      }
    }
    @include bp.phone {
      .field-inline,
      .name {
        min-height: var(--touch-min);
      }
      .field-inline.rank-by {
        flex: 1 1 100%;
      }
      .field-inline.rank-by select {
        flex: 1;
        max-width: none;
      }
      .updated {
        margin-left: 0;
      }
    }
    @include bp.coarse {
      .field-inline,
      .name {
        min-height: var(--touch-min);
      }
    }
  `,
})
export class RankedView {
  private readonly api = inject(StrategiesService);

  /** The data-built standfirst for the page header. */
  readonly lead = output<string>();

  protected readonly sorts = SORTS;
  protected readonly sort = signal<SortKey>('sharpe');
  protected readonly retired = signal(false);

  protected readonly board = resource({
    params: () => ({ sort: this.sort(), include_retired: this.retired() }),
    loader: ({ params }) => this.api.leaderboard(params),
  });
  protected readonly auto = autoRefresh(() => [this.board]);

  /** Ranked rows first, in the server's order; rows with no trial result after. */
  protected readonly rows = computed(() => {
    const rows = this.board.hasValue() ? this.board.value().rows : [];
    return [...rows.filter(hasTrialResult), ...rows.filter((r) => !hasTrialResult(r))];
  });
  protected readonly asOf = computed(() => {
    const d = this.board.hasValue() ? this.board.value().as_of : null;
    return d ? formatDate(d) : null;
  });
  private readonly decisions = computed(
    () => new Map(this.rows().map((r) => [r.strategy_id, rowDecision(r)])),
  );

  protected readonly columns: TableColumn<LeaderboardRow>[] = [
    { key: 'strategy_id', label: msg('Strategy'), mobile: 'title', sortable: false, help: false },
    {
      key: 'decision',
      label: msg('Status'),
      value: (r) => DECISION_ORDER[rowDecision(r).id],
      hoist: 'never',
      mobile: 'inline',
      help: false,
    },
    {
      key: 'total_return',
      label: msg('Trial return'),
      value: (r) => (hasTrialResult(r) ? r.paper.total_return : null),
      format: 'signedPercent',
      digits: 2,
      tone: true,
      hoist: 'never',
      mobile: 'figure',
      help: 'total_return',
    },
    {
      key: 'max_drawdown',
      label: msg('Worst drop'),
      value: (r) => (hasTrialResult(r) ? r.paper.max_drawdown : null),
      format: 'percent',
      digits: 2,
      help: 'max_drawdown',
    },
    {
      key: 'sharpe',
      label: msg('Sharpe'),
      value: (r) => (hasTrialResult(r) ? r.paper.sharpe : null),
      format: 'number',
      digits: 2,
      help: 'sharpe',
    },
    // How many settings the lab tried for it: a Sharpe never stands without it (P2).
    {
      key: 'n_trials',
      label: msg('Settings tried'),
      value: (r) => r.n_trials || null,
      format: 'integer',
      help: 'trials',
    },
    {
      key: 'days',
      label: msg('Days on trial'),
      value: (r) => r.paper.days,
      format: 'integer',
      help: false,
    },
    {
      key: 'trades',
      label: msg('Trades'),
      value: (r) => r.paper.trades + r.book_trades,
      format: 'integer',
      mobile: 'hide',
      help: false,
    },
    {
      key: 'tests',
      label: msg('Tests passed'),
      value: (r) => (r.survival_total ? r.survival_passed / r.survival_total : null),
      display: (r) => `${r.survival_passed} of ${r.survival_total}`,
      format: 'number',
      mobile: 'hide',
      help: false,
    },
  ];
  protected readonly rowKey = (r: LeaderboardRow) => r.strategy_id;
  protected readonly name = (r: LeaderboardRow) => rowStrategyName(r) ?? r.strategy_id;
  protected readonly kind = strategyKindName;
  protected readonly ranked = hasTrialResult;

  protected decision(r: LeaderboardRow): Decision {
    return this.decisions().get(r.strategy_id) ?? rowDecision(r);
  }

  protected rankLabel(r: LeaderboardRow): string {
    return hasTrialResult(r) ? t('Rank {n}', { n: r.rank }) : t('Not ranked yet');
  }

  constructor() {
    effect(() => {
      if (this.board.hasValue()) this.lead.emit(rankedStandfirst(this.board.value().rows));
    });
  }
}
