import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';

import type { PriceAlertView } from '../../api/models';
import { PriceAlertsService } from '../../api/price-alerts.service';
import { WatchlistsService } from '../../api/watchlists.service';
import { SessionService } from '../../core/auth/session.service';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { undoDelete } from '../../core/notify/undo';
import { formatAgoFull, formatDate, formatNumber, formatPrice } from '../../core/format/format';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { type DetailGroup, DetailGroups, RowDetail } from '../../shared/ui/data-table/row-detail';
import { PageHeader } from '../../shared/ui/page-header';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { NotificationsTabs } from './notifications-tabs';
import { PriceAlertEditor } from './price-alert-editor';
import { PriceAlertEvents } from './price-alert-events';
import {
  alertTitle,
  checkTimeText,
  conditionText,
  distanceToLevel,
  isEventAlert,
  frequencyText,
  lastPrice,
  lastPriceNote,
  levelText,
  targetText,
} from './price-alert-text';
import { PermissionNote } from '../../shared/ui/permission-note';
import { AssistantOrigin, assistantOrigins } from '../../shared/ui/assistant-origin';

/**
 * Your price alerts: make one on a ticker or a watchlist, switch it on or
 * off, change its level, delete it, and see when each fired. A firing goes to
 * the feed, push, email and Telegram like any other notification.
 */
