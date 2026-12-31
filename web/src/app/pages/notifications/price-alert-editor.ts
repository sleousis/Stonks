import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  output,
  resource,
  signal,
  untracked,
  viewChildren,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type {
  PriceAlertCreate,
  PriceAlertQuote,
  PriceAlertView,
  WatchlistView,
} from '../../api/models';
import { PriceAlertsService } from '../../api/price-alerts.service';
import { SessionService } from '../../core/auth/session.service';
import { formatDate, formatPrice } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { PermissionNote } from '../../shared/ui/permission-note';
import { type SegmentOption, Segmented } from '../../shared/ui/segmented';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import { settleTickerFields } from '../ticker-settle';
import {
  type AlertCondition,
  type AlertSubject,
  CONDITIONS,
  SUBJECTS,
  conditionText,
  isEventAlert,
  targetText,
} from './price-alert-text';

type Target = 'ticker' | 'watchlist';
type Trigger = 'once' | 'every';

const TRIGGERS: SegmentOption<Trigger>[] = [
  { value: 'once', label: msg('Once') },
  { value: 'every', label: msg('Every time') },
];

const TARGETS: SegmentOption<Target>[] = [
  { value: 'ticker', label: msg('One ticker') },
  { value: 'watchlist', label: msg('One of my lists') },
];

/**
 * Make a price alert, or change one. An alert watches one ticker or every
 * ticker of a watchlist, and fires when the price rises above or falls below
 * a level, moves by a percent either way over a number of days, or when the
 * company reports earnings or goes ex-dividend within some days. Editing
 * keeps the target and the condition (make a new alert for another one) and
 * starts the alert fresh from the next price.
 *
 *   <app-price-alert-editor [watchlists]="lists" [editing]="alert" (saved)="reload()" />
 */
