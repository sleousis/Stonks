import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { LiveService } from '../../api/live.service';
import type { OwnerStepView, PathItemView } from '../../api/models';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { DateTimePipe, DayPipe } from '../../shared/format.pipes';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';

export type PathState = PathItemView['state'];
export type PathPlace = NonNullable<PathItemView['place']>;

export interface PathLink {
  path: string;
  fragment?: string;
  query?: Record<string, string>;
}

/** Each gate's name in console words, by its key (the server's title otherwise). */
const PATH_TITLES: Record<string, string> = {
  paper_days: msg('Paper days'),
  recent_replay: msg('Recent sessions replay cleanly'),
  go_live: msg('Approval check'),
  broker: msg('Broker connected'),
  account_checks: msg('Your account checks'),
  stage_gateway_readonly: msg('Read-only gateway stage'),
  stage_broker_paper: msg('Broker paper stage'),
  broker_paper_sessions: msg('Broker paper sessions'),
  kill_switch_drill: msg('Stop trading tested'),
  rehearsals: msg('Rehearsals'),
  allocation: msg('Allocation'),
  stage_live_small: msg('Real money stage (small)'),
};

/** The same two steps at an exchange with no paper account, by the server's title. */
const PRACTICE_TITLES: Record<string, string> = {
  'Practice stage': msg('Practice stage'),
  'Practice sessions': msg('Practice sessions'),
};

export function pathTitle(item: Pick<PathItemView, 'key' | 'title'>): string {
  const practice = PRACTICE_TITLES[item.title];
  if (practice) return t(practice);
  const known = PATH_TITLES[item.key];
  return known ? t(known) : item.title;
}

export const PATH_STATE_WORDS: Record<PathState, string> = {
  done: msg('Done'),
  todo: msg('To do'),
  waiting: msg('Waiting for your admin'),
  later: msg('Later'),
};

/** Each step Stonks cannot see, in console words, by its key (REQ-LEAD-START-2). */
const STEP_WORDS: Record<string, { title: string; detail: string }> = {
  account_funded: {
    title: msg('Broker account approved and funded'),
    detail: msg('Your broker approved the account and the money you will trade is in it.'),
  },
  second_username: {
    title: msg('A second username for Stonks'),
    detail: msg(
      'A username of its own for Stonks, with trading rights, so your own login stays yours.',
    ),
  },
  phone_approval: {
    title: msg('Login approval on your phone'),
    detail: msg("The broker's phone app approves that username's login, every week."),
  },
  market_data: {
    title: msg('Market data'),
    detail: msg(
      'Price data for each market you trade is on for that username, as a private person.',
    ),
  },
  trading_permissions: {
    title: msg('Trading permissions'),
    detail: msg('The account may trade what your strategies buy, in each market they buy it.'),
  },
  order_limits: {
    title: msg("The broker's own order limits"),
    detail: msg("The broker's limits per order are set at or below the limits Stonks keeps."),
  },
};

/** The step's title and sentence in console words (the server's otherwise). */
export function stepWords(step: Pick<OwnerStepView, 'key' | 'title' | 'detail'>): {
  title: string;
  detail: string;
} {
  const known = STEP_WORDS[step.key];
  return known
    ? { title: t(known.title), detail: t(known.detail) }
    : { title: step.title, detail: step.detail };
}

/** A guide is a path in this install's docs, read on the public repository. */
export function guideUrl(guide: string): string {
  return `https://github.com/sleousis/Stonks/blob/main/${guide}`;
}

export function pathTone(state: PathState): 'positive' | 'warn' | 'neutral' | 'info' {
  if (state === 'done') return 'positive';
  if (state === 'todo') return 'warn';
  if (state === 'waiting') return 'info';
  return 'neutral';
}

/**
 * Where an item's action is done, as a console route. `admin` has none:
 * an admin acts there, outside this person's console.
 */
export function pathLink(place: PathItemView['place'], portfolioId: string): PathLink | null {
  const here = (fragment: string): PathLink => ({
    path: '/going-live',
    fragment,
    query: { portfolio: portfolioId },
  });
  switch (place) {
    case 'follows':
      return { path: '/' };
    case 'strategies':
      return { path: '/strategies' };
    case 'plans':
      return { path: '/plans' };
    case 'connections':
      return { path: '/connections' };
    case 'profile':
      return { path: '/profile' };
    case 'stage':
      return here('stage');
    case 'allocation':
      return here('allocation');
    default:
      return null;
  }
}

/**
 * The path to real money of one portfolio (REQ-UX-MONEY-13,
 * REQ-EXEC-STAGE-12): every gate left between paper and live, in order,
 * checked by the server now. Each item has its state and the one action
 * that clears it, linked to where it is done. The first item not done is
 * marked as the next step.
 */
@Component({
  selector: 'app-live-path-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, StatusPill, ErrorState, LoadingState, TranslatePipe, DayPipe, DateTimePipe],
  templateUrl: './live-path-card.html',
  styleUrl: './live-path-card.scss',
})
export class LivePathCard {
  private readonly live = inject(LiveService);

  readonly portfolioId = input.required<string>();

  protected readonly view = resource({
    params: () => ({ id: this.portfolioId() }),
    loader: ({ params }) => this.live.path(params.id),
  });

  protected readonly title = pathTitle;
  protected readonly stepWords = stepWords;
  protected readonly guideUrl = guideUrl;
  /** The step being saved, so its box waits for the answer. */
  protected readonly saving = signal<string | null>(null);
  /** Why the last tick did not save. */
  protected readonly tickError = signal<string | null>(null);
  protected readonly tone = pathTone;
  protected readonly stateWords = PATH_STATE_WORDS;
  protected readonly done = computed(() =>
    this.view.hasValue() ? this.view.value().items.filter((i) => i.state === 'done').length : 0,
  );

  protected readonly stepsDone = computed(() =>
    this.view.hasValue() ? (this.view.value().owner_steps ?? []).filter((s) => s.done).length : 0,
  );

  protected link(item: PathItemView): PathLink | null {
    return pathLink(item.place, this.portfolioId());
  }

  /** Store the owner's mark. The answer is the whole path, checked again. */
  protected async tick(step: OwnerStepView, done: boolean): Promise<void> {
    this.saving.set(step.key);
    this.tickError.set(null);
    try {
      const next = await this.live.tickStep(this.portfolioId(), step.key, done);
      this.view.set(next);
    } catch {
      this.tickError.set(t(msg('Your answer was not saved. Try again.')));
      this.view.reload();
    } finally {
      this.saving.set(null);
    }
  }
}
