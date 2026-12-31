import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';

import { InsightsService } from '../../api/insights.service';
import type { PeriodReportView } from '../../api/models';
import { PortfolioService } from '../../api/portfolio.service';
import { MISSING, formatDate, formatMoney, formatPercent, isoDay } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { PrintService } from '../../shared/print.service';
import { ratesLine, returnCovers } from '../../shared/returns';
import { BookStamp } from '../../shared/ui/book-stamp';
import { ExportButton } from '../../shared/ui/export-button';
import { LeftOutNote, STALE_RATE, StaleNote } from '../../shared/ui/figure-notes';
import { NoBook, bookState } from '../../shared/ui/no-book';
import { PageHeader } from '../../shared/ui/page-header';
import { Segmented, type SegmentOption } from '../../shared/ui/segmented';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { monthName } from '../journal/journal-format';
import { InsightsNav } from './insights-nav';
import { unpricedText } from './unpriced';

type Kind = PeriodReportView['kind'];

const KINDS: readonly SegmentOption<Kind>[] = [
  { value: 'month', label: msg('Month') },
  { value: 'quarter', label: msg('Quarter') },
  { value: 'year', label: msg('Year') },
];

/** How far back each picker goes. */
const MONTHS_BACK = 24;
const QUARTERS_BACK = 12;
const YEARS_BACK = 8;

/** The periods of one kind as the API names them, the running one first. */
export function periodKeys(kind: Kind, now = new Date()): string[] {
  const [year, monthNumber] = isoDay(now).split('-').map(Number);
  const month = monthNumber - 1;
  const pad = (n: number) => String(n).padStart(2, '0');
  if (kind === 'year') return Array.from({ length: YEARS_BACK }, (_, i) => String(year - i));
  if (kind === 'quarter') {
    const latest = year * 4 + Math.floor(month / 3);
    return Array.from({ length: QUARTERS_BACK }, (_, i) => {
      const q = latest - i;
      return `${Math.floor(q / 4)}-Q${(q % 4) + 1}`;
    });
  }
  const latest = year * 12 + month;
  return Array.from({ length: MONTHS_BACK }, (_, i) => {
    const m = latest - i;
    return `${Math.floor(m / 12)}-${pad((m % 12) + 1)}`;
  });
}

/** The period of one kind that holds `day` (YYYY-MM-DD). */
export function periodOf(kind: Kind, day: string): string {
  const [year, month] = day.split('-');
  if (kind === 'year') return year;
  return kind === 'month' ? `${year}-${month}` : `${year}-Q${Math.ceil(Number(month) / 3)}`;
}

/**
 * The periods a portfolio can report on: from its first saved value on, and
 * always the running one. Keys of one kind sort as text.
 */
export function heldPeriods(kind: Kind, keys: readonly string[], firstDay: string | null) {
  const from = firstDay ? periodOf(kind, firstDay) : null;
  return keys.filter((key, i) => i === 0 || (from !== null && key >= from));
}

/**
 * The period the page opens on: the last finished one, which a report is
 * usually for, unless the portfolio had no two days in it. Then the running
 * one, so the page never opens on an empty report (U-27).
 */
export function openingPeriod(kind: Kind, keys: readonly string[], firstDay: string | null) {
  if (!firstDay) return keys[0];
  const second = new Date(`${firstDay}T00:00:00Z`);
  second.setUTCDate(second.getUTCDate() + 1);
  const from = periodOf(kind, second.toISOString().slice(0, 10));
  return keys.length > 1 && from <= keys[1] ? keys[1] : keys[0];
}

/** "March 2026", "Q1 2026" or "2026". */
export function periodName(key: string): string {
  const [year, part] = key.split('-');
  if (!part) return year;
  if (part.startsWith('Q')) return `${part} ${year}`;
  return monthName(key);
}

export interface ReportRow {
  key: string;
  label: string;
  value: string;
  /** The days the figure covers and what it counts. */
  covers: string;
}

