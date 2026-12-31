import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
  signal,
} from '@angular/core';

import { ChartsService } from '../../api/charts.service';
import { formatDate } from '../../core/format/format';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { GuideLink } from '../../shared/ui/guide-link';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { FAN_HEIGHT, FAN_WIDTH, fanGeometry, fanSummary } from './forecast-fan-view';
import { ResearchOnly } from '../../shared/ui/research-only';

/**
 * A model's forecast fan for the next closes (REQ-ADV-FCAST-13). Shown to
 * traders and admins only (Owner ADV7), always labelled with the model, its
 * cutoff and "research only".
 */
@Component({
  selector: 'app-forecast-fan',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ResearchOnly, LoadingState, ErrorState, TranslatePipe, GuideLink],
  template: `
    <section class="page-section" aria-labelledby="fan-title">
      <header class="section-head">
        <h2 id="fan-title">
          {{ 'Forecast fan' | t }} <span class="tag">{{ 'Research only' | t }}</span>
        </h2>
        <app-guide-link guide="forecasting" />
      </header>
      <app-research-only />
      <div class="controls">
        <label>
          <span>{{ 'Model' | t }}</span>
          <select [value]="model()" (change)="model.set($any($event.target).value)">
            @for (m of known(); track m.name) {
              <option [value]="m.name">{{ m.name }}</option>
            } @empty {
              <option [value]="model()">{{ model() }}</option>
            }
          </select>
        </label>
        <label>
          <span>{{ 'Days ahead' | t }}</span>
          <select [value]="horizon()" (change)="horizon.set(+$any($event.target).value)">
            @for (h of horizons; track h) {
              <option [value]="h">{{ h }}</option>
            }
          </select>
        </label>
      </div>
      @if (fan.error(); as err) {
        <app-error-state
          [title]="'No forecast for this ticker' | t"
          [error]="err"
          (retry)="fan.reload()"
        />
      } @else if (!fan.hasValue()) {
        <app-loading-state [label]="'Drawing the forecast' | t" [rows]="3" />
      } @else {
        @let f = fan.value();
        @if (geometry(); as g) {
          <svg
            [attr.viewBox]="'0 0 ' + width + ' ' + height"
            role="img"
            [attr.aria-label]="summary()"
            preserveAspectRatio="none"
          >
            <path class="outer" [attr.d]="g.outer" />
            <path class="inner" [attr.d]="g.inner" />
            <path class="median" [attr.d]="g.median" />
          </svg>
        }
        <p class="summary">{{ summary() }}</p>
        <p class="muted small">
          {{ f.model }}: {{ f.description }}
          {{
            f.cutoff
              ? ('Trained on data up to {date}.' | t: { date: date(f.cutoff) })
              : ('Learns only from the closes of this ticker.' | t)
          }}
          {{
            'Bands are 10 to 90 and 30 to 70 percent. A forecast is research, not advice; it does not trade.'
              | t
          }}
        </p>
      }
    </section>
  `,
  styles: `
    :host {
      display: block;
    }
    .tag {
      font-size: var(--text-sm);
      font-weight: normal;
      color: var(--ink-2);
      border: 1px solid var(--rule);
      padding: 0 var(--space-1);
      margin-left: var(--space-2);
    }
    .controls {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-3);
      margin: var(--space-3) 0;
    }
    label {
      display: grid;
      gap: var(--space-1);
    }
    select {
      min-height: 44px;
    }
    svg {
      width: 100%;
      height: 10rem;
      display: block;
    }
    .outer {
      fill: var(--accent-soft);
    }
    .inner {
      fill: var(--accent-soft);
      opacity: 0.8;
    }
    .median {
      fill: none;
      stroke: var(--ink);
      stroke-width: 1.5;
      vector-effect: non-scaling-stroke;
    }
    .muted {
      color: var(--ink-2);
    }
    .small {
      font-size: var(--text-sm);
    }
  `,
})
export class ForecastFan {
  readonly ticker = input.required<string>();
  private readonly api = inject(ChartsService);

  protected readonly width = FAN_WIDTH;
  protected readonly height = FAN_HEIGHT;
  protected readonly horizons = [5, 10, 20, 40, 60];
  protected readonly model = signal('ets');
  protected readonly horizon = signal(20);

  protected readonly models = resource({ loader: () => this.api.forecastModels() });
  /** A failed read has no value to ask: asking for it would end the whole page. */
  protected readonly known = computed(() => (this.models.hasValue() ? this.models.value() : []));
  protected readonly fan = resource({
    params: () =>
      this.ticker() ? { t: this.ticker(), m: this.model(), h: this.horizon() } : undefined,
    loader: ({ params }) => this.api.forecast(params.t, params.m, params.h),
  });
  protected readonly geometry = computed(() =>
    this.fan.hasValue() ? fanGeometry(this.fan.value()) : null,
  );
  protected readonly summary = computed(() =>
    this.fan.hasValue() ? fanSummary(this.fan.value()) : '',
  );

  protected date(value: string): string {
    return formatDate(value);
  }
}
