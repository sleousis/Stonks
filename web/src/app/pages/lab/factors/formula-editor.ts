import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  effect,
  inject,
  input,
  linkedSignal,
  output,
  signal,
  untracked,
} from '@angular/core';

import { FactorsService } from '../../../api/factors.service';
import type { ExpressionCheckView } from '../../../api/models';
import { warmupText } from './factor-requests';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { ValueText } from '../../../shared/ui/value-text';

/** How long typing must pause before the formula is checked. */
export const CHECK_DELAY_MS = 350;
/** The least time between two checks sent, so typing sends at most two a second. */
export const MIN_CHECK_GAP_MS = 500;

/** The fields and functions of the expression language, for the help line. */
export const FORMULA_FIELDS = ['$open', '$high', '$low', '$close', '$volume'] as const;
export const FORMULA_FUNCTIONS = [
  'Ref',
  'Mean',
  'Std',
  'Sum',
  'Max',
  'Min',
  'Rank',
  'CSRank',
  'CSZScore',
  'CSDemean',
  'CSWinsorize',
  'Mask',
  'Corr',
  'Slope',
  'Rsquare',
  'Resi',
  'Quantile',
  'IdxMax',
  'IdxMin',
  'Delta',
  'Log',
  'Abs',
  'Sign',
  'Greater',
  'Less',
  'If',
] as const;

/**
 * A factor formula with a live check: parses, point in time, no raw price
 * levels. Shows the canonical form and the warm-up in bars. Emits the
 * formula once it checks out, and `null` while it does not.
 *
 *   <app-formula-editor [initial]="expr" (valid)="formula.set($event)" />
 */
@Component({
  selector: 'app-formula-editor',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ValueText, TranslatePipe],
  template: `
    <div class="field">
      <label for="formula-text">{{ 'Formula' | t }}</label>
      <textarea
        id="formula-text"
        class="input mono"
        rows="3"
        autocomplete="off"
        autocapitalize="off"
        spellcheck="false"
        placeholder="$close / Ref($close, 20) - 1"
        aria-describedby="formula-status formula-help"
        [attr.aria-invalid]="check()?.ok === false"
        [value]="text()"
        (input)="edit($any($event.target).value)"
      ></textarea>
    </div>

    <div id="formula-status" class="status" role="status" aria-live="polite">
      @if (!text().trim()) {
        <span class="muted">{{ 'Type a formula to check it.' | t }}</span>
      } @else if (checking()) {
        <span class="muted">{{ 'Checking the formula' | t }}</span>
      } @else if (failed()) {
        <span class="bad">{{
          'Could not check the formula right now. Try again in a moment.' | t
        }}</span>
      } @else if (check(); as c) {
        @if (c.ok) {
          <span class="good">{{ 'Looks good.' | t }}</span>
          <dl class="facts">
            <div>
              <dt>{{ 'Reads as' | t }}</dt>
              <dd class="mono">{{ c.canonical }}</dd>
            </div>
            <div>
              <dt>{{ 'Warm-up' | t }}</dt>
              <dd class="num"><app-value [text]="warmup(c.lookback_bars)" /></dd>
            </div>
          </dl>
        } @else {
          <span class="bad">{{ c.error || ('This formula does not work.' | t) }}</span>
        }
      }
    </div>

    <details id="formula-help" class="help">
      <summary>
        <span class="disclosure-chev" aria-hidden="true"></span>{{ 'Fields and functions' | t }}
      </summary>
      <p>
        {{ 'Fields:' | t }} <span class="mono">{{ fields }}</span>
      </p>
      <p>
        {{ 'Functions:' | t }} <span class="mono">{{ functions }}</span>
      </p>
      <p>
        {{
          'A formula may not read ahead: Ref with a negative offset is refused. Compare prices as ratios, such as $close / Ref($close, 20), so a later split does not change the value.'
            | t
        }}
      </p>
      <p>
        {{
          'To compare a name only with its own sector or size group, add sector or size at the end, such as CSRank($close / Ref($close, 20), sector). A group with fewer than 10 names uses the whole list. Mask(x, condition) leaves out the names that fail the condition.'
            | t
        }}
      </p>
    </details>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: grid;
      gap: var(--space-3);
      min-width: 0;
    }
    .mono {
      font-family: var(--font-mono);
      overflow-wrap: anywhere;
    }
    .status {
      display: grid;
      gap: var(--space-2);
      min-height: 1.5rem;
      font-size: var(--text-sm);
    }
    .good {
      color: var(--up);
      font-weight: var(--weight-medium);
    }
    .bad {
      color: var(--down);
      overflow-wrap: anywhere;
    }
    .facts {
      display: grid;
      gap: var(--space-2) var(--space-4);
      grid-template-columns: repeat(auto-fit, minmax(min(100%, 10rem), 1fr));
      margin: 0;
      dt {
        font-size: var(--text-xs);
        color: var(--muted);
      }
      dd {
        margin: 0;
      }
    }
    .help {
      font-size: var(--text-sm);
      color: var(--ink-2);
      p {
        margin: var(--space-2) 0 0;
        overflow-wrap: anywhere;
      }
      summary {
        cursor: pointer;
        min-height: 32px;
        display: flex;
        align-items: center;
        gap: var(--space-2);
        @include bp.coarse {
          min-height: var(--touch-min);
        }
        @include bp.phone {
          min-height: var(--touch-min);
        }
      }
    }
  `,
})
export class FormulaEditor {
  private readonly factors = inject(FactorsService);

