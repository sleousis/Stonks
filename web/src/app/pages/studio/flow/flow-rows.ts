import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';

import { msg } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { OPS, type Part, type Row, isRow } from './flow-model';

/** One choice for a side of a comparison: a block, by the input name the rule reads it under. */
export interface SideOption {
  /** The value written into the row: an input name. */
  side: string;
  label: string;
  /** The block it reads, when one is there. */
  from?: string;
}

/** The deepest nesting a rule may have, as in a version 1 spec. */
export const MAX_NESTING = 4;
const NUMBER = '#';

/**
 * The nested rows of one rule: comparisons, groups of all or any, and "is
 * not" (REQ-FLOW-MAP-4). The same form serves the step list and the map. It
 * only says what changed: the parent turns it into edits.
 */
@Component({
  selector: 'app-flow-rows',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, FlowRows],
  template: `
    <ol class="rows" [attr.aria-label]="label()">
      @for (part of parts(); track $index; let i = $index) {
        <li class="part" [attr.data-focus]="path() + '.' + i">
          @if (asRow(part); as row) {
            <div class="row" role="group" [attr.aria-label]="'Condition {n}' | t: { n: i + 1 }">
              <div class="side">
                <select
                  class="input"
                  [attr.aria-label]="'Left side of condition {n}' | t: { n: i + 1 }"
                  (change)="setSide(i, 0, $any($event.target).value)"
                >
                  @for (o of sides(); track o.side) {
                    <option [value]="o.side" [selected]="row[0] === o.side">{{ o.label }}</option>
                  }
                  <option [value]="number" [selected]="isNumber(row[0])">
                    {{ 'A number' | t }}
                  </option>
                </select>
                @if (isNumber(row[0])) {
                  <input
                    class="input num"
                    type="number"
                    inputmode="decimal"
                    step="any"
                    [attr.aria-label]="'Number on the left of condition {n}' | t: { n: i + 1 }"
                    [value]="row[0]"
                    (change)="setNumber(i, 0, $any($event.target).value)"
                  />
                }
              </div>
              <select
                class="input op"
                [attr.aria-label]="'Comparison of condition {n}' | t: { n: i + 1 }"
                (change)="setOp(i, $any($event.target).value)"
              >
                @for (op of ops; track op.id) {
                  <option [value]="op.id" [selected]="row[1] === op.id">{{ op.words | t }}</option>
                }
              </select>
              <div class="side">
                <select
                  class="input"
                  [attr.aria-label]="'Right side of condition {n}' | t: { n: i + 1 }"
                  (change)="setSide(i, 2, $any($event.target).value)"
                >
                  @for (o of sides(); track o.side) {
                    <option [value]="o.side" [selected]="row[2] === o.side">{{ o.label }}</option>
                  }
                  <option [value]="number" [selected]="isNumber(row[2])">
                    {{ 'A number' | t }}
                  </option>
                </select>
                @if (isNumber(row[2])) {
                  <input
                    class="input num"
                    type="number"
                    inputmode="decimal"
                    step="any"
                    [attr.aria-label]="'Number on the right of condition {n}' | t: { n: i + 1 }"
                    [value]="row[2]"
                    (change)="setNumber(i, 2, $any($event.target).value)"
                  />
                }
              </div>
              <div class="row-actions">
                <button type="button" class="btn btn-ghost btn-compact" (click)="negate(i)">
                  {{ 'Turn into “is not”' | t }}
                </button>
                <button
                  type="button"
                  class="btn btn-ghost btn-icon remove"
                  [attr.aria-label]="'Remove condition {n}' | t: { n: i + 1 }"
                  [title]="'Remove condition {n}' | t: { n: i + 1 }"
                  (click)="remove(i)"
                >
                  <svg viewBox="0 0 16 16" aria-hidden="true">
                    <path d="m4.5 4.5 7 7m0-7-7 7" />
                  </svg>
                </button>
              </div>
            </div>
          } @else if (notOf(part); as inner) {
            <div class="nest not" role="group" [attr.aria-label]="'Is not' | t">
              <div class="nest-head">
                <span class="nest-word">{{ 'This is not true:' | t }}</span>
                <button type="button" class="btn btn-ghost btn-compact" (click)="unwrap(i)">
                  {{ 'Remove “is not”' | t }}
                </button>
              </div>
              <app-flow-rows
                [parts]="[inner]"
                [sides]="sides()"
                [depth]="depth() + 1"
                [path]="path() + '.' + i"
                [single]="true"
                [label]="'Is not' | t"
                (partsChange)="setNot(i, $event)"
              />
            </div>
          } @else if (groupOf(part); as g) {
            <div class="nest" role="group" [attr.aria-label]="groupWords(g.form) | t">
              <div class="nest-head">
                <select
                  class="input form"
                  [attr.aria-label]="'How this group decides' | t"
                  (change)="setGroupForm(i, $any($event.target).value)"
                >
                  <option value="all" [selected]="g.form === 'all'">
                    {{ 'All of these are true' | t }}
                  </option>
                  <option value="any" [selected]="g.form === 'any'">
                    {{ 'Any of these is true' | t }}
                  </option>
                </select>
              </div>
              <app-flow-rows
                [parts]="g.rows"
                [sides]="sides()"
                [depth]="depth() + 1"
                [path]="path() + '.' + i"
                [label]="groupWords(g.form) | t"
                (partsChange)="setGroup(i, g.form, $event)"
              />
            </div>
          }
        </li>
      }
    </ol>
    @if (!single()) {
      <div class="add">
        <button type="button" class="btn btn-compact" (click)="addRow()">
          {{ '+ Add a condition' | t }}
        </button>
        @if (depth() < maxNesting) {
          <button type="button" class="btn btn-ghost btn-compact" (click)="addGroup()">
            {{ '+ Add a group' | t }}
          </button>
        }
      </div>
    }
  `,
  styleUrl: './flow-rows.scss',
})
export class FlowRows {
  readonly parts = input.required<readonly Part[]>();
  readonly sides = input.required<readonly SideOption[]>();
  readonly depth = input(1);
  /** A not holds one part: no Add buttons. */
  readonly single = input(false);
  readonly label = input('');
  /** Where these rows sit, so focus can find its row again after a change. */
  readonly path = input('rows');
  readonly partsChange = output<Part[]>();

