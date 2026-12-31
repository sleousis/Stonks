import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  output,
  signal,
} from '@angular/core';

import type { IntradayCheckView, IntradayDayView, IntradaySetupView } from '../../api/models';
import { type PortfolioRef, PortfoliosService } from '../../api/portfolios.service';
import { formatDate, formatDateTime, formatNumber, formatPercent } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { checkLabel } from '../../shared/live-stages';
import { BusyButton } from '../../shared/ui/busy-button';
import { CheckList, type CheckListItem } from '../../shared/ui/check-list';
import { Sheet } from '../../shared/ui/sheet';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';

const MOST_MINUTES = 180;

/** One check of the real-money checklist: what was measured, in the console's words. */
export function intradayCheck(c: IntradayCheckView): CheckListItem {
  return {
    key: c.name,
    title: checkLabel(c.name),
    state: c.passed ? 'passed' : 'not_run',
    label: c.passed ? null : msg('Not yet'),
    tone: c.passed ? null : 'neutral',
    detail: checkDetail(c),
  };
}

function checkDetail(c: IntradayCheckView): string {
  const n = c.measured ?? null;
  switch (c.name) {
    case 'intraday_sessions':
      return t('{n} of {need} finished days on real-time prices.', { n: n ?? 0, need: c.required });
    case 'intraday_orders':
      return t('{n} of {need} filled orders on those days.', { n: n ?? 0, need: c.required });
    case 'intraday_no_drift':
      if (n === null) return t('No finished day was replayed yet.');
      return n === 0
        ? t('Replayed after the close, the days decided the same.')
        : t('Days with a difference nothing explains: {n}.', { n });
    default:
      if (n === null) return t('No filled order to compare yet.');
      return t('Orders cost {paid} on average. At most {limit} is fine.', {
        paid: bps(n),
        limit: bps(c.required),
      });
  }
}

function bps(v: number | null | undefined): string {
  return formatPercent(v == null ? v : v / 10_000, { digits: 3 });
}

/** What the replay after the close said about a day. */
export function dayResult(d: IntradayDayView): string {
  switch (d.check) {
    case 'same':
      return t('The replay decided the same');
    case 'differs':
      return t('The replay decided something else');
    case 'not_checked':
      return t('Not replayed, so it does not count');
    default:
      return t('The replay runs after the close');
  }
}

/** A typed whole number of minutes, or null when it is not one from 0 to 180. */
export function minutes(text: string): number | null {
  const n = Number(text);
  return text.trim() !== '' && Number.isInteger(n) && n >= 0 && n <= MOST_MINUTES ? n : null;
}

/**
 * An intraday strategy on one of the person's own paper portfolios
 * (REQ-LEAD-INTRA-1): the strategy, the tickers, the daily loss limit and
 * when it may buy. What it needs before real money and its last days fold
 * below. The page hosts one and calls `open(portfolio)`.
 */