@Component({
  selector: 'app-price-alert-editor',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, Segmented, PermissionNote, TickerInput, TranslatePipe],
  template: `
    <section class="panel" aria-labelledby="alert-editor-title">
      <div class="panel-head">
        <h2 id="alert-editor-title">
          {{ editing() ? ('Change the alert' | t) : ('New price alert' | t) }}
        </h2>
      </div>
      <form class="panel-body form" novalidate (submit)="$event.preventDefault(); save()">
        @if (editing(); as a) {
          <p class="fixed">
            <span class="muted">{{ 'Watches' | t }}</span> {{ fixedTarget() }}.
            <span class="muted">{{ 'Fires when it' | t }}</span> {{ conditionLabel(a) }}.
            <span class="hint">{{ 'To watch something else, make a new alert.' | t }}</span>
          </p>
        } @else {
          <div class="field">
            <span class="label">{{ 'Watch' | t }}</span>
            <app-segmented [label]="'Watch' | t" [options]="targets" [(value)]="target" />
          </div>
          @if (target() === 'ticker') {
            <app-ticker-input
              [label]="'Ticker' | t"
              idPrefix="pa-ticker"
              [single]="true"
              [tickers]="ticker() ? [ticker()] : []"
              [error]="errors()['ticker'] ?? null"
              (tickersChange)="ticker.set($event[0] ?? '')"
            />
          } @else {
            <div class="field">
              <label for="pa-watchlist">{{ 'List' | t }}</label>
              <select
                id="pa-watchlist"
                class="input"
                [attr.aria-invalid]="!!errors()['watchlist']"
                [attr.aria-describedby]="
                  errors()['watchlist'] ? 'pa-watchlist-error' : 'pa-watchlist-hint'
                "
                (change)="watchlist.set($any($event.target).value)"
              >
                <option value="" [selected]="!watchlist()">{{ 'Pick a list' | t }}</option>
                @for (w of watchlists(); track w.id) {
                  <option [value]="w.id" [selected]="w.id === watchlist()">
                    {{ w.name }} ({{ w.tickers.length }})
                  </option>
                }
              </select>
              @if (errors()['watchlist']; as e) {
                <span id="pa-watchlist-error" class="hint error">{{ e }}</span>
              } @else if (watchlists().length === 0) {
                <span id="pa-watchlist-hint" class="hint">
                  {{ 'You have no lists yet.' | t }}
                  <a routerLink="/watchlists">{{ 'Make one' | t }}</a>.
                </span>
              } @else {
                <span id="pa-watchlist-hint" class="hint">
                  {{ 'Every ticker in the list is checked, also ones you add later.' | t }}
                </span>
              }
            </div>
          }
          <div class="field">
            <span class="label">{{ 'Tell me about' | t }}</span>
            <app-segmented [label]="'Tell me about' | t" [options]="subjects" [(value)]="subject" />
          </div>
          @if (subject() === 'price') {
            <div class="field">
              <span class="label">{{ 'Fires when the price' | t }}</span>
              <app-segmented
                [label]="'Fires when the price' | t"
                [options]="conditions"
                [(value)]="priceCondition"
              />
            </div>
          }
        }

        @if (isEvent()) {
          <div class="field">
            <label for="pa-ahead">{{ 'How many days before' | t }}</label>
            <input
              id="pa-ahead"
              class="input num"
              type="number"
              inputmode="numeric"
              min="1"
              max="30"
              step="1"
              [value]="ahead()"
              [attr.aria-invalid]="!!errors()['ahead']"
              [attr.aria-describedby]="errors()['ahead'] ? 'pa-ahead-error' : 'pa-ahead-hint'"
              (input)="ahead.set($any($event.target).value)"
            />
            @if (errors()['ahead']; as e) {
              <span id="pa-ahead-error" class="hint error">{{ e }}</span>
            } @else {
              <span id="pa-ahead-hint" class="hint">{{
                'From 1 to 30 days. You hear again if an earnings date you were told moves.' | t
              }}</span>
            }
          </div>
        } @else if (condition() === 'moves_pct') {
          <div class="form-grid form-grid-2">
            <div class="field">
              <label for="pa-pct">{{ 'Percent move' | t }}</label>
              <input
                id="pa-pct"
                class="input num"
                type="number"
                inputmode="decimal"
                min="0"
                max="1000"
                step="any"
                [value]="pct()"
                [attr.aria-invalid]="!!errors()['pct']"
                [attr.aria-describedby]="errors()['pct'] ? 'pa-pct-error' : 'pa-pct-hint'"
                (input)="pct.set($any($event.target).value)"
              />
              @if (errors()['pct']; as e) {
                <span id="pa-pct-error" class="hint error">{{ e }}</span>
              } @else {
                <span id="pa-pct-hint" class="hint">{{
                  'Up or down, for example 8 for 8%.' | t
                }}</span>
              }
            </div>
            <div class="field">
              <label for="pa-days">{{ 'Over how many days' | t }}</label>
              <input
                id="pa-days"
                class="input num"
                type="number"
                inputmode="numeric"
                min="1"
                max="365"
                step="1"
                [value]="days()"
                [attr.aria-invalid]="!!errors()['days']"
                [attr.aria-describedby]="errors()['days'] ? 'pa-days-error' : null"
                (input)="days.set($any($event.target).value)"
              />
              @if (errors()['days']; as e) {
                <span id="pa-days-error" class="hint error">{{ e }}</span>
              }
            </div>
          </div>
        } @else {
          <div class="field">
            <label for="pa-level">{{ 'Price level' | t }}</label>
            <input
              id="pa-level"
              class="input num"
              type="number"
              inputmode="decimal"
              min="0"
              step="any"
              [value]="level()"
              [attr.aria-invalid]="!!errors()['level']"
              [attr.aria-describedby]="errors()['level'] ? 'pa-level-error' : 'pa-level-hint'"
              (input)="level.set($any($event.target).value)"
            />
            @if (errors()['level']; as e) {
              <span id="pa-level-error" class="hint error">{{ e }}</span>
            } @else {
              <span id="pa-level-hint" class="hint">{{ "Checked on each day's close." | t }}</span>
            }
          </div>
        }

        @if (quote.hasValue() && quote.value(); as q) {
          @if (q.has_prices && q.last_close !== null && q.last_close !== undefined) {
            <p class="quote">
              {{ 'Last close {price} on {day}' | t: { price: closeText(q), day: dayText(q) } }}
            </p>
          } @else if (!q.has_prices) {
            <p class="quote warn" role="status">
              {{
                'Stonks has no prices for {ticker} yet, so this alert could not fire. Saving it also fetches the last year of prices.'
                  | t: { ticker: q.ticker }
              }}
            </p>
          }
        }

        <div class="field">
          <span class="label">{{ 'How often' | t }}</span>
          <app-segmented [label]="'How often' | t" [options]="triggers" [(value)]="trigger" />
          <span class="hint">
            @if (trigger() === 'once') {
              {{ 'Fires once, then turns itself off.' | t }}
            } @else if (isEvent()) {
              {{ 'Fires once before every date.' | t }}
            } @else {
              {{ 'Fires on every crossing, then waits the cooldown.' | t }}
            }
          </span>
        </div>

        <div class="form-grid form-grid-2">
          @if (trigger() === 'every' && !isEvent()) {
            <div class="field">
              <label for="pa-cooldown">{{ 'Cooldown in hours' | t }}</label>
              <input
                id="pa-cooldown"
                class="input num"
                type="number"
                inputmode="numeric"
                min="0"
                max="8760"
                step="1"
                [value]="cooldown()"
                [attr.aria-invalid]="!!errors()['cooldown']"
                [attr.aria-describedby]="errors()['cooldown'] ? 'pa-cooldown-error' : null"
                (input)="cooldown.set($any($event.target).value)"
              />
              @if (errors()['cooldown']; as e) {
                <span id="pa-cooldown-error" class="hint error">{{ e }}</span>
              }
            </div>
          }
          <div class="field">
            <label for="pa-ends"
              >{{ 'Ends on' | t }} <span class="muted">{{ '(optional)' | t }}</span></label
            >
            <input
              id="pa-ends"
              class="input num"
              type="date"
              [min]="today"
              [value]="ends()"
              (input)="ends.set($any($event.target).value)"
            />
          </div>
        </div>

        <div class="field">
          <label for="pa-name"
            >{{ 'Name' | t }} <span class="muted">{{ '(optional)' | t }}</span></label
          >
          <input
            id="pa-name"
            class="input"
            maxlength="80"
            [placeholder]="preview()"
            [value]="name()"
            (input)="name.set($any($event.target).value)"
          />
        </div>

        <div class="actions">
          @if (editing()) {
            <button type="button" class="btn" (click)="cancelled.emit()">
              {{ 'Cancel' | t }}
            </button>
          }
          <button type="submit" class="btn btn-primary" [disabled]="busy() || !canManage()">
            {{ editing() ? ('Save changes' | t) : ('Save alert' | t) }}
          </button>
          <app-permission-note permission="notifications.manage" />
        </div>
      </form>
    </section>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .form {
      display: grid;
      gap: var(--space-4);
    }
    .label {
      font-size: var(--text-sm);
      font-weight: var(--weight-medium);
    }
    .fixed {
      display: grid;
      gap: var(--space-1);
      overflow-wrap: anywhere;
    }
    .quote {
      margin: 0;
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    .quote.warn {
      color: var(--warn);
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
  `,
})
export class PriceAlertEditor {
  private readonly api = inject(PriceAlertsService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);

