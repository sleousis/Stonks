import { ChangeDetectionStrategy, Component, computed, inject, input, output } from '@angular/core';

import type { FlowBlock } from '../../../api/models';
import { t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { FlowEditor } from './flow-editor';
import { type FlowEdit, lengthWords, percent } from './flow-model';
import { type Range, type Triable, allTries, firstRange, triables } from './ranges';

/** A change of one range, with the words Undo says for it. */
export interface RangeChange {
  edit: FlowEdit;
  label: string;
}

/**
 * Values the lab may try (REQ-STRAT-STUDIO-20): each number of the block a
 * range fits, with one button to start and a From and a To once it has one.
 * The value of the block stays what a backtest and the daily run use.
 */
@Component({
  selector: 'app-try-range',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    @if (items().length) {
      <fieldset class="group">
        <legend class="group-title">{{ 'Let the lab try' | t }}</legend>
        <p class="hint">
          {{
            'A lab run tries values in the range and keeps the best one. Each value it tries counts, so a good result must be better to pass.'
              | t
          }}
        </p>
        <ul class="items">
          @for (x of items(); track x.field; let i = $index) {
            <li class="item" [attr.data-focus]="'try.' + i">
              <span class="what" [id]="'try-' + i">
                {{ x.what }}
                @if (x.setting) {
                  <span class="now">{{ now(x) }}</span>
                }
              </span>
              @if (x.range; as r) {
                <span class="ends" role="group" [attr.aria-labelledby]="'try-' + i">
                  <label class="end">
                    <span>{{ 'From' | t }}</span>
                    <input
                      class="input"
                      type="number"
                      inputmode="decimal"
                      [id]="'try-low-' + i"
                      [step]="x.whole ? 1 : 'any'"
                      [value]="shown(x, r[0])"
                      (change)="move(x, 0, $any($event.target))"
                    />
                  </label>
                  <label class="end">
                    <span>{{ 'To' | t }}</span>
                    <input
                      class="input"
                      type="number"
                      inputmode="decimal"
                      [id]="'try-high-' + i"
                      [step]="x.whole ? 1 : 'any'"
                      [value]="shown(x, r[1])"
                      (change)="move(x, 1, $any($event.target))"
                    />
                  </label>
                  @if (x.share) {
                    <span class="unit" aria-hidden="true">%</span>
                  } @else if (x.candles) {
                    <span class="unit">{{ daily() ? ('days' | t) : ('candles' | t) }}</span>
                  }
                </span>
                <button
                  type="button"
                  class="btn btn-ghost btn-compact act"
                  [attr.aria-label]="'Stop trying a range for “{what}”' | t: { what: x.what }"
                  (click)="stop(x)"
                >
                  {{ 'Stop trying' | t }}
                </button>
              } @else {
                <button
                  type="button"
                  class="btn btn-compact act"
                  [disabled]="full()"
                  [attr.aria-label]="'Try a range for “{what}”' | t: { what: x.what }"
                  (click)="start(x)"
                >
                  {{ 'Try a range' | t }}
                </button>
              }
            </li>
          }
        </ul>
        <p class="hint used" [class.full]="full()">{{ usedWords() }}</p>
      </fieldset>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    :host:empty {
      display: none;
    }
    .group {
      display: grid;
      gap: var(--space-3);
      min-width: 0;
      margin: 0;
      padding: 0;
      border: 0;
    }
    .group-title {
      width: 100%;
      margin-bottom: var(--space-2);
      padding: 0 0 var(--space-1);
      border-bottom: 1px solid var(--rule);
      font-size: var(--text-md);
      font-weight: var(--weight-semibold);
    }
    .hint {
      margin: 0;
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .items {
      display: grid;
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .item {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-1) var(--space-3);
      padding: var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
      &:first-child {
        padding-top: 0;
      }
    }
    .what {
      flex: 1 1 10rem;
      min-width: 0;
      color: var(--ink);
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    .now {
      color: var(--muted);
      white-space: nowrap;
    }
    .ends {
      display: flex;
      flex: 1 1 100%;
      flex-wrap: wrap;
      align-items: center;
      order: 1;
      gap: var(--space-2) var(--space-3);
    }
    .end {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .input {
      width: 6rem;
      font-family: var(--font-mono);
      font-variant-numeric: tabular-nums;
    }
    .unit {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .act {
      flex: none;
    }
    .used.full {
      color: var(--ink-2);
    }
  `,
})
export class TryRange {
  private readonly editor = inject(FlowEditor);

  readonly block = input.required<FlowBlock>();
  readonly changed = output<RangeChange>();

  protected readonly daily = computed(
    () => (this.editor.document()?.decides?.interval ?? '1d') === '1d',
  );
  protected readonly items = computed(() =>
    triables(this.block(), this.editor.document(), this.editor.catalogue()),
  );
  private readonly most = computed(() => this.editor.catalogue()?.limits['tries'] ?? 3);
  private readonly used = computed(
    () =>
      allTries(this.editor.document(), this.editor.catalogue(), this.editor.check()?.unused ?? [])
        .length,
  );
  protected readonly full = computed(() => this.used() >= this.most());
  protected readonly usedWords = computed(() =>
    this.full()
      ? t('All {most} ranges of this strategy are used. Stop one to try another number.', {
          most: this.most(),
        })
      : t('{n} of {most} ranges used in this strategy.', { n: this.used(), most: this.most() }),
  );

  protected now(x: Triable): string {
    const value = x.share
      ? percent(x.value)
      : x.candles
        ? lengthWords(x.value, this.editor.document())
        : String(x.value);
    return t('now {value}', { value });
  }

  /** A number as the field shows it: a share as a percent. */
  protected shown(x: Triable, n: number): string {
    return String(x.share ? Math.round(n * 10000) / 100 : n);
  }

  protected start(x: Triable): void {
    this.send(x, firstRange(x));
  }

  protected stop(x: Triable): void {
    this.send(x, null);
  }

  protected move(x: Triable, end: 0 | 1, field: HTMLInputElement): void {
    const n = Number(field.value);
    if (!x.range || field.value.trim() === '' || !Number.isFinite(n)) {
      // Nothing to try there: the field shows the range as it is.
      if (x.range) field.value = this.shown(x, x.range[end]);
      return;
    }
    const range: Range = [...x.range];
    range[end] = x.share ? n / 100 : n;
    this.send(x, range);
  }

  private send(x: Triable, range: Range | null): void {
    this.changed.emit({
      edit: {
        op: 'set_try',
        id: this.block().id,
        field: x.field,
        low: range?.[0] ?? null,
        high: range?.[1] ?? null,
      },
      label: t('the range to try for “{what}”', { what: x.what }),
    });
  }
}