@Component({
  selector: 'app-intraday-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, TranslatePipe, Sheet, ErrorState, LoadingState, TickerInput, CheckList],
  template: `
    <app-sheet
      [wide]="true"
      [open]="!!book()"
      labelledBy="intraday-title"
      describedBy="intraday-message"
      (dismiss)="close()"
    >
      @if (book(); as p) {
        <form class="sheet-form" novalidate (submit)="$event.preventDefault(); save()">
          <h2 id="intraday-title">{{ 'Trade during the day: {name}' | t: { name: p.name } }}</h2>
          <p id="intraday-message" class="sheet-message">
            {{
              'A strategy watches real-time prices and trades this portfolio by itself while the US market is open. Practice money only.'
                | t
            }}
          </p>
          @if (failed(); as err) {
            <app-error-state
              [title]="'Could not load these settings' | t"
              [error]="err"
              (retry)="open(p)"
            />
          } @else if (setup(); as s) {
            @if (s.blocked; as why) {
              <p class="callout" data-tone="neutral" role="note" data-testid="blocked">
                {{ why | t }}
              </p>
            }
            @if (s.on || s.trading_now) {
              <div class="state" data-testid="state">
                <p>
                  <strong>{{ (s.trading_now ? 'Trading now.' : 'On.') | t }}</strong>
                  @if (s.trading_now) {
                    {{ 'Change it after the close. To stop it at once, use Stop trading.' | t }}
                  } @else if (s.next_open) {
                    {{ 'It trades from' | t }}
                    <span class="num">{{ dateTime(s.next_open) }}</span>.
                  }
                </p>
                @if (s.on && !s.trading_now) {
                  <button
                    type="button"
                    class="btn btn-compact"
                    [appBusy]="busy()"
                    (click)="turnOff()"
                  >
                    {{ 'Turn it off' | t }}
                  </button>
                }
              </div>
            }
            @if (editable()) {
              <!-- Marked, so the first thing to fix takes the focus before the tickers do. -->
              <fieldset
                class="field"
                role="radiogroup"
                [attr.aria-invalid]="shown().strategy ? true : null"
                [attr.aria-describedby]="shown().strategy ? 'intraday-strategy-error' : null"
              >
                <legend>{{ 'Strategy' | t }}</legend>
                @for (o of s.strategies; track o.id) {
                  <label class="pick">
                    <input
                      type="radio"
                      name="intraday-strategy"
                      [value]="o.id"
                      [checked]="strategy() === o.id"
                      (change)="strategy.set(o.id)"
                    />
                    <span class="pick-text">
                      <span class="pick-title">{{ o.title | t }}</span>
                      <span class="hint">{{ o.summary | t }}</span>
                    </span>
                  </label>
                }
                @if (shown().strategy; as e) {
                  <span id="intraday-strategy-error" class="error" role="alert">{{ e | t }}</span>
                }
              </fieldset>
              <app-ticker-input
                [label]="'Tickers' | t"
                idPrefix="intraday-tickers"
                assetClass="equity"
                [allowSave]="false"
                [hint]="'US tickers only, at most {n}.' | t: { n: s.max_tickers }"
                [error]="shown().tickers ?? null"
                [tickers]="tickers()"
                (tickersChange)="tickers.set($event)"
                (unresolvedChange)="unresolved.set($event)"
              />
              <div class="field">
                <label for="intraday-loss">{{ 'Daily loss limit (%)' | t }}</label>
                <input
                  id="intraday-loss"
                  class="input num"
                  type="number"
                  inputmode="decimal"
                  min="0.1"
                  step="0.1"
                  autocomplete="off"
                  aria-describedby="intraday-loss-hint"
                  [attr.aria-invalid]="shown().loss ? true : null"
                  [value]="loss()"
                  (input)="loss.set($any($event.target).value)"
                />
                @if (shown().loss; as e) {
                  <span id="intraday-loss-hint" class="error" role="alert">{{ e }}</span>
                } @else {
                  <span id="intraday-loss-hint" class="hint">{{
                    'It buys nothing more that day once the portfolio falls this far from its high of the day. At most {most} here.'
                      | t: { most: percent(s.largest_loss_limit) }
                  }}</span>
                }
                <label class="pick">
                  <input
                    type="checkbox"
                    [checked]="closeAtLimit()"
                    (change)="closeAtLimit.set($any($event.target).checked)"
                  />
                  {{ 'Sell everything too when it gets there' | t }}
                </label>
              </div>
              <fieldset
                class="field"
                [attr.aria-describedby]="shown().minutes ? 'intraday-minutes-error' : null"
              >
                <legend>{{ 'When it may buy' | t }}</legend>
                <div class="pair">
                  <div class="field">
                    <label for="intraday-delay">{{ 'Minutes to wait after the open' | t }}</label>
                    <input
                      id="intraday-delay"
                      class="input num"
                      type="number"
                      inputmode="numeric"
                      min="0"
                      max="180"
                      [attr.aria-invalid]="shown().minutes ? true : null"
                      [attr.aria-describedby]="shown().minutes ? 'intraday-minutes-error' : null"
                      [value]="delay()"
                      (input)="delay.set($any($event.target).value)"
                    />
                  </div>
                  <div class="field">
                    <label for="intraday-cutoff">{{
                      'Minutes to stop before the close' | t
                    }}</label>
                    <input
                      id="intraday-cutoff"
                      class="input num"
                      type="number"
                      inputmode="numeric"
                      min="0"
                      max="180"
                      [attr.aria-invalid]="shown().minutes ? true : null"
                      [attr.aria-describedby]="shown().minutes ? 'intraday-minutes-error' : null"
                      [value]="cutoff()"
                      (input)="cutoff.set($any($event.target).value)"
                    />
                  </div>
                </div>
                @if (shown().minutes; as e) {
                  <span id="intraday-minutes-error" class="error" role="alert">{{ e | t }}</span>
                }
                <label class="pick">
                  <input
                    type="checkbox"
                    [checked]="flatten()"
                    (change)="flatten.set($any($event.target).checked)"
                  />
                  {{ 'Sell everything before the close, so it holds nothing overnight' | t }}
                </label>
              </fieldset>
            }
            @if (checks().length) {
              <details class="fold" data-testid="checklist">
                <summary>
                  <span class="disclosure-chev" aria-hidden="true"></span>
                  {{ 'Before real money: {n} of {all} checks passed' | t: tally() }}
                </summary>
                <app-check-list [label]="'Before real money' | t" [items]="checks()" />
              </details>
            }
            @if (s.days?.length) {
              <details class="fold" data-testid="days">
                <summary>
                  <span class="disclosure-chev" aria-hidden="true"></span>
                  {{ 'Last trading days' | t }}
                </summary>
                <ul class="days">
                  @for (d of s.days; track d.day) {
                    <li>
                      <span class="day-head">
                        <span class="num">{{ date(d.day) }}</span>
                        <span>{{ result(d) }}</span>
                      </span>
                      <span class="hint">{{
                        'Orders: {orders}, filled: {filled}'
                          | t: { orders: count(d.orders), filled: count(d.filled_orders) }
                      }}</span>
                      @if (d.details.length) {
                        <span class="hint">{{ d.details[0] | t }}</span>
                      }
                    </li>
                  }
                </ul>
              </details>
            }
          } @else {
            <app-loading-state [label]="'Loading these settings' | t" [rows]="3" />
          }
          <div class="sheet-actions">
            <button type="button" class="btn" (click)="close()">
              {{ (editable() ? 'Cancel' : 'Close') | t }}
            </button>
            @if (editable()) {
              <button type="submit" class="btn btn-primary" [appBusy]="busy()">
                {{ (setup()?.on ? 'Save' : 'Turn on') | t }}
              </button>
            }
          </div>
        </form>
      }
    </app-sheet>
  `,
  styles: `
    @use 'breakpoints' as bp;

    fieldset {
      min-width: 0;
      margin: 0;
      padding: 0;
      border: 0;
    }
    legend {
      margin-bottom: var(--space-1);
      padding: 0;
      color: var(--ink-2);
      font-size: var(--text-compact);
      font-weight: var(--weight-label);
    }
    .pick {
      display: flex;
      align-items: center;
      gap: var(--space-3);
      min-height: var(--touch-min);
      color: var(--ink);
      font-size: var(--text-md);
      font-weight: var(--weight-regular);
      cursor: pointer;
    }
    .pick input {
      flex: none;
      width: 18px;
      height: 18px;
      margin: 0;
      accent-color: var(--accent);
    }
    .pick-text {
      display: grid;
      gap: 2px;
      padding-block: var(--space-1);
    }
    .pick-title {
      font-weight: var(--weight-semibold);
    }
    .pair {
      display: grid;
      grid-template-columns: 1fr 1fr;
      align-items: end;
      gap: var(--space-3);
    }
    .state {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-3);
      padding-block: var(--space-3);
      border-block: 1px solid var(--rule);
    }
    .state .btn {
      min-height: var(--touch-min);
    }
    .fold {
      border-top: 1px solid var(--rule);
    }
    .fold summary {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      min-height: var(--touch-min);
      font-weight: var(--weight-semibold);
      cursor: pointer;
      list-style: none;
    }
    .fold summary::-webkit-details-marker {
      display: none;
    }
    .days {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .days li {
      display: grid;
      gap: 2px;
      padding-block: var(--space-2);
      border-top: 1px solid var(--rule);
      overflow-wrap: anywhere;
    }
    .day-head {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-1) var(--space-3);
    }
    .days .hint {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    @include bp.phone {
      .pair {
        grid-template-columns: 1fr;
      }
    }
  `,
})
export class IntradaySheet {
  private readonly api = inject(PortfoliosService);
  private readonly toasts = inject(ToastService);

