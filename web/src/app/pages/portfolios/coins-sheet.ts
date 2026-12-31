import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { CoinHoldingView, CryptoFeesView, PortfolioCoinsView } from '../../api/models';
import { type PortfolioRef, PortfoliosService } from '../../api/portfolios.service';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import {
  formatDateTime,
  formatMoney,
  formatPercent,
  formatQuantity,
} from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { Sheet } from '../../shared/ui/sheet';
import { ErrorState, LoadingState } from '../../shared/ui/states';

/** "BTC" for `BTC-EUR.CC`. */
export function coinName(ticker: string): string {
  return ticker.replace(/-[A-Z0-9]+\.CC$/, '');
}

/** What an exchange charges, in one line. */
export function feeWords(f: CryptoFeesView, currency: string | null): string {
  const pct = (bps: number) => formatPercent(bps / 10_000);
  const line = t('{taker} for a market order, {maker} for a limit order that waits.', {
    taker: pct(f.taker_bps),
    maker: pct(f.maker_bps),
  });
  if (!f.minimum) return line;
  const least = formatMoney(f.minimum, { currency });
  return f.max_fraction === null
    ? `${line} ${t('At least {least}.', { least })}`
    : `${line} ${t('At least {least}, but never above {most} of the order.', {
        least,
        most: formatPercent(f.max_fraction),
      })}`;
}

/**
 * What a portfolio does with coins (REQ-LEAD-COIN-1, -13, -17): the currency
 * they trade in, the exchange whose fees they pay, and at a connected
 * exchange the coins Stonks did not buy. The page hosts one and calls
 * `open(portfolio)`.
 */
@Component({
  selector: 'app-coins-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, RouterLink, Sheet, ErrorState, LoadingState],
  template: `
    <app-sheet
      [open]="!!book()"
      labelledBy="coins-title"
      describedBy="coins-message"
      (dismiss)="close()"
    >
      @if (book(); as p) {
        <form class="sheet-form" novalidate (submit)="$event.preventDefault(); save()">
          <h2 id="coins-title">{{ 'Coins in {name}' | t: { name: p.name } }}</h2>
          @if (failed(); as err) {
            <app-error-state
              [title]="'Could not load the coins' | t"
              [error]="err"
              (retry)="open(p)"
            />
          } @else if (view(); as v) {
            @if (v.exchange; as exchange) {
              <p id="coins-message" class="sheet-message">
                {{
                  'Coins here trade in {currency} and pay the fees of {exchange}. Both come from the connection.'
                    | t: { currency: v.quote_currency ?? '', exchange }
                }}
                <a [routerLink]="['/connections', v.connection_id]" (click)="close()">{{
                  'See the connection' | t
                }}</a>
              </p>
              <section aria-labelledby="coins-held">
                <h3 id="coins-held">{{ 'What the account holds' | t }}</h3>
                @if (v.holdings.length) {
                  <ul>
                    @for (h of v.holdings; track h.ticker) {
                      <li>
                        <div class="coin">
                          <strong>{{ name(h) }}</strong>
                          <span class="num">{{ quantity(h.quantity) }}</span>
                          <span class="num worth">{{ worth(h) }}</span>
                        </div>
                        @if (h.managed) {
                          <p>
                            {{
                              'Your strategies may sell {quantity}.'
                                | t: { quantity: quantity(h.managed) }
                            }}
                          </p>
                        }
                        @if (h.outside) {
                          <p>
                            {{
                              '{quantity} came from outside Stonks. Stonks never sells it.'
                                | t: { quantity: quantity(h.outside) }
                            }}
                          </p>
                        }
                        <div class="moves">
                          @if (h.outside) {
                            <button
                              type="button"
                              class="btn btn-compact"
                              [disabled]="busy() || !canManage()"
                              [attr.aria-label]="'Let Stonks manage {coin}' | t: { coin: name(h) }"
                              (click)="handOver(h)"
                            >
                              {{ 'Let Stonks manage it' | t }}
                            </button>
                          }
                          @if (h.adopted) {
                            <button
                              type="button"
                              class="btn btn-ghost btn-compact"
                              [disabled]="busy() || !canManage()"
                              [attr.aria-label]="'Take back {coin}' | t: { coin: name(h) }"
                              (click)="takeBack(h)"
                            >
                              {{ 'Take back {quantity}' | t: { quantity: quantity(h.adopted) } }}
                            </button>
                          }
                        </div>
                      </li>
                    }
                  </ul>
                } @else {
                  <p class="hint">
                    {{
                      (v.holdings_at ? 'No coins.' : 'Nothing read yet. Sync the connection first.')
                        | t
                    }}
                  </p>
                }
                @if (v.holdings_at; as at) {
                  <p class="read">{{ 'Read {time}.' | t: { time: when(at) } }}</p>
                }
              </section>
            } @else {
              <p id="coins-message" class="sheet-message">
                {{
                  'This applies when a strategy or you buy coins here. You can always sell what you hold.'
                    | t
                }}
              </p>
              <div class="field">
                <label for="coins-currency">{{ 'Buy coins in' | t }}</label>
                <select
                  id="coins-currency"
                  class="input"
                  aria-describedby="coins-currency-hint"
                  (change)="currency.set($any($event.target).value)"
                >
                  <option value="" [selected]="!currency()">{{ 'Any currency' | t }}</option>
                  @for (c of v.quote_currencies; track c) {
                    <option [value]="c" [selected]="currency() === c">{{ c }}</option>
                  }
                </select>
                <span id="coins-currency-hint" class="hint">{{
                  'A coin has its own price in each currency. With one chosen, Stonks buys no coin priced in another.'
                    | t
                }}</span>
              </div>
              <div class="field">
                <label for="coins-fees">{{ 'Pay the fees of' | t }}</label>
                <select
                  id="coins-fees"
                  class="input"
                  aria-describedby="coins-fees-hint"
                  (change)="fees.set($any($event.target).value)"
                >
                  <option value="" [selected]="!fees()">
                    {{ 'No exchange yet, use the highest fee' | t }}
                  </option>
                  @for (f of v.fee_exchanges; track f.name) {
                    <option [value]="f.name" [selected]="fees() === f.name">{{ f.label }}</option>
                  }
                </select>
                <span id="coins-fees-hint" class="hint">{{
                  feeHint() ?? ('Paper trades and tests of this portfolio pay these fees.' | t)
                }}</span>
              </div>
            }
          } @else {
            <app-loading-state [label]="'Loading the coins' | t" [rows]="3" />
          }
          <div class="sheet-actions">
            @if (view()?.exchange) {
              <button type="button" class="btn" (click)="close()">{{ 'Close' | t }}</button>
            } @else {
              <button type="button" class="btn" (click)="close()">{{ 'Cancel' | t }}</button>
              <button type="submit" class="btn btn-primary" [disabled]="!view() || busy()">
                {{ 'Save' | t }}
              </button>
            }
          </div>
        </form>
      }
    </app-sheet>
  `,
  styles: `
    h3 {
      margin: 0 0 var(--space-2);
      font-size: var(--text-md);
    }
    ul {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    li {
      display: grid;
      gap: var(--space-1);
      padding: var(--space-3) 0;
      border-top: 1px solid var(--line);
    }
    li p,
    .read {
      margin: 0;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .coin {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-1) var(--space-3);
      align-items: baseline;
    }
    .worth {
      margin-inline-start: auto;
    }
    .moves {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      margin-top: var(--space-1);
    }
  `,
})
export class CoinsSheet {
  private readonly api = inject(PortfoliosService);
  private readonly confirm = inject(ConfirmService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);

