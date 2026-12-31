import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  output,
  resource,
} from '@angular/core';

import { DataHoldsService } from '../../api/data-holds.service';
import type { DataHaltView, DataHoldsView, HeldOrderView } from '../../api/models';
import { formatDateTime } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { FirstView } from '../../shared/first-view';
import { autoRefresh } from '../../shared/auto-refresh';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { keepLoaded, loadedAt } from '../../shared/ui/data-table/keep-latest';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { ErrorState } from '../../shared/ui/states';
import { TickerName } from '../../shared/ticker/ticker-name';

type HoldReason = HeldOrderView['reason'];

/** Why our data holds a buy back, in trader words. */
export const HOLD_REASON: Readonly<Record<HoldReason, string>> = {
  stale_price: msg('No fresh price'),
  price_gap: msg('Two price sources disagree'),
  quarantine: msg('The newest price failed our checks'),
  not_trading: msg('No longer trading'),
  backup_source: msg('The newest price came from a backup source'),
  source_gone: msg('Our price source gave no new prices'),
};

/** The halt in one sentence. */
export function haltSentence(h: DataHaltView): string {
  if (h.reason === 'source_gone') {
    return t('New real-money buys are stopped: our price source gave no new prices.');
  }
  return h.reason === 'price_gap'
    ? t('New buys are stopped in every portfolio: two price sources disagree.')
    : t('New buys are stopped in every portfolio: prices are out of date.');
}

/** "AAA.US, BBB.US and 4 more". */
export function haltTickers(h: DataHaltView): string {
  const names = h.tickers.join(', ');
  return h.more ? t('{names} and {n} more', { names, n: h.more }) : names;
}

/**
 * What our data holds back (REQ-DATA-FRESH-8): the halt that stale or
 * disputed prices opened, and the buys left out, each with its tickers, the
 * reason and the portfolios with their PAPER or LIVE stamp. Nothing shows
 * while nothing is held.
 */
@Component({
  selector: 'app-data-holds-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TickerName, TranslatePipe, ModeStamp, ErrorState, RefreshNote],
  template: `
    @if (shown() ? null : holds.error(); as err) {
      <app-error-state
        [title]="'Could not read what our data holds back' | t"
        [error]="err"
        (retry)="holds.reload()"
      />
    } @else if (shown(); as v) {
      @if (holds.error()) {
        <app-refresh-note [at]="readAt()" (retry)="holds.reload()" />
      }
      <section class="callout" data-tone="warn" aria-labelledby="holds-title">
        <h2 id="holds-title" class="callout-title">{{ 'Held back by our data' | t }}</h2>
        @if (v.halt; as h) {
          <div class="halt">
            <p>
              <strong>{{ sentence(h) }}</strong>
              {{ 'Since {when}.' | t: { when: when(h.since) } }}
            </p>
            @if (h.tickers.length) {
              <p class="ticker names">{{ tickers(h) }}</p>
            }
            @if (h.books.length) {
              <ul class="books" [attr.aria-label]="'Portfolios it covers' | t">
                @for (b of h.books; track b.portfolio_id) {
                  <li>{{ b.portfolio_name }} <app-mode-stamp size="sm" [live]="b.live" /></li>
                }
              </ul>
            }
          </div>
        }
        @if (v.held_orders?.length) {
          <p>{{ 'These buys did not go out. Sells still do.' | t }}</p>
          <ul class="orders" [attr.aria-label]="'Buys held back' | t">
            @for (o of v.held_orders; track o.ticker) {
              <li>
                <strong class="ticker">{{ o.ticker }}</strong>
                <app-ticker-name inline [ticker]="o.ticker" />
                <span>{{ reason[o.reason] | t }}</span>
                <ul class="books" [attr.aria-label]="'Portfolios' | t">
                  @for (b of o.books; track b.portfolio_id) {
                    <li>{{ b.portfolio_name }} <app-mode-stamp size="sm" [live]="b.live" /></li>
                  }
                </ul>
              </li>
            }
          </ul>
        }
      </section>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    section {
      margin-bottom: var(--space-5);
    }
    ul {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .halt,
    .orders {
      display: grid;
      gap: var(--space-2);
      max-width: none;
    }
    .orders > li,
    .books {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: var(--space-1) var(--space-3);
    }
    .books > li {
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
      overflow-wrap: anywhere;
    }
    .names {
      overflow-wrap: anywhere;
    }
  `,
})
export class DataHoldsPanel {
  private readonly api = inject(DataHoldsService);

  /** Bump to read again (after a data update). */
  readonly refresh = input(0);
  /** Each answer, so the page can mark the tickers a live portfolio holds. */
  readonly loaded = output<DataHoldsView>();

  protected readonly holds = resource({
    params: () => ({ refresh: this.refresh() }),
    loader: () => this.api.get(),
  });
  protected readonly auto = autoRefresh(() => [this.holds]);
  private readonly last = keepLoaded(this.holds);
  protected readonly readAt = loadedAt(this.holds);
  protected readonly shown = computed(() => {
    const v = this.last() ?? null;
    return v && (v.halt || v.held_orders?.length) ? v : null;
  });
  protected readonly reason = HOLD_REASON;
  protected readonly sentence = haltSentence;
  protected readonly tickers = haltTickers;
  protected readonly when = formatDateTime;

  constructor() {
    // It stands on the first screen: hold that until this has answered (REQ-UX-PAGE-8).
    inject(FirstView, { optional: true })?.wait(this.holds);
    effect(() => {
      if (this.holds.hasValue()) this.loaded.emit(this.holds.value());
    });
  }
}