  /** The set-up changed, so the page reads its lists again. */
  readonly changed = output<void>();

  protected readonly book = signal<PortfolioRef | null>(null);
  protected readonly setup = signal<IntradaySetupView | null>(null);
  protected readonly failed = signal<unknown>(null);
  protected readonly busy = signal(false);
  protected readonly tried = signal(false);

  protected readonly strategy = signal('');
  protected readonly tickers = signal<string[]>([]);
  protected readonly unresolved = signal<string[]>([]);
  protected readonly loss = signal('');
  protected readonly closeAtLimit = signal(false);
  protected readonly delay = signal('');
  protected readonly cutoff = signal('');
  protected readonly flatten = signal(true);

  protected readonly dateTime = formatDateTime;
  protected readonly date = formatDate;
  protected readonly result = dayResult;
  protected readonly checks = computed(() => (this.setup()?.checklist ?? []).map(intradayCheck));
  protected readonly tally = computed(() => ({
    n: this.checks().filter((c) => c.state === 'passed').length,
    all: this.checks().length,
  }));
  protected readonly editable = computed(() => {
    const s = this.setup();
    return !!s && !s.blocked && !s.trading_now;
  });

  protected readonly errors = computed(() => {
    const s = this.setup();
    const out: { strategy?: string; tickers?: string; loss?: string; minutes?: string } = {};
    if (!s) return out;
    if (!this.strategy()) out.strategy = msg('Choose a strategy.');
    if (this.unresolved().length) out.tickers = t('Fix or remove the tickers that were not found.');
    else if (!this.tickers().length) out.tickers = t('Add at least one ticker.');
    else if (this.tickers().length > (s.max_tickers ?? Infinity)) {
      out.tickers = t('At most {n} tickers. Remove some.', { n: s.max_tickers });
    }
    const loss = Number(this.loss());
    const most = s.largest_loss_limit * 100;
    if (!this.loss().trim() || !(loss >= 0.1) || loss > most + 1e-9) {
      out.loss = t('Give a number from 0.1 to {most}.', { most: formatNumber(most) });
    }
    if (minutes(this.delay()) === null || minutes(this.cutoff()) === null) {
      out.minutes = msg('Give whole minutes from 0 to 180.');
    }
    return out;
  });
  /** Errors show once a save was tried. */
  protected readonly shown = computed(() => (this.tried() ? this.errors() : {}));

