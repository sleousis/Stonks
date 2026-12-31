import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  inject,
  input,
  signal,
} from '@angular/core';

import { LabService } from '../../api/lab.service';
import type { BacktestResult, PlanReplayView, PlanView } from '../../api/models';
import { PlansService } from '../../api/plans.service';
import {
  formatDate,
  formatMoney,
  formatMonth,
  formatPercent,
  isoDay,
} from '../../core/format/format';
import { errorMessage } from '../../core/http/api-error';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { type JobHandle, JobsService } from '../../core/jobs/jobs.service';
import { JobProgress } from '../../shared/ui/job-progress';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';

/** Where the same deposits ended, one row of the table. */
interface Outcome {
  deposited: number;
  value: number;
  money_return?: number | null;
  return_is_yearly?: boolean | null;
  worst_fall?: number | null;
}

/** What the section shows, from either kind of replay. */
interface Shown {
  summary: string;
  rows: { label: string; it: Outcome }[];
  months: PlanReplayView['start_months'];
  notes: string[];
}

/**
 * How the plan would have done over past years: the same amount, dates and
 * mix through the plan's own buying code (REQ-LEAD-EASE-3), beside the same
 * deposits kept in cash and, if picked, put into one benchmark. It also
 * names the worst and best month to have started (REQ-LEAD-SIM-3).
 *
 * A plan on a followed strategy is replayed as a backtest of the strategy,
 * which counts as one more look at it (REQ-LEAD-SIM-4).
 */
