import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  output,
  resource,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { TickerName } from '../../shared/ticker/ticker-name';
import { JournalService } from '../../api/journal.service';
import type { JournalTradeView } from '../../api/models';
import { formatDate, formatMoney, toneClass } from '../../core/format/format';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { Sheet } from '../../shared/ui/sheet';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { type JournalFilters, filterQuery } from './journal-filters';
import { formatR } from './journal-format';

/** More trades than this in one day are a link to the trades list. */
const DAY_LIMIT = 100;

/**
 * The trades that closed on one day of the P&L calendar (REQ-BOOKS-PERF-1),
 * in the sheet every phone page uses. The calendar's filters still apply.
 */
@Component({
  selector: 'app-journal-day-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TickerName, RouterLink, Sheet, ErrorState, LoadingState, TranslatePipe],
  template: `
    <app-sheet [open]="day() !== null" labelledBy="day-sheet-title" (dismiss)="dismiss.emit()">
      @if (day(); as iso) {
        <div class="sheet-form">
          <header class="head">
            <h2 id="day-sheet-title">{{ dayText(iso) }}</h2>
            @if (total() !== null) {
              <span class="total num" [class]="tone(total())">{{ money(total()) }}</span>
            }
          </header>
          @if (trades.error(); as err) {
            <app-error-state
              [title]="'Could not load the trades of this day' | t"
              [error]="err"
              (retry)="trades.reload()"
            />
          } @else if (!trades.hasValue()) {
            <app-loading-state [label]="'Loading the trades of this day' | t" [rows]="3" />
          } @else if (trades.value().items.length === 0) {
            <p class="sheet-message">{{ 'No trade closed on this day.' | t }}</p>
          } @else {
            <ul class="trades">
              @for (l of trades.value().items; track l.leg_id) {
                <li>
                  <a [routerLink]="['/journal/trades', l.trade_id]" (click)="dismiss.emit()">
                    <span class="name">
                      <span class="ticker">{{ l.ticker }}</span>
                      <app-ticker-name [ticker]="l.ticker" inline />
                      <span class="muted">{{
                        l.side === 'short' ? ('short' | t) : ('long' | t)
                      }}</span>
                    </span>
                    <span class="figure num" [class]="tone(result(l))">{{ resultText(l) }}</span>
                    <span class="r num muted">{{ r(l) }}</span>
                  </a>
                </li>
              }
            </ul>
            @if (trades.value().total > trades.value().items.length) {
              <a
                class="text-link touch-link"
                routerLink="/journal"
                [queryParams]="{ status: 'closed', since: iso, until: iso, tab: null }"
                queryParamsHandling="merge"
                (click)="dismiss.emit()"
                >{{ 'See all {n} trades' | t: { n: trades.value().total } }}</a
              >
            }
          }
          <div class="sheet-actions">
            @if (canWrite()) {
              <button type="button" class="btn" (click)="note.emit()">
                {{ 'Write the day note' | t }}
              </button>
            }
            <button type="button" class="btn btn-primary" (click)="dismiss.emit()">
              {{ 'Close' | t }}
            </button>
          </div>
        </div>
      }
    </app-sheet>
  `,
  styles: `
    .head {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      justify-content: space-between;
      gap: var(--space-1) var(--space-3);
    }
    .total {
      font-size: var(--text-section);
      font-weight: var(--weight-semibold);
    }
    .trades {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .trades li {
      border-top: 1px solid var(--rule);
    }
    .trades a {
      display: grid;
      grid-template-columns: minmax(0, 1fr) auto;
      align-items: center;
      gap: 2px var(--space-3);
      min-height: var(--touch-min);
      padding: var(--space-2) 0;
      color: var(--ink);
      text-decoration: none;
    }
    .trades a:hover .ticker {
      text-decoration: underline;
    }
    .name {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: var(--space-2);
      min-width: 0;
    }
    .ticker {
      font-weight: var(--weight-semibold);
    }
    .figure {
      font-size: var(--text-lead);
      font-weight: var(--weight-semibold);
      text-align: right;
    }
    .r {
      grid-column: 2;
      font-size: var(--text-sm);
      text-align: right;
    }
  `,
})
export class JournalDaySheet {
  private readonly journal = inject(JournalService);
  private readonly ctx = inject(PortfolioContextService);

  /** The day shown; null closes the sheet. */
  readonly day = input.required<string | null>();
  /** What that day made or lost, as the calendar counts it. */
  readonly total = input<number | null>(null);
  readonly currency = input<string | null>(null);
  readonly filters = input<JournalFilters>({});
  readonly canWrite = input(false);
  readonly dismiss = output<void>();
  readonly note = output<void>();

  /** The calendar's own filters, narrowed to the day; its date range still counts. */
  private readonly query = computed(() => {
    const day = this.day();
    if (day === null) return undefined;
    const f = filterQuery(this.filters());
    return {
      ...f,
      status: 'closed' as const,
      since: f.since && f.since > day ? f.since : day,
      until: f.until && f.until < day ? f.until : day,
      limit: DAY_LIMIT,
    };
  });

  protected readonly trades = resource({
    params: () => {
      const query = this.query();
      return query ? { portfolio: this.ctx.selectedId(), query } : undefined;
    },
    loader: ({ params }) => this.journal.trades(params.query),
  });

  protected readonly tone = (value: number | null) => (value === null ? '' : toneClass(value));
  protected readonly dayText = (iso: string) => formatDate(iso);
  protected readonly r = (l: JournalTradeView) => formatR(l.r_multiple);

  /** The result in the portfolio's currency, like the calendar; its own when no rate is stored. */
  protected result(l: JournalTradeView): number {
    return l.pnl_base ?? l.pnl;
  }
  protected resultText(l: JournalTradeView): string {
    const currency = l.pnl_base == null ? l.currency : this.currency();
    return formatMoney(this.result(l), { currency, signed: true });
  }
  protected money(value: number | null): string {
    return formatMoney(value, { currency: this.currency(), signed: true });
  }
}