  readonly watchlists = input<readonly WatchlistView[]>([]);
  /** The alert being changed, or null to make a new one. */
  readonly editing = input<PriceAlertView | null>(null);
  readonly saved = output<PriceAlertView>();
  readonly cancelled = output<void>();

  protected readonly targets = TARGETS;
  protected readonly subjects = SUBJECTS;
  protected readonly conditions = CONDITIONS;
  protected readonly triggers = TRIGGERS;
  /** Today as YYYY-MM-DD, the earliest end date. */
  protected readonly today = new Date().toISOString().slice(0, 10);

  protected readonly target = signal<Target>('ticker');
  protected readonly ticker = signal('');
  protected readonly watchlist = signal('');
  protected readonly subject = signal<AlertSubject>('price');
  protected readonly priceCondition = signal<AlertCondition>('crosses_above');
  protected readonly condition = computed<AlertCondition>(() => {
    const subject = this.subject();
    return subject === 'price' ? this.priceCondition() : subject;
  });
  protected readonly isEvent = computed(() => isEventAlert({ condition: this.condition() }));
  protected readonly level = signal('');
  protected readonly pct = signal('');
  protected readonly days = signal('5');
  /** Days before the event (REQ-NOTIF-EVENT-3). */
  protected readonly ahead = signal('7');
  protected readonly name = signal('');
  /** A new alert fires once by default (REQ-NOTIF-PRICE-8). */
  protected readonly trigger = signal<Trigger>('once');
  protected readonly cooldown = signal('24');
  protected readonly ends = signal('');
  protected readonly busy = signal(false);
  protected readonly tried = signal(false);

