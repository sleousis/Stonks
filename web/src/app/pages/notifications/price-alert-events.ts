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

import { queryPage } from '../../core/router/url-state';
import type { PriceAlertEventView, PriceAlertView, WatchlistView } from '../../api/models';
import { PriceAlertsService } from '../../api/price-alerts.service';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { keepLatest } from '../../shared/ui/data-table/keep-latest';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { alertTitle } from './price-alert-text';

const PAGE_SIZE = 25;

/**
 * When your price alerts fired, newest first, one page at a time. Filter to
 * one alert. Each firing links to the ticker's chart.
 */
@Component({
  selector: 'app-price-alert-events',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, DataTable, TableCell, LoadingState, EmptyState, ErrorState, TranslatePipe],
  template: `
    <section class="panel" aria-labelledby="alert-events-title">
      <div class="panel-head">
        <h2 id="alert-events-title">{{ 'When they fired' | t }}</h2>
        <div class="field filter">
          <label for="pa-events-rule" class="visually-hidden">{{ 'Show firings of' | t }}</label>
          <select id="pa-events-rule" class="input" (change)="rule.set($any($event.target).value)">
            <option value="" [selected]="!rule()">{{ 'Every alert' | t }}</option>
            @for (a of alerts(); track a.id) {
              <option [value]="a.id" [selected]="a.id === rule()">{{ title(a) }}</option>
            }
          </select>
        </div>
      </div>
      @let p = page();
      @if (events.error(); as err) {
        <app-error-state
          [title]="'Could not load firings' | t"
          [error]="err"
          (retry)="events.reload()"
        />
      } @else if (!p) {
        <app-loading-state [label]="'Loading firings' | t" [rows]="3" />
      } @else if (p.items.length === 0) {
        <app-empty-state [title]="'No firings yet' | t" [message]="emptyMessage | t" />
      } @else {
        @for (k of [rule()]; track k) {
          <app-data-table
            [caption]="'Price alert firings, newest first' | t"
            [rows]="p.items"
            [columns]="columns"
            [rowKey]="key"
            [total]="p.total"
            [offset]="p.offset"
            [pageSize]="pageSize"
            [busy]="events.isLoading()"
            (pageChange)="offset.set($event.offset)"
          >
            <ng-template appCell="ticker" [appCellOf]="p.items" let-e>
              <a class="cell-link ticker" [routerLink]="['/charts', e.ticker]">{{ e.ticker }}</a>
            </ng-template>
          </app-data-table>
        }
      }
    </section>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .panel-head {
      flex-wrap: wrap;
      gap: var(--space-2);
    }
    .filter {
      min-width: 12rem;
    }
  `,
})
export class PriceAlertEvents {
  private readonly api = inject(PriceAlertsService);

  readonly alerts = input<readonly PriceAlertView[]>([]);
  readonly watchlists = input<readonly WatchlistView[]>([]);
  /** Bump to read the first page again (after an alert changes). */
  readonly refresh = input(0);

  protected readonly pageSize = PAGE_SIZE;
  protected readonly emptyMessage = msg(
    "Alerts are checked after each day's prices arrive. A firing shows here and in your feed.",
  );
  protected readonly rule = signal('');
  protected readonly offset = queryPage('fired-page', PAGE_SIZE, () => [
    this.rule(),
    this.refresh(),
  ]);
  protected readonly events = resource({
    params: () => ({
      rule_id: this.rule() || null,
      limit: PAGE_SIZE,
      offset: this.offset(),
      refresh: this.refresh(),
    }),
    loader: ({ params }) =>
      this.api.events({ rule_id: params.rule_id, limit: params.limit, offset: params.offset }),
  });
  protected readonly page = keepLatest(this.events);

  private readonly names = computed(() => {
    const out = new Map<string, string>();
    for (const a of this.alerts()) out.set(a.id, alertTitle(a, this.watchlists()));
    return out;
  });

  protected readonly columns: TableColumn<PriceAlertEventView>[] = [
    { key: 'ticker', label: msg('Ticker'), mobile: 'title' },
    { key: 'price', label: msg('Price'), format: 'price', currency: (e) => e.currency },
    { key: 'detail', label: msg('What happened'), value: (e) => t(e.detail) },
    {
      key: 'rule_id',
      label: msg('Alert'),
      value: (e) => this.names().get(e.rule_id) ?? t('A deleted alert'),
      mobile: 'hide',
    },
    { key: 'observed_at', label: msg('Price of'), format: 'date' },
    { key: 'created_at', label: msg('Fired'), format: 'ago', mobile: 'hide' },
  ];
  protected readonly key = (e: PriceAlertEventView) => String(e.id);
  protected title(a: PriceAlertView): string {
    return alertTitle(a, this.watchlists());
  }
}