@Component({
  selector: 'app-price-alerts-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    AssistantOrigin,
    PermissionNote,
    PageHeader,
    NotificationsTabs,
    PriceAlertEditor,
    PriceAlertEvents,
    DataTable,
    TableCell,
    RowDetail,
    DetailGroups,
    LoadingState,
    EmptyState,
    ErrorState,
    TranslatePipe,
  ],
  template: `
    <app-page-header
      [title]="'Price alerts' | t"
      [description]="
        'Get told when a price crosses a level or moves fast, or before earnings and ex-dividend dates. Alerts read each closing price, and with real-time prices also the price during the day.'
          | t
      "
    />
    <app-notifications-tabs />

    <div class="layout">
      <app-price-alert-editor
        [watchlists]="lists()"
        [editing]="editing()"
        (saved)="afterSave()"
        (cancelled)="editing.set(null)"
      />

      <section class="page-section" aria-labelledby="alerts-title">
        <header class="section-head">
          <h2 id="alerts-title">
            {{ 'Your alerts' | t }}
            @if (alerts.hasValue()) {
              <span class="count num">{{ alerts.value().length }}</span>
            }
          </h2>
        </header>
        @if (alerts.error(); as err) {
          <app-error-state
            [title]="'Could not load alerts' | t"
            [error]="err"
            (retry)="alerts.reload()"
          />
        } @else if (!alerts.hasValue()) {
          <app-loading-state [label]="'Loading alerts' | t" [rows]="3" />
        } @else if (alerts.value().length === 0) {
          <app-empty-state
            [title]="'No price alerts yet' | t"
            [message]="
              'Make one with the form. It fires into your feed and on the channels you turned on in Settings.'
                | t
            "
          />
        } @else {
          <app-permission-note permission="notifications.manage" [action]="changeAction" />
          <app-data-table
            urlKey="alerts"
            [caption]="'Your price alerts' | t"
            [rows]="alerts.value()"
            [columns]="columns()"
            [rowKey]="key"
            [pageSize]="0"
          >
            <ng-template appCell="alert" [appCellOf]="alerts.value()" let-a>
              <span class="alert-cell" [class.off]="!a.enabled">
                <span class="name" [class.ticker]="!a.name && a.target_kind === 'ticker'">{{
                  title(a)
                }}</span>
                <span class="rule">
                  @if (a.name) {
                    {{ target(a) }}:
                  }
                  {{ condition(a) }}
                </span>
                <span class="rule muted">{{ frequency(a) }}</span>
                @if (a.missing_prices) {
                  <span class="rule warn">{{ missingText(a) }}</span>
                }
              </span>
            </ng-template>
            <ng-template appCell="last_price" [appCellOf]="alerts.value()" let-a>
              @if (price(a); as p) {
                <span class="price-cell">
                  {{ p }}
                  @if (priceNote(a); as note) {
                    <span class="rule words muted">{{ note }}</span>
                  }
                </span>
              } @else {
                <span class="muted words">{{
                  a.target_kind === 'watchlist'
                    ? ('One per ticker' | t)
                    : ('No price stored yet' | t)
                }}</span>
              }
            </ng-template>
            <ng-template appCell="last_fired" [appCellOf]="alerts.value()" let-a>
              @if (fired(a); as f) {
                <time [attr.datetime]="f.datetime" [title]="f.full" aria-hidden="true">{{
                  f.text
                }}</time><span class="visually-hidden">{{ f.label }}</span>
              } @else {
                <span class="muted words">{{ 'Never' | t }}</span>
              }
            </ng-template>
            <ng-template appCell="enabled" [appCellOf]="alerts.value()" let-a>
              <label class="switch">
                <input
                  type="checkbox"
                  role="switch"
                  [checked]="a.enabled"
                  [disabled]="busy() === a.id || !canManage()"
                  (change)="toggle(a, $any($event.target).checked)"
                />
                <span aria-hidden="true">{{ a.enabled ? ('On' | t) : ('Off' | t) }}</span>
                <span class="visually-hidden">{{ '{name} on' | t: { name: title(a) } }}</span>
              </label>
            </ng-template>
            <ng-template appRowDetail [appRowDetailOf]="alerts.value()" let-a>
              <div class="detail">
                <app-assistant-origin [origin]="origins().get(a.id)" />
                <app-detail-groups [groups]="detailGroups(a)" />
                <div class="detail-actions">
                  <button
                    type="button"
                    class="btn"
                    [disabled]="!canManage()"
                    [attr.aria-label]="'Change {name}' | t: { name: title(a) }"
                    (click)="editing.set(a)"
                  >
                    {{ 'Change' | t }}
                  </button>
                  <button
                    type="button"
                    class="btn btn-danger"
                    [disabled]="busy() === a.id || !canManage()"
                    [attr.aria-label]="'Delete {name}' | t: { name: title(a) }"
                    (click)="remove(a)"
                  >
                    {{ 'Delete' | t }}
                  </button>
                </div>
              </div>
            </ng-template>
          </app-data-table>
        }
      </section>
    </div>

    <app-price-alert-events
      [alerts]="alerts.hasValue() ? alerts.value() : []"
      [watchlists]="lists()"
      [refresh]="version()"
    />
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: grid;
      gap: var(--space-6);
      grid-template-columns: minmax(0, 1fr);
      min-width: 0;
    }
    app-page-header {
      margin-bottom: -28px;
    }
    .layout {
      display: grid;
      gap: var(--section-gap) var(--column-gap);
      min-width: 0;
      @include bp.from-desktop {
        grid-template-columns: minmax(0, 1fr) minmax(0, 2fr);
        align-items: start;
      }
    }
    .alert-cell {
      display: grid;
      gap: 2px;
      min-width: 0;
    }
    .alert-cell.off .name,
    .alert-cell.off .rule {
      color: var(--muted);
    }
    .name {
      font-weight: var(--weight-semibold);
      overflow-wrap: anywhere;
    }
    .rule {
      font-size: var(--text-sm);
      color: var(--ink-2);
      overflow-wrap: anywhere;
    }
    .rule.warn {
      color: var(--warn);
    }
    /* Words in a figure column stay in the body face. */
    .words {
      font-family: var(--font-sans);
    }
    /* The price, with the day it is from under it. */
    .price-cell {
      display: inline-grid;
      gap: 2px;
      justify-items: end;
    }
    @include bp.phone {
      .price-cell {
        justify-items: start;
      }
    }
    .switch {
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
      min-height: var(--touch-min);
      cursor: pointer;
    }
    .switch input {
      width: 20px;
      height: 20px;
      accent-color: var(--accent);
    }
    .detail {
      display: grid;
      gap: var(--space-4);
    }
    .detail-actions {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
    }
  `,
})
export class PriceAlertsPage {
  private readonly api = inject(PriceAlertsService);
  private readonly watchlistsApi = inject(WatchlistsService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);

  protected readonly alerts = resource({ loader: () => this.api.list() });
  private readonly watchlists = resource({ loader: () => this.watchlistsApi.list(true) });
  protected readonly lists = computed(() =>
    this.watchlists.hasValue() ? this.watchlists.value() : [],
  );
  /** Alerts a chat made, for their Created by assistant line (CHAT-TOOL-10). */
  protected readonly origins = assistantOrigins('price_alert');
  protected readonly editing = signal<PriceAlertView | null>(null);
  protected readonly busy = signal<string | null>(null);
  protected readonly version = signal(0);
  protected readonly changeAction = msg('Change or delete an alert');
  protected readonly canManage = computed(() => this.session.can('notifications.manage'));

  protected readonly key = (a: PriceAlertView) => a.id;

