import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  inject,
  resource,
  signal,
  viewChild,
} from '@angular/core';

import { JournalService } from '../../api/journal.service';
import { SessionService } from '../../core/auth/session.service';
import {
  MISSING,
  MONEY_MASK,
  formatDate,
  formatMoney,
  isoDay,
  moneyHidden,
  toneClass,
} from '../../core/format/format';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { FirstView } from '../../shared/first-view';
import { FirstTrade } from '../../shared/ui/first-trade';
import { LeftOutNote, STALE_RATE, StaleNote } from '../../shared/ui/figure-notes';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatTile } from '../../shared/ui/stat-tile';
import { JournalDayNote } from './journal-day-note';
import { JournalDayNoteView } from './journal-day-note-view';
import { JournalDaySheet } from './journal-day-sheet';
import { JournalFilterBar, filterQuery, journalFilterState } from './journal-filters';
import { monthGrid, monthName, shiftMonth, unconvertedText } from './journal-format';
import { msg, t } from '../../core/i18n/translate';
import { ratesLine } from '../../shared/returns';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

const WEEKDAYS = [
  msg('Mon'),
  msg('Tue'),
  msg('Wed'),
  msg('Thu'),
  msg('Fri'),
  msg('Sat'),
  msg('Sun'),
];

/**
 * Realised P&L on the day each trade closed, one month at a time, with the
 * week's total at the end of each row and the months listed below. Money is
 * in the portfolio's base currency.
 */