/** The report as rows: each figure, its value and the days behind it. */
export function reportRows(r: PeriodReportView): ReportRow[] {
  const money = (v: number | null, signed = false) =>
    v == null ? MISSING : formatMoney(v, { currency: r.currency, signed });
  const pct = (v: number | null | undefined) =>
    v == null ? MISSING : formatPercent(v, { signed: true, digits: 2 });
  const days = (a: string | null | undefined, b: string | null | undefined) =>
    a && b ? t('{start} to {end}', { start: formatDate(a), end: formatDate(b) }) : '';
  const held = days(r.first_day, r.last_day);
  const whole = days(r.start, r.end);
  const row = (key: string, label: string, value: string, covers: string): ReportRow => ({
    key,
    label,
    value,
    covers,
  });
  const method = (m: 'TWR' | 'MWR', label: string) => {
    const f = r.returns.find((x) => x.method === m);
    return row(m, label, pct(f?.value), f ? returnCovers(f) : t('Cannot be measured'));
  };
  return [
    row(
      'start',
      t('Value at the start'),
      money(r.start_value),
      r.first_day ? formatDate(r.first_day) : '',
    ),
    row('end', t('Value at the end'), money(r.end_value), r.last_day ? formatDate(r.last_day) : ''),
    method('TWR', t('Time-weighted return')),
    method('MWR', t('Money-weighted return')),
    row(
      'benchmark',
      r.benchmark ? t('Benchmark, {ticker}', { ticker: r.benchmark.ticker }) : t('Benchmark'),
      pct(r.benchmark?.value),
      r.benchmark
        ? t('{days}, dividends in', { days: days(r.benchmark.start_day, r.benchmark.end_day) })
        : t('No prices for these dates'),
    ),
    row('flows', t('Net deposits'), money(r.net_flows, true), held),
    row(
      'realised',
      t('Realised P&L'),
      money(r.realised, true),
      t('Closed {days}, fees in, dividends apart', { days: whole }),
    ),
    row(
      'unrealised',
      t('Unrealised P&L'),
      money(r.unrealised, true),
      r.prices_as_of
        ? t('Open on {day}, oldest price {price}', {
            day: formatDate(r.last_day ?? r.end),
            price: formatDate(r.prices_as_of),
          })
        : t('No open positions'),
    ),
    row('fees', t('Fees'), money(r.fees), whole),
    row(
      'dividends',
      t('Dividends'),
      money(r.dividends),
      t('{days}, after tax withheld', { days: whole }),
    ),
    row(
      'drawdown',
      t('Largest drawdown'),
      pct(r.largest_drawdown),
      r.drawdown_peak_day && r.drawdown_low_day
        ? t('From the peak on {peak} to the low on {low}', {
            peak: formatDate(r.drawdown_peak_day),
            low: formatDate(r.drawdown_low_day),
          })
        : held,
    ),
  ];
}

/**
 * One month, quarter or year of the picked portfolio (REQ-BOOKS-PNL-13):
 * both returns beside the benchmark, deposits, realised and unrealised
 * profit, fees, dividends and the largest drawdown, each with the days it
 * covers. It downloads as CSV and prints on one page.
 */
@Component({
  selector: 'app-period-report-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    LeftOutNote,
    StaleNote,
    BookStamp,
    TranslatePipe,
    PageHeader,
    InsightsNav,
    ExportButton,
    NoBook,
    Segmented,
    LoadingState,
    ErrorState,
  ],
  template: `
    <app-page-header
      [title]="'Period report' | t"
      [description]="'One month, quarter or year of this portfolio, to keep, print or send.' | t"
    >
      <app-book-stamp stamp />
      <!-- Also while the portfolio loads, so the header keeps its height. -->
      @if (book() !== 'none') {
        <ng-container ngProjectAs="[actions]">
          <app-export-button
            kind="period-report"
            [period]="period()"
            [label]="'Report CSV' | t"
            [ghost]="true"
          />
          <button
            type="button"
            class="btn print"
            [disabled]="!report.hasValue() || report.isLoading()"
            (click)="print()"
          >
            {{ 'Print or save as PDF' | t }}
          </button>
        </ng-container>
      }
    </app-page-header>
    <app-insights-nav class="print-hide" />

    @if (book() === 'none') {
      <app-no-book importCsv [message]="'Reports show here once you have a portfolio.' | t" />
    } @else {
      <div class="pick print-hide">
        <app-segmented [label]="'Report length' | t" [options]="kinds" [(value)]="kind" />
        <div class="field">
          <label for="report-period">{{ 'Period' | t }}</label>
          <select id="report-period" class="input" (change)="period.set($any($event.target).value)">
            @for (key of keys(); track key) {
              <option [value]="key" [selected]="key === period()">{{ name(key) }}</option>
            }
          </select>
        </div>
      </div>

      <section class="page-section" aria-labelledby="report-title">
        <header class="section-head">
          <h2 id="report-title">{{ title() }}</h2>
        </header>
        <div class="section-body">
          @if (report.error(); as err) {
            <app-error-state
              [title]="'Could not load the report' | t"
              [error]="err"
              (retry)="report.reload()"
            />
          } @else if (!report.hasValue()) {
            <app-loading-state [label]="'Loading the report' | t" [rows]="8" />
          } @else {
            @let r = report.value();
            <p class="hint">
              {{
                r.series === 'live'
                  ? ('Real money, in {currency}.' | t: { currency: r.currency })
                  : ('Paper money, in {currency}.' | t: { currency: r.currency })
              }}
              @if (!r.complete) {
                {{ 'This period is still running.' | t }}
              }
            </p>
            <table class="table report">
              <caption class="visually-hidden">
                {{
                  title()
                }}
              </caption>
              <thead>
                <tr>
                  <th scope="col">{{ 'Figure' | t }}</th>
                  <th scope="col" class="end">{{ 'Value' | t }}</th>
                  <th scope="col">{{ 'Covers' | t }}</th>
                </tr>
              </thead>
              <tbody>
                @for (row of rows(); track row.key) {
                  <tr>
                    <th scope="row">{{ row.label }}</th>
                    <td class="num card-money">{{ row.value }}</td>
                    <td class="covers">{{ row.covers }}</td>
                  </tr>
                }
              </tbody>
            </table>
            @if (rates(r.fx_first_day, r.fx_last_day); as line) {
              <p class="hint">{{ line }}</p>
            }
            @if (r.fx_stale_day; as old) {
              <app-stale-note [day]="old" [text]="staleRate | t" />
            }
            @if (unpriced(); as text) {
              <app-left-out-note [text]="text" />
            }
            @if (notes().length) {
              <ul class="callout notes" [attr.aria-label]="'About these numbers' | t">
                @for (note of notes(); track note) {
                  <li>{{ note }}</li>
                }
              </ul>
            }
            <p class="print-only hint">
              {{ 'Stonks, printed {day}. Not financial or tax advice.' | t: { day: today } }}
            </p>
          }
        </div>
      </section>
    }
  `,
  styles: `
    @use 'money-cards' as cards;

    .report {
      @include cards.stack;
    }
    /* Narrow phones: a long label ("Print or save as PDF" in Greek) gets a row
       of its own, or it stands three lines deep in half of one. */
    @media (max-width: 22.5rem) {
      app-export-button,
      .print {
        grid-column: 1 / -1;
      }
    }
    .pick {
      display: flex;
      flex-wrap: wrap;
      align-items: end;
      gap: var(--space-3) var(--space-4);
      margin: var(--space-4) 0;
    }
    .hint {
      max-width: var(--measure);
      margin: 0 0 var(--space-3);
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .report {
      margin-bottom: var(--space-4);
    }
    .report th[scope='row'] {
      font-weight: var(--weight-semibold);
      text-align: left;
    }
    .report td.num {
      text-align: right;
      white-space: nowrap;
    }
    .covers {
      color: var(--muted);
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    /* At 320px (a zoomed page too) the three columns still fit. */
    @media (max-width: 359.98px) {
      .report th,
      .report td {
        padding-inline: var(--space-1);
      }
      .report th {
        overflow-wrap: anywhere;
      }
    }
    .notes {
      margin: 0 0 var(--space-4);
      padding-left: var(--space-7);
      font-size: var(--text-sm);
    }
  `,
})
export class PeriodReportPage {
  private readonly api = inject(InsightsService);
  private readonly books = inject(PortfolioService);
  private readonly ctx = inject(PortfolioContextService);
  private readonly printer = inject(PrintService);