  /**
   * Decide first: which alert, its level, where the price is now and how far
   * it has to go, when it last fired, and whether it is on. Change and Delete
   * sit in the row's detail.
   */
  protected readonly columns = computed<TableColumn<PriceAlertView>[]>(() => [
    {
      key: 'alert',
      label: msg('Alert'),
      value: (a) => this.title(a),
      mobile: 'title',
      priority: 1,
      hoist: 'never',
      wrap: true,
      help: false,
    },
    {
      key: 'level',
      label: msg('Level'),
      value: (a) => a.level ?? a.pct ?? a.days_ahead ?? null,
      display: (a) => levelText(a),
      format: 'number',
      align: 'end',
      help: false,
    },
    {
      key: 'last_price',
      label: msg('Last price'),
      value: (a) => lastPrice(a),
      format: 'price',
      currency: (a) => a.currency,
      mobile: 'figure',
      help: false,
      missing: (a) =>
        isEventAlert(a)
          ? null
          : a.target_kind === 'watchlist'
            ? t('One per ticker')
            : t('No price stored yet'),
    },
    {
      key: 'distance',
      label: msg('Distance'),
      sub: t('to the level'),
      value: (a) => distanceToLevel(a),
      format: 'signedPercent',
      help: false,
    },
    {
      key: 'last_fired',
      label: msg('Last fired'),
      value: (a) => a.last_fired_at ?? null,
      format: 'ago',
      help: false,
    },
    {
      key: 'enabled',
      label: msg('On'),
      value: (a) => a.enabled,
      format: 'onOff',
      hoist: 'never',
      mobile: 'inline',
      help: false,
    },
  ]);

  /**
   * What the row's detail adds: the rule in full, its history and the last
   * price per ticker, in one untitled group.
   */
  protected detailGroups(a: PriceAlertView): DetailGroup[] {
    const seen = Object.entries(a.last_seen ?? {}) as [
      string,
      { price?: number; observed_at?: string },
    ][];
    return [
      {
        title: t('More'),
        items: [
          { label: t('Watches'), text: this.target(a) },
          { label: t('Fires when'), text: this.condition(a) },
          { label: t('Checked'), text: checkTimeText(a) },
          { label: t('Created'), text: formatDate(a.created_at), figure: true },
          { label: t('Times fired'), text: formatNumber(a.times_fired ?? 0), figure: true },
          {
            label: t('Last fired'),
            text: a.last_fired_at ? formatAgoFull(a.last_fired_at).full : t('Never'),
            figure: !!a.last_fired_at,
          },
          ...seen.map(([ticker, s]) => ({
            label: t('Last price of {ticker}', { ticker }),
            text: t('{price} on {date}', {
              price: formatPrice(s.price ?? null, a.currency),
              date: formatDate(s.observed_at ?? null),
            }),
            figure: true,
          })),
        ],
      },
    ];
  }

  protected price(a: PriceAlertView): string | null {
    const price = lastPrice(a);
    return price === null ? null : formatPrice(price, a.currency);
  }
  protected readonly priceNote = lastPriceNote;

  protected fired(a: PriceAlertView) {
    return a.last_fired_at ? formatAgoFull(a.last_fired_at) : null;
  }

  protected title(a: PriceAlertView): string {
    return alertTitle(a, this.lists());
  }
  protected target(a: PriceAlertView): string {
    return targetText(a, this.lists());
  }
  protected condition(a: PriceAlertView): string {
    return conditionText(a);
  }
  /** REQ-NOTIF-PRICE-13: an alert whose ticker had no close for 5 checks cannot fire. */
  protected missingText(a: PriceAlertView): string {
    return t(
      'No prices for {tickers} in the last {runs} checks. This alert cannot fire until they come in.',
      {
        tickers: (a.no_price_tickers ?? []).join(', '),
        runs: a.no_price_runs ?? 0,
      },
    );
  }

  protected frequency(a: PriceAlertView): string {
    return frequencyText(a);
  }

  protected afterSave(): void {
    this.editing.set(null);
    this.alerts.reload();
  }

  protected async toggle(a: PriceAlertView, on: boolean): Promise<void> {
    this.busy.set(a.id);
    try {
      await this.api.update(a.id, { enabled: on });
      this.toasts.success(
        on
          ? t('Turned on {name}.', { name: this.title(a) })
          : t('Turned off {name}.', { name: this.title(a) }),
      );
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(null);
      this.alerts.reload();
    }
  }

  /** At once, with Undo (REQ-UX-SAFE-9): it costs nothing to take back. */
  protected async remove(a: PriceAlertView): Promise<void> {
    const name = this.title(a);
    this.busy.set(a.id);
    try {
      await this.api.delete(a.id);
      this.toasts.success(
        t('Deleted the alert {name}.', { name }),
        undefined,
        undoDelete(
          this.toasts,
          name,
          () => this.api.restore(a.id),
          () => this.readAgain(),
        ),
      );
      if (this.editing()?.id === a.id) this.editing.set(null);
      this.readAgain();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(null);
    }
  }

  private readAgain(): void {
    this.alerts.reload();
    this.version.update((v) => v + 1);
  }
}
