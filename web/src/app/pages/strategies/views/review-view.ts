import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  output,
  resource,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import type { BrokerInfo, LeaderboardRow } from '../../../api/models';
import { StrategiesService } from '../../../api/strategies.service';
import { SystemService } from '../../../api/system.service';
import { UpdatedAgo, autoRefresh } from '../../../shared/auto-refresh';
import {
  approvalUnreadLine,
  brokerName,
  isRealMoneyBroker,
  tradesRealMoney,
} from '../../../shared/governance';
import { keepLoaded } from '../../../shared/ui/data-table/keep-latest';
import { ModeStamp } from '../../../shared/ui/mode-stamp';
import { RefreshNote } from '../../../shared/ui/refresh-note';
import { EmptyState, ErrorState, LoadingState } from '../../../shared/ui/states';
import { realMoneyBooksLine } from '../../orders/tick-confirm';
import { DECISION_ORDER } from '../decision';
import { rowDecision } from './ranked-view';
import { type ReviewRow, ReviewTable } from './review-table';

export type { ReviewRow } from './review-table';

/** Ready first, then the rest on trial, then failed; by name inside each. */
export function reviewOrder(rows: readonly LeaderboardRow[]): ReviewRow[] {
  return rows
    .map((r) => ({ ...r, decision: rowDecision(r) }))
    .sort(
      (a, b) =>
        DECISION_ORDER[a.decision.id] - DECISION_ORDER[b.decision.id] ||
        a.strategy_id.localeCompare(b.strategy_id),
    );
}

/** The standfirst, from the queue: "2 ready to approve, 5 on trial." */
export function reviewStandfirst(rows: readonly ReviewRow[]): string {
  const onTrial = rows.filter((r) => r.status === 'shadow').length;
  if (!onTrial) return t('Nothing is on trial. Test a strategy in the lab and put it on trial.');
  const ready = rows.filter((r) => r.decision.id === 'ready').length;
  return ready
    ? t('{ready} ready to approve, {onTrial} on trial. Open one to approve it.', { ready, onTrial })
    : t('{onTrial} on trial, none ready to approve yet.', { onTrial });
}

/**
 * Strategies > To review (F2, F13, F14): the queue of strategies on
 * trial, one decision pill and one line of evidence each, the ones ready to
 * approve first. Approved strategies fold into a group below. Judging and
 * approving happen on the strategy page's Review tab. Traders and admins: the
 * host page shows the view to them, and the API checks every approval too.
 */
@Component({
  selector: 'app-review-view',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TranslatePipe,
    RouterLink,
    ReviewTable,
    RefreshNote,
    ModeStamp,
    UpdatedAgo,
    LoadingState,
    EmptyState,
    ErrorState,
  ],
  templateUrl: './review-view.html',
  styleUrl: './review-view.scss',
})
export class ReviewView {
  private readonly strategiesApi = inject(StrategiesService);
  private readonly systemApi = inject(SystemService);

  /** The data-built standfirst for the page header. */
  readonly lead = output<string>();

  protected readonly board = resource({
    loader: () => this.strategiesApi.leaderboard({ sort: 'verdict', include_retired: false }),
  });
  protected readonly broker = resource({ loader: () => this.systemApi.broker() });
  protected readonly auto = autoRefresh(() => [this.board]);

  /** The last answer stays when a refresh fails (REQ-STRAT-STATE-6). */
  protected readonly shown = keepLoaded(this.board);

  private readonly rows = computed(() => reviewOrder(this.shown()?.rows ?? []));
  /** On trial: the queue. */
  protected readonly queue = computed(() => this.rows().filter((r) => r.status === 'shadow'));
  /** Approved: folded below the queue. */
  protected readonly approved = computed(() => this.rows().filter((r) => r.status === 'active'));
  /** Approved strategies past their periodic review open the group (REQ-STRAT-MON-4). */
  protected readonly reviewsDue = computed(
    () => this.approved().filter((r) => r.review_due).length,
  );

  /** The stamp beside the money line: LIVE whenever real money can move. */
  protected readonly realMoney = tradesRealMoney;

  /** What approving does with money, in one sentence. */
  protected moneyLine(b: BrokerInfo): string {
    const broker = brokerName(b);
    if (isRealMoneyBroker(b))
      return t('Approving lets portfolios at {broker} send real orders for it.', { broker });
    if (!tradesRealMoney(b) && b.kind === 'simulated')
      return t('Approving moves no real money: orders trade paper money.');
    if (!tradesRealMoney(b))
      return t('Approving moves no real money: {broker} trades paper money.', { broker });
    return b.real_money_books === null ? approvalUnreadLine() : realMoneyBooksLine(b);
  }

  constructor() {
    effect(() => {
      if (this.shown()) this.lead.emit(reviewStandfirst(this.rows()));
    });
  }
}
