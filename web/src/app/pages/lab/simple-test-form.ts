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
  LabRunRequest,
  StrategyClassInfo,
  UniverseView,
  WatchlistView,
} from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PermissionNote } from '../../shared/ui/permission-note';
import {
  type LabRunForm,
  SUITES,
  type SuitePreset,
  buildLabRunRequest,
  defaultLabRunForm,
  groupStrategies,
  labRunErrors,
  withUnresolved,
} from './lab-requests';
import {
  type MemoryWindow,
  memoryWindow,
  readLabMemory,
  windowFromMemory,
  windowWords,
} from './lab-memory';
import { LockboxNote } from './lockbox-note';
import { LabLockboxState } from './lockbox-state.service';
import { SharedHistoryNote } from './shared-history-note';
import { StrategyPicker } from './strategy-picker';
import { WindowFields } from './window-fields';

/** The suite a first test runs: the everyday check, under a minute (ux-ease flow 4). */
export const SIMPLE_SUITE: SuitePreset = 'quick';

/** The fields the simple form owns; everything else keeps the lab-run defaults. */
export type SimpleTestForm = Pick<
  LabRunForm,
  'classPath' | 'tickers' | 'universeId' | 'start' | 'end'
> & { suite?: SuitePreset };

/**
 * The request a simple test sends: a lab run on daily bars with the named
 * suite (Quick unless the person ran another last) and every other setting
 * at its default. Nothing goes on trial.
 */
export function simpleTestRequest(f: SimpleTestForm, today?: Date, idea = ''): LabRunRequest {
  const form: LabRunForm = {
    ...defaultLabRunForm(today),
    ...f,
    interval: '1d',
    suite: f.suite ?? SIMPLE_SUITE,
    ensureData: !!f.universeId,
    // The ledger shows the catalog's idea when the trader wrote none.
    hypothesis: idea,
  };
  return buildLabRunRequest(form);
}

/** "Quick tests on the last 12 months, daily." */
export function defaultsSentence(suite: SuitePreset, window: MemoryWindow): string {
  const label = SUITES.find((s) => s.id === suite)?.label ?? 'Quick';
  return t('{suite} tests on {window}, daily.', { suite: t(label), window: windowWords(window) });
}

/** How long a suite usually takes, said only where it holds. */
export function timeEstimate(suite: string | null | undefined): string | null {
  if (suite === 'quick') return t('usually under a minute');
  if (suite === 'promotion') return t('usually a few minutes');
  return null;
}

/** The first yardstick in the catalog (Buy and hold), or '' when there is none. */
export function yardstick(classes: readonly StrategyClassInfo[]): string {
  const first = groupStrategies(classes)[0];
  return first?.label === 'Yardsticks' ? (first.classes[0]?.class_path ?? '') : '';
}

/** Field errors of a simple test, in the same words as the full form. */
export function simpleTestErrors(f: SimpleTestForm): Record<string, string> {
  const all = labRunErrors({ ...defaultLabRunForm(), ...f, suite: SIMPLE_SUITE });
  const out: Record<string, string> = {};
  for (const key of ['strategy', 'tickers', 'start', 'end'] as const) {
    const text = all[key];
    if (text) out[key] = text;
  }
  return out;
}

/**
 * "Test a strategy" with what a first test needs (ux-ease flow 4): the
 * strategy search inline at the top, the basket (typed tickers or a stored
 * universe, read point in time), one sentence stating the defaults, and
 * Test it. The suite and window are the person's last ones, kept in this
 * browser, else Quick tests on the two years before the lockbox
 * (REQ-LAB-DATA-12); every other field sits under the page's Advanced
 * disclosure.
 */
