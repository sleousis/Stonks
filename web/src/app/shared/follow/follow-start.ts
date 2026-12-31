import { Injectable, computed, inject, linkedSignal } from '@angular/core';

import type { StrategyStatus } from '../../api/models';
import { type PortfolioRef, PortfoliosService } from '../../api/portfolios.service';
import { FOLLOW_ON_PAPER, followPermission } from '../../core/auth/paper-access';
import { SessionService } from '../../core/auth/session.service';
import { t } from '../../core/i18n/translate';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { enumCodec, readStored, writeStored } from '../../core/storage/stored';

/** How a new follower starts. Approve each trade and Automatic are never starting modes. */
export type FollowMode = 'notify' | 'paper';

const STORAGE_KEY = 'stonks.follow-mode';
const CODEC = enumCodec<FollowMode>(['notify', 'paper']);
/** The starting cash of the paper portfolio a first Paper follow opens. */
export const DEFAULT_PAPER_CASH = 100000;

/**
 * How a new follow starts, the same on Get set up and on a strategy's page
 * (U-13): the mode the person used last, else Paper for someone with no
 * portfolio yet (one is opened for them and no money moves), else Alerts
 * only, so a follow never trades a portfolio unasked. The last choice is
 * kept per person on this browser.
 */
@Injectable({ providedIn: 'root' })
export class FollowStart {
  private readonly session = inject(SessionService);
  private readonly ctx = inject(PortfolioContextService);
  private readonly api = inject(PortfoliosService);

  private readonly key = computed(() => {
    const id = this.session.me()?.user_id;
    return id ? `${STORAGE_KEY}.${id}` : null;
  });
  private readonly last = linkedSignal<FollowMode | null>(() => {
    const key = this.key();
    return key ? readStored(key, CODEC, null) : null;
  });

  /** May start a follow at all. */
  readonly allowed = computed(() => this.session.can(FOLLOW_ON_PAPER));
  /** The portfolios this person may follow in: a broker's only with the Trader role. */
  readonly books = computed<PortfolioRef[]>(() =>
    this.ctx
      .options()
      .filter((p) => p.status !== 'archived' && this.session.can(followPermission('paper', p))),
  );
  /** The list has loaded and holds none of them: a Paper follow opens one first. */
  readonly opensOne = computed(() => this.ctx.state() === 'ready' && this.books().length === 0);
  /** The portfolio list has answered, so the starting mode will not flip. */
  readonly ready = computed(
    () => this.ctx.askedBefore() || !['idle', 'loading'].includes(this.ctx.state()),
  );
  readonly mode = computed<FollowMode>(() => this.last() ?? (this.opensOne() ? 'paper' : 'notify'));
  /** Where a Paper follow goes until the person picks: the portfolio shown now, else the first. */
  readonly book = computed(() => {
    const current = this.ctx.current()?.id;
    const books = this.books();
    return books.find((p) => p.id === current)?.id ?? books[0]?.id ?? '';
  });

  remember(mode: FollowMode): void {
    this.last.set(mode);
    const key = this.key();
    if (key) writeStored(key, mode, CODEC);
  }

  /** Opens the paper portfolio a first Paper follow needs, and returns its id. */
  async openPaperPortfolio(): Promise<string> {
    const made = await this.api.create({
      name: t('Paper portfolio'),
      initial_cash: DEFAULT_PAPER_CASH,
    });
    await this.ctx.load(true);
    this.ctx.select(made.id);
    return made.id;
  }
}

/** What a new follow does, in the same words wherever it was made. */
export function followedText(
  name: string,
  mode: FollowMode,
  where: string | null,
  status: StrategyStatus | null,
): string {
  if (mode === 'notify') return t('You follow {name} for alerts.', { name });
  const done = t('You follow {name} on Paper in {where}.', { name, where: where ?? '' });
  return status === 'shadow' ? `${done} ${t('It trades for you once it is approved.')}` : done;
}
