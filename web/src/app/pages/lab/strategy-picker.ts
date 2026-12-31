import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  Injector,
  afterNextRender,
  computed,
  inject,
  input,
  linkedSignal,
  model,
  signal,
} from '@angular/core';

import type { StrategyClassInfo } from '../../api/models';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { assetClassWords, groupStrategies, strategyTitle } from './lab-requests';

/**
 * Pick a strategy from the catalog, compactly (F57, F145). With nothing
 * picked it shows a search box over the plain names and descriptions and
 * three suggestions, Buy and hold first, as native radios grouped by the
 * kind of idea, plus "Show all strategies" for the rest. Once one is picked
 * the list folds to that strategy's card and a "Change" button, so the
 * basket and the dates fit in the first screen. The picked radio stays the
 * same element while the list folds, so keyboard focus and screen readers
 * keep their place.
 *
 * `inline` keeps the search and the list open at all times, with no Change
 * button: the Lab's first form, where picking a strategy is one tap
 * (ux-ease flow 4).
 */
/** Suggestions shown before Show all strategies. */
const FIRST_SHOWN = 3;

@Component({
  selector: 'app-strategy-picker',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    <fieldset
      class="picker"
      [class.folded]="folded()"
      [attr.aria-describedby]="error() ? idPrefix() + '-strategy-error' : null"
    >
      <legend>{{ 'Strategy' | t }}</legend>
      @if (!folded()) {
        <input
          class="input search"
          type="search"
          autocomplete="off"
          spellcheck="false"
          [placeholder]="'Search by name or description' | t"
          [attr.aria-label]="'Search {n} strategies' | t: { n: classes().length }"
          [attr.aria-controls]="idPrefix() + '-strategy-list'"
          [value]="query()"
          (input)="query.set($any($event.target).value)"
        />
      }
      <div class="list" [id]="idPrefix() + '-strategy-list'" tabindex="-1">
        @for (g of shownGroups(); track g.label) {
          <div class="group" role="group" [attr.aria-label]="g.label | t">
            <p class="group-label" aria-hidden="true">{{ g.label | t }}</p>
            @for (c of g.classes; track c.class_path) {
              <label class="option" [class.selected]="value() === c.class_path">
                <input
                  type="radio"
                  [name]="idPrefix() + '-strategy'"
                  [value]="c.class_path"
                  [checked]="value() === c.class_path"
                  (change)="pick(c.class_path)"
                />
                <span class="text">
                  <span class="name">{{ title(c) }}</span>
                  @if (c.description) {
                    <span class="desc">{{ c.description }}</span>
                  }
                  <span class="tags">
                    {{ assets(c.applicable_asset_classes) }} ·
                    {{ c.parameters.length }}
                    {{ c.parameters.length === 1 ? ('setting' | t) : ('settings' | t) }}
                    @if (c.required_history_bars) {
                      ·
                      {{
                        c.required_history_bars === 1
                          ? ('needs 1 period of history' | t)
                          : ('needs {n} periods of history' | t: { n: c.required_history_bars })
                      }}
                    }
                  </span>
                </span>
              </label>
            }
          </div>
        } @empty {
          <p class="muted none">{{ 'No strategy matches “{query}”.' | t: { query: query() } }}</p>
        }
      </div>
      <div class="actions">
        @if (folded()) {
          <button
            type="button"
            class="btn btn-compact"
            [attr.aria-label]="'Change strategy, {name} picked' | t: { name: pickedTitle() }"
            (click)="browse()"
          >
            {{ 'Change' | t }}
          </button>
        } @else {
          @if (hiddenCount() > 0) {
            <button type="button" class="btn btn-tertiary more" (click)="showAll.set(true)">
              {{ 'Show all {n} strategies' | t: { n: classes().length } }}
            </button>
          }
          @if (value() && !inline()) {
            <button type="button" class="btn btn-ghost btn-compact" (click)="fold()">
              {{ 'Keep {name}' | t: { name: pickedTitle() } }}
            </button>
          }
        }
      </div>
      @if (error()) {
        <span class="error" [id]="idPrefix() + '-strategy-error'">{{ error() }}</span>
      }
    </fieldset>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .picker {
      margin: 0;
      padding: 0;
      border: 0;
      min-width: 0;
      display: grid;
      gap: var(--space-2);
    }
    legend {
      padding: 0;
      margin-bottom: var(--space-1);
      color: var(--ink-2);
      font-size: var(--text-sm);
      font-weight: var(--weight-label);
    }
    .desc {
      max-width: var(--measure);
    }
    /* The list sits in a field edge and grows with the form: a hairline
       between rows, the picked row accent soft inside a 1px accent ring. */
    .list {
      border: 1px solid var(--rule-control);
      border-radius: var(--r-ctl);
      background: var(--raise);
      overflow: hidden;
    }
    .group + .group {
      border-top: 1px solid var(--rule);
    }
    /* Group labels (Yardsticks, Trend following): small muted headers. */
    .group-label {
      padding: var(--space-2) var(--space-3) var(--space-1);
      font-size: var(--text-xs);
      font-weight: var(--weight-label);
      color: var(--muted);
      background: var(--sunk);
    }
    /* Folded: the picked strategy alone, as its card. */
    .folded .group-label {
      display: none;
    }
    .folded .option {
      cursor: default;
    }
    .folded input[type='radio'] {
      position: absolute;
      opacity: 0;
      pointer-events: none;
    }
    .folded .option.selected {
      grid-template-columns: minmax(0, 1fr);
      background: var(--raise);
      box-shadow: none;
    }
    .option {
      position: relative;
      display: grid;
      grid-template-columns: auto minmax(0, 1fr);
      gap: var(--space-2);
      align-items: start;
      min-height: var(--touch-min);
      padding: var(--space-2) var(--space-3);
      cursor: pointer;
      transition: background-color var(--dur-fast) var(--ease-out);
    }
    .option + .option {
      border-top: 1px solid var(--rule);
    }
    .option:hover {
      background: var(--sunk);
    }
    .option.selected {
      background: var(--accent-soft);
      box-shadow: inset 0 0 0 1px var(--accent-line);
    }
    input[type='radio'] {
      margin: 2px 0 0;
      width: 16px;
      height: 16px;
      accent-color: var(--accent);
    }
    @media (pointer: coarse) {
      input[type='radio'] {
        width: 18px;
        height: 18px;
      }
    }
    .text {
      display: grid;
      gap: 2px;
      min-width: 0;
    }
    .name {
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
      overflow-wrap: anywhere;
    }
    .desc {
      font-size: var(--text-sm);
      color: var(--ink-2);
    }
    .tags {
      font-size: var(--text-xs);
      color: var(--muted);
    }
    .none {
      padding: var(--space-3);
      font-size: var(--text-sm);
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
    .actions:empty {
      display: none;
    }
    .error {
      font-size: var(--text-xs);
      color: var(--down);
    }
  `,
})
export class StrategyPicker {
  readonly classes = input.required<readonly StrategyClassInfo[]>();
  readonly value = model.required<string>();
  readonly idPrefix = input('strategy');
  readonly error = input<string | null>(null);
  /** Never fold: the search and the suggestions stay in view. */
  readonly inline = input(false);

  protected readonly query = signal('');
  protected readonly groups = computed(() => groupStrategies(this.classes(), this.query()));
  /** Every strategy shows once asked, or while a search is typed. */
  protected readonly showAll = signal(false);
  /**
   * Folded to the picked strategy's card. A new pick folds it; Change opens
   * the list again.
   */
  protected readonly folded = linkedSignal(
    () =>
      !this.inline() && !!this.value() && this.classes().some((c) => c.class_path === this.value()),
  );
  /** The suggestions and the picked one, all of them, or the picked one alone. */
  protected readonly shownGroups = computed(() => {
    const groups = this.groups();
    const picked = this.value();
    if (this.folded()) {
      return groupStrategies(this.classes())
        .map((g) => ({ ...g, classes: g.classes.filter((c) => c.class_path === picked) }))
        .filter((g) => g.classes.length > 0);
    }
    if (this.showAll() || this.query().trim()) return groups;
    let left = FIRST_SHOWN;
    return groups
      .map((g) => ({
        ...g,
        classes: g.classes.filter((c) => left-- > 0 || c.class_path === picked),
      }))
      .filter((g) => g.classes.length > 0);
  });
  /** How many strategies the short list leaves out. */
  protected readonly hiddenCount = computed(() => {
    const all = this.groups().reduce((n, g) => n + g.classes.length, 0);
    const shown = this.shownGroups().reduce((n, g) => n + g.classes.length, 0);
    return all - shown;
  });
  protected readonly pickedTitle = computed(() => {
    const c = this.classes().find((x) => x.class_path === this.value());
    return c ? strategyTitle(c) : '';
  });
  protected readonly title = strategyTitle;
  protected readonly assets = assetClassWords;

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);

  protected pick(classPath: string): void {
    this.value.set(classPath);
    this.query.set('');
    if (!this.inline()) this.folded.set(true);
  }

  /** Change: open the list with the search focused. */
  protected browse(): void {
    this.folded.set(false);
    afterNextRender(
      () => this.host.nativeElement.querySelector<HTMLInputElement>('input.search')?.focus(),
      { injector: this.injector },
    );
  }

  /** Keep the picked one: fold the list again, focus back on Change. */
  protected fold(): void {
    this.query.set('');
    this.folded.set(true);
    afterNextRender(
      () => this.host.nativeElement.querySelector<HTMLButtonElement>('.actions .btn')?.focus(),
      { injector: this.injector },
    );
  }
}