@Component({
  selector: 'app-journal-calendar',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TranslatePipe,
    StatTile,
    EmptyState,
    ErrorState,
    LoadingState,
    FirstView,
    FirstTrade,
    JournalDayNote,
    JournalDayNoteView,
    JournalDaySheet,
    JournalFilterBar,
    LeftOutNote,
    StaleNote,
  ],
  styleUrl: './journal.scss',
  template: `
    <section class="page-section" aria-labelledby="cal-title">
      <header class="section-head">
        <h2 id="cal-title">{{ 'P&L calendar' | t }}</h2>
        <div class="month-nav">
          <button
            type="button"
            class="btn btn-ghost btn-icon"
            (click)="month.set(prev())"
            [attr.aria-label]="'Show {month}' | t: { month: label(prev()) }"
          >
            <svg
              viewBox="0 0 16 16"
              fill="none"
              stroke="currentColor"
              stroke-width="1.6"
              aria-hidden="true"
            >
              <path d="M10 3.5 5.5 8l4.5 4.5" />
            </svg>
          </button>
          <span class="month-name" aria-live="polite">{{ label(month()) }}</span>
          <button
            type="button"
            class="btn btn-ghost btn-icon"
            (click)="month.set(next())"
            [attr.aria-label]="'Show {month}' | t: { month: label(next()) }"
          >
            <svg
              viewBox="0 0 16 16"
              fill="none"
              stroke="currentColor"
              stroke-width="1.6"
              aria-hidden="true"
            >
              <path d="M6 3.5 10.5 8 6 12.5" />
            </svg>
          </button>
        </div>
      </header>

      <div class="section-body">
        <app-first-view [label]="'Loading the calendar' | t" [reads]="[calendar]" [rows]="5">
          <app-journal-filters [state]="filters" />
          @if (calendar.error(); as err) {
            <app-error-state
              [title]="'Could not load the calendar' | t"
              [error]="err"
              (retry)="calendar.reload()"
            />
          } @else if (!calendar.hasValue()) {
            <app-loading-state [label]="'Loading the calendar' | t" [rows]="5" />
          } @else if (calendar.value().trades === 0 && calendar.value().unconverted === 0) {
            @if (filtered()) {
              <app-empty-state
                [title]="'No trades match these filters' | t"
                [message]="'Change or clear the filters to see more trades.' | t"
              />
            } @else {
              <app-first-trade
                [title]="'No closed trades yet' | t"
                [message]="'Each day fills in when a trade closes.' | t"
              />
            }
          } @else {
            @let cal = calendar.value();
            <div class="tiles summary-strip" [attr.aria-label]="'Calendar totals' | t">
              <app-stat-tile
                [label]="'Realised' | t"
                [value]="money(cal.total)"
                [detail]="closedText(cal.trades)"
                [help]="false"
              />
              <app-stat-tile
                [label]="'This month' | t"
                [value]="money(monthTotal())"
                [help]="false"
              />
              <app-stat-tile
                [label]="'Best day this month' | t"
                [value]="best() ? money(best()!.pnl) : missing"
                [detail]="best() ? dayText(best()!.key) : null"
                [help]="false"
              />
              <app-stat-tile
                [label]="'Worst day this month' | t"
                [value]="worst() ? money(worst()!.pnl) : missing"
                [detail]="worst() ? dayText(worst()!.key) : null"
                [help]="false"
              />
            </div>
            @if (cal.unconverted > 0) {
              <app-left-out-note [text]="leftOut(cal)" />
            }
            @if (cal.fx_stale_day; as old) {
              <app-stale-note [day]="old" [text]="staleRate | t" />
            }
            @if (rates(cal.fx_first_day, cal.fx_last_day); as line) {
              <p class="lead">{{ line }}</p>
            }
            <div class="cal-layout">
              <table class="cal">
                <caption class="visually-hidden">
                  {{
                    'Realised P&L by day in {month}, with the total of each week'
                      | t: { month: label(month()) }
                  }}
                </caption>
                <thead>
                  <tr>
                    @for (d of weekdays; track d) {
                      <th scope="col">{{ d | t }}</th>
                    }
                    <th scope="col" class="week-head">{{ 'Week' | t }}</th>
                  </tr>
                </thead>
                <tbody>
                  @for (w of weeks(); track $index) {
                    <tr>
                      @for (c of w.cells; track $index) {
                        <td
                          [class.pad]="c.iso === null"
                          [class.traded]="c.pnl !== null"
                          [class.today]="c.iso === today"
                          [class]="tone(c.pnl)"
                        >
                          @if (c.iso) {
                            <button
                              type="button"
                              class="day num day-pick"
                              [attr.aria-label]="
                                c.day + ', ' + ('Trades of {day}' | t: { day: dayText(c.iso) })
                              "
                              (click)="openDay(c.iso)"
                            >
                              {{ c.day }}
                            </button>
                            @if (noted().has(c.iso)) {
                              <span class="note-mark" [title]="'Has a day note' | t">
                                <span class="visually-hidden">{{ 'Has a day note' | t }}</span>
                              </span>
                            }
                            @if (c.pnl !== null) {
                              <span class="amt num">{{ money(c.pnl) }}</span>
                              <span class="amt-short num" aria-hidden="true">{{
                                short(c.pnl)
                              }}</span>
                              <span class="visually-hidden">{{ tradesText(c.trades) }}</span>
                            }
                          }
                        </td>
                      }
                      <td class="week num" [class]="tone(w.total)">
                        @if (w.total !== null) {
                          <span class="amt-full">{{ money(w.total) }}</span>
                          <span class="amt-short" aria-hidden="true">{{ short(w.total) }}</span>
                        }
                      </td>
                    </tr>
                  }
                </tbody>
              </table>

              @if (tradedWeeks().length > 0) {
                <!-- Phones hide the week column, so a day keeps 44px (REQ-BOOKS-PERF-1). -->
                <div class="by-week">
                  <h3 class="sub-title">{{ 'By week' | t }}</h3>
                  <ul class="row-list">
                    @for (w of tradedWeeks(); track w.from) {
                      <li>
                        <span class="row-main"
                          >{{ '{from} to {to}' | t: { from: dayText(w.from), to: dayText(w.to) } }}
                        </span>
                        <span class="row-figure num" [class]="tone(w.total)">{{
                          money(w.total)
                        }}</span>
                      </li>
                    }
                  </ul>
                </div>
              }
              @if (cal.months.length > 0) {
                <div class="by-month">
                  <h3 class="sub-title">{{ 'By month' | t }}</h3>
                  <ul class="row-list months">
                    @for (m of cal.months; track m.key) {
                      <li [class.current]="m.key === month()">
                        <button type="button" class="month-pick" (click)="month.set(m.key)">
                          <span class="row-main">{{ label(m.key) }}</span>
                          <span class="row-meta">{{
                            '{closed} closed, {won} won' | t: { closed: m.trades, won: m.wins }
                          }}</span>
                        </button>
                        <span class="row-figure" [class]="tone(m.pnl)">{{ money(m.pnl) }}</span>
                      </li>
                    }
                  </ul>
                </div>
              }
            </div>
          }
          @if (canWrite()) {
            <app-journal-day-note #note [(picked)]="picked" (saved)="calendar.reload()" />
          } @else {
            <app-journal-day-note-view [picked]="picked()" />
          }
        </app-first-view>
        <app-journal-day-sheet
          [day]="sheetDay()"
          [total]="sheetTotal()"
          [currency]="base()"
          [filters]="filters.filters()"
          [canWrite]="canWrite()"
          (dismiss)="sheetDay.set(null)"
          (note)="writeNote()"
        />
      </div>
    </section>
  `,
  styles: `
    /* The whole square is the button; the amounts sit on top of it. */
    .day-pick {
      position: absolute;
      inset: 0;
      display: flex;
      align-items: flex-start;
      width: 100%;
      background: none;
      border: 0;
      border-radius: inherit;
      padding: var(--space-2);
      text-align: left;
      color: inherit;
      cursor: pointer;
    }
    .day-pick:hover {
      background: color-mix(in srgb, var(--ink) 6%, transparent);
    }
    .day-pick:focus-visible {
      outline-offset: -2px;
    }
    .amt,
    .amt-short,
    .note-mark {
      pointer-events: none;
    }
    .note-mark {
      position: absolute;
      top: var(--space-2);
      right: var(--space-2);
      width: 0.4rem;
      height: 0.4rem;
      border-radius: 50%;
      background: var(--accent, currentColor);
    }
  `,
})
export class JournalCalendar {
  protected readonly missing = MISSING;
  protected readonly rates = ratesLine;
  protected readonly staleRate = STALE_RATE;
  protected readonly leftOut = unconvertedText;
  private readonly journal = inject(JournalService);
  private readonly ctx = inject(PortfolioContextService);

