import {
  ChangeDetectionStrategy,
  Component,
  effect,
  inject,
  signal,
  untracked,
} from '@angular/core';

import { LiveService } from '../../api/live.service';
import type { DowntimeChangeView, DowntimeHoldView } from '../../api/models';
import type { PortfolioRef } from '../../api/portfolios.service';
import { formatDateTime, formatNumber } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { BusyButton } from '../../shared/ui/busy-button';
import { ModeStamp } from '../../shared/ui/mode-stamp';

/** One change while Stonks was off, in a plain sentence. */
export function changeText(c: DowntimeChangeView): string {
  const n = formatNumber(c.quantity);
  if (c.kind === 'stop_ended') {
    return t('The stop on {ticker} ended at your broker.', { ticker: c.ticker });
  }
  const price = c.price === null || c.price === undefined ? '' : formatNumber(c.price);
  if (c.side === 'sell') {
    return c.protective
      ? t('Its stop sold {n} {ticker} at {price}.', { n, ticker: c.ticker, price })
      : t('Sold {n} {ticker} at {price}.', { n, ticker: c.ticker, price });
  }
  return c.protective
    ? t('Its stop bought back {n} {ticker} at {price}.', { n, ticker: c.ticker, price })
    : t('Bought {n} {ticker} at {price}.', { n, ticker: c.ticker, price });
}

/** "1 full trading day" or "3 full trading days". */
export function missedText(sessions: number): string {
  return sessions === 1
    ? t('Stonks was off for 1 full trading day.')
    : t('Stonks was off for {n} full trading days.', { n: sessions });
}

interface Waiting {
  portfolio: PortfolioRef;
  hold: DowntimeHoldView;
}

/**
 * Portfolio > Portfolios: after Stonks was off for a full trading day, a
 * real-money portfolio still sends its sales but holds new buys until its
 * owner reads what changed and confirms (REQ-EXEC-DOWN-6). Nothing shows
 * when no real-money portfolio waits.
 */
@Component({
  selector: 'app-downtime-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, TranslatePipe, ModeStamp],
  template: `
    @if (waiting().length > 0) {
      <section class="page-section" aria-labelledby="downtime-title">
        <h2 id="downtime-title">{{ 'New buys wait for you' | t }}</h2>
        @for (w of waiting(); track w.hold.id) {
          <div class="book live-frame" [attr.data-testid]="'downtime-' + w.portfolio.id">
            <div class="head">
              <app-mode-stamp [live]="true" size="sm" />
              <h3 class="name">{{ w.portfolio.name }}</h3>
            </div>
            <p>
              {{ missed(w.hold.sessions) }}
              <span class="num">{{
                '{from} to {until}'
                  | t: { from: time(w.hold.off_from), until: time(w.hold.off_until) }
              }}</span>
            </p>
            <p class="muted note">
              {{ 'Sales still go out. New buys wait until you have read what changed.' | t }}
            </p>
            @if (w.hold.changes.length === 0) {
              <p>{{ 'Nothing was bought or sold meanwhile.' | t }}</p>
            } @else {
              <ul class="rows" [attr.aria-label]="'What changed meanwhile' | t">
                @for (c of w.hold.changes; track $index) {
                  <li>
                    <span>{{ change(c) }}</span>
                    <span class="muted num when">{{ time(c.at) }}</span>
                  </li>
                }
              </ul>
            }
            @if (failed() === w.hold.id) {
              <p class="callout" data-tone="warn" role="alert">
                {{ 'That did not go through. Check your connection and try again.' | t }}
              </p>
            }
            <button
              type="button"
              class="btn btn-primary"
              [appBusy]="busy() === w.hold.id"
              (click)="confirm(w)"
            >
              {{ busy() === w.hold.id ? ('Confirming' | t) : ('I have read it, buy again' | t) }}
            </button>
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
    .book {
      display: grid;
      gap: var(--space-2);
      min-width: 0;
      padding: var(--space-3) 0;
    }
    .book p {
      margin: 0;
      overflow-wrap: anywhere;
    }
    .note {
      font-size: var(--text-sm);
    }
    .head {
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
    .rows {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .rows li {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      padding: var(--space-2) 0;
      border-top: 1px solid var(--rule);
      overflow-wrap: anywhere;
    }
    .when {
      margin-left: auto;
      font-size: var(--text-sm);
    }
    .btn {
      justify-self: start;
      min-height: 44px;
    }
  `,
})
export class DowntimePanel {
  private readonly live = inject(LiveService);
  private readonly ctx = inject(PortfolioContextService);

  protected readonly waiting = signal<Waiting[]>([]);
  protected readonly busy = signal<number | null>(null);
  protected readonly failed = signal<number | null>(null);
  private generation = 0;

  protected readonly change = changeText;
  protected readonly missed = missedText;
  protected readonly time = (v: string) => formatDateTime(v);

  constructor() {
    effect(() => {
      this.ctx.options();
      untracked(() => void this.load());
    });
  }

  async load(): Promise<void> {
    const mine = ++this.generation;
    const real = this.ctx.options().filter((p) => p.trading === 'live');
    const found = await Promise.all(
      real.map(async (portfolio): Promise<Waiting[]> => {
        try {
          const view = await this.live.downtime(portfolio.id);
          return view.holds
            .filter((h) => h.confirmed_at === null)
            .map((hold) => ({ portfolio, hold }));
        } catch {
          return [];
        }
      }),
    );
    if (mine === this.generation) this.waiting.set(found.flat());
  }

  async confirm(w: Waiting): Promise<void> {
    this.busy.set(w.hold.id);
    this.failed.set(null);
    try {
      await this.live.confirmDowntime(w.portfolio.id, w.hold.id);
      await this.load();
    } catch {
      this.failed.set(w.hold.id);
    } finally {
      this.busy.set(null);
    }
  }
}
