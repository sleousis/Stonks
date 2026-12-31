import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';

import { DecisionsService } from '../../api/decisions.service';
import type { TradeDecisionView } from '../../api/models';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { strategyDisplayName } from '../strategy-names';
import { bookState } from './no-book';
import { EmptyState, ErrorState, LoadingState } from './states';
import { TickerInput } from './ticker-input/ticker-input';

/** Short labels for the outcome chip. */
export const OUTCOME_LABELS: Record<string, string> = {
  traded: msg('Traded'),
  trimmed: msg('Trimmed'),
  kept_out: msg('Kept out'),
  held: msg('Held'),
};

/** Why the broker's sizes dropped an order (REQ-LEAD-COIN-11). */
const LOT_REASONS: Record<string, string> = {
  below_min_quantity: msg('Below the smallest order the broker takes.'),
  below_min_value: msg('Worth less than the smallest order the broker takes.'),
};

/** The rule and quantities, or the weights, as one short line. */
export function decisionDetail(d: TradeDecisionView): string {
  const x = d.detail ?? {};
  if ((d.step === 'risk_rule' || d.step === 'lots') && x['original_quantity'] != null) {
    const change = t('{from} to {to} shares', {
      from: String(x['original_quantity']),
      to: String(x['adjusted_quantity']),
    });
    const least = LOT_REASONS[String(x['reason'] ?? '')];
    return least ? `${change}. ${t(least)}` : change;
  }
  if (d.step === 'buffer' && x['target_weight'] != null) {
    const now = x['current_weight'];
    return t('target {target}, now {now}', {
      target: pct(x['target_weight']),
      now: now == null ? t('not known') : pct(now),
    });
  }
  if (d.step === 'rank' && x['winner']) {
    return t('{strategy} won the book', { strategy: strategyDisplayName(String(x['winner'])) });
  }
  return '';
}

function pct(v: unknown): string {
  return `${Math.round(Number(v) * 1000) / 10}%`;
}

/** One trading day of decisions. */
export interface DecisionDay {
  day: string;
  rows: TradeDecisionView[];
}

/** Option orders are checked in their own run the same day: both are the latest. */
function inLatestRun(d: TradeDecisionView, latest: TradeDecisionView): boolean {
  const options = 'options:';
  return (
    d.tick_id === latest.tick_id ||
    (d.as_of === latest.as_of &&
      (d.tick_id.startsWith(options) || latest.tick_id.startsWith(options)))
  );
}

/**
 * The rows to show, grouped by day (newest first). By default only the
 * latest run, without the plain holds that make up most rows.
 */
export function groupDecisions(items: TradeDecisionView[], showAll: boolean): DecisionDay[] {
  const latest = items[0];
  const shown = showAll
    ? items
    : items.filter((d) => inLatestRun(d, latest) && d.outcome !== 'held');
  const days: DecisionDay[] = [];
  for (const d of shown) {
    const last = days.at(-1);
    if (last?.day === d.as_of) last.rows.push(d);
    else days.push({ day: d.as_of, rows: [d] });
  }
  return days;
}

/**
 * Why did a ticker trade or not? Pick one ticker with the shared ticker
 * field, or read the latest run. It sits where trades are (F68): on a
 * trading run's page it reads that run's rows, on an order's page it starts
 * on the order's ticker, on a strategy page it reads that strategy's rows.
 */
