import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { Mover, TodayMarketsView } from '../../api/models';
import { oldestDay } from '../../core/format/data-day';
import { formatNumber } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { AsOf, EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { HomeStore } from './home-store';
import { type MoveRow, UNREAD, USUAL_LANE, moveRow } from './markets-view';

interface MoveGroup {
  id: string;
  title: string;
  rows: MoveRow[];
}

/**
 * What moved in what you hold and watch (REQ-UX-TODAY-12): the biggest
 * moves between the last two closes, each against that instrument's own
 * usual day, with the dated facts between the two closes under it. The
 * usual day is one lane down the list, so a bar that leaves the lane is the
 * unusual one, whatever the size of its percent. The facts are never called
 * the cause.
 */
@Component({
  selector: 'app-moves-section',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, RouterLink, AsOf, EmptyState, ErrorState, LoadingState],
  template: `
    <!-- Built in the update pass, like the breadth card: a deferred view
         fills its text a tick after it is created (axe empty-heading). -->
    @if (shown) {
      <section class="page-section" aria-labelledby="home-moves">
        <header class="section-head">
          <h2 id="home-moves">{{ 'What moved' | t }}</h2>
          <a routerLink="/calendar" class="text-link">{{ 'See what is coming up' | t }}</a>
        </header>
        @if (store.markets.error(); as err) {
          <div class="section-body">
            <app-error-state
              [title]="'Could not load what moved' | t"
              [error]="err"
              (retry)="store.markets.reload()"
            />
          </div>
        } @else if (!view()) {
          <div class="section-body">
            <app-loading-state [label]="'Loading what moved' | t" [rows]="4" />
          </div>
        } @else if (nothingFollowed()) {
          <div class="section-body">
            <app-empty-state
              compact
              [title]="'Nothing held or watched yet' | t"
              [message]="
                'Put the names you care about on a watchlist. Their moves, and the news around them, show here.'
                  | t
              "
            >
              <a class="btn" routerLink="/watchlists">{{ 'Make a watchlist' | t }}</a>
            </app-empty-state>
          </div>
        } @else {
          @if (groups().length) {
            <div class="grid head" aria-hidden="true">
              <span>{{ 'Ticker' | t }}</span>
              <span>{{ 'Against its usual day' | t }}</span>
              <span class="r">{{ 'Day change' | t }}</span>
            </div>
          }
          @for (g of groups(); track g.id) {
            <h3 class="group" [id]="'home-moves-' + g.id">{{ g.title | t }}</h3>
            <ul class="moves" [attr.aria-labelledby]="'home-moves-' + g.id">
              @for (m of g.rows; track m.ticker) {
                <li class="grid move">
                  <span class="who">
                    <a class="ticker" [routerLink]="['/charts', m.ticker]">{{ m.ticker }}</a>
                    @if (m.name) {
                      <span class="name">{{ m.name }}</span>
                    }
                  </span>
                  <span class="figures">
                    <span class="change num" [class]="m.tone">{{ m.change }}</span>
                    <span class="last num">{{ m.last }}</span>
                  </span>
                  <span class="against">
                    @if (m.gauge; as g) {
                      <span class="gauge" aria-hidden="true">
                        <span
                          class="lane"
                          [style.left.%]="lane.start"
                          [style.width.%]="lane.width"
                        ></span>
                        <span
                          class="bar"
                          [class.up]="g.up"
                          [class.broken]="g.broken"
                          [style.left.%]="g.start"
                          [style.width.%]="g.width"
                        ></span>
                      </span>
                    }
                    <span class="compare num-text">{{ m.compare }}</span>
                  </span>
                  @if (m.facts.length) {
                    <ul class="facts">
                      @for (f of m.facts; track f.kind) {
                        <li>
                          @if (f.url) {
                            <a [href]="f.url" target="_blank" rel="noopener noreferrer"
                              ><bdi>{{ f.text }}</bdi
                              ><span class="visually-hidden">
                                {{ '(opens in a new tab)' | t }}</span
                              ></a
                            >
                          } @else {
                            <bdi>{{ f.text }}</bdi>
                          }
                          @if (f.source) {
                            <bdi class="source">{{ f.source }}</bdi>
                          }
                        </li>
                      }
                    </ul>
                  }
                </li>
              }
            </ul>
          }
          <div class="notes">
            @if (hasFacts()) {
              <p>
                {{
                  'The lines under a name came out between its last two closes. They may explain the move, or not.'
                    | t
                }}
              </p>
            }
            @if (unread('prices')) {
              <p>{{ unreadText | t }}</p>
            } @else if (!groups().length) {
              <p>
                {{
                  'There are no recent prices for what you hold and watch, so nothing shows here yet.'
                    | t
                }}
              </p>
            }
            @if (unread('calendars')) {
              <p>
                {{
                  'Could not read the dates around these moves. Reload the page to try again.' | t
                }}
              </p>
            } @else if (noDates()) {
              <p>
                {{
                  'No earnings or dividend dates are stored. They come with a data plan that includes calendars.'
                    | t
                }}
              </p>
            }
            @if (rest(); as line) {
              <p>{{ line }}</p>
            }
            @if (unpriced(); as line) {
              <p>{{ line }}</p>
            }
            <app-as-of [day]="priceDay()" />
          </div>
        }
      </section>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
      min-width: 0;
    }
    .grid {
      display: grid;
      grid-template-columns: minmax(0, 1fr) 11.5rem 6.5rem;
      column-gap: var(--space-5);
    }
    .head {
      align-items: center;
      min-height: 36px;
      border-bottom: 1px solid var(--rule);
      color: var(--muted);
      font-size: var(--text-xs);
      font-weight: var(--weight-medium);
    }
    .r {
      text-align: right;
    }
    .group {
      padding: var(--space-3) 0 var(--space-1);
      color: var(--ink-2);
      font-size: var(--text-xs);
      font-weight: var(--weight-label);
    }
    .moves,
    .facts {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .move {
      grid-template-areas:
        'who against figures'
        'facts facts facts';
      align-items: center;
      padding: var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
      font-size: var(--text-md);
    }
    .who {
      grid-area: who;
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: 0 var(--space-2);
      min-width: 0;
    }
    .ticker {
      display: inline-flex;
      align-items: center;
      min-height: 28px;
      color: var(--ink);
      text-decoration: none;

      @include bp.coarse {
        min-height: var(--touch-min);
      }
    }
    .ticker:hover,
    .ticker:focus-visible {
      text-decoration: underline;
    }
    .name {
      min-width: 0;
      overflow: hidden;
      color: var(--muted);
      font-size: var(--text-sm);
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .figures {
      grid-area: figures;
      display: grid;
      justify-items: end;
      gap: 2px;
    }
    .change {
      font-weight: var(--weight-semibold);
    }
    .last,
    .compare {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .against {
      grid-area: against;
      display: grid;
      gap: 3px;
      min-width: 0;
    }
    /* One usual day each way is the lane. It stands at the same place in
       every row, so down the list it reads as one column. */
    .gauge {
      position: relative;
      display: block;
      height: 14px;
      overflow: hidden;
    }
    .gauge::before {
      content: '';
      position: absolute;
      inset: 50% 0 auto;
      border-top: 1px solid var(--rule);
    }
    .lane {
      position: absolute;
      inset-block: 0;
      border-inline: 1px solid var(--rule-control);
      background: var(--sunk);
    }
    .bar {
      position: absolute;
      top: 4px;
      height: 6px;
      min-width: 2px;
      border-radius: 1px;
      background: var(--down);
    }
    .bar.up {
      background: var(--up);
    }
    /* Past the end of the scale: the bar is cut near its end, as on an axis with a break. */
    .bar.broken::after {
      content: '';
      position: absolute;
      inset-block: -1px;
      left: 6px;
      width: 3px;
      background: var(--bg);
      transform: skewX(-20deg);
    }
    .bar.broken.up::after {
      right: 6px;
      left: auto;
    }
    .facts {
      grid-area: facts;
      display: grid;
      gap: 2px;
      padding: 2px 0 var(--space-1);
      color: var(--ink-2);
      font-size: var(--text-sm);
      line-height: 1.45;
    }
    .facts li {
      max-width: var(--measure);
      overflow-wrap: anywhere;
    }
    .facts a {
      color: inherit;
      text-decoration: underline;
      text-decoration-color: var(--rule-control);
      text-underline-offset: 3px;

      @include bp.coarse {
        display: inline-block;
        /* One line of 1.45em and this make a full touch target. */
        padding-block: calc((var(--touch-min) - 1.45em) / 2);
      }
    }
    .facts a:hover,
    .facts a:focus-visible {
      color: var(--ink);
      text-decoration-color: currentcolor;
    }
    .source {
      margin-left: var(--space-1);
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .notes {
      display: grid;
      gap: var(--space-1);
      padding-top: var(--space-3);
      color: var(--muted);
      font-size: var(--text-sm);
    }
    /* Phones: the name and the change on one line, the gauge across the row under them. */
    @include bp.phone {
      .head {
        display: none;
      }
      .move {
        grid-template-columns: minmax(0, 1fr) auto;
        grid-template-areas:
          'who figures'
          'against against'
          'facts facts';
        row-gap: var(--space-1);
        padding: var(--space-3) 0;
      }
      .against {
        /* A set width for the words, so the lane stands at one place in every row. */
        grid-template-columns: minmax(0, 1fr) 8.5rem;
        align-items: center;
        gap: var(--space-3);
      }
      .gauge + .compare {
        text-align: right;
      }
      .change {
        font-size: var(--text-lead);
      }
    }
  `,
})
export class MovesSection {
  protected readonly shown = true;
  protected readonly lane = USUAL_LANE;
  protected readonly store = inject(HomeStore);