  /** The formula to start from. A new value replaces what was typed. */
  readonly initial = input('');
  /** The formula when it checks out, `null` while it does not. */
  readonly valid = output<string | null>();

  protected readonly text = linkedSignal(() => this.initial());
  protected readonly check = signal<ExpressionCheckView | null>(null);
  protected readonly checking = signal(false);
  protected readonly failed = signal(false);
  protected readonly fields = FORMULA_FIELDS.join(', ');
  protected readonly functions = FORMULA_FUNCTIONS.join(', ');
  protected readonly warmup = warmupText;

  private timer: ReturnType<typeof setTimeout> | null = null;
  private seq = 0;
  /** When the last check was sent (`performance.now()`), or never. */
  private lastSent: number | null = null;

  constructor() {
    inject(DestroyRef).onDestroy(() => this.clearTimer());
    // Check what the page opened with, and again when it hands a new formula.
    effect(() => {
      this.initial();
      untracked(() => this.schedule(0));
    });
  }

  protected edit(value: string): void {
    this.text.set(value);
    this.valid.emit(null);
    this.schedule(CHECK_DELAY_MS);
  }

  private schedule(delay: number): void {
    this.clearTimer();
    const expression = this.text().trim();
    const seq = ++this.seq;
    if (!expression) {
      this.check.set(null);
      this.checking.set(false);
      this.failed.set(false);
      this.valid.emit(null);
      return;
    }
    this.checking.set(true);
    const sinceLast = this.lastSent === null ? Infinity : performance.now() - this.lastSent;
    const wait = Math.max(delay, MIN_CHECK_GAP_MS - sinceLast);
    this.timer = setTimeout(() => void this.run(expression, seq), wait);
  }

  private async run(expression: string, seq: number): Promise<void> {
    this.lastSent = performance.now();
    try {
      const result = await this.factors.check(expression);
      if (seq !== this.seq) return; // typed on since
      this.failed.set(false);
      this.check.set(result);
      this.valid.emit(result.ok ? expression : null);
    } catch {
      if (seq !== this.seq) return;
      this.check.set(null);
      this.failed.set(true);
      this.valid.emit(null);
    } finally {
      if (seq === this.seq) this.checking.set(false);
    }
  }

  private clearTimer(): void {
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null;
  }
}
