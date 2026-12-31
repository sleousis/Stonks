import {
  ChangeDetectionStrategy,
  Component,
  type ElementRef,
  afterNextRender,
  computed,
  input,
  output,
  signal,
  viewChild,
} from '@angular/core';

import type { FactorView } from '../../../api/models';
import { t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import {
  RESEARCH_SETS,
  directionText,
  factorName,
  familyName,
  matchesQuery,
} from '../factors/factor-requests';
import { FormulaEditor } from '../factors/formula-editor';

/** How many matches show at once; the search narrows the rest. */
const SHOWN = 12;

/**
 * Finds a factor of the library, or takes a formula, and hands it to the
 * ranking being edited. It stays open so several can be added in a row.
 *
 *   <app-factor-picker [catalog]="factors" [used]="ids" (pick)="add($event)" (done)="close()" />
 */
@Component({
  selector: 'app-factor-picker',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FormulaEditor, TranslatePipe],
  template: `
    <div
      class="picker"
      role="group"
      [attr.aria-label]="label()"
      (keydown.escape)="$event.stopPropagation(); done.emit()"
    >
      <div class="top">
        <div class="field">
          <label for="rk-search">{{ 'Find a factor' | t }}</label>
          <input
            #search
            id="rk-search"
            class="input"
            type="search"
            autocomplete="off"
            [placeholder]="'Momentum, value, dividend' | t"
            [value]="query()"
            (input)="query.set($any($event.target).value)"
          />
        </div>
        <button type="button" class="btn btn-ghost" (click)="done.emit()">{{ 'Close' | t }}</button>
      </div>

      @if (matches().length) {
        <ul class="found">
          @for (f of matches().slice(0, limit); track f.id) {
            <li>
              <span class="what">
                <span class="name">{{ name(f) }}</span>
                <span class="meta">{{ family(f.family) }}. {{ direction(f.direction) }}.</span>
              </span>
              <button
                type="button"
                class="btn btn-compact"
                [disabled]="used().has(f.id)"
                [attr.aria-label]="
                  used().has(f.id)
                    ? ('{name} is in the ranking' | t: { name: name(f) })
                    : ('Add {name}' | t: { name: name(f) })
                "
                (click)="pick.emit(f.id)"
              >
                {{ used().has(f.id) ? ('Added' | t) : ('Add' | t) }}
              </button>
            </li>
          }
        </ul>
        <p class="count" role="status">
          @if (matches().length > limit) {
            {{
              'The first {shown} of {n}. Search to narrow them.'
                | t: { shown: limit, n: matches().length }
            }}
          }
        </p>
      } @else {
        <p class="none" role="status">
          {{ 'No factor matches. Try another word, or write a formula.' | t }}
        </p>
      }

      <details class="formula" (toggle)="writing.set($any($event.target).open)">
        <summary>
          <span class="disclosure-chev" aria-hidden="true"></span>{{ 'Write a formula' | t }}
        </summary>
        @if (writing()) {
          <app-formula-editor (valid)="formula.set($event)" />
          <button type="button" class="btn" [disabled]="!formula()" (click)="addFormula()">
            {{ 'Add this formula' | t }}
          </button>
        }
      </details>
    </div>
  `,
  styles: `
    @use 'breakpoints' as bp;
    .picker {
      display: grid;
      gap: var(--space-3);
      padding: var(--space-4);
      border-radius: var(--r-sheet);
      background: var(--sunk);
    }
    .top {
      display: flex;
      align-items: flex-end;
      gap: var(--space-3);
      .field {
        flex: 1 1 auto;
        min-width: 0;
        margin: 0;
      }
    }
    .found {
      display: grid;
      margin: 0;
      padding: 0;
      list-style: none;
      @include bp.from-desktop {
        grid-template-columns: repeat(2, minmax(0, 1fr));
        column-gap: var(--space-6);
      }
    }
    .found li {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-3);
      padding: var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
    }
    .what {
      display: grid;
      gap: 2px;
      min-width: 0;
    }
    .name {
      font-size: var(--text-md);
      font-weight: var(--weight-medium);
      overflow-wrap: anywhere;
    }
    .meta,
    .count,
    .none {
      margin: 0;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .count:empty {
      display: none;
    }
    .btn-compact {
      flex: none;
      @include bp.phone {
        min-height: var(--touch-min);
      }
    }
    .formula {
      display: grid;
      gap: var(--space-3);
      summary {
        display: flex;
        align-items: center;
        gap: var(--space-2);
        min-height: var(--touch-min);
        cursor: pointer;
        font-size: var(--text-sm);
      }
      .btn {
        margin-top: var(--space-3);
      }
    }
  `,
})
export class FactorPicker {
  readonly catalog = input<readonly FactorView[]>([]);
  /** The factors already in the ranking: each goes in once. */
  readonly used = input<ReadonlySet<string>>(new Set());
  /** The group they go to; empty for the ranking itself. */
  readonly groupName = input('');
  readonly pick = output<string>();
  readonly done = output<void>();

  protected readonly limit = SHOWN;
  protected readonly query = signal('');
  protected readonly writing = signal(false);
  protected readonly formula = signal<string | null>(null);
  protected readonly name = factorName;
  protected readonly family = familyName;
  protected readonly direction = directionText;
  protected readonly label = computed(() =>
    this.groupName()
      ? t('Add a factor to {group}', { group: this.groupName() })
      : t('Add a factor'),
  );

  /** Research sets show only once a search asks for them. */
  protected readonly matches = computed(() => {
    const q = this.query();
    return this.catalog().filter(
      (f) => (q.trim() || !RESEARCH_SETS.includes(f.set ?? '')) && matchesQuery(f, q),
    );
  });

  private readonly search = viewChild.required<ElementRef<HTMLInputElement>>('search');

  constructor() {
    afterNextRender(() => this.search().nativeElement.focus());
  }

  protected addFormula(): void {
    const text = this.formula();
    if (text) this.pick.emit(text);
  }
}