  constructor() {
    this.store.need('markets');
  }

  protected readonly view = computed(() =>
    this.store.markets.hasValue() ? this.store.markets.value() : null,
  );
  protected readonly nothingFollowed = computed(() => {
    const v = this.view();
    return !!v && v.held + v.watched === 0;
  });
  protected readonly groups = computed<MoveGroup[]>(() => {
    const movers = this.view()?.movers ?? [];
    const group = (id: string, title: string, held: boolean): MoveGroup => ({
      id,
      title,
      rows: movers.filter((m: Mover) => m.held === held).map(moveRow),
    });
    return [
      group('held', msg('In your portfolios'), true),
      group('watched', msg('On your watchlists'), false),
    ].filter((g) => g.rows.length);
  });
  protected readonly hasFacts = computed(() =>
    this.groups().some((g) => g.rows.some((r) => r.facts.length > 0)),
  );
  /** The oldest close among the rows, so one date covers them all. */
  protected readonly priceDay = computed(() =>
    oldestDay((this.view()?.movers ?? []).map((m) => m.day)),
  );
  protected readonly unreadText = UNREAD;
  protected unread(kind: TodayMarketsView['unread'][number]): boolean {
    return !!this.view()?.unread.includes(kind);
  }
  protected readonly noDates = computed(() => !!this.view()?.missing.includes('calendars'));
  protected readonly rest = computed(() => {
    const n = this.view()?.quiet ?? 0;
    if (n === 0) return '';
    return n === 1
      ? t('1 more of your names is not listed, as its move stands out less.')
      : t('{n} more of your names are not listed, as their moves stand out less.', {
          n: formatNumber(n),
        });
  });
  /** Followed names without a recent price: the first few by name, the rest counted. */
  protected readonly unpriced = computed(() => {
    const v = this.view();
    if (!v?.unpriced_count) return '';
    const names = v.unpriced.join(', ');
    const more = v.unpriced_count - v.unpriced.length;
    return more > 0
      ? t('No recent price for {names} and {n} more.', { names, n: formatNumber(more) })
      : t('No recent price for {names}.', { names });
  });
}
