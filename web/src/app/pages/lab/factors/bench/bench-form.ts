import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  output,
  signal,
} from '@angular/core';

import type {
  FactorBenchRequest,
  FactorSetView,
  UniverseView,
  WatchlistView,
} from '../../../../api/models';
import { SessionService } from '../../../../core/auth/session.service';
import { formatDate, formatNumber } from '../../../../core/format/format';
import { t } from '../../../../core/i18n/translate';
import { TranslatePipe } from '../../../../core/i18n/translate.pipe';
import { PermissionNote } from '../../../../shared/ui/permission-note';
import { LabLockboxState } from '../../lockbox-state.service';
import { BasketPicker } from '../basket-picker';
import { RESEARCH_SETS, defaultBasket, defaultFactorRunForm } from '../factor-requests';
import {
  type BenchForm,
  DEFAULT_SETS,
  HORIZONS,
  aheadText,
  benchErrors,
  buildBench,
  ownLines,
  setName,
} from './bench-requests';

/** What to compare: sets of factors, your own formulas, the names and the window. */
@Component({
  selector: 'app-bench-form',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BasketPicker, PermissionNote, TranslatePipe],
  template: `
    @let f = form();
    <form class="form" novalidate (submit)="$event.preventDefault(); submit()">
      <fieldset
        class="sets"
        [attr.aria-invalid]="!!errors()['sets']"
        [attr.aria-describedby]="errors()['sets'] ? 'fb-sets-error' : null"
      >
        <legend>{{ 'Factors to compare' | t }}</legend>
        <div class="set-list">
          @for (s of shownSets(); track s.name) {
            <label class="check set">
              <input
                type="checkbox"
                [checked]="f.sets.includes(s.name)"
                (change)="toggle(s.name, $any($event.target).checked)"
              />
              <span
                >{{ name(s.name) }} <span class="num n">{{ count(s.count) }}</span></span
              >
            </label>
          }
        </div>
        @if (errors()['sets']; as e) {
          <span class="error" id="fb-sets-error">{{ e }}</span>
        }
      </fieldset>

      <details class="own" [open]="!!f.own">
        <summary>
          <span class="disclosure-chev" aria-hidden="true"></span
          >{{ 'Add formulas of your own' | t }}
        </summary>
        <div class="field">
          <label for="fb-own">{{ 'Your formulas, one to a line' | t }}</label>
          <textarea
            id="fb-own"
            class="input mono"
            rows="3"
            spellcheck="false"
            autocapitalize="off"
            [placeholder]="example"
            [value]="f.own"
            [attr.aria-invalid]="!!errors()['own']"
            [attr.aria-describedby]="errors()['own'] ? 'fb-own-error' : 'fb-own-hint'"
            (input)="patch({ own: $any($event.target).value })"
          ></textarea>
          @if (errors()['own']; as e) {
            <span class="error" id="fb-own-error">{{ e }}</span>
          } @else {
            <span class="hint" id="fb-own-hint">{{
              'See if your idea adds something new, or repeats a factor that exists.' | t
            }}</span>
          }
        </div>
      </details>

      <app-basket-picker
        idPrefix="fb"
        [basket]="basket()"
        [universes]="universes()"
        [universesReady]="universesReady()"
        [watchlists]="watchlists()"
        [error]="errors()['basket'] ?? null"
        (basketChange)="basket.set($event)"
      />

      <div class="grid">
        <div class="field">
          <label for="fb-start">{{ 'From' | t }}</label>
          <input
            id="fb-start"
            class="input"
            type="date"
            [value]="f.start"
            [attr.aria-invalid]="!!errors()['start']"
            [attr.aria-describedby]="errors()['start'] ? 'fb-start-error' : null"
            (input)="patch({ start: $any($event.target).value })"
          />
          @if (errors()['start']; as e) {
            <span class="error" id="fb-start-error">{{ e }}</span>
          }
        </div>
        <div class="field">
          <label for="fb-end">{{ 'To' | t }}</label>
          <input
            id="fb-end"
            class="input"
            type="date"
            [value]="f.end"
            [attr.aria-invalid]="!!errors()['end']"
            [attr.aria-describedby]="errors()['end'] ? 'fb-end-error' : 'fb-end-hint'"
            (input)="patch({ end: $any($event.target).value })"
          />
          @if (errors()['end']; as e) {
            <span class="error" id="fb-end-error">{{ e }}</span>
          } @else if (endNote(); as note) {
            <span class="hint" id="fb-end-hint">{{ note }}</span>
          }
        </div>
        <div class="field">
          <label for="fb-horizon">{{ 'Test the returns of the next' | t }}</label>
          <select
            id="fb-horizon"
            class="input"
            (change)="patch({ horizon: +$any($event.target).value })"
          >
            @for (h of horizons; track h) {
              <option [value]="h" [selected]="f.horizon === h">{{ ahead(h) }}</option>
            }
          </select>
        </div>
      </div>

      <div class="actions">
        @if (canRun()) {
          <button class="btn btn-primary" type="submit" [disabled]="busy()">
            {{ busy() ? ('Starting' | t) : ('Compare the factors' | t) }}
          </button>
          @if (tries(); as n) {
            <p class="small">
              {{
                n === 1
                  ? ('It counts as 1 try.' | t)
                  : ('It counts as {n} tries, one for each factor.' | t: { n: count(n) })
              }}
            </p>
          }
        } @else {
          <app-permission-note permission="lab.run" instead />
        }
      </div>
    </form>
  `,
  styles: `
    @use 'breakpoints' as bp;
    .form {
      display: grid;
      gap: var(--space-5);
      min-width: 0;
    }
    .sets {
      display: grid;
      gap: var(--space-2);
      min-width: 0;
      margin: 0;
      padding: 0;
      border: 0;
    }
    legend {
      padding: 0;
      margin-bottom: var(--space-1);
      font-size: var(--text-sm);
      font-weight: var(--weight-medium);
    }
    .set-list {
      display: grid;
      gap: 0 var(--space-4);
      grid-template-columns: repeat(auto-fill, minmax(min(100%, 15rem), 1fr));
    }
    .set {
      min-height: 32px;
      @include bp.phone {
        min-height: var(--touch-min);
      }
      @include bp.coarse {
        min-height: var(--touch-min);
      }
    }
    .n {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .own summary {
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
      min-height: 32px;
      color: var(--ink-2);
      font-size: var(--text-sm);
      cursor: pointer;
      @include bp.phone {
        min-height: var(--touch-min);
      }
      @include bp.coarse {
        min-height: var(--touch-min);
      }
    }
    .own .field {
      max-width: 46rem;
      margin-top: var(--space-2);
    }
    .mono {
      font-family: var(--font-mono);
    }
    .grid {
      display: grid;
      gap: var(--space-3) var(--space-4);
      align-items: start;
      @include bp.from-tablet {
        grid-template-columns: repeat(3, minmax(0, 1fr));
      }
      > .field {
        min-width: 0;
        align-content: start;
      }
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-4);
    }
    .small {
      margin: 0;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
  `,
})
export class BenchFormView {
  private readonly session = inject(SessionService);
  private readonly lockbox = inject(LabLockboxState);

