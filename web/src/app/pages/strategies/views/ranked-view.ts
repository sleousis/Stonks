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
import { UpdatedAgo, autoRefresh } from '../../../shared/auto-refresh';
import { STATUS_WORDS } from '../../../shared/governance-labels';
import { explainsNoReturn, quotable } from '../../../shared/strategy-figures';
import { keepLoaded } from '../../../shared/ui/data-table/keep-latest';
import { StrategyReturn } from '../../../shared/ui/figures-note';
import { RefreshNote } from '../../../shared/ui/refresh-note';
import { rowStrategyName, strategyKindName } from '../../../shared/strategy-names';
import { DataTable, TableCell, type TableColumn } from '../../../shared/ui/data-table/data-table';
import { AsOf, EmptyState, ErrorState, LoadingState } from '../../../shared/ui/states';
import { DECISION_ORDER, type Decision, decisionOf } from '../decision';
import { DecisionPill } from '../decision-pill';

type SortKey = NonNullable<NonNullable<GetLeaderboardData['query']>['sort']>;

/** Never by return alone (REQ-STRAT-INV-8). */
export const SORTS: readonly { id: SortKey; label: string }[] = [
  { id: 'verdict', label: msg('Verdict') },
  { id: 'sharpe', label: msg('Risk-adjusted (Sharpe)') },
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
    approved_by_override: r.approved_by_override,
    golive_passed: r.golive_passed,
    survival_passed: r.survival_passed,
    survival_total: r.survival_total,
    days: r.paper.days,
  });
}

/**
 * A rank means something only once the strategy has enough trial days to
 * judge (F2, REQ-STRAT-STATE-4).
 */
export function hasTrialResult(r: LeaderboardRow): boolean {
  return r.paper.days > 0 && quotable(r.figures);
}

/** "3 ranked, 2 too early to rank." */
export function rankedStandfirst(rows: readonly LeaderboardRow[]): string {
  if (!rows.length) return t('No strategies to rank yet.');
  const ranked = rows.filter(hasTrialResult).length;
  const waiting = rows.length - ranked;
  if (!ranked) return t('No strategy has a trial result yet, so nothing is ranked.');
  return waiting
    ? t('{ranked} ranked, {waiting} with too few trial days to rank.', { ranked, waiting })
    : t('{ranked} ranked.', { ranked });
}

/**
 * Strategies > Ranked (F2): every strategy side by side, ranked by its
 * verdict (approved and passing first), with one decision each. Every
 * return carries its source, its period and the lab trials behind it. A
 * rank shows only once a strategy has enough trial days. Each row opens the strategy page,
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
    StrategyReturn,
    RefreshNote,
    UpdatedAgo,
    LoadingState,
    AsOf,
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
      @if (!shown() && board.error()) {
        <app-error-state
          [title]="'Could not load the ranking' | t"
          [error]="board.error()"
          (retry)="board.reload()"
        />
      } @else if (!shown()) {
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
        @if (board.error()) {
          <app-refresh-note (retry)="board.reload()" />
        }
        @if (asOf(); as d) {
          <div class="as-of">
            <!-- Each row says why its own figures are old. -->
            <app-as-of [day]="d" [stale]="false" />
            <p>{{ "Trial results are paper money on each strategy's own test book." | t }}</p>
          </div>
        }
        <app-data-table
          class="ranked-table"
          [caption]="'Strategies ranked' | t"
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
          <ng-template appCell="total_return" [appCellOf]="rows()" let-r>
            <app-strategy-return [value]="r.paper.total_return" [figures]="r.figures" />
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
      /* A long name takes a second line, never the next column. */
      min-width: 8rem;
      white-space: normal;
      overflow-wrap: anywhere;
    }
    .cls {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    /* Narrower than its columns (tablets, small laptops): Days, Trades and
       Tests passed go; the strategy page shows both. Phones keep the card list. */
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
  protected readonly sort = signal<SortKey>('verdict');
  protected readonly retired = signal(false);

  protected readonly board = resource({
    params: () => ({ sort: this.sort(), include_retired: this.retired() }),
    loader: ({ params }) => this.api.leaderboard(params),
  });
  protected readonly auto = autoRefresh(() => [this.board]);
  /** The last ranking stays when a refresh fails; another order starts over. */
  protected readonly shown = keepLoaded(this.board, () => `${this.sort()} ${this.retired()}`);

  /** Ranked rows first, in the server's order; rows with no trial result after. */
  protected readonly rows = computed(() => {
    const rows = this.shown()?.rows ?? [];
    return [...rows.filter(hasTrialResult), ...rows.filter((r) => !hasTrialResult(r))];
  });
  protected readonly asOf = computed(() => this.shown()?.as_of ?? null);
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
      sortable: false,
      help: false,
    },
    {
      key: 'total_return',
      label: msg('Trial return'),
      value: (r) => (hasTrialResult(r) ? r.paper.total_return : null),
      format: 'signedPercent',
      digits: 2,
      sortable: false,
      hoist: 'never',
      mobile: 'figure',
      keepEmpty: (r) => explainsNoReturn(r.figures),
      help: 'total_return',
    },
    {
      key: 'trials',
      // How many settings the lab tried for it: a score never stands without it (P2).
      label: msg('Settings tried'),
      value: (r) => r.n_trials || (r.figures.trials ?? null),
      // An unknown count is news too: the search behind the return is not on record.
      keepEmpty: () => true,
      missing: msg('Not recorded'),
      format: 'integer',
      hoist: 'never',
      mobile: 'show',
      help: 'trials',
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
      display: (r) =>
        t('{passed} of {total}', { passed: r.survival_passed, total: r.survival_total }),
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
      const board = this.shown();
      if (board) this.lead.emit(rankedStandfirst(board.rows));
    });
  }
}
