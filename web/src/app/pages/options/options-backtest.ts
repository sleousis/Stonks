import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  input,
  signal,
  viewChildren,
} from '@angular/core';

import type {
  OptionStrategyView,
  OptionUnderlyingView,
  OptionsBacktestView,
} from '../../api/models';
import { OptionsService } from '../../api/options.service';
import { SessionService } from '../../core/auth/session.service';
import { MISSING, formatNumber, formatPercent } from '../../core/format/format';
import { JobsService } from '../../core/jobs/jobs.service';
import { ToastService } from '../../core/notify/toast.service';
import type { ChartSeries } from '../../shared/chart/chart-engine';
import { TimeSeriesChart } from '../../shared/chart/time-series-chart';
import { BusyButton } from '../../shared/ui/busy-button';
import { JobProgress } from '../../shared/ui/job-progress';
import { ParamForm } from '../../shared/ui/param-form/param-form';
import {
  type ParamValues,
  defaultParamValues,
  paramErrors,
  paramPayload,
} from '../../shared/ui/param-form/param-spec';
import { PermissionNote } from '../../shared/ui/permission-note';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import { settleTickerFields } from '../ticker-settle';
import { JobFollower } from '../lab/job-follower';
import {
  type BacktestForm,
  backtestErrors,
  buildBacktestRequest,
  MAX_UNDERLYINGS,
  checkLabel,
  defaultBacktestForm,
  optionsStrategyName,
  splitTickers,
} from './options-view';
import { ValueText } from '../../shared/ui/value-text';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ResearchOnly } from '../../shared/ui/research-only';

/**
 * Runs an options backtest on the stored chains as a background job, with
 * its validation checks, and shows the equity curve, the figures and the
 * verdict. Research only: nothing it does trades options.
 */
