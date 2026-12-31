import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
  signal,
  viewChildren,
} from '@angular/core';

import type { OptionRunView, OptionStrategyView, OptionUnderlyingView } from '../../api/models';
import { OptionsService } from '../../api/options.service';
import { SessionService } from '../../core/auth/session.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { BusyButton } from '../../shared/ui/busy-button';
import { ParamForm } from '../../shared/ui/param-form/param-form';
import {
  type ParamValues,
  defaultParamValues,
  paramErrors,
  paramPayload,
} from '../../shared/ui/param-form/param-spec';
import { PermissionNote } from '../../shared/ui/permission-note';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import { settleTickerFields } from '../ticker-settle';
import { OptionRun } from './option-run';
import {
  type PaperRunForm,
  buildPaperRun,
  defaultPaperRunForm,
  paperRunErrors,
  splitRuns,
} from './option-runs-view';
import { MAX_UNDERLYINGS, optionsStrategyName, splitTickers } from './options-view';

/**
 * The options strategies that run each day (REQ-LEAD-OPT-1): the running
 * ones with what each still needs before real money, the stopped ones
 * folded away, and the form that starts one on paper.
 */
@Component({
  selector: 'app-option-runs',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    ErrorState,
    LoadingState,
    OptionRun,
    ParamForm,
    PermissionNote,
    TickerInput,
    TranslatePipe,
  ],
  template: `
    <header class="section-head">
      <h2 id="runs-title">
        {{ 'Strategies that run each day' | t }}
        @if (split().running.length; as n) {
          <span class="count num">{{ n }}</span>
        }
      </h2>
    </header>
    <div class="section-body">
      <p class="lead">
        {{
          'A strategy you start here trades on paper after each US close, with the same checks and tickets as real money.'
            | t
        }}
      </p>
      @if (runs.error(); as err) {
        <app-error-state
          [title]="'Could not load your strategies' | t"
          [error]="err"
          (retry)="runs.reload()"
        />
      } @else if (!runs.hasValue()) {
        <app-loading-state [label]="'Loading your strategies' | t" [rows]="2" />
      } @else {
        @for (r of split().running; track r.id) {
          <app-option-run [run]="r" (changed)="replace($event)" />
        }
        @if (split().stopped.length; as n) {
          <details class="stopped">
            <summary>
              <span class="disclosure-chev" aria-hidden="true"></span>
              {{ n === 1 ? ('1 stopped strategy' | t) : ('{n} stopped strategies' | t: { n }) }}
            </summary>
            @for (r of split().stopped; track r.id) {
              <app-option-run [run]="r" />
            }
          </details>
        }
      }

      <details class="starter" [attr.open]="startOpen() ? '' : null">
        <summary>
          <span class="disclosure-chev" aria-hidden="true"></span>
          {{ 'Run a strategy on paper' | t }}
        </summary>
        @let f = form();
        <form novalidate (submit)="$event.preventDefault(); start()">
          <div class="grid">
            <div class="field">
              <label for="orun-strategy">{{ 'Strategy' | t }}</label>
              <select
                id="orun-strategy"
                class="input"
                [attr.aria-invalid]="!!errors()['strategy']"
                [attr.aria-describedby]="errors()['strategy'] ? 'orun-strategy-error' : null"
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
                <span id="orun-strategy-error" class="error">{{ e }}</span>
              }
            </div>
            <app-ticker-input
              [label]="'Underlyings' | t"
              idPrefix="orun-underlyings"
              [hint]="'US listings with options.' | t"
              [max]="maxUnderlyings"
              [tickers]="underlyingList()"
              [error]="errors()['underlyings'] ?? null"
              (tickersChange)="patch({ underlyings: $event.join(', ') })"
            />
            <div class="field">
              <label for="orun-cash">{{ 'Paper money, in US dollars' | t }}</label>
              <input
                id="orun-cash"
                class="input num"
                type="number"
                inputmode="decimal"
                min="1"
                [value]="f.cash ?? ''"
                [attr.aria-invalid]="!!errors()['cash']"
                [attr.aria-describedby]="errors()['cash'] ? 'orun-cash-error' : null"
                (input)="setCash($any($event.target).value)"
              />
              @if (errors()['cash']; as e) {
                <span id="orun-cash-error" class="error">{{ e }}</span>
              }
            </div>
          </div>
          @if (strategy(); as s) {
            <app-param-form
              idPrefix="orun-param"
              [params]="s.parameters"
              [values]="params()"
              (valuesChange)="params.set($event)"
              [showErrors]="tried()"
            />
          }
          @if (!underlyings().length) {
            <p class="callout" data-tone="warn" role="note">
              {{
                'No option chains are stored here yet. A day counts only when the quotes of that day are stored, so ask your admin to turn on the daily option chains.'
                  | t
              }}
            </p>
          }
          <p class="hint">
            {{
              'It gets a paper portfolio of its own. The settings stay fixed: real money later needs a backtest and paper days with exactly these.'
                | t
            }}
          </p>
          <div class="actions">
            <button
              class="btn btn-primary"
              type="submit"
              [disabled]="!canStart()"
              [appBusy]="starting()"
            >
              {{ starting() ? ('Starting' | t) : ('Start on paper' | t) }}
            </button>
            <app-permission-note permission="paper.manage" />
          </div>
        </form>
      </details>
    </div>
  `,
  styles: `
    @use 'breakpoints' as bp;

    :host {
      display: block;
      min-width: 0;
    }
    .lead {
      max-width: var(--measure);
      margin: 0;
      color: var(--ink-2);
      font-size: var(--text-md);
    }
    summary {
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
      min-height: var(--touch-min);
      font-weight: var(--weight-semibold);
      cursor: pointer;
    }
    .stopped,
    .starter {
      margin-top: var(--space-2);
    }
    form {
      display: grid;
      gap: var(--space-4);
      padding-top: var(--space-2);
    }
    .grid {
      display: grid;
      gap: var(--space-3) var(--space-4);
      align-items: start;

      @include bp.from-tablet {
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }
      @include bp.from-desktop {
        grid-template-columns: repeat(3, minmax(0, 1fr));
      }
    }
    .callout,
    .hint {
      max-width: var(--measure);
      margin: 0;
    }
    .hint {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-3);
    }
  `,
})
export class OptionRuns {
  private readonly api = inject(OptionsService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);