  /** The library's sets with how many factors each has. */
  readonly sets = input.required<readonly FactorSetView[]>();
  /** The sets picked at the start come first, the big research set last. */
  protected readonly shownSets = computed(() => {
    const place = (s: FactorSetView) =>
      DEFAULT_SETS.includes(s.name) ? 0 : RESEARCH_SETS.includes(s.name) ? 2 : 1;
    return [...this.sets()].sort((a, b) => place(a) - place(b));
  });
  readonly universes = input<readonly UniverseView[]>([]);
  readonly universesReady = input(false);
  readonly watchlists = input<readonly WatchlistView[]>([]);
  readonly busy = input(false);
  readonly submitted = output<FactorBenchRequest>();

  protected readonly horizons = HORIZONS;
  protected readonly example = '$close / Ref($close, 60) - 1';
  protected readonly canRun = computed(() => this.session.can('lab.run'));
  protected readonly basket = signal(defaultBasket());
  /** Five years that end the day before the days kept for the last test. */
  protected readonly form = linkedSignal<string | null, BenchForm>({
    source: () => this.lockbox.defaultStart(),
    computation: (lockboxStart, prev) => {
      const { start, end } = defaultFactorRunForm(null, undefined, lockboxStart);
      return { sets: DEFAULT_SETS, own: '', horizon: 21, ...prev?.value, start, end };
    },
  });
  protected readonly tried = signal(false);
  private readonly allErrors = computed(() =>
    benchErrors(this.form(), this.basket(), this.watchlists()),
  );
  protected readonly errors = computed(() => (this.tried() ? this.allErrors() : {}));

  /** The server cuts a window that reaches the kept days. Say so before it starts. */
  protected readonly endNote = computed(() => {
    const start = this.lockbox.start();
    return start && this.lockbox.reaches(this.form().end)
      ? t('It will stop before {date}. Later days are kept for the last test.', {
          date: formatDate(start),
        })
      : null;
  });
  protected readonly tries = computed(() => {
    const f = this.form();
    const picked = this.sets().filter((s) => f.sets.includes(s.name));
    return picked.reduce((n, s) => n + s.count, 0) + ownLines(f.own).length;
  });

  protected readonly name = setName;
  protected readonly ahead = aheadText;
  protected readonly count = (n: number) => formatNumber(n, { digits: 0 });

  protected patch(p: Partial<BenchForm>): void {
    this.form.update((f) => ({ ...f, ...p }));
  }

  protected toggle(set: string, on: boolean): void {
    const rest = this.form().sets.filter((s) => s !== set);
    this.patch({ sets: on ? [...rest, set] : rest });
  }

  submit(): void {
    if (!this.canRun() || this.busy()) return;
    this.tried.set(true);
    if (Object.keys(this.allErrors()).length) return;
    this.submitted.emit(buildBench(this.form(), this.basket(), this.watchlists()));
  }
}