@Component({
  selector: 'app-options-backtest',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    ResearchOnly,
    TranslatePipe,
    ValueText,
    ParamForm,
    JobProgress,
    PermissionNote,
    StatusPill,
    TimeSeriesChart,
    ErrorState,
    LoadingState,
    TickerInput,
  ],
  template: `
    @let f = form();
    <form class="form" novalidate (submit)="$event.preventDefault(); start()">
      <div class="grid">
        <div class="field">
          <label for="obt-strategy">{{ 'Strategy' | t }}</label>
          <select
            id="obt-strategy"
            class="input"
            [attr.aria-invalid]="!!errors()['strategy']"
            [attr.aria-describedby]="errors()['strategy'] ? 'obt-strategy-error' : null"
            (change)="pickStrategy($any($event.target).value)"
          >
            <option value="" [selected]="!f.strategy">{{ 'Pick a strategy' | t }}</option>
            @for (s of strategies(); track s.id) {
              <option [value]="s.id" [selected]="f.strategy === s.id">
                {{ strategyName(s.id) }}
              </option>
            }
          </select>
          @if (errors()['strategy']; as e) {
            <span class="error" id="obt-strategy-error">{{ e }}</span>
          }
        </div>
        <app-ticker-input
          [label]="'Underlyings' | t"
          idPrefix="obt-underlyings"
          [hint]="'Underlyings with stored option chains.' | t"
          [max]="maxUnderlyings"
          [tickers]="underlyingList()"
          [error]="errors()['underlyings'] ?? null"
          (tickersChange)="patch({ underlyings: $event.join(', ') })"
        />
        <div class="field">
          <label for="obt-start">{{ 'From' | t }}</label>
          <input
            id="obt-start"
            class="input"
            type="date"
            [value]="f.start"
            [attr.aria-invalid]="!!errors()['start']"
            [attr.aria-describedby]="errors()['start'] ? 'obt-start-error' : null"
            (input)="patch({ start: $any($event.target).value })"
          />
          @if (errors()['start']; as e) {
            <span class="error" id="obt-start-error">{{ e }}</span>
          }
        </div>
        <div class="field">
          <label for="obt-end">{{ 'To' | t }}</label>
          <input
            id="obt-end"
            class="input"
            type="date"
            [value]="f.end"
            [attr.aria-invalid]="!!errors()['end']"
            [attr.aria-describedby]="errors()['end'] ? 'obt-end-error' : null"
            (input)="patch({ end: $any($event.target).value })"
          />
          @if (errors()['end']; as e) {
            <span class="error" id="obt-end-error">{{ e }}</span>
          }
        </div>
        <div class="field">
          <label for="obt-cash">{{ 'Starting cash' | t }}</label>
          <input
            id="obt-cash"
            class="input num"
            type="number"
            inputmode="decimal"
            min="1"
            [value]="f.cash ?? ''"
            [attr.aria-invalid]="!!errors()['cash']"
            [attr.aria-describedby]="errors()['cash'] ? 'obt-cash-error' : null"
            (input)="setCash($any($event.target).value)"
          />
          @if (errors()['cash']; as e) {
            <span class="error" id="obt-cash-error">{{ e }}</span>
          }
        </div>
        <label class="check">
          <input
            type="checkbox"
            [checked]="f.validation"
            (change)="patch({ validation: $any($event.target).checked })"
          />
          {{ 'Run the validation checks' | t }}
        </label>
      </div>

      @if (strategy(); as s) {
        <p class="hypothesis">{{ s.hypothesis }}</p>
        <app-param-form
          idPrefix="obt-param"
          [params]="s.parameters"
          [values]="params()"
          (valuesChange)="params.set($event)"
          [showErrors]="tried()"
        />
      }

      <div class="actions">
        <button class="btn btn-primary" type="submit" [disabled]="!canRun()" [appBusy]="starting()">
          {{ starting() ? ('Starting' | t) : ('Run backtest' | t) }}
        </button>
        @if (!canRun()) {
          <app-permission-note permission="lab.run" />
        }
      </div>
    </form>

    @if (run.handle(); as h) {
      @if (!h.done() || h.status() !== 'succeeded') {
        <app-job-progress [label]="'Options backtest' | t" [handle]="h" />
      }
      @if (run.error(); as err) {
        <app-error-state
          [title]="'Could not load the result' | t"
          [error]="err"
          (retry)="run.retry()"
        />
      } @else if (run.loading()) {
        <app-loading-state [label]="'Loading the result' | t" [rows]="4" />
      } @else if (run.result(); as r) {
        <section class="result" aria-labelledby="obt-result-title">
          <div class="result-head">
            <h3 id="obt-result-title">
              {{
                '{strategy} on {underlyings}'
                  | t: { strategy: strategyName(r.strategy), underlyings: r.underlyings.join(', ') }
              }}
            </h3>
            @if (r.verdict !== 'not_run') {
              <app-status-pill
                [status]="r.verdict"
                [label]="r.verdict === 'passed' ? ('Checks passed' | t) : ('Checks failed' | t)"
              />
            }
          </div>
          <app-research-only kind="hypothetical" />
          @if (r.synthetic) {
            <p class="warn callout" data-tone="warn" role="note">
              {{
                'These chains are generated, not market quotes. The result shows the tools work and is never evidence for the strategy.'
                  | t
              }}
            </p>
          } @else if (!r.evidence) {
            <p class="warn callout" data-tone="warn" role="note">
              {{
                'Not evidence yet: this window holds {days} days of real option quotes, and a result needs {min}. Chain history is only collected from now on.'
                  | t: { days: r.real_quote_days ?? 0, min: r.min_real_quote_days ?? 0 }
              }}
            </p>
          }
          <dl class="figures">
            <div>
              <dt>{{ 'Return' | t }}</dt>
              <dd><app-value [text]="pct(r.final_return)" /></dd>
            </div>
            <div>
              <dt>{{ 'Sharpe' | t }}</dt>
              <dd><app-value [text]="num(r.sharpe)" /></dd>
            </div>
            <div>
              <dt>{{ 'Max drawdown' | t }}</dt>
              <dd><app-value [text]="pct(r.max_drawdown)" /></dd>
            </div>
            <div>
              <dt>{{ 'Fills' | t }}</dt>
              <dd>{{ r.fills }}</dd>
            </div>
            <div>
              <dt>{{ 'Not filled' | t }}</dt>
              <dd>{{ r.rejected }}</dd>
            </div>
            <div>
              <dt>{{ 'Days' | t }}</dt>
              <dd>{{ r.days }}</dd>
            </div>
          </dl>
          @if (r.benchmark; as b) {
            <section class="bench" aria-labelledby="obt-bench-title">
              <h4 id="obt-bench-title">
                {{
                  'Against buy and hold of {underlyings}'
                    | t: { underlyings: b.underlyings.join(', ') }
                }}
              </h4>
              <p class="bench-note">
                {{ 'The same starting cash, split evenly and held over the same days.' | t }}
              </p>
              <dl class="figures">
                <div>
                  <dt>{{ 'Buy and hold return' | t }}</dt>
                  <dd><app-value [text]="pct(b.final_return)" /></dd>
                </div>
                <div>
                  <dt>{{ 'Buy and hold Sharpe' | t }}</dt>
                  <dd><app-value [text]="num(b.sharpe)" /></dd>
                </div>
                <div>
                  <dt>{{ 'Buy and hold max drawdown' | t }}</dt>
                  <dd><app-value [text]="pct(b.max_drawdown)" /></dd>
                </div>
                <div>
                  <dt>{{ 'Return over buy and hold' | t }}</dt>
                  <dd><app-value [text]="excess(r)" /></dd>
                </div>
              </dl>
            </section>
          }
          @if (series(r).length) {
            <app-time-series-chart
              [ariaLabel]="'Options backtest equity' | t"
              [summary]="chartSummary(r)"
              [series]="series(r)"
              [height]="240"
            />
          }
          @if (r.validation.length) {
            <h4>{{ 'Validation checks' | t }}</h4>
            <ul class="checks">
              @for (c of r.validation; track c.test_id) {
                <li>
                  <span>{{ label(c.test_id) }}</span>
                  <app-status-pill [status]="c.passed ? 'passed' : 'failed'" />
                </li>
              }
            </ul>
          }
        </section>
      }
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: grid;
      gap: var(--space-4);
      min-width: 0;
    }
    .form {
      display: grid;
      gap: var(--space-3);
    }
    .grid {
      display: grid;
      gap: var(--space-3) var(--space-4);
      align-items: start;
      @include bp.from-tablet {
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }
    }
    .check {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      align-self: end;
      min-height: var(--input-h);
    }
    .hypothesis {
      margin: 0;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-3);
    }
    .result {
      display: grid;
      gap: var(--space-3);
      min-width: 0;
    }
    .result-head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-2);
    }
    h3,
    h4 {
      margin: 0;
      font-size: var(--text-md);
      font-weight: var(--weight-semibold);
      overflow-wrap: anywhere;
    }
    .warn {
      margin: 0;
    }
    .figures {
      display: grid;
      gap: var(--space-3);
      grid-template-columns: repeat(2, minmax(0, 1fr));
      margin: 0;
      padding: var(--space-3);
      border-radius: var(--r-ctl);
      background: var(--sunk);
      @include bp.from-tablet {
        grid-template-columns: repeat(3, minmax(0, 1fr));
      }
      dt {
        color: var(--muted);
        font-size: var(--text-xs);
      }
      dd {
        margin: var(--space-1) 0 0;
        font-family: var(--font-mono);
        font-size: var(--text-lg);
        font-variant-numeric: tabular-nums slashed-zero;
      }
    }
    .bench {
      display: grid;
      gap: var(--space-2);
      min-width: 0;
    }
    .bench-note {
      margin: 0;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .checks {
      display: grid;
      gap: var(--space-2);
      margin: 0;
      padding: 0;
      list-style: none;
      li {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: var(--space-2);
        min-height: var(--touch-min);
      }
    }
  `,
})
export class OptionsBacktest {
  private readonly api = inject(OptionsService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);