@Component({
  selector: 'app-simple-test-form',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    StrategyPicker,
    WindowFields,
    PermissionNote,
    LockboxNote,
    SharedHistoryNote,
    TranslatePipe,
  ],
  template: `
    <form class="lab-form" novalidate (submit)="$event.preventDefault(); submit()">
      <app-strategy-picker
        idPrefix="st"
        [inline]="true"
        [classes]="classes()"
        [value]="form().classPath"
        [error]="errors()['strategy'] ?? null"
        (valueChange)="patch({ classPath: $event })"
      />

      <fieldset class="group">
        <legend>{{ 'Test it on' | t }}</legend>
        <!-- The tickers and window go to the shared Lab history (REQ-LAB-ROLE-9). -->
        <app-shared-history-note />
        @if (universes().length) {
          <div class="kinds" role="radiogroup" [attr.aria-label]="'Test it on' | t">
            <label class="kind">
              <input
                type="radio"
                name="st-basket"
                value="tickers"
                [checked]="!universeId()"
                (change)="pickBasket('')"
              />
              {{ 'Tickers I type' | t }}
            </label>
            <label class="kind">
              <input
                type="radio"
                name="st-basket"
                value="universe"
                [checked]="!!universeId()"
                (change)="pickBasket(universes()[0].id)"
              />
              {{ 'A universe' | t }}
            </label>
          </div>
        }
        @if (universeId()) {
          <div class="field">
            <label for="st-universe">{{ 'Universe' | t }}</label>
            <select
              id="st-universe"
              class="input"
              aria-describedby="st-universe-hint"
              (change)="pickBasket($any($event.target).value)"
            >
              @for (u of universes(); track u.id) {
                <option [value]="u.id" [selected]="universeId() === u.id">
                  {{ u.name || u.id }}
                </option>
              }
            </select>
            <span class="hint" id="st-universe-hint">
              {{
                'Point in time: names that were members then, even ones that later left. Missing prices are fetched first.'
                  | t
              }}
            </span>
          </div>
        }
        <app-window-fields
          idPrefix="st"
          [value]="windowValue()"
          [errors]="errors()"
          [showTickers]="!universeId()"
          [showInterval]="false"
          [showWindow]="false"
          [tickersLabel]="'Tickers' | t"
          [tickersHint]="'Type a ticker or name, or paste a list. Or use Add a list or index.' | t"
          (patch)="patch($event)"
          (unresolved)="unresolved.set($event)"
        />
      </fieldset>

      <div class="form-actions">
        <div class="what-runs">
          <p class="defaults">{{ defaults() }}</p>
          <p class="hint">
            @if (estimate(); as e) {
              {{ capital(e) }}.
            }
            {{ 'Nothing trades and nothing goes on trial.' | t }}
          </p>
          @if (windowError(); as e) {
            <p class="error">{{ e }} {{ 'Change the dates under Advanced.' | t }}</p>
          }
          @if (lockbox.reaches(form().end)) {
            <app-lockbox-note
              idPrefix="st"
              [end]="form().end"
              [reason]="lockboxReason()"
              (fix)="patch({ end: $event })"
              (reasonChange)="lockboxReason.set($event)"
            />
          }
        </div>
        @if (canRun()) {
          <button
            type="submit"
            class="btn btn-primary"
            [disabled]="busy()"
            [attr.aria-busy]="busy()"
          >
            {{ busy() ? ('Starting…' | t) : ('Test it' | t) }}
          </button>
        } @else {
          <app-permission-note permission="lab.run" instead />
        }
      </div>
    </form>
  `,
  styleUrl: './lab-form.scss',
  styles: `
    .what-runs {
      flex: 1 1 14rem;
      display: grid;
      gap: var(--space-1);
      margin: 0;
    }
    .defaults {
      margin: 0;
      font-size: var(--text-md);
      font-weight: var(--weight-medium);
      color: var(--ink);
    }
    .what-runs .hint,
    .what-runs .error {
      margin: 0;
    }
    .kinds {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-1) var(--space-4);
    }
    .kind {
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
      min-height: var(--touch-min);
      font-size: var(--text-md);
      cursor: pointer;
    }
  `,
})
export class SimpleTestFormView {
  readonly classes = input.required<readonly StrategyClassInfo[]>();
  readonly universes = input<readonly UniverseView[]>([]);
  /** The viewer's lists: the ticker field offers them under Add from, My lists. */
  readonly watchlists = input<readonly WatchlistView[]>([]);
  /** Tickers to start from (a watchlist opened in the lab, or a strategy's own). */
  readonly tickers = input<string | null>(null);
  /** A stored universe to start from (`?universe=`). */
  readonly universe = input<string | null>(null);
  /** A strategy to start from ("Test again in Lab"). */
  readonly classPath = input<string | null>(null);
  readonly busy = input(false);
  readonly submitted = output<LabRunRequest>();

