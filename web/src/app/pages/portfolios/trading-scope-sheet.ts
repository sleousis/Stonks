import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';

import type { TradingScopeView } from '../../api/models';
import { type PortfolioRef, PortfoliosService } from '../../api/portfolios.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { BusyButton } from '../../shared/ui/busy-button';
import { Sheet } from '../../shared/ui/sheet';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { ASSET_CLASS_LABELS, assetClassLabel } from '../data/data-labels';

type AssetClass = NonNullable<TradingScopeView['asset_classes']>[number];
const CLASSES = Object.keys(ASSET_CLASS_LABELS) as AssetClass[];
const MIN_REASON = 3;

/** "us, lse US" as the market codes ["US", "LSE"]. */
export function marketCodes(text: string): string[] {
  return [
    ...new Set(
      text
        .split(/[\s,;]+/)
        .map((m) => m.replace(/^\./, '').toUpperCase())
        .filter(Boolean),
    ),
  ];
}

/**
 * What a portfolio may trade (REQ-EXEC-MAN-16): the asset classes and the
 * markets it may open. It holds for its strategies and for the orders its
 * owner places by hand. Selling what it holds always works. The page hosts
 * one and calls `open(portfolio)`.
 */
@Component({
  selector: 'app-trading-scope-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, TranslatePipe, Sheet, ErrorState, LoadingState],
  template: `
    <app-sheet
      [open]="!!book()"
      labelledBy="scope-title"
      describedBy="scope-message"
      (dismiss)="close()"
    >
      @if (book(); as p) {
        <form class="sheet-form" novalidate (submit)="$event.preventDefault(); save()">
          <h2 id="scope-title">{{ 'What {name} may trade' | t: { name: p.name } }}</h2>
          <p id="scope-message" class="sheet-message">
            {{
              'New positions stay inside these limits, from strategies and from your own orders. You can always sell what you hold.'
                | t
            }}
          </p>
          @if (failed(); as err) {
            <app-error-state
              [title]="'Could not load these limits' | t"
              [error]="err"
              (retry)="open(p)"
            />
          } @else if (!loaded()) {
            <app-loading-state [label]="'Loading the limits' | t" [rows]="2" />
          } @else {
            <fieldset
              class="field"
              [attr.aria-describedby]="noClass() ? 'scope-class-error' : null"
            >
              <legend>{{ 'Kinds of investment' | t }}</legend>
              @for (c of classes; track c) {
                <label class="pick">
                  <input
                    type="checkbox"
                    [checked]="picked().has(c)"
                    (change)="toggle(c, $any($event.target).checked)"
                  />
                  {{ classLabel(c) }}
                </label>
              }
              @if (noClass()) {
                <span id="scope-class-error" class="error" role="alert">{{
                  'Choose at least one.' | t
                }}</span>
              }
            </fieldset>
            <div class="field">
              <label for="scope-markets">{{ 'Markets' | t }}</label>
              <input
                id="scope-markets"
                class="input"
                autocomplete="off"
                autocapitalize="characters"
                maxlength="400"
                aria-describedby="scope-markets-hint"
                [attr.aria-invalid]="badMarket() ? true : null"
                [value]="markets()"
                (input)="markets.set($any($event.target).value)"
              />
              @if (badMarket(); as bad) {
                <span id="scope-markets-hint" class="error" role="alert">{{
                  '{market} is not a market code. Use letters and numbers, like US.'
                    | t: { market: bad }
                }}</span>
              } @else {
                <span id="scope-markets-hint" class="hint">{{
                  'The letters after the dot of a ticker, like US in AAPL.US. Separate them with commas. Empty means every market.'
                    | t
                }}</span>
              }
            </div>
            <div class="field">
              <label for="scope-reason">{{ 'Reason' | t }}</label>
              <input
                id="scope-reason"
                class="input"
                autocomplete="off"
                maxlength="500"
                aria-describedby="scope-reason-hint"
                [attr.aria-invalid]="tried() && noReason() ? true : null"
                [value]="reason()"
                (input)="reason.set($any($event.target).value)"
              />
              @if (tried() && noReason()) {
                <span id="scope-reason-hint" class="error" role="alert">{{
                  'Say why, in a few words.' | t
                }}</span>
              } @else {
                <span id="scope-reason-hint" class="hint">{{ 'Kept in the audit log.' | t }}</span>
              }
            </div>
          }
          <div class="sheet-actions">
            <button type="button" class="btn" (click)="close()">{{ 'Cancel' | t }}</button>
            <button type="submit" class="btn btn-primary" [disabled]="!loaded()" [appBusy]="busy()">
              {{ 'Save' | t }}
            </button>
          </div>
        </form>
      }
    </app-sheet>
  `,
  styles: `
    fieldset {
      margin: 0;
      padding: 0;
      border: 0;
    }
    .pick {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      min-height: var(--touch-min);
    }
  `,
})
export class TradingScopeSheet {
  private readonly api = inject(PortfoliosService);
  private readonly toasts = inject(ToastService);

  protected readonly classes = CLASSES;
  protected readonly classLabel = assetClassLabel;
  protected readonly book = signal<PortfolioRef | null>(null);
  protected readonly loaded = signal(false);
  protected readonly failed = signal<unknown>(null);
  protected readonly picked = signal<ReadonlySet<AssetClass>>(new Set());
  protected readonly markets = signal('');
  protected readonly reason = signal('');
  protected readonly tried = signal(false);
  protected readonly busy = signal(false);

  protected readonly noClass = computed(() => this.picked().size === 0);
  protected readonly badMarket = computed(
    () => marketCodes(this.markets()).find((m) => !/^[A-Z0-9]{1,16}$/.test(m)) ?? null,
  );
  protected readonly noReason = computed(() => this.reason().trim().length < MIN_REASON);

  async open(p: PortfolioRef): Promise<void> {
    this.loaded.set(false);
    this.failed.set(null);
    this.tried.set(false);
    this.reason.set('');
    this.book.set(p);
    try {
      const scope = await this.api.scope(p.id);
      // Closed, or opened for another portfolio, while this one loaded.
      if (this.book() !== p) return;
      this.picked.set(new Set(scope.asset_classes ?? CLASSES));
      this.markets.set((scope.markets ?? []).join(', '));
      this.loaded.set(true);
    } catch (err) {
      if (this.book() === p) this.failed.set(err);
    }
  }

  protected close(): void {
    this.book.set(null);
  }

  protected toggle(c: AssetClass, on: boolean): void {
    const next = new Set(this.picked());
    if (on) next.add(c);
    else next.delete(c);
    this.picked.set(next);
  }

  protected async save(): Promise<void> {
    const p = this.book();
    this.tried.set(true);
    if (!p || this.busy() || this.noClass() || this.badMarket() || this.noReason()) return;
    const classes = CLASSES.filter((c) => this.picked().has(c));
    const markets = marketCodes(this.markets());
    this.busy.set(true);
    try {
      await this.api.setScope(p.id, {
        // Every box ticked is no limit, so a class added later is not left out.
        asset_classes: classes.length === CLASSES.length ? null : classes,
        markets: markets.length ? markets : null,
        reason: this.reason().trim(),
      });
      this.close();
      this.toasts.success(t('Saved what {name} may trade.', { name: p.name }));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }
}