  readonly strategies = input<readonly OptionStrategyView[]>([]);
  readonly underlyings = input<readonly OptionUnderlyingView[]>([]);

  protected readonly runs = resource({ loader: () => this.api.runs() });
  protected readonly split = computed(() =>
    splitRuns(this.runs.hasValue() ? this.runs.value() : []),
  );

  protected readonly canStart = computed(() => this.session.can('paper.manage'));
  protected readonly maxUnderlyings = MAX_UNDERLYINGS;
  protected readonly strategyName = optionsStrategyName;
  protected readonly form = signal<PaperRunForm>(defaultPaperRunForm());
  protected readonly params = signal<ParamValues>({});
  protected readonly tried = signal(false);
  protected readonly starting = signal(false);
  /** The form starts open until there is a first run. */
  protected readonly startOpen = computed(
    () => this.runs.hasValue() && this.runs.value().length === 0,
  );

  protected readonly underlyingList = computed(() => splitTickers(this.form().underlyings));
  protected readonly strategy = computed(
    () => this.strategies().find((s) => s.id === this.form().strategy) ?? null,
  );
  private readonly allErrors = computed(() => {
    const s = this.strategy();
    const errs = paperRunErrors(this.form());
    if (s && Object.keys(paramErrors(s.parameters, this.params())).length) {
      errs['params'] = t('Fix the parameters.');
    }
    return errs;
  });
  protected readonly errors = computed(() => (this.tried() ? this.allErrors() : {}));
  private readonly tickerFields = viewChildren(TickerInput);

  protected patch(p: Partial<PaperRunForm>): void {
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

  protected replace(run: OptionRunView): void {
    this.runs.update((all) => all?.map((r) => (r.id === run.id ? run : r)));
  }

  protected async start(): Promise<void> {
    if (!this.canStart() || this.starting()) return;
    await settleTickerFields(this.tickerFields());
    this.tried.set(true);
    if (Object.keys(this.allErrors()).length) return;
    const s = this.strategy();
    this.starting.set(true);
    try {
      const made = await this.api.startPaperRun(
        buildPaperRun(this.form(), s ? paramPayload(s.parameters, this.params()) : {}),
      );
      this.runs.update((all) => [made, ...(all ?? [])]);
      this.form.set(defaultPaperRunForm());
      this.params.set({});
      this.tried.set(false);
      this.toasts.success(
        t('{strategy} runs on paper from the next US close.', {
          strategy: optionsStrategyName(made.strategy),
        }),
      );
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.starting.set(false);
    }
  }
}