  protected readonly canManage = computed(() => this.session.can('notifications.manage'));

  /** The ticker whose price the alert watches, when it watches one. A date needs no price. */
  private readonly watchedTicker = computed(() => {
    const a = this.editing();
    if (a) return a.target_kind === 'ticker' && !isEventAlert(a) ? (a.ticker ?? '') : '';
    if (this.isEvent()) return '';
    return this.target() === 'ticker' ? this.ticker().trim().toUpperCase() : '';
  });

  /** The last close next to the level, or that there is none (REQ-NOTIF-PRICE-14, -15). */
  protected readonly quote = resource({
    params: () => this.watchedTicker() || undefined,
    loader: async ({ params }) => {
      try {
        return await this.api.quote(params);
      } catch {
        return null; // the quote is a hint: the form works without it
      }
    },
  });

  protected closeText(q: PriceAlertQuote): string {
    return formatPrice(q.last_close, q.currency);
  }

  protected dayText(q: PriceAlertQuote): string {
    return formatDate(q.last_close_on);
  }

  constructor() {
    // Load the alert being edited into the form (and clear it after).
    effect(() => {
      const a = this.editing();
      untracked(() => this.load(a));
    });
  }

  protected readonly fixedTarget = computed(() => {
    const a = this.editing();
    return a ? targetText(a, this.watchlists()) : '';
  });

  protected conditionLabel(a: PriceAlertView): string {
    if (a.condition === 'earnings_within') return t('reports earnings soon');
    if (a.condition === 'ex_dividend_within') return t('goes ex-dividend soon');
    const label = CONDITIONS.find((o) => o.value === a.condition)?.label;
    return (label ? t(label) : a.condition).toLowerCase();
  }

  /** What the alert will say, as the name's placeholder. */
  protected readonly preview = computed(() =>
    conditionText({
      condition: this.condition(),
      level: Number(this.level()) || 0,
      pct: Number(this.pct()) || 0,
      window_days: Number(this.days()) || 1,
      days_ahead: Number(this.ahead()) || 1,
    }),
  );

