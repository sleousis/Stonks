import {
  ChangeDetectionStrategy,
  Component,
  Injector,
  afterNextRender,
  computed,
  inject,
  input,
  model,
  signal,
} from '@angular/core';

import type { FactorView } from '../../../api/models';
import { formatPercent } from '../../../core/format/format';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { FactorPicker } from './factor-picker';
import {
  type Direction,
  type GroupNode,
  type LeafNode,
  MAX_DEPTH,
  type RankNode,
  type Starter,
  addChild,
  editNode,
  group,
  groupName,
  leaf,
  leafDirection,
  leafName,
  leaves,
  rows,
} from './ranking-tree';

/** Starting points, titled by idea and never by a past return. */
const STARTERS: readonly Starter[] = [
  {
    name: msg('Trend and calm'),
    factors: [
      { factor: 'mom_12_1', weight: 2 },
      { factor: 'low_vol_60', weight: 1 },
    ],
  },
  {
    name: msg('Good companies at a fair price'),
    factors: [
      { factor: 'gross_profitability', weight: 1 },
      { factor: 'piotroski_f', weight: 1 },
      { factor: 'book_to_market', weight: 2 },
    ],
  },
];

/**
 * The factors of a ranking, each with its weight and which end is best, in
 * groups when a person wants them. Every line shows its part of the score,
 * so a weight is never a number without a meaning.
 *
 *   <app-ranking-editor [(tree)]="tree" [catalog]="factors" [errors]="errors()" />
 */