  readonly strategies = input<readonly OptionStrategyView[]>([]);
  readonly underlyings = input<readonly OptionUnderlyingView[]>([]);

  protected readonly canRun = computed(() => this.session.can('lab.run'));
  protected readonly strategyName = optionsStrategyName;
  protected readonly form = signal<BacktestForm>(defaultBacktestForm());
  protected readonly params = signal<ParamValues>({});
  protected readonly tried = signal(false);
  protected readonly starting = signal(false);

  protected readonly maxUnderlyings = MAX_UNDERLYINGS;
  /** The underlyings field's value; the form keeps the comma list the request reads. */
  protected readonly underlyingList = computed(() => splitTickers(this.form().underlyings));

  protected readonly strategy = computed(
    () => this.strategies().find((s) => s.id === this.form().strategy) ?? null,
  );
  private readonly allErrors = computed(() => {
    const s = this.strategy();
    const errs = backtestErrors(this.form());
    if (s && Object.keys(paramErrors(s.parameters, this.params())).length) {
      errs['params'] = t('Fix the parameters.');
    }
    return errs;
  });
  protected readonly errors = computed(() => (this.tried() ? this.allErrors() : {}));

  protected readonly run = new JobFollower<OptionsBacktestView>(
    inject(JobsService),
    inject(DestroyRef),
    (id) => this.api.backtestResult(id),
  );

