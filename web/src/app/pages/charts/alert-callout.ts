import { ChangeDetectionStrategy, Component, inject, input, resource } from '@angular/core';
import { RouterLink } from '@angular/router';

import { AlertTriggersService } from '../../api/alert-triggers.service';
import type { AlertTriggerView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { AlertPrices } from '../../shared/ui/alert-prices';
import { PermissionNote } from '../../shared/ui/permission-note';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { type AlertCondition, conditionText } from '../notifications/price-alert-text';

/** What fired, in one line: "breakout: Rises above 250", or that the rule is not the same. */
export function ruleText(a: AlertTriggerView): string {
  if (a.kind === 'signal') return t('Strategy: {name}', { name: a.rule_name ?? '' });
  if (a.kind === 'screen') return t('Screen: {name}', { name: a.rule_name ?? '' });
  if (a.rule_state === 'deleted') return t('You deleted this price alert since.');
  if (a.rule_state === 'changed' || !a.condition) {
    return t('You changed this price alert since it fired.');
  }
  const rule = conditionText({
    condition: a.condition as AlertCondition,
    level: a.level ?? null,
    pct: a.pct ?? null,
    window_days: a.window_days ?? null,
    days_ahead: a.days_ahead ?? null,
    currency: a.currency ?? null,
  });
  return a.rule_name ? `${a.rule_name}: ${rule}` : rule;
}

/**
 * The alert that opened this ticker's page (REQ-UX-XAREA-5): its words as
 * they were sent, the rule that fired, the price then and now, and Place
 * order, which opens an empty ticket for this ticker. Someone else's alert
 * reads "No access".
 */
@Component({
  selector: 'app-alert-callout',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, TranslatePipe, AlertPrices, PermissionNote, ErrorState, LoadingState],
  template: `
    @if (trigger.error(); as err) {
      <app-error-state
        item
        [title]="'Could not load your alert' | t"
        [error]="err"
        (retry)="trigger.reload()"
      />
    } @else if (!trigger.hasValue()) {
      <app-loading-state [label]="'Loading your alert' | t" [rows]="2" />
    } @else {
      @let a = trigger.value();
      <section class="alert" aria-labelledby="alert-title">
        <h2 id="alert-title">{{ a.title }}</h2>
        <p>{{ a.detail }}</p>
        <p class="source">{{ 'From your notification' | t }}</p>
        <p class="rule">
          <mark>{{ rule(a) }}</mark>
        </p>
        <app-alert-prices [trigger]="a" />
        @if (others(a); as names) {
          @if (names.length) {
            <nav class="names" [attr.aria-label]="'Other names in this alert' | t">
              <span>{{ 'Also in this alert:' | t }}</span>
              @for (name of names; track name) {
                <a
                  class="chip num"
                  [routerLink]="['/charts', name]"
                  [queryParams]="{ alert: a.ref }"
                  >{{ name }}</a
                >
              }
            </nav>
          }
        }
        <div class="actions">
          @if (session.can('portfolio.trade')) {
            <a
              class="btn btn-primary"
              routerLink="/orders/new"
              [queryParams]="{ ticker: a.ticker, alert: a.ref }"
              >{{ 'Place order' | t }}</a
            >
          }
          <app-permission-note permission="portfolio.trade" />
          @switch (a.kind) {
            @case ('price') {
              <a class="btn" routerLink="/notifications/price-alerts">{{
                'Your price alerts' | t
              }}</a>
            }
            @case ('screen') {
              <a class="btn" routerLink="/screener" [queryParams]="{ screen: a.screen_id }">{{
                'Open the screen' | t
              }}</a>
            }
            @case ('signal') {
              <a class="btn" [routerLink]="['/strategies', a.strategy_id]">{{
                'Open the strategy' | t
              }}</a>
            }
          }
        </div>
      </section>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
      margin-bottom: var(--space-5);
    }
    .alert {
      display: grid;
      gap: var(--space-3);
      min-width: 0;
      padding: var(--space-4);
      border: 1px solid var(--accent);
      border-radius: var(--r-sheet);
      background: var(--raise);
      overflow-wrap: anywhere;
    }
    p,
    h2 {
      margin: 0;
      max-width: var(--measure);
    }
    h2 {
      font-size: var(--text-body);
      font-weight: var(--weight-semibold);
    }
    .source {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    mark {
      padding: 2px var(--space-2);
      border-radius: var(--r-ctl);
      background: var(--accent-soft, var(--sunk));
      color: var(--ink);
      font-weight: var(--weight-semibold);
      box-decoration-break: clone;
    }
    .names,
    .actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
    .names {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
  `,
})
export class AlertCallout {
  private readonly api = inject(AlertTriggersService);
  protected readonly session = inject(SessionService);

  /** `price.12`, `screen.3` or `signal.8`, as the notification's link carries it. */
  readonly alert = input.required<string>();
  readonly ticker = input.required<string>();

  protected readonly rule = ruleText;
  protected readonly trigger = resource({
    params: () => ({ ref: this.alert(), ticker: this.ticker() }),
    loader: ({ params }) => this.api.get(params.ref, params.ticker),
  });
  protected readonly others = (a: AlertTriggerView) =>
    (a.tickers ?? []).filter((name) => name !== a.ticker);
}