@Component({
  selector: 'app-ranking-editor',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FactorPicker, TranslatePipe],
  template: `
    @if (lines().length) {
      <div class="head" aria-hidden="true">
        <span>{{ 'Factor' | t }}</span>
        <span>{{ 'Better when' | t }}</span>
        <span>{{ 'Weight' | t }}</span>
        <span class="end">{{ 'Part of the score' | t }}</span>
        <span></span>
      </div>
      <ul class="lines">
        @for (row of lines(); track row.node.key) {
          @let n = row.node;
          @let label = nameOf(n);
          <li [class.group]="n.kind === 'group'" [style.--depth]="row.depth">
            <div class="what">
              @if (n.kind === 'group') {
                <label class="visually-hidden" [for]="'rk-group-' + n.key">{{
                  'Group name' | t
                }}</label>
                <input
                  class="input"
                  [id]="'rk-group-' + n.key"
                  maxlength="80"
                  autocomplete="off"
                  [placeholder]="'Group name' | t"
                  [value]="n.name"
                  [disabled]="readonly()"
                  (input)="rename(n.key, $any($event.target).value)"
                />
              } @else {
                <span class="name" [class.mono]="!catalog().has(n.factor)">{{ label }}</span>
              }
            </div>
            <div class="dir">
              @if (n.kind === 'factor') {
                <label class="visually-hidden" [for]="'rk-dir-' + n.key">{{
                  'Better when, for {name}' | t: { name: label }
                }}</label>
                <select
                  class="input"
                  [id]="'rk-dir-' + n.key"
                  [disabled]="readonly()"
                  (change)="turn(n.key, $any($event.target).value)"
                >
                  <option value="higher" [selected]="direction(n) === 'higher'">
                    {{ 'High is good' | t }}
                  </option>
                  <option value="lower" [selected]="direction(n) === 'lower'">
                    {{ 'Low is good' | t }}
                  </option>
                </select>
              }
            </div>
            <div class="weight">
              <label [for]="'rk-weight-' + n.key"
                ><span class="weight-word" aria-hidden="true">{{ 'Weight' | t }}</span
                ><span class="visually-hidden">{{
                  'Weight of {name}' | t: { name: label }
                }}</span></label
              >
              <input
                class="input num"
                type="number"
                inputmode="decimal"
                min="0"
                max="1000"
                step="any"
                [id]="'rk-weight-' + n.key"
                [value]="n.weight ?? ''"
                [disabled]="readonly()"
                [attr.aria-invalid]="!!errors()[n.key]"
                [attr.aria-describedby]="errors()[n.key] ? 'rk-error-' + n.key : null"
                (input)="weigh(n.key, $any($event.target).value)"
              />
            </div>
            <span class="share num" [class.muted]="n.kind === 'group'">
              <span class="visually-hidden">{{ 'Part of the score:' | t }} </span>{{
                share(row.share)
              }}
            </span>
            @if (!readonly()) {
              <button
                type="button"
                class="remove"
                [attr.aria-label]="'Remove {name}' | t: { name: label }"
                (click)="remove(n.key)"
              >
                <svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true">
                  <path
                    d="m3 3 6 6M9 3 3 9"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="1.5"
                    stroke-linecap="round"
                  />
                </svg>
              </button>
            }
            @if (errors()[n.key]; as e) {
              <span class="error" [id]="'rk-error-' + n.key">{{ e }}</span>
            }
            @if (n.kind === 'group' && !readonly()) {
              <div class="group-add">
                <button
                  type="button"
                  class="btn btn-compact"
                  [id]="'rk-add-' + n.key"
                  [attr.aria-expanded]="adding() === n.key"
                  (click)="toggle(n.key)"
                >
                  {{ 'Add a factor to {group}' | t: { group: label } }}
                </button>
                @if (row.depth + 1 < maxDepth) {
                  <button type="button" class="btn btn-ghost btn-compact" (click)="addGroup(n.key)">
                    {{ 'Add a group inside' | t }}
                  </button>
                }
              </div>
              @if (adding() === n.key) {
                <app-factor-picker
                  class="wide"
                  [catalog]="list()"
                  [used]="used()"
                  [groupName]="label"
                  (pick)="add(n.key, $event)"
                  (done)="close(n.key)"
                />
              }
            }
          </li>
        }
      </ul>
    } @else if (!readonly()) {
      <div class="start">
        <p>
          {{
            'Pick the factors that should decide which names come first. Give the ones you trust more a higher weight.'
              | t
          }}
        </p>
        @if (starters().length) {
          <div class="starters">
            <span>{{ 'Or start from an idea and change it:' | t }}</span>
            @for (s of starters(); track s.name) {
              <button type="button" class="btn" (click)="begin(s)">{{ s.name | t }}</button>
            }
          </div>
        }
      </div>
    }

    @if (errors()['tree']; as e) {
      <p class="error" role="alert">{{ e }}</p>
    }

    @if (!readonly()) {
      <div class="adds">
        <button
          type="button"
          class="btn"
          [id]="'rk-add-' + tree().key"
          [attr.aria-expanded]="adding() === tree().key"
          (click)="toggle(tree().key)"
        >
          {{ 'Add a factor' | t }}
        </button>
        @if (lines().length) {
          <button type="button" class="btn btn-ghost" (click)="addGroup(tree().key)">
            {{ 'Add a group' | t }}
          </button>
        }
      </div>
      @if (adding() === tree().key) {
        <app-factor-picker
          [catalog]="list()"
          [used]="used()"
          (pick)="add(tree().key, $event)"
          (done)="close(tree().key)"
        />
      }
    }
    <p class="visually-hidden" role="status">{{ said() }}</p>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: grid;
      gap: var(--space-3);
      min-width: 0;
    }
    .head,
    .lines li {
      display: grid;
      gap: var(--space-2) var(--space-3);
      align-items: center;
      grid-template-columns: minmax(0, 1fr) auto var(--touch-min);
      @include bp.from-tablet {
        grid-template-columns: minmax(0, 1fr) 11rem 6rem 7rem var(--touch-min);
      }
    }
    .head {
      display: none;
      padding-bottom: var(--space-2);
      border-bottom: 1px solid var(--rule);
      color: var(--ink-2);
      font-size: var(--text-xs);
      font-weight: var(--weight-label);
      @include bp.from-tablet {
        display: grid;
      }
    }
    .end {
      text-align: right;
    }
    .lines {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .lines li {
      padding: var(--space-3) 0;
      padding-left: calc(var(--depth) * var(--space-4));
      border-bottom: 1px solid var(--rule);
      @include bp.from-tablet {
        padding-block: var(--space-2);
        padding-left: calc(var(--depth) * var(--space-6));
      }
    }
    .what {
      min-width: 0;
    }
    .name {
      font-weight: var(--weight-medium);
      overflow-wrap: anywhere;
    }
    .mono {
      font-family: var(--font-mono);
      font-size: var(--text-sm);
    }
    .group .input:not(.num) {
      font-weight: var(--weight-semibold);
    }
    .share {
      text-align: right;
    }
    /* Phones: the name, its part and the remove button on one line, the two
       settings under it. */
    .what {
      order: 1;
    }
    .share {
      order: 2;
    }
    .remove {
      order: 3;
    }
    .dir {
      order: 4;
    }
    .weight {
      order: 5;
      grid-column: 2 / -1;
      display: flex;
      align-items: center;
      gap: var(--space-2);
      .input {
        width: 6rem;
      }
    }
    .weight-word {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .group .dir {
      display: none;
    }
    .group .weight {
      grid-column: 1 / -1;
      justify-content: flex-end;
    }
    @include bp.from-tablet {
      .dir {
        order: 2;
      }
      .weight,
      .group .weight {
        order: 3;
        grid-column: auto;
        /* The hidden label takes no room, so the box sits under its head. */
        gap: 0;
        .input {
          width: 100%;
        }
      }
      .share {
        order: 4;
      }
      .remove {
        order: 5;
      }
      .weight-word {
        display: none;
      }
      .group .dir {
        display: block;
      }
    }
    .remove {
      display: grid;
      place-items: center;
      width: var(--touch-min);
      height: var(--touch-min);
      padding: 0;
      border: 0;
      border-radius: var(--r-ctl);
      background: none;
      color: var(--muted);
      cursor: pointer;
      &:hover {
        color: var(--ink);
        background: var(--sunk);
      }
      &:focus-visible {
        outline: 2px solid var(--accent);
        outline-offset: -2px;
      }
    }
    .error,
    .group-add,
    .wide {
      order: 6;
      grid-column: 1 / -1;
    }
    .group-add,
    .adds,
    .starters {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-3);
    }
    .group-add .btn {
      @include bp.phone {
        min-height: var(--touch-min);
      }
    }
    .start {
      display: grid;
      gap: var(--space-3);
      max-width: var(--measure);
      p {
        margin: 0;
      }
    }
    .starters span {
      flex-basis: 100%;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    p.error {
      margin: 0;
    }
  `,
})
export class RankingEditor {
  private readonly injector = inject(Injector);