@Component({
  selector: 'app-plan-replay',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [JobProgress, TickerInput, TranslatePipe],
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
      <button type="submit" class="btn" [disabled]="loading()">
        {{ loading() ? ('Replaying…' | t) : ('Replay the past' | t) }}
      </button>
    </form>
    @if (onStrategy()) {
      <p class="hint">
        {{
          'This runs a test of the strategy and counts as one more look at its results. It stops where the strategy keeps back months for its final check.'
            | t
        }}
      </p>
    }
    @if (job(); as j) {
      <app-job-progress [label]="'The replay' | t" [handle]="j" />
    }
    @if (failed(); as why) {
      <p class="callout" data-tone="warn" role="alert">{{ why }}</p>
    }
    @if (found(); as r) {
      <div class="result" aria-live="polite">
        <p>{{ r.summary }}</p>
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
              @for (row of r.rows; track row.label) {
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
        @if (r.months; as m) {
          <section class="starts" aria-labelledby="starts-title">
            <h3 id="starts-title">{{ 'If you had started in another month' | t }}</h3>
            <dl>
              <div>
                <dt>{{ 'Worst month to start' | t }}</dt>
                <dd>
                  {{ month(m.worst.month) }}
                  <span class="num">{{ pct(m.worst.money_return) }}</span>
                  @if (m.return_is_yearly) {
                    <span class="muted">{{ 'a year' | t }}</span>
                  }
                </dd>
              </div>
              <div>
                <dt>{{ 'Best month to start' | t }}</dt>
                <dd>
                  {{ month(m.best.month) }}
                  <span class="num">{{ pct(m.best.money_return) }}</span>
                  @if (m.return_is_yearly) {
                    <span class="muted">{{ 'a year' | t }}</span>
                  }
                </dd>
              </div>
              <div>
                <dt>{{ 'All the money at once did better' | t }}</dt>
                <dd>
                  {{ t('{n} of {all} months', { n: m.lump_sum_better, all: m.tried }) }}
                </dd>
              </div>
            </dl>
            <p class="hint">{{ m.note | t }}</p>
          </section>
        }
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
      max-width: 70ch;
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
    .starts {
      display: grid;
      gap: var(--space-3);
      margin-top: var(--space-2);
    }
    .starts h3 {
      margin: 0;
      font-size: var(--text-md);
    }
    dl {
      display: grid;
      gap: var(--space-2);
      margin: 0;
      max-width: 44rem;
    }
    dl > div {
      display: grid;
      gap: 0 var(--space-4);
      padding-bottom: var(--space-2);
      border-bottom: 1px solid var(--rule);
      @include bp.from-tablet {
        grid-template-columns: minmax(0, 1fr) auto;
      }
    }
    dt {
      color: var(--muted);
    }
    dd {
      margin: 0;
    }
    dd .muted {
      margin-left: var(--space-1);
      font-size: var(--text-xs);
    }
    .hint {
      margin: 0;
      max-width: 70ch;
      color: var(--muted);
      font-size: var(--text-sm);
    }
  `,
})
export class PlanReplay {
  private readonly api = inject(PlansService);
  private readonly lab = inject(LabService);
  private readonly jobs = inject(JobsService);
  private readonly destroyRef = inject(DestroyRef);

  readonly plan = input.required<PlanView>();

  protected readonly t = t;
  protected readonly today = isoDay();
  protected readonly from = signal(yearsAgo(5));
  protected readonly benchmark = signal<string[]>([]);
  protected readonly loading = signal(false);
  protected readonly failed = signal<string | null>(null);
  protected readonly found = signal<Shown | null>(null);
  protected readonly job = signal<JobHandle | null>(null);
  protected readonly onStrategy = computed(() => this.plan().terms.target.kind === 'strategy');

  protected readonly cash = (v: number) => formatMoney(v, { currency: this.plan().terms.currency });
  protected readonly pct = (v: number | null | undefined) =>
    formatPercent(v ?? null, { digits: 1 });

  protected readonly month = formatMonth;

  private ofMix(r: PlanReplayView): Shown {
    return {
      summary: t(
        'Dates worked: {n}, from {start} to {end}. Fees: {fees}. Still in cash: {carried}.',
        {
          n: r.dates,
          start: formatDate(r.start),
          end: formatDate(r.end),
          fees: this.cash(r.fees),
          carried: this.cash(r.carried),
        },
      ),
      rows: [
        { label: t('This plan'), it: r.plan },
        { label: t('Kept in cash'), it: r.cash },
        ...(r.benchmark ? [{ label: r.benchmark.name, it: r.benchmark }] : []),
      ],
      months: r.start_months ?? null,
      notes: r.notes ?? [],
    };
  }

  private ofStrategy(r: BacktestResult): Shown | null {
    const m = r.money;
    if (!m) return null;
    const cut = r.checks?.asked_end && r.checks.asked_end !== r.end;
    return {
      summary: t('Dates worked: {n}, from {start} to {end}.', {
        n: m.deposits,
        start: formatDate(r.start),
        end: formatDate(r.end),
      }),
      rows: [
        { label: t('This plan'), it: m.strategy },
        { label: t('Kept in cash'), it: m.cash },
        ...(m.benchmark && r.benchmark ? [{ label: r.benchmark.name, it: m.benchmark }] : []),
      ],
      months: null,
      notes: [
        ...(cut
          ? [
              t(
                'It ends on {date}. Later months are kept back for the final check of the strategy.',
                { date: formatDate(r.end) },
              ),
            ]
          : []),
        t(
          'Past prices, with splits and dividends counted in. The past does not say what comes next.',
        ),
      ],
    };
  }

  private async strategyReplay(body: { start?: string; benchmark?: string }): Promise<Shown> {
    const started = await this.api.replayStrategy(this.plan().id, body);
    const handle = this.jobs.track(started.id, this.destroyRef);
    this.job.set(handle);
    const last = await handle.finished;
    if (last?.status !== 'succeeded') {
      throw new Error(handle.error() ?? t('The replay did not finish. Try again.'));
    }
    const shown = this.ofStrategy(await this.lab.backtestResult(started.id));
    if (!shown) throw new Error(t('There were no prices to trade on in this range.'));
    return shown;
  }

  protected async run(): Promise<void> {
    if (this.loading()) return;
    this.loading.set(true);
    this.failed.set(null);
    try {
      const [benchmark] = this.benchmark();
      const ask = {
        ...(this.from() ? { start: this.from() } : {}),
        ...(benchmark ? { benchmark } : {}),
      };
      this.found.set(
        this.onStrategy()
          ? await this.strategyReplay(ask)
          : this.ofMix(await this.api.replay(this.plan().id, ask)),
      );
    } catch (e) {
      this.found.set(null);
      this.failed.set(errorMessage(e));
    } finally {
      this.job.set(null);
      this.loading.set(false);
    }
  }
}

function yearsAgo(n: number): string {
  const d = new Date();
  d.setFullYear(d.getFullYear() - n);
  return isoDay(d);
}
