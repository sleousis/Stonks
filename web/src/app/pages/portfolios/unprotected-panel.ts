import {
  ChangeDetectionStrategy,
  Component,
  effect,
  inject,
  signal,
  untracked,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { LiveService } from '../../api/live.service';
import type { LiveStopsView, UnprotectedPositionView } from '../../api/models';
import type { PortfolioRef } from '../../api/portfolios.service';
import { formatDateTime, formatNumber, formatPercent } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { brokerWords } from '../../shared/broker-words';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { ErrorState } from '../../shared/ui/states';
import { TickerName } from '../../shared/ticker/ticker-name';

type Reason = UnprotectedPositionView['reason'];

/** The API's own sentence says why: it names the broker (eToro). */
const BROKER_CANNOT = 'broker_cannot' satisfies Reason;

/** Why a position has no stop, in one plain sentence each. */
const REASONS: Record<Exclude<Reason, typeof BROKER_CANNOT>, string> = {
  stops_off: msg('Protective stops are off.'),
  no_stop_asked: msg('You bought it with no stop price.'),
  not_placed: msg('Its stop is not placed yet. The next check places it.'),
  unconfirmed: msg('Its stop was sent, but the broker has not confirmed it.'),
  refused: msg('The broker refused its stop.'),
  ended: msg('Its stop was cancelled or ran out at the broker.'),
  partial: msg('Its stop covers only part of it.'),
  paused: msg('Trading is stopped, so no new stop goes out.'),
  option: msg('Stonks places no stops on options.'),
  outside: msg('It was not bought through Stonks. Look at your broker for its stop.'),
};

export function reasonText(p: Pick<UnprotectedPositionView, 'reason' | 'detail'>): string {
  if (p.reason === BROKER_CANNOT) return `${t(p.detail ?? '')}.`;
  const text = t(REASONS[p.reason]);
  const detail = brokerWords(p.detail);
  return detail ? `${text} ${detail}` : text;
}

/** The quantity with no stop, always positive. */
export function bareQuantity(p: Pick<UnprotectedPositionView, 'quantity' | 'covered'>): number {
  return Math.max(Math.abs(p.quantity) - p.covered, 0);
}

interface Book {
  portfolio: PortfolioRef;
  view: LiveStopsView | null;
}

/**
 * Portfolio > Portfolios: every real-money position with no confirmed stop
 * at the broker, its share of the portfolio and why (REQ-EXEC-DOWN-3).
 * While Stonks is off nothing sells these if the price falls. Nothing shows
 * for someone with no real-money portfolio.
 */
@Component({
  selector: 'app-unprotected-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TickerName, TranslatePipe, RouterLink, ModeStamp, ErrorState],
  template: `
    @if (books().length > 0) {
      <section class="page-section" aria-labelledby="unprotected-title">
        <h2 id="unprotected-title">{{ 'Positions with no stop' | t }}</h2>
        <p class="muted note">
          {{
            'A stop at your broker sells a position when its price falls too far, even while Stonks is off. These have none.'
              | t
          }}
        </p>
        @for (b of books(); track b.portfolio.id) {
          <div class="book live-frame" [attr.data-testid]="'unprotected-' + b.portfolio.id">
            <div class="head">
              <app-mode-stamp [live]="true" size="sm" />
              <h3 class="name">{{ b.portfolio.name }}</h3>
              <a
                class="btn btn-compact"
                routerLink="/going-live"
                [queryParams]="{ portfolio: b.portfolio.id }"
                fragment="stops"
                >{{ 'Protective stops' | t }}</a
              >
            </div>
            @if (!b.view) {
              <app-error-state
                [title]="'Could not load the stops of this portfolio' | t"
                [error]="loadError"
                (retry)="load()"
              />
            } @else if (b.view.unprotected.length === 0) {
              <p>{{ 'Every position has a stop the broker confirmed.' | t }}</p>
            } @else {
              <ul class="rows">
                @for (p of b.view.unprotected; track p.ticker + p.holder) {
                  <li>
                    <div class="line">
                      <strong>{{ p.ticker }}</strong> <app-ticker-name inline [ticker]="p.ticker" />
                      <span class="num">{{
                        '{n} with no stop' | t: { n: quantity(bare(p)) }
                      }}</span>
                      <span class="share num">{{
                        p.share_of_portfolio === null
                          ? ('Share not known' | t)
                          : ('{share} of the portfolio'
                            | t: { share: percent(p.share_of_portfolio) })
                      }}</span>
                    </div>
                    <p class="why">{{ reason(p) }}</p>
                    @if (p.since; as since) {
                      <p class="muted since">{{ 'Since {time}' | t: { time: time(since) } }}</p>
                    }
                  </li>
                }
              </ul>
            }
          </div>
        }
      </section>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .note,
    .why,
    .since {
      margin: 0;
      font-size: var(--text-sm);
    }
    .note {
      margin-bottom: var(--space-3);
    }
    .book {
      display: grid;
      gap: var(--space-2);
      min-width: 0;
      padding: var(--space-3) 0;
    }
    .head,
    .line {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
    .name {
      margin: 0;
      font-size: var(--text-base);
      overflow-wrap: anywhere;
    }
    .head .btn {
      min-height: 44px;
      margin-left: auto;
    }
    .rows {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .rows li {
      display: grid;
      gap: var(--space-1);
      padding: var(--space-2) 0;
      border-top: 1px solid var(--rule);
      overflow-wrap: anywhere;
    }
    .share {
      margin-left: auto;
    }
  `,
})
export class UnprotectedPanel {
  private readonly live = inject(LiveService);
  private readonly ctx = inject(PortfolioContextService);

  protected readonly loadError = new Error(t('Check your connection and try again.'));
  protected readonly books = signal<Book[]>([]);
  private generation = 0;

  protected readonly bare = bareQuantity;
  protected readonly reason = reasonText;
  protected readonly time = (v: string) => formatDateTime(v);
  protected readonly quantity = (v: number) => formatNumber(v);
  protected readonly percent = (v: number) => formatPercent(v, { digits: 1 });

  constructor() {
    effect(() => {
      this.ctx.options();
      untracked(() => void this.load());
    });
  }

  async load(): Promise<void> {
    const mine = ++this.generation;
    const real = this.ctx.options().filter((p) => p.trading === 'live');
    const books = await Promise.all(
      real.map(async (portfolio): Promise<Book> => {
        try {
          return { portfolio, view: await this.live.stops(portfolio.id) };
        } catch {
          return { portfolio, view: null };
        }
      }),
    );
    if (mine === this.generation) this.books.set(books);
  }
}