  protected readonly book = signal<PortfolioRef | null>(null);
  protected readonly view = signal<PortfolioCoinsView | null>(null);
  protected readonly failed = signal<unknown>(null);
  protected readonly currency = signal('');
  protected readonly fees = signal('');
  protected readonly busy = signal(false);
  protected readonly canManage = computed(() => this.session.can('portfolio.manage'));

  protected readonly feeHint = computed(() => {
    const found = this.view()?.fee_exchanges.find((f) => f.name === this.fees());
    return found ? feeWords(found, this.currency() || null) : null;
  });

  protected readonly quantity = formatQuantity;
  protected readonly when = formatDateTime;
  protected name(h: CoinHoldingView): string {
    return coinName(h.ticker);
  }
  protected worth(h: CoinHoldingView): string {
    return h.price === null ? '' : formatMoney(h.quantity * h.price, { currency: h.currency });
  }

  async open(p: PortfolioRef): Promise<void> {
    this.view.set(null);
    this.failed.set(null);
    this.book.set(p);
    try {
      const v = await this.api.coins(p.id);
      // Closed, or opened for another portfolio, while this one loaded.
      if (this.book() !== p) return;
      this.currency.set(v.quote_currency ?? '');
      this.fees.set(v.fee_exchange ?? '');
      this.view.set(v);
    } catch (err) {
      if (this.book() === p) this.failed.set(err);
    }
  }

  protected close(): void {
    this.book.set(null);
  }

  protected async save(): Promise<void> {
    const p = this.book();
    const v = this.view();
    if (!p || !v || v.exchange || this.busy()) return;
    this.busy.set(true);
    try {
      await this.api.setCoins(p.id, {
        quote_currency: this.currency() || null,
        fee_exchange: this.fees() || null,
      });
      this.close();
      this.toasts.success(t('Saved how {name} trades coins.', { name: p.name }));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }

  protected async handOver(h: CoinHoldingView): Promise<void> {
    const what = { quantity: formatQuantity(h.outside), coin: coinName(h.ticker) };
    const ok = await this.confirm.confirm({
      title: t('Let Stonks manage {quantity} {coin}?', what),
      message: t(
        'Your strategies in this portfolio may then sell these coins, like the ones they bought. No order goes out now.',
      ),
      points: [t('You can take back what has not been sold.')],
      confirmLabel: t('Let Stonks manage it'),
    });
    if (ok) await this.move(h, h.outside, 'adopt');
  }

  protected async takeBack(h: CoinHoldingView): Promise<void> {
    await this.move(h, h.adopted, 'release');
  }

  private async move(
    h: CoinHoldingView,
    quantity: number,
    action: 'adopt' | 'release',
  ): Promise<void> {
    const p = this.book();
    if (!p || this.busy()) return;
    this.busy.set(true);
    try {
      const now = await this.api.handOverCoin(p.id, { ticker: h.ticker, quantity, action });
      if (this.book() === p) this.view.set(now);
      const coin = coinName(h.ticker);
      this.toasts.success(
        action === 'adopt'
          ? t('Your strategies may now sell this {coin}.', { coin })
          : t('Stonks leaves this {coin} alone again.', { coin }),
      );
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }
}
