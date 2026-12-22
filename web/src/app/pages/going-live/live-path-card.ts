import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { LiveService } from '../../api/live.service';
import type { PathItemView } from '../../api/models';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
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

export function pathTitle(item: Pick<PathItemView, 'key' | 'title'>): string {
  const known = PATH_TITLES[item.key];
  return known ? t(known) : item.title;
}

export const PATH_STATE_WORDS: Record<PathState, string> = {
  done: msg('Done'),
  todo: msg('To do'),
  waiting: msg('Waiting for your admin'),
  later: msg('Later'),
};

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
  imports: [RouterLink, StatusPill, ErrorState, LoadingState, TranslatePipe],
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
  protected readonly tone = pathTone;
  protected readonly stateWords = PATH_STATE_WORDS;
  protected readonly done = computed(() =>
    this.view.hasValue() ? this.view.value().items.filter((i) => i.state === 'done').length : 0,
  );

  protected link(item: PathItemView): PathLink | null {
    return pathLink(item.place, this.portfolioId());
  }
}