  private readonly session = inject(SessionService);

  protected readonly canWrite = computed(() => this.session.can('portfolio.manage'));
  protected readonly weekdays = WEEKDAYS;
  protected readonly today = isoDay();
  readonly month = signal(isoDay().slice(0, 7));

  /** The trades list's filters, from the URL (REQ-BOOKS-JRN-21); the calendar counts closed trades. */
  protected readonly filters = journalFilterState();

  protected readonly filtered = computed(
    () => Object.keys(filterQuery(this.filters.filters())).length > 0,
  );

  protected readonly calendar = resource({
    params: () => ({
      portfolio: this.ctx.selectedId(),
      filters: filterQuery(this.filters.filters()),
    }),
    loader: ({ params }) => this.journal.calendar(params.filters),
  });

  /** The day the note shows (null: today). */
  protected readonly picked = signal<string | null>(null);
  /** The day whose trades are open in the sheet. */
  protected readonly sheetDay = signal<string | null>(null);
  protected readonly sheetTotal = computed(() => {
    const day = this.sheetDay();
    if (day === null || !this.calendar.hasValue()) return null;
    return this.calendar.value().days.find((d) => d.key === day)?.pnl ?? null;
  });
  protected readonly base = computed(() =>
    this.calendar.hasValue() ? this.calendar.value().base_currency : null,
  );
  private readonly note = viewChild('note', { read: ElementRef });
  /** Days with a note, marked on the calendar. */
  protected readonly noted = computed(
    () =>
      new Set(
        this.calendar.hasValue() ? (this.calendar.value().day_notes ?? []).map((n) => n.day) : [],
      ),
  );

