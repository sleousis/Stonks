import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { CalendarsService } from '../../api/calendars.service';
import type { EarningsWarning } from '../../api/models';
import { formatDate, marketDateTime } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { timingLabel } from '../calendar/calendar-view';

/** A ticker worth asking about: `AAPL.US`, `BRK-B.US`, `BTC-USD.CC`. */
const TICKER = /^[A-Z0-9][A-Z0-9.-]{0,30}\.[A-Z]{1,6}$/;

/** "Earnings on 2026-10-29, after the close, before the next open (2026-10-30 13:30)." */
export function warningText(w: EarningsWarning): string {
  const when = timingLabel(w.before_after_market).toLowerCase();
  const values = {
    ticker: w.ticker,
    date: formatDate(w.report_date),
    when,
    open: marketDateTime(w.next_open, w.exchange_time_zone),
  };
  const first = w.before_after_market
    ? t('{ticker} reports earnings on {date}, {when}, before the next open ({open}).', values)
    : t('{ticker} reports earnings on {date}, before the next open ({open}).', values);
  return `${first} ${t('An order placed now fills after the report, and the price can jump.')}`;
}

/**
 * The order ticket's warning line: the ticker reports earnings between now
 * and the next open, so an order placed now fills after the report. Shows
 * nothing when there is no report, and nothing when the check fails (the
 * call is silent, so a failure never blocks the ticket).
 */
@Component({
  selector: 'app-earnings-warning',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, TranslatePipe],
  template: `
    @if (warning(); as w) {
      <p class="warning callout" data-tone="warn" role="status">
        <span class="mark" aria-hidden="true">!</span>
        <span class="text">
          <strong>{{ 'Earnings before the next open.' | t }}</strong> {{ text(w) }}
          <a
            [routerLink]="['/calendar']"
            [queryParams]="{ ticker: w.ticker, date: w.report_date }"
            >{{ 'See the calendar' | t }}</a
          >
        </span>
      </p>
    }
  `,
  styles: `
    :host {
      display: block;
    }
    .warning {
      display: flex;
      gap: var(--space-2);
      align-items: flex-start;
      overflow-wrap: anywhere;
    }
    .warning > * + * {
      margin-top: 0;
    }
    .mark {
      display: inline-grid;
      place-items: center;
      flex: none;
      width: 1.25rem;
      height: 1.25rem;
      border: 2px solid var(--warn);
      border-radius: var(--r-pill);
      color: var(--warn);
      font-weight: var(--weight-bold);
      line-height: 1;
    }
    .text a {
      display: inline-block;
      min-height: 24px;
    }
  `,
})
export class EarningsWarningLine {
  private readonly api = inject(CalendarsService);

  /** The ticket's ticker, as typed. */
  readonly ticker = input<string>('');

  private readonly symbol = computed(() => {
    const s = this.ticker().trim().toUpperCase();
    return TICKER.test(s) ? s : null;
  });

  protected readonly check = resource({
    params: () => this.symbol() ?? undefined,
    loader: ({ params }) => this.api.earningsWarnings([params]),
  });

  protected readonly warning = computed<EarningsWarning | null>(() => {
    const s = this.symbol();
    if (!s || !this.check.hasValue()) return null;
    return this.check.value().warnings.find((w) => w.ticker === s) ?? null;
  });

  protected readonly text = warningText;
}