  protected readonly errors = computed(() => {
    const out: Record<string, string> = {};
    if (!this.tried()) return out;
    if (!this.editing()) {
      if (this.target() === 'ticker' && !this.ticker().trim()) {
        out['ticker'] = t('Enter a ticker, like AAPL.US.');
      }
      if (this.target() === 'watchlist' && !this.watchlist()) {
        out['watchlist'] = t('Pick a list.');
      }
    }
    if (this.isEvent()) {
      const ahead = Number(this.ahead());
      if (!(Number.isInteger(ahead) && ahead >= 1 && ahead <= 30)) {
        out['ahead'] = t('Enter whole days from 1 to 30.');
      }
    } else if (this.condition() === 'moves_pct') {
      const pct = Number(this.pct());
      if (!(pct > 0 && pct <= 1000)) out['pct'] = t('Enter a percent above 0, up to 1000.');
      const days = Number(this.days());
      if (!(Number.isInteger(days) && days >= 1 && days <= 365)) {
        out['days'] = t('Enter whole days from 1 to 365.');
      }
    } else if (!(Number(this.level()) > 0)) {
      out['level'] = t('Enter a price above zero.');
    }
    if (this.trigger() === 'every' && !this.isEvent()) {
      const hours = Number(this.cooldown());
      if (!(Number.isInteger(hours) && hours >= 0 && hours <= 8760)) {
        out['cooldown'] = t('Enter whole hours from 0 to 8760.');
      }
    }
    return out;
  });

  /** The ticker fields, so a submit waits for typed codes to be checked first. */
  private readonly tickerFields = viewChildren(TickerInput);

  async save(): Promise<void> {
    this.tried.set(true);
    await settleTickerFields(this.tickerFields());
    if (Object.keys(this.errors()).length) return;
    const event = this.isEvent();
    const moves = this.condition() === 'moves_pct';
    const thresholds = {
      level: moves || event ? null : Number(this.level()),
      pct: moves ? Number(this.pct()) : null,
      window_days: moves ? Number(this.days()) : null,
      days_ahead: event ? Number(this.ahead()) : null,
      name: this.name().trim() || null,
      trigger_mode: this.trigger(),
      cooldown_hours: this.trigger() === 'every' && !event ? Number(this.cooldown()) : null,
      expires_on: this.ends() || null,
    };
    this.busy.set(true);
    try {
      const editing = this.editing();
      let result: PriceAlertView;
      if (editing) {
        result = await this.api.update(editing.id, thresholds);
        this.toasts.success(
          event
            ? t('Saved the alert.')
            : t('Saved the alert. It starts fresh from the next price.'),
        );
      } else {
        const q = this.quote.hasValue() ? this.quote.value() : null;
        const body: PriceAlertCreate = {
          ...thresholds,
          condition: this.condition(),
          ticker: this.target() === 'ticker' ? this.ticker().trim().toUpperCase() : null,
          watchlist_id: this.target() === 'watchlist' ? this.watchlist() : null,
          enabled: true,
          // The person was told above: no prices yet means fetch them too.
          if_no_prices: q && !q.has_prices ? 'fetch' : 'refuse',
        };
        result = await this.api.create(body);
        this.toasts.success(
          result.fetch_job_id
            ? t('Saved the alert: {rule}. Fetching the prices of {ticker} now.', {
                rule: conditionText(result),
                ticker: result.ticker ?? '',
              })
            : t('Saved the alert: {rule}.', { rule: conditionText(result) }),
        );
        this.load(null);
      }
      this.saved.emit(result);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }

  private load(a: PriceAlertView | null): void {
    this.tried.set(false);
    this.name.set(a?.name ?? '');
    this.trigger.set(a?.trigger_mode ?? 'once');
    this.cooldown.set(a?.cooldown_hours == null ? '24' : String(a.cooldown_hours));
    this.ends.set(a?.expires_on ?? '');
    if (!a) {
      this.ticker.set('');
      this.level.set('');
      this.pct.set('');
      this.days.set('5');
      this.ahead.set('7');
      return;
    }
    this.target.set(a.target_kind);
    if (a.condition === 'earnings_within' || a.condition === 'ex_dividend_within') {
      this.subject.set(a.condition);
    } else {
      this.subject.set('price');
      this.priceCondition.set(a.condition);
    }
    this.level.set(a.level === null ? '' : String(a.level));
    this.pct.set(a.pct === null ? '' : String(a.pct));
    this.days.set(a.window_days === null ? '5' : String(a.window_days));
    this.ahead.set(String(a.days_ahead ?? 7));
  }
}