  protected readonly prev = computed(() => shiftMonth(this.month(), -1));
  protected readonly next = computed(() => shiftMonth(this.month(), 1));

  protected readonly weeks = computed(() =>
    monthGrid(this.month(), this.calendar.hasValue() ? this.calendar.value().days : []),
  );

  /** The weeks with a closed trade, each by its first and last day in the month. */
  protected readonly tradedWeeks = computed(() =>
    this.weeks().flatMap((w) => {
      const days = w.cells.flatMap((c) => (c.iso ? [c.iso] : []));
      return w.total === null ? [] : [{ from: days[0], to: days[days.length - 1], total: w.total }];
    }),
  );

  protected readonly monthTotal = computed(() => {
    if (!this.calendar.hasValue()) return 0;
    return this.calendar.value().months.find((m) => m.key === this.month())?.pnl ?? 0;
  });

  /** The days of the month shown, so best and worst never come from another month. */
  private readonly monthDays = computed(() =>
    this.calendar.hasValue()
      ? this.calendar.value().days.filter((d) => d.key.startsWith(this.month()))
      : [],
  );
  protected readonly best = computed(() => {
    const days = this.monthDays().filter((d) => d.pnl > 0);
    return days.length ? days.reduce((a, b) => (b.pnl > a.pnl ? b : a)) : null;
  });
  protected readonly worst = computed(() => {
    const days = this.monthDays().filter((d) => d.pnl < 0);
    return days.length ? days.reduce((a, b) => (b.pnl < a.pnl ? b : a)) : null;
  });

  protected openDay(day: string): void {
    this.picked.set(day);
    this.sheetDay.set(day);
  }

  /** Close the sheet and go to the note of the day it showed. */
  protected writeNote(): void {
    this.sheetDay.set(null);
    // After the sheet has closed and given focus back to the day.
    setTimeout(() => {
      const field = this.note()?.nativeElement.querySelector('#note-plan') as HTMLElement | null;
      field?.focus({ preventScroll: true });
      field?.scrollIntoView?.({ block: 'center' });
    });
  }

  protected tradesText(n: number): string {
    return n === 1 ? t('{n} trade', { n }) : t('{n} trades', { n });
  }

  protected closedText(n: number): string {
    return n === 1 ? t('{n} trade closed', { n }) : t('{n} trades closed', { n });
  }

  protected dayText(iso: string): string {
    return formatDate(iso);
  }

  protected label(month: string): string {
    return monthName(month);
  }

  protected money(value: number | null | undefined): string {
    return formatMoney(value, { currency: this.base(), signed: true });
  }

  /**
   * A figure that fits a phone's day square: signed, whole units, thousands
   * as k (+205, -1.2k). The full amount stays in the cell for screen readers.
   * It is a money amount too, so Hide money amounts masks it (REQ-BOOKS-X-10).
   */
  protected short(value: number): string {
    if (moneyHidden()) return MONEY_MASK;
    const sign = value > 0 ? '+' : value < 0 ? '-' : '';
    const abs = Math.abs(value);
    if (abs >= 1_000_000) return `${sign}${(abs / 1_000_000).toFixed(1)}m`;
    if (abs >= 10_000) return `${sign}${Math.round(abs / 1000)}k`;
    if (abs >= 1000) return `${sign}${(abs / 1000).toFixed(1)}k`;
    return `${sign}${Math.round(abs)}`;
  }

  protected tone(value: number | null): string {
    return value === null ? '' : toneClass(value);
  }
}