  protected readonly book = computed(() => bookState(this.ctx));
  protected readonly kinds = KINDS;
  protected readonly kind = signal<Kind>('month');
  /** The day of the portfolio's first saved value; null before it has one. */
  private readonly history = resource({
    params: () => (this.book() === 'ready' ? { portfolio: this.ctx.selectedId() } : undefined),
    loader: async () => (await this.books.pnl({ view: 'overview' })).first_day ?? null,
  });
  /** Known, or not to be had: then every period is offered, as before. */
  private readonly settled = computed(() => this.history.hasValue() || !!this.history.error());
  protected readonly keys = computed(() => {
    const all = periodKeys(this.kind());
    return this.history.hasValue() ? heldPeriods(this.kind(), all, this.history.value()) : all;
  });
  protected readonly period = linkedSignal(() =>
    this.history.hasValue()
      ? openingPeriod(this.kind(), this.keys(), this.history.value())
      : this.keys()[1],
  );

  protected readonly report = resource({
    params: () =>
      this.book() === 'ready' && this.settled()
        ? { portfolio: this.ctx.selectedId(), period: this.period() }
        : undefined,
    loader: ({ params }) => this.api.periodReport(params.period),
  });
  protected readonly rows = computed(() =>
    this.report.hasValue() ? reportRows(this.report.value()) : [],
  );
  protected readonly title = computed(() => {
    const name = this.ctx.current()?.name;
    const period = periodName(this.period());
    return name ? t('{portfolio}, {period}', { portfolio: name, period }) : period;
  });
  protected readonly name = periodName;
  protected readonly rates = ratesLine;
  protected readonly staleRate = STALE_RATE;
  /** Positions left out for want of a price (REQ-BOOKS-ST-2). */
  protected readonly unpriced = computed(() =>
    this.report.hasValue() ? unpricedText(this.report.value().unpriced ?? []) : null,
  );
  /** The server's notes, less the one the partial line already says. */
  protected readonly notes = computed(() => {
    if (!this.report.hasValue()) return [];
    const r = this.report.value();
    // i18n-ok: the start of the server's own note, matched and not shown.
    const said = r.unpriced?.length ? `${r.unpriced.join(', ')}: no close` : null;
    return (r.notes ?? []).filter((n) => !said || !n.startsWith(said));
  });
  protected readonly today = formatDate(new Date().toISOString());

  protected print(): void {
    void this.printer.print();
  }
}