@Component({
  selector: 'app-why-not-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [EmptyState, ErrorState, LoadingState, TickerInput, TranslatePipe],
  template: `
    <section class="panel" aria-labelledby="why-not-title">
      <div class="panel-head">
        <h2 id="why-not-title">
          {{ title() | t }}
        </h2>
      </div>
      <div class="panel-body">
        <div class="ask" role="search" [attr.aria-label]="'Ask about one ticker' | t">
          <app-ticker-input
            class="ask-field"
            [label]="'Ticker' | t"
            idPrefix="why-not-ticker"
            [placeholder]="'Ticker or name, e.g. AAPL' | t"
            [single]="true"
            [allowSave]="false"
            [tickers]="ticker() ? [ticker()] : []"
            (tickersChange)="ticker.set($event[0] ?? '')"
          />
          @if (ticker()) {
            <button type="button" class="btn btn-ghost" (click)="clear()">
              {{ 'Show all tickers' | t }}
            </button>
          }
        </div>
        @if (rows.error(); as err) {
          <app-error-state
            [title]="'Could not load the decisions' | t"
            [error]="err"
            (retry)="rows.reload()"
          />
        } @else if (!rows.hasValue()) {
          <app-loading-state [label]="'Loading the decisions' | t" [rows]="3" />
        } @else if (rows.value().items.length === 0) {
          <app-empty-state
            [title]="'Nothing recorded yet' | t"
            [message]="'Each trading run records why a ticker did or did not trade.' | t"
          />
        } @else {
          @for (g of groups(); track g.day) {
            <h3 class="day">{{ g.day }}</h3>
            <ul class="rows">
              @for (d of g.rows; track d.tick_id + d.ticker) {
                <li class="row">
                  <span class="chip" [attr.data-outcome]="d.outcome">{{ label(d.outcome) }}</span>
                  <span class="what">
                    <strong>{{ d.summary }}</strong>
                    @if (d.strategy_id || detail(d)) {
                      <span class="muted">
                        @if (d.strategy_id) {
                          {{ strategyName(d.strategy_id) }}
                        }
                        @if (detail(d); as extra) {
                          @if (d.strategy_id) {
                            ·
                          }
                          {{ extra }}
                        }
                      </span>
                    }
                  </span>
                </li>
              }
            </ul>
          } @empty {
            <p class="muted">
              {{
                tickId()
                  ? ('Nothing traded or was left out on this run.' | t)
                  : ('Nothing traded or was left out on the latest run.' | t)
              }}
            </p>
          }
          @if (!ticker() && !tickId()) {
            <button type="button" class="btn btn-ghost toggle" (click)="showAll.set(!showAll())">
              {{ showAll() ? ('Show the latest run only' | t) : ('Show all' | t) }}
            </button>
          }
        }
      </div>
    </section>
  `,
  styles: `
    :host {
      display: block;
    }
    .ask {
      display: flex;
      flex-wrap: wrap;
      align-items: flex-end;
      gap: var(--space-2);
      margin-bottom: var(--space-3);
    }
    .ask-field {
      flex: 1 1 16rem;
      min-width: 0;
    }
    .ask .btn {
      min-height: var(--touch-min);
    }
    .rows {
      display: grid;
      gap: var(--space-2);
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .row {
      display: flex;
      align-items: flex-start;
      gap: var(--space-2);
    }
    .what {
      display: grid;
      gap: 2px;
      min-width: 0;
      overflow-wrap: anywhere;
    }
    .chip {
      flex: none;
      padding: 2px var(--space-2);
      border-radius: var(--radius-sm);
      background: var(--accent-soft);
      font-size: var(--text-sm);
    }
    .day {
      margin: var(--space-3) 0 var(--space-2);
      font-size: var(--text-sm);
      color: var(--muted);
    }
    .day:first-of-type {
      margin-top: 0;
    }
    .toggle {
      margin-top: var(--space-3);
      min-height: var(--touch-min);
    }
    .chip[data-outcome='kept_out'] {
      background: var(--warn-soft);
    }
  `,
})
export class WhyNotPanel {
  /** A strategy page: that strategy's rows. */
  readonly strategyId = input<string | null>(null);
  /** A portfolio page: that portfolio (default: the one picked in the header). */
  readonly portfolioId = input<string | null>(null);
  /** Start on one ticker (an order or a run's page asks about its own ticker). */
  readonly startTicker = input<string | null>(null);
  /** A trading run's page: only that run's rows. */
  readonly tickId = input<string | null>(null);

  private readonly api = inject(DecisionsService);
  private readonly ctx = inject(PortfolioContextService);

  protected readonly ticker = linkedSignal(() => this.startTicker() ?? '');
  protected readonly showAll = signal(false);

  protected readonly rows = resource({
    params: () => {
      const book = this.portfolioId() ? 'ready' : bookState(this.ctx);
      return book === 'pending'
        ? undefined
        : {
            book,
            portfolioId: this.portfolioId() ?? this.ctx.selectedId(),
            strategyId: this.strategyId(),
            tickId: this.tickId(),
            ticker: this.ticker(),
          };
    },
    // Someone with no portfolio has no decisions to read (the server would answer 404).
    loader: async ({ params: { book, ...query } }) =>
      book === 'none' ? { items: [] } : this.api.list({ ...query, limit: 50 }),
  });

  /** An asked ticker shows all its rows, otherwise the latest run's trades and cuts. */
  protected readonly groups = computed(() =>
    this.rows.hasValue()
      ? groupDecisions(this.rows.value().items, this.showAll() || !!this.ticker())
      : [],
  );

  protected readonly title = computed(() => {
    if (this.strategyId()) return msg('Why did it trade a ticker or not?');
    if (this.tickId()) return msg('Why did a ticker trade or not on this run?');
    return msg('Why did a ticker trade or not?');
  });

  protected clear(): void {
    this.ticker.set('');
  }

  protected label(outcome: string): string {
    return t(OUTCOME_LABELS[outcome] ?? outcome);
  }

  protected readonly strategyName = (id: string) => strategyDisplayName(id);

  protected detail(d: TradeDecisionView): string {
    return decisionDetail(d);
  }
}
