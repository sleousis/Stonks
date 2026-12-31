import { ChangeDetectionStrategy, Component, inject, input, signal } from '@angular/core';

import type { PlanOutcomeView, PlanReplayView, PlanView } from '../../api/models';
import { PlansService } from '../../api/plans.service';
import { formatDate, formatMoney, formatPercent, isoDay } from '../../core/format/format';
import { errorMessage } from '../../core/http/api-error';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { BusyButton } from '../../shared/ui/busy-button';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';

/**
 * How the plan would have done over past years: the same amount, dates and
 * mix through the plan's own buying code (REQ-LEAD-EASE-3), beside the same
 * deposits kept in cash and, if picked, put into one benchmark.
 */
@Component({
  selector: 'app-plan-replay',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, TickerInput, TranslatePipe],
  template: `
    <form class="ask" novalidate (submit)="$event.preventDefault(); run()">
      <div class="field">
        <label for="replay-from">{{ 'From' | t }}</label>
        <input
          id="replay-from"
          class="input num"
          type="date"
          [max]="today"
          [value]="from()"
          (input)="from.set($any($event.target).value)"
        />
      </div>
      <app-ticker-input
        [label]="'Compare with (optional)' | t"
        idPrefix="replay-benchmark"
        [single]="true"
        [tickers]="benchmark()"
        (tickersChange)="benchmark.set($event)"
      />
      <button type="submit" class="btn" [appBusy]="loading()">
        {{ loading() ? ('Replaying…' | t) : ('Replay the past' | t) }}
      </button>
    </form>
    @if (failed(); as why) {
      <p class="callout" data-tone="warn" role="alert">{{ why }}</p>
    }
    @if (found(); as r) {
      <div class="result" aria-live="polite">
        <p>
          {{
            t('Dates worked: {n}, from {start} to {end}. Fees: {fees}. Still in cash: {carried}.', {
              n: r.dates,
              start: date(r.start),
              end: date(r.end),
              fees: cash(r.fees),
              carried: cash(r.carried),
            })
          }}
        </p>
        <div class="scroll" tabindex="0" role="region" [attr.aria-label]="'The replay' | t">
          <table>
            <thead>
              <tr>
                <th scope="col">{{ 'The same money' | t }}</th>
                <th scope="col" class="num">{{ 'Put in' | t }}</th>
                <th scope="col" class="num">{{ 'Worth' | t }}</th>
                <th scope="col" class="num">{{ 'Return' | t }}</th>
                <th scope="col" class="num">{{ 'Worst fall' | t }}</th>
              </tr>
            </thead>
            <tbody>
              @for (row of rows(r); track row.label) {
                <tr>
                  <th scope="row">{{ row.label }}</th>
                  <td class="num">{{ cash(row.it.deposited) }}</td>
                  <td class="num">{{ cash(row.it.value) }}</td>
                  <td class="num">
                    {{ pct(row.it.money_return) }}
                    @if (row.it.return_is_yearly) {
                      <span class="muted">{{ 'a year' | t }}</span>
                    }
                  </td>
                  <td class="num">{{ pct(row.it.worst_fall) }}</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
        @for (n of r.notes; track n) {
          <p class="hint">{{ n | t }}</p>
        }
      </div>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: grid;
      gap: var(--space-4);
      grid-template-columns: minmax(0, 1fr);
      min-width: 0;
    }
    .ask {
      display: grid;
      gap: var(--space-3);
      align-items: end;
      max-width: 44rem;
      @include bp.from-tablet {
        grid-template-columns: 11rem minmax(0, 1fr) auto;
      }
    }
    .result {
      display: grid;
      gap: var(--space-3);
      grid-template-columns: minmax(0, 1fr);
    }
    .result p {
      margin: 0;
      max-width: var(--measure);
    }
    .scroll {
      overflow-x: auto;
    }
    table {
      width: 100%;
      min-width: 34rem;
      border-collapse: collapse;
    }
    th,
    td {
      padding: var(--space-2) var(--space-3) var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
      text-align: left;
      white-space: nowrap;
    }
    .num {
      text-align: right;
    }
    td .muted {
      font-family: var(--font-sans);
      font-size: var(--text-xs);
    }
    .hint {
      color: var(--muted);
      font-size: var(--text-sm);
    }
  `,
})
export class PlanReplay {
  private readonly api = inject(PlansService);

  readonly plan = input.required<PlanView>();

  protected readonly t = t;
  protected readonly today = isoDay();
  protected readonly from = signal(yearsAgo(5));
  protected readonly benchmark = signal<string[]>([]);
  protected readonly loading = signal(false);
  protected readonly failed = signal<string | null>(null);
  protected readonly found = signal<PlanReplayView | null>(null);

  protected readonly date = (d: string) => formatDate(d);
  protected readonly cash = (v: number) => formatMoney(v, { currency: this.plan().terms.currency });
  protected readonly pct = (v: number | null | undefined) =>
    formatPercent(v ?? null, { digits: 1 });

  protected rows(r: PlanReplayView): { label: string; it: PlanOutcomeView }[] {
    return [
      { label: t('This plan'), it: r.plan },
      { label: t('Kept in cash'), it: r.cash },
      ...(r.benchmark ? [{ label: r.benchmark.name, it: r.benchmark }] : []),
    ];
  }

  protected async run(): Promise<void> {
    if (this.loading()) return;
    this.loading.set(true);
    this.failed.set(null);
    try {
      const [benchmark] = this.benchmark();
      this.found.set(
        await this.api.replay(this.plan().id, {
          ...(this.from() ? { start: this.from() } : {}),
          ...(benchmark ? { benchmark } : {}),
        }),
      );
    } catch (e) {
      this.found.set(null);
      this.failed.set(errorMessage(e));
    } finally {
      this.loading.set(false);
    }
  }
}

function yearsAgo(n: number): string {
  const d = new Date();
  d.setFullYear(d.getFullYear() - n);
  return isoDay(d);
}
