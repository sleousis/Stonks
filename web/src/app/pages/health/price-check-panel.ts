import { ChangeDetectionStrategy, Component, computed, inject, resource } from '@angular/core';

import { HealthService } from '../../api/health.service';
import type { PriceCheckItemView, PriceCheckView } from '../../api/models';
import { formatAgo, formatDateTime } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { autoRefresh } from '../../shared/auto-refresh';
import { keeping } from '../../shared/keep-resource';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { AdminDetail } from '../../shared/ui/admin-detail';
import { ErrorState } from '../../shared/ui/states';
import { StatusPill, type PillTone } from '../../shared/ui/status-pill';
import { TickerName } from '../../shared/ticker/ticker-name';

export interface PriceCheckState {
  status: string;
  label: string;
  tone: PillTone;
}

/** How a check's status reads. */
export function priceCheckState(c: PriceCheckView): PriceCheckState {
  switch (c.status) {
    case 'clean':
      return { status: 'ok', label: t('Prices agree'), tone: 'positive' };
    case 'gaps':
      return { status: 'warn', label: t('Gaps, those buys held'), tone: 'warn' };
    case 'systematic':
      return { status: 'halted', label: t('Vendor off, trading halted'), tone: 'negative' };
    default:
      return { status: 'skipped', label: t('Nothing compared'), tone: 'neutral' };
  }
}

/** The items worth a line: gaps first, then tickers not compared. */
export function notableItems(c: PriceCheckView): PriceCheckItemView[] {
  const rank = (i: PriceCheckItemView) => (i.status === 'gap' ? 0 : 1);
  return c.items
    .filter((i) => i.status !== 'ok')
    .sort((a, b) => rank(a) - rank(b) || a.ticker.localeCompare(b.ticker));
}

/**
 * Health: the newest second-source price check (roadmap 23.6). Before the
 * tick, held and signalled tickers' vendor closes and adjusted returns are
 * compared with a second source. A gap holds that ticker's new buys for the
 * day. When most tickers gap the vendor is off and the operational halt
 * opens. Hidden before the first check.
 */
@Component({
  selector: 'app-price-check-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RefreshNote, TickerName, AdminDetail, StatusPill, ErrorState, TranslatePipe],
  template: `
    @if (check.error(); as err) {
      <section class="panel" aria-labelledby="price-check-title">
        <div class="panel-head">
          <h2 id="price-check-title">{{ 'Second-source prices' | t }}</h2>
        </div>
        <app-error-state
          [title]="'Could not load the price check' | t"
          [error]="err"
          (retry)="check.reload()"
        />
      </section>
    } @else if (check.hasValue() && check.value(); as c) {
      <section class="panel" aria-labelledby="price-check-title">
        <div class="panel-head">
          <h2 id="price-check-title">{{ 'Second-source prices' | t }}</h2>
          <app-status-pill
            [status]="state(c).status"
            [label]="state(c).label"
            [tone]="state(c).tone"
          />
        </div>
        @if (auto.stale()) {
          <app-refresh-note [at]="auto.updatedAt()" (retry)="auto.refresh()" />
        }
        <div class="body">
          <p class="muted num-text">
            {{
              '{compared} of {checked} tickers compared with {source} for {date}, {when}.'
                | t
                  : {
                      compared: c.tickers_compared,
                      checked: c.tickers_checked,
                      source: c.source,
                      date: c.as_of,
                      when: when(c.checked_at),
                    }
            }}
          </p>
          @if (c.held.length) {
            <p class="problem callout" data-tone="loss" role="note">
              {{ 'New buys held today:' | t }} <strong>{{ c.held.join(', ') }}</strong>.
              {{ 'Sells still go out.' | t }}
            </p>
          }
          @if (c.halt_id) {
            <p class="hint">
              {{
                'Halt #{id} stops new buys everywhere. It clears after a later check agrees and the health check runs.'
                  | t: { id: c.halt_id }
              }}
            </p>
          }
          @if (items().length) {
            <ul class="items">
              @for (i of items(); track i.ticker) {
                <li [class.gap]="i.status === 'gap'">
                  <strong class="key ticker">{{ i.ticker }}</strong>
                  <app-ticker-name inline [ticker]="i.ticker" />
                  <span class="muted">{{ i.detail | t }}</span>
                  <app-admin-detail [text]="i.error_detail" />
                </li>
              }
            </ul>
          }
        </div>
      </section>
    }
  `,
  styles: `
    .body {
      display: grid;
      gap: var(--space-2);
      padding: var(--space-3) var(--space-4);
    }
    .items {
      display: grid;
      gap: var(--space-1);
      margin: 0;
      padding-left: var(--space-4);
    }
    .items li {
      overflow-wrap: anywhere;
    }
    .items li.gap strong {
      color: var(--down);
    }
    .key {
      margin-right: var(--space-2);
      font-family: var(--font-mono);
    }
    .problem {
      overflow-wrap: anywhere;
    }
    @media (max-width: 767.98px) {
      .body {
        padding: var(--space-3);
      }
    }
  `,
})
export class PriceCheckPanel {
  private readonly health = inject(HealthService);

  protected readonly check = keeping(resource({ loader: () => this.health.priceCheck() }));
  protected readonly auto = autoRefresh(() => [this.check]);

  protected readonly items = computed(() => {
    const c = this.check.hasValue() ? this.check.value() : null;
    return c ? notableItems(c) : [];
  });
  protected readonly state = priceCheckState;
  protected readonly when = (at: string) => `${formatAgo(at)}, ${formatDateTime(at)}`;

  reload(): void {
    this.auto.refresh();
  }
}