  protected readonly ops = OPS;
  protected readonly number = NUMBER;
  protected readonly maxNesting = MAX_NESTING;
  protected readonly firstSide = computed(() => this.sides()[0]?.side ?? null);

  protected asRow(part: Part): Row | null {
    return isRow(part) ? part : null;
  }

  protected notOf(part: Part): Part | null {
    return !isRow(part) && 'not' in part ? part.not : null;
  }

  protected groupOf(part: Part): { form: 'all' | 'any'; rows: Part[] } | null {
    if (isRow(part)) return null;
    if ('all' in part) return { form: 'all', rows: part.all };
    if ('any' in part) return { form: 'any', rows: part.any };
    return null;
  }

  protected groupWords(form: 'all' | 'any'): string {
    return form === 'all' ? msg('All of these are true') : msg('Any of these is true');
  }

  protected isNumber(v: unknown): boolean {
    return typeof v === 'number';
  }

  private emit(next: Part[]): void {
    this.partsChange.emit(next);
  }

  private withRow(i: number, change: (row: Row) => Row): void {
    const parts = [...this.parts()];
    const row = parts[i];
    if (!isRow(row)) return;
    parts[i] = change([...row] as Row);
    this.emit(parts);
  }

  protected setSide(i: number, at: 0 | 2, value: string): void {
    this.withRow(i, (row) => {
      row[at] = value === NUMBER ? 0 : value;
      return row;
    });
  }

  protected setNumber(i: number, at: 0 | 2, raw: string): void {
    const n = Number(raw);
    if (raw.trim() === '' || !Number.isFinite(n)) return;
    this.withRow(i, (row) => {
      row[at] = n;
      return row;
    });
  }

  protected setOp(i: number, op: string): void {
    this.withRow(i, (row) => {
      row[1] = op;
      return row;
    });
  }

  protected remove(i: number): void {
    this.emit(this.parts().filter((_, at) => at !== i));
  }

  protected negate(i: number): void {
    const parts = [...this.parts()];
    parts[i] = { not: parts[i] };
    this.emit(parts);
  }

  protected unwrap(i: number): void {
    const parts = [...this.parts()];
    const inner = this.notOf(parts[i]);
    if (inner) parts[i] = inner;
    this.emit(parts);
  }

  protected setNot(i: number, inner: Part[]): void {
    const parts = [...this.parts()];
    if (inner.length) parts[i] = { not: inner[0] };
    else parts.splice(i, 1);
    this.emit(parts);
  }

  protected setGroup(i: number, form: 'all' | 'any', rows: Part[]): void {
    const parts = [...this.parts()];
    if (rows.length) parts[i] = form === 'all' ? { all: rows } : { any: rows };
    else parts.splice(i, 1);
    this.emit(parts);
  }

  protected setGroupForm(i: number, form: string): void {
    const g = this.groupOf(this.parts()[i]);
    if (g) this.setGroup(i, form === 'any' ? 'any' : 'all', g.rows);
  }

  private newRow(): Row {
    return [this.firstSide() ?? 0, '>', 0];
  }

  protected addRow(): void {
    this.emit([...this.parts(), this.newRow()]);
  }

  protected addGroup(): void {
    this.emit([...this.parts(), { any: [this.newRow()] }]);
  }
}