  constructor() {
    // Fill the window from the first stored underlying once they load.
    effect(() => {
      const first = this.underlyings()[0];
      const f = this.form();
      if (first && !f.underlyings && !f.start && !f.end) {
        this.form.set({
          ...f,
          underlyings: first.underlying,
          start: first.first_day,
          end: first.last_day,
        });
      }
    });
  }

  protected patch(p: Partial<BacktestForm>): void {
    this.form.update((f) => ({ ...f, ...p }));
  }

  protected setCash(raw: string): void {
    const n = raw.trim() === '' ? null : Number(raw);
    this.patch({ cash: n === null || Number.isNaN(n) ? null : n });
  }

  protected pickStrategy(id: string): void {
    this.patch({ strategy: id });
    const s = this.strategies().find((x) => x.id === id);
    this.params.set(s ? defaultParamValues(s.parameters) : {});
  }

  protected pct(v: number | null | undefined): string {
    return v === null || v === undefined ? MISSING : formatPercent(v);
  }

  protected num(v: number | null | undefined): string {
    return v === null || v === undefined ? MISSING : formatNumber(v, { digits: 2 });
  }

  protected label(id: string): string {
    return checkLabel(id);
  }

  /** The strategy's return minus buy and hold's, signed; the empty mark when either is unknown. */
  protected excess(r: OptionsBacktestView): string {
    const mine = r.final_return;
    const held = r.benchmark?.final_return;
    if (mine == null || held == null) return MISSING;
    return formatPercent(mine - held, { signed: true });
  }

  protected series(r: OptionsBacktestView): ChartSeries[] {
    if (!r.equity.length) return [];
    const lines: ChartSeries[] = [
      {
        id: 'equity',
        label: r.benchmark ? t('Strategy') : t('Equity'),
        kind: 'line',
        color: 'primary',
        format: 'money',
        currency: r.currency,
        points: r.equity.map((p) => ({ time: p.date, value: p.value })),
      },
    ];
    if (r.benchmark?.equity.length) {
      // The same starting cash, so both lines share one money axis.
      lines.push({
        id: 'benchmark',
        label: t('Buy and hold'),
        kind: 'line',
        color: 'muted',
        format: 'money',
        currency: r.currency,
        points: r.benchmark.equity.map((p) => ({ time: p.date, value: p.value })),
      });
    }
    return lines;
  }

  protected chartSummary(r: OptionsBacktestView): string {
    const values = { strategy: optionsStrategyName(r.strategy), days: r.days };
    const text =
      r.final_return == null
        ? t('Equity of {strategy} over {days} days, with no final return.', values)
        : t('Equity of {strategy} over {days} days, ending at a return of {return}.', {
            ...values,
            return: this.pct(r.final_return),
          });
    const held = r.benchmark?.final_return;
    return held == null
      ? text
      : `${text} ${t('Buy and hold of the underlyings returned {return} over the same days.', {
          return: this.pct(held),
        })}`;
  }

  /** The ticker fields, so a submit waits for typed codes to be checked first. */
  private readonly tickerFields = viewChildren(TickerInput);

  async start(): Promise<void> {
    if (!this.canRun()) return;
    await settleTickerFields(this.tickerFields());
    this.tried.set(true);
    if (Object.keys(this.allErrors()).length) return;
    const s = this.strategy();
    const body = buildBacktestRequest(
      this.form(),
      s ? paramPayload(s.parameters, this.params()) : {},
    );
    this.starting.set(true);
    let jobId: string;
    try {
      jobId = (await this.api.startBacktest(body)).id;
    } catch {
      return; // toasted by the error interceptor
    } finally {
      this.starting.set(false);
    }
    this.toasts.success(
      t('Started the options backtest of {strategy}.', {
        strategy: optionsStrategyName(body.strategy),
      }),
    );
    await this.run.follow(jobId);
  }
}