  private readonly session = inject(SessionService);
  protected readonly lockbox = inject(LabLockboxState);
  protected readonly canRun = computed(() => this.session.can('lab.run'));
  /** An admin's reason to open the lockbox (REQ-LAB-DATA-12). */
  protected readonly lockboxReason = signal('');

  /** The window and suite to run on: the person's last ones, else the defaults. */
  private readonly memory = readLabMemory();
  protected readonly suite = signal<SuitePreset>(this.memory.suite ?? SIMPLE_SUITE);

  protected readonly form = linkedSignal<
    {
      tickers: string | null;
      universe: string | null;
      classPath: string | null;
      lockboxStart: string | null;
    },
    SimpleTestForm
  >({
    source: () => ({
      tickers: this.tickers(),
      universe: this.universe(),
      classPath: this.classPath(),
      lockboxStart: this.lockbox.defaultStart(),
    }),
    computation: ({ tickers, universe, classPath, lockboxStart }, prev) => {
      const same = prev?.source;
      if (
        prev &&
        same?.tickers === tickers &&
        same.universe === universe &&
        same.classPath === classPath
      )
        // Only the lockbox moved (the server answered): move the window, keep what was typed.
        return { ...prev.value, ...windowFromMemory(this.memory, undefined, lockboxStart) };
      const m = this.memory;
      const has = (path: string | null | undefined) =>
        !!path && this.classes().some((c) => c.class_path === path);
      // A link (a watchlist, a universe or a strategy) wins over what was kept.
      const linked = tickers !== null || universe !== null || classPath !== null;
      const pick = has(classPath)
        ? classPath!
        : !linked && has(m.classPath)
          ? m.classPath!
          : yardstick(this.classes()); // With nothing asked for, Buy and hold (F57).
      return {
        classPath: pick,
        tickers: tickers ?? (linked ? '' : (m.tickers ?? '')),
        universeId: universe ?? (linked ? '' : (m.universeId ?? '')),
        ...windowFromMemory(m, undefined, lockboxStart),
      };
    },
  });
  /** A kept universe that is gone reads as typed tickers. */
  protected readonly universeId = computed(() => {
    const id = this.form().universeId;
    if (!id) return '';
    const list = this.universes();
    return list.length && !list.some((u) => u.id === id) ? '' : id;
  });
  private readonly window = computed(() => memoryWindow(this.form().start, this.form().end));
  protected readonly defaults = computed(() => defaultsSentence(this.suite(), this.window()));
  protected readonly estimate = computed(() => timeEstimate(this.suite()));
  protected readonly windowValue = computed(() => ({ ...this.form(), interval: '1d' }));
  protected readonly tried = signal(false);
  /** Typed codes the ticker field could not match; they hold the submit. */
  protected readonly unresolved = signal<string[]>([]);
  private readonly allErrors = computed<Record<string, string>>(() => {
    const f = { ...this.form(), universeId: this.universeId() };
    const e = simpleTestErrors(f);
    return f.universeId ? e : withUnresolved(e, this.unresolved());
  });
  protected readonly errors = computed<Record<string, string>>(() =>
    this.tried() ? this.allErrors() : {},
  );
  /** The window has no fields here, so its error is said under the defaults. */
  protected readonly windowError = computed(
    () => this.errors()['start'] ?? this.errors()['end'] ?? null,
  );

  protected capital(text: string): string {
    return text.charAt(0).toUpperCase() + text.slice(1);
  }

  protected patch(p: Partial<SimpleTestForm>): void {
    this.form.update((f) => ({ ...f, ...p }));
  }

  /** Typed tickers ('') or a stored universe, read point in time. */
  protected pickBasket(universeId: string): void {
    this.form.update((f) => ({ ...f, universeId }));
  }

  protected submit(): void {
    if (!this.canRun()) return;
    this.tried.set(true);
    if (Object.keys(this.allErrors()).length) return;
    const end = this.form().end;
    if (this.lockbox.blocks(end, this.lockboxReason())) {
      document.getElementById('st-lockbox-fix')?.focus();
      return;
    }
    const idea = this.classes().find((c) => c.class_path === this.form().classPath)?.description;
    const body = simpleTestRequest(
      { ...this.form(), universeId: this.universeId(), suite: this.suite() },
      undefined,
      idea ?? '',
    );
    const reason = this.lockbox.reason(end, this.lockboxReason());
    this.submitted.emit(reason ? { ...body, open_lockbox_reason: reason } : body);
  }
}