  readonly tree = model.required<GroupNode>();
  /** The library by id; an id it does not hold shows as it was typed. */
  readonly catalog = input<ReadonlyMap<string, FactorView>>(new Map());
  readonly errors = input<Readonly<Record<string, string>>>({});
  /** A person who may read rankings but not change them. */
  readonly readonly = input(false);
  /** A starting point was picked on a ranking with no name yet. */
  readonly name = model('');

  protected readonly maxDepth = MAX_DEPTH;
  protected readonly lines = computed(() => rows(this.tree()));
  protected readonly list = computed(() => [...this.catalog().values()]);
  protected readonly used = computed(() => new Set(leaves(this.tree()).map((l) => l.factor)));
  protected readonly starters = computed(() =>
    STARTERS.filter((s) => s.factors.every((f) => this.catalog().has(f.factor))),
  );
  /** The group whose picker is open. */
  protected readonly adding = signal<number | null>(null);
  protected readonly said = signal('');

  protected nameOf(n: RankNode): string {
    return n.kind === 'group' ? groupName(n) : leafName(n.factor, this.catalog());
  }

  protected direction(n: LeafNode): Direction {
    return leafDirection(n, this.catalog());
  }

  protected share(value: number | null): string {
    return formatPercent(value, { digits: 1 });
  }

  protected toggle(key: number): void {
    this.adding.update((k) => (k === key ? null : key));
  }

  /** Closes the picker and gives the keyboard back to the button that opened it. */
  protected close(key: number): void {
    this.adding.set(null);
    this.focus(`rk-add-${key}`);
  }

  protected add(parent: number, factor: string): void {
    if (this.used().has(factor)) return;
    this.tree.update((tree) => addChild(tree, parent, leaf(factor)));
    this.said.set(t('Added {name}.', { name: leafName(factor, this.catalog()) }));
  }

  protected addGroup(parent: number): void {
    const made = group();
    this.tree.update((tree) => addChild(tree, parent, made));
    this.focus(`rk-group-${made.key}`);
  }

  protected begin(s: Starter): void {
    this.tree.update((tree) =>
      s.factors.reduce((all, f) => addChild(all, tree.key, leaf(f.factor, f.weight)), tree),
    );
    if (!this.name().trim()) this.name.set(t(s.name));
    this.focus(`rk-add-${this.tree().key}`);
  }

  protected rename(key: number, name: string): void {
    this.change(key, (n) => (n.kind === 'group' ? { ...n, name } : n));
  }

  protected turn(key: number, direction: Direction): void {
    this.change(key, (n) => (n.kind === 'factor' ? { ...n, direction } : n));
  }

  protected weigh(key: number, raw: string): void {
    const w = raw.trim() === '' ? null : Number(raw);
    this.change(key, (n) => ({ ...n, weight: w === null || Number.isNaN(w) ? null : w }));
  }

  protected remove(key: number): void {
    const gone = this.lines().find((r) => r.node.key === key);
    this.change(key, () => null);
    if (gone) this.said.set(t('Removed {name}.', { name: this.nameOf(gone.node) }));
    this.focus(`rk-add-${this.tree().key}`);
  }

  private change(key: number, edit: (n: RankNode) => RankNode | null): void {
    this.tree.update((tree) => editNode(tree, key, edit));
  }

  private focus(id: string): void {
    afterNextRender(() => document.getElementById(id)?.focus(), { injector: this.injector });
  }
}
