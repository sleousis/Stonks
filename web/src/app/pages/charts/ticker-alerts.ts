import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  afterRenderEffect,
  computed,
  inject,
  input,
  resource,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { PriceAlertView } from '../../api/models';
import { PriceAlertsService } from '../../api/price-alerts.service';
import { WatchlistContextService } from '../../core/watchlists/watchlist-context.service';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { alertTitle, conditionText, frequencyText } from '../notifications/price-alert-text';

/** Your alerts that watch `ticker`: on the ticker itself, or on a list it is in. */
export function alertsOn(
  alerts: readonly PriceAlertView[],
  ticker: string,
  listTickers: (watchlistId: string) => readonly string[],
): PriceAlertView[] {
  return alerts.filter((a) =>
    a.target_kind === 'ticker'
      ? a.ticker === ticker
      : !!a.watchlist_id && listTickers(a.watchlist_id).includes(ticker),
  );
}

/**
 * Your price alerts on the ticker page (REQ-NOTIF-PRICE-10). A firing links
 * here with `?alert=<id>#price-alerts`, and that alert is marked and
 * scrolled into view, so the person sees which rule fired next to the chart.
 *
 *   <app-ticker-alerts [ticker]="symbol()" [highlight]="alert()" />
 */
@Component({
  selector: 'app-ticker-alerts',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, LoadingState, ErrorState, TranslatePipe],
  template: `
    <section id="price-alerts" class="page-section" aria-labelledby="ticker-alerts-title">
      <header class="section-head">
        <h2 id="ticker-alerts-title">{{ 'Your price alerts' | t }}</h2>
        <a class="head-note" routerLink="/notifications/price-alerts">{{
          'All price alerts' | t
        }}</a>
      </header>
      @if (alerts.error(); as err) {
        <app-error-state
          [title]="'Could not load alerts' | t"
          [error]="err"
          (retry)="alerts.reload()"
        />
      } @else if (!alerts.hasValue()) {
        <app-loading-state [label]="'Loading alerts' | t" [rows]="2" />
      } @else if (mine().length === 0) {
        <p class="muted">
          {{ 'No price alerts on {ticker}.' | t: { ticker: ticker() } }}
          <a routerLink="/notifications/price-alerts">{{ 'Make one' | t }}</a>
        </p>
      } @else {
        <ul class="alerts">
          @for (a of mine(); track a.id) {
            <li
              [attr.data-alert]="a.id"
              [class.picked]="a.id === highlight()"
              [attr.aria-current]="a.id === highlight() ? 'true' : null"
            >
              <span class="name">{{ title(a) }}</span>
              <span>{{ condition(a) }}</span>
              <span class="muted">
                {{ frequency(a) }}
                @if (!a.enabled) {
                  · {{ 'Off' | t }}
                }
              </span>
              @if (a.id === highlight()) {
                <span class="tag">{{ 'This alert fired' | t }}</span>
              }
            </li>
          }
        </ul>
      }
    </section>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .alerts {
      list-style: none;
      margin: 0;
      padding: 0;
      display: grid;
      gap: var(--space-2);
    }
    li {
      display: grid;
      gap: var(--space-1);
      padding: var(--space-3);
      border: 1px solid var(--rule);
      border-radius: var(--radius-md);
      overflow-wrap: anywhere;
      scroll-margin-top: var(--space-8);
    }
    li.picked {
      border-color: var(--accent);
      background: var(--accent-soft);
    }
    .name {
      font-weight: var(--weight-medium);
    }
    .tag {
      font-size: var(--text-sm);
      font-weight: var(--weight-medium);
      color: var(--accent);
    }
  `,
})
export class TickerAlerts {
  private readonly api = inject(PriceAlertsService);
  private readonly watch = inject(WatchlistContextService);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);

  readonly ticker = input.required<string>();
  /** The alert a notification opened this page for. */
  readonly highlight = input<string | null | undefined>(null);

  protected readonly alerts = resource({
    params: () => this.ticker(),
    loader: () => this.api.list(),
  });

  protected readonly mine = computed(() =>
    this.alerts.hasValue()
      ? alertsOn(this.alerts.value(), this.ticker(), (id) => this.listTickers(id))
      : [],
  );

  constructor() {
    // Bring the alert that fired into view once it has rendered.
    afterRenderEffect(() => {
      const id = this.highlight();
      if (!id || !this.mine().some((a) => a.id === id)) return;
      const row = this.host.nativeElement.querySelector<HTMLElement>(
        `[data-alert="${CSS.escape(id)}"]`,
      );
      row?.scrollIntoView({ block: 'center' });
    });
  }

  private listTickers(id: string): readonly string[] {
    return this.watch.lists().find((w) => w.id === id)?.tickers ?? [];
  }

  protected title(a: PriceAlertView): string {
    return alertTitle(a, this.watch.lists());
  }

  protected condition(a: PriceAlertView): string {
    return conditionText(a);
  }

  protected frequency(a: PriceAlertView): string {
    return frequencyText(a);
  }
}