  async open(p: PortfolioRef): Promise<void> {
    this.setup.set(null);
    this.failed.set(null);
    this.book.set(p);
    try {
      const view = await this.api.intraday(p.id);
      // Closed, or opened for another portfolio, while this one loaded.
      if (this.book() === p) this.fill(view);
    } catch (err) {
      if (this.book() === p) this.failed.set(err);
    }
  }

  protected close(): void {
    this.book.set(null);
  }

  protected percent(v: number): string {
    return formatPercent(v, { digits: 1 });
  }

  protected count(n: number): string {
    return formatNumber(n, { digits: 0 });
  }

  protected async save(): Promise<void> {
    const p = this.book();
    this.tried.set(true);
    if (!p || !this.editable() || this.busy() || Object.keys(this.errors()).length) return;
    this.busy.set(true);
    try {
      const view = await this.api.setIntraday(p.id, {
        strategy_id: this.strategy(),
        tickers: this.tickers(),
        loss_limit: Number((Number(this.loss()) / 100).toFixed(6)),
        close_at_limit: this.closeAtLimit(),
        entry_delay_minutes: minutes(this.delay())!,
        entry_cutoff_minutes: minutes(this.cutoff())!,
        flatten_at_close: this.flatten(),
      });
      this.close();
      this.toasts.success(
        view.next_open
          ? t('{name} trades during the day from {when}.', {
              name: p.name,
              when: formatDateTime(view.next_open),
            })
          : t('{name} trades during the day from the next open.', { name: p.name }),
      );
      this.changed.emit();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }

  protected async turnOff(): Promise<void> {
    const p = this.book();
    if (!p || this.busy()) return;
    this.busy.set(true);
    try {
      await this.api.turnOffIntraday(p.id);
      const was = this.setup();
      if (was) this.fill({ ...was, on: false, next_open: null });
      this.toasts.success(t('{name} no longer trades during the day.', { name: p.name }));
      this.changed.emit();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }

  /** The form as it is set up now, or the usual values the first time. */
  private fill(view: IntradaySetupView): void {
    const plan = view.plan;
    this.tried.set(false);
    this.unresolved.set([]);
    this.strategy.set(plan?.strategy_id ?? '');
    this.tickers.set(plan?.tickers ?? []);
    this.loss.set(String(Number(((plan?.loss_limit ?? view.usual_loss_limit) * 100).toFixed(4))));
    this.closeAtLimit.set(plan?.close_at_limit ?? false);
    this.delay.set(String(plan?.entry_delay_minutes ?? 5));
    this.cutoff.set(String(plan?.entry_cutoff_minutes ?? 10));
    this.flatten.set(plan?.flatten_at_close ?? true);
    this.setup.set(view);
  }
}
