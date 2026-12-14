import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  output,
  signal,
} from '@angular/core';

import type { IntervalInfo, SignalIcRequest, StrategyClassInfo } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PermissionNote } from '../../shared/ui/permission-note';
import { type WindowForm, withUnresolved } from './lab-requests';
import {
  type SignalIcForm,
  buildSignalIcRequest,
  defaultSignalIcForm,
  signalIcErrors,
} from './research-requests';
import { StrategyPicker } from './strategy-picker';
import { WindowFields, barUnit } from './window-fields';

/** Pick a strategy and tickers to measure how well its scores rank the next moves. */
@Component({
  selector: 'app-signal-ic-form',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [StrategyPicker, WindowFields, PermissionNote, TranslatePipe],
  template: `
    <form class="lab-form" novalidate (submit)="$event.preventDefault(); submit()">
      <fieldset class="group">
        <legend>{{ 'What to check it on' | t }}</legend>
        <app-window-fields
          idPrefix="ic"
          [value]="form()"
          [errors]="errors()"
          [intervals]="intervals()"
          [commonIntervals]="true"
          [tickersHint]="
            'At least 10 tickers. Type them, paste a list, or add a list or an index.' | t
          "
          (patch)="patch($event)"
          (unresolved)="unresolved.set($event)"
        />
        <div class="field">
          <label for="ic-horizons">{{ 'Look ahead ({unit})' | t: { unit: unit() } }}</label>
          @if (presets(); as ps) {
            <div class="presets" role="group" [attr.aria-label]="'Look ahead presets' | t">
              @for (p of ps; track p.label) {
                <button
                  type="button"
                  class="btn btn-compact btn-ghost"
                  [attr.aria-pressed]="form().horizons === p.value"
                  (click)="patch({ horizons: p.value })"
                >
                  {{ p.label | t }}
                </button>
              }
            </div>
          }
          <input
            id="ic-horizons"
            class="input num"
            inputmode="numeric"
            autocomplete="off"
            spellcheck="false"
            placeholder="1, 5, 21"
            aria-describedby="ic-horizons-hint"
            [value]="form().horizons"
            [attr.aria-invalid]="!!errors()['horizons']"
            (input)="patch({ horizons: $any($event.target).value })"
          />
          @if (errors()['horizons']; as e) {
            <span class="error" id="ic-horizons-hint">{{ e }}</span>
          } @else {
            <span class="hint" id="ic-horizons-hint">
              {{
                'How far ahead to check each score, in {unit}. Blank checks the usual spread.'
                  | t: { unit: unit() }
              }}
            </span>
          }
        </div>
      </fieldset>
      <app-strategy-picker
        idPrefix="ic"
        [classes]="classes()"
        [value]="form().classPath"
        [error]="errors()['strategy'] ?? null"
        (valueChange)="patch({ classPath: $event })"
      />
      <div class="form-actions">
        @if (errorCount(); as n) {
          <p class="error summary" role="alert">
            {{
              n === 1
                ? ('Fix the highlighted field to run it.' | t)
                : ('Fix the {n} highlighted fields to run it.' | t: { n })
            }}
          </p>
        }
        @if (canRun()) {
          <button
            type="submit"
            class="btn btn-primary"
            [disabled]="busy()"
            [attr.aria-busy]="busy()"
          >
            {{ busy() ? ('Starting…' | t) : ('Measure signal' | t) }}
          </button>
        } @else {
          <app-permission-note permission="lab.run" instead />
        }
      </div>
    </form>
  `,
  styleUrls: ['./lab-form.scss'],
  styles: `
    .presets {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-1) var(--space-2);
    }
  `,
})
export class SignalIcFormView {
  readonly classes = input.required<readonly StrategyClassInfo[]>();
  readonly intervals = input<readonly IntervalInfo[]>([]);
  readonly busy = input(false);
  readonly submitted = output<SignalIcRequest>();

  private readonly session = inject(SessionService);
  protected readonly canRun = computed(() => this.session.can('lab.run'));

  protected readonly form = signal<SignalIcForm>(defaultSignalIcForm());
  protected readonly tried = signal(false);
  /** Typed codes the ticker field could not match; they hold the submit. */
  protected readonly unresolved = signal<string[]>([]);
  private readonly allErrors = computed(() =>
    withUnresolved(signalIcErrors(this.form()), this.unresolved()),
  );
  protected readonly errors = computed(() => (this.tried() ? this.allErrors() : {}));
  protected readonly errorCount = computed(() => Object.keys(this.errors()).length);

  /** The look-ahead unit for the picked bars: "days" for daily (F60). */
  protected readonly unit = computed(() => barUnit(this.form().interval));
  /** Quick picks on daily bars: next day, week and month. */
  protected readonly presets = computed(() =>
    this.form().interval === '1d'
      ? [
          { label: msg('Next day'), value: '1' },
          { label: msg('Day, week, month'), value: '1, 5, 21' },
          { label: msg('Up to a quarter'), value: '1, 5, 21, 63' },
        ]
      : null,
  );

  protected patch(p: Partial<SignalIcForm> | Partial<WindowForm>): void {
    this.form.update((f) => ({ ...f, ...p }));
  }

  protected submit(): void {
    if (!this.canRun()) return;
    this.tried.set(true);
    if (Object.keys(this.allErrors()).length) return;
    this.submitted.emit(buildSignalIcRequest(this.form()));
  }
}
