import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  inject,
  input,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';

import { LabService } from '../../../api/lab.service';
import type { FactorView, LabRunView, UniverseView, WatchlistView } from '../../../api/models';
import { SystemService } from '../../../api/system.service';
import { SessionService } from '../../../core/auth/session.service';
import { ConfirmService } from '../../../core/confirm/confirm.service';
import { JobsService } from '../../../core/jobs/jobs.service';
import { ToastService } from '../../../core/notify/toast.service';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { LabRunResultView } from '../../../shared/lab-results/lab-run-result';
import { JobProgress } from '../../../shared/ui/job-progress';
import { PermissionNote } from '../../../shared/ui/permission-note';
import { ErrorState, LoadingState } from '../../../shared/ui/states';
import { JobFollower } from '../job-follower';
import { LockboxNote } from '../lockbox-note';
import { SharedHistoryNote } from '../shared-history-note';
import { LabLockboxState } from '../lockbox-state.service';
import { BasketPicker } from './basket-picker';
import {
  FACTOR_STRATEGY_CLASS,
  type FactorRunForm,
  type FactorSuite,
  basketText,
  buildFactorRunRequest,
  defaultFactorRunForm,
  factorRunErrors,
  type Basket,
} from './factor-requests';

const SUITES: readonly { id: FactorSuite; label: string }[] = [
  { id: 'quick', label: msg('Quick: unseen data and each sub-period') },
  { id: 'standard', label: msg('Standard: adds noisy prices, walk-forward and higher costs') },
  { id: 'promotion', label: msg('Full: every test the approval check asks for, slow') },
];

/**
 * Tests a factor as a strategy: the `factor` strategy holds the top slice
 * of the names by the factor, rebalanced on month ends. The factor stays
 * fixed while the lab tunes the slice and runs a survival suite. Nothing
 * starts paper trading from here.
 */
@Component({
  selector: 'app-factor-lab-run',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BasketPicker,
    JobProgress,
    LabRunResultView,
    PermissionNote,
    ErrorState,
    LoadingState,
    LockboxNote,
    SharedHistoryNote,
    TranslatePipe,
  ],
  template: `
    @let f = form();
    <form class="form" novalidate (submit)="$event.preventDefault(); start()">
      @if (!sharedBasket()) {
        <app-basket-picker
          idPrefix="fr"
          [basket]="f.basket"
          [universes]="universes()"
          [watchlists]="watchlists()"
          [error]="errors()['basket']"
          (basketChange)="patch({ basket: $event })"
        />
      } @else if (errors()['basket']; as e) {
        <p class="error" role="alert">{{ e }}</p>
      }
      <div class="grid">
        <div class="field">
          <label for="fr-start">{{ 'From' | t }}</label>
          <input
            id="fr-start"
            class="input"
            type="date"
            [value]="f.start"
            [attr.aria-invalid]="!!errors()['start']"
            (input)="patch({ start: $any($event.target).value })"
          />
          @if (errors()['start']; as e) {
            <span class="error">{{ e }}</span>
          }
        </div>
        <div class="field">
          <label for="fr-end">{{ 'To' | t }}</label>
          <input
            id="fr-end"
            class="input"
            type="date"
            [value]="f.end"
            [attr.aria-invalid]="!!errors()['end']"
            (input)="patch({ end: $any($event.target).value })"
          />
          @if (errors()['end']; as e) {
            <span class="error">{{ e }}</span>
          }
        </div>
        <div class="field">
          <label for="fr-suite">{{ 'Robustness tests' | t }}</label>
          <select
            id="fr-suite"
            class="input"
            (change)="patch({ suite: $any($event.target).value })"
          >
            @for (s of suites; track s.id) {
              <option [value]="s.id" [selected]="f.suite === s.id">{{ s.label | t }}</option>
            }
          </select>
        </div>
        <div class="field">
          <label for="fr-budget">{{ 'Settings to try' | t }}</label>
          <input
            id="fr-budget"
            class="input num"
            type="number"
            inputmode="numeric"
            min="1"
            max="1000"
            step="1"
            aria-describedby="fr-budget-hint"
            [value]="f.budget ?? ''"
            [attr.aria-invalid]="!!errors()['budget']"
            (input)="setBudget($any($event.target).value)"
          />
          @if (errors()['budget']; as e) {
            <span class="error" id="fr-budget-hint">{{ e }}</span>
          } @else {
            <span class="hint" id="fr-budget-hint">
              {{ 'Slices of names to try. Every one counts against the factor strategy.' | t }}
            </span>
          }
        </div>
      </div>
      @if (lockbox.reaches(f.end)) {
        <app-lockbox-note
          idPrefix="fr"
          [end]="f.end"
          [reason]="lockboxReason()"
          (fix)="patch({ end: $event })"
          (reasonChange)="lockboxReason.set($event)"
        />
      }
      <app-shared-history-note />
      <div class="field">
        <label for="fr-hypothesis">{{ 'Why it should work' | t }}</label>
        <textarea
          id="fr-hypothesis"
          class="input"
          rows="3"
          aria-describedby="fr-hypothesis-hint"
          [value]="f.hypothesis"
          [attr.aria-invalid]="!!errors()['hypothesis']"
          (input)="patch({ hypothesis: $any($event.target).value })"
        ></textarea>
        @if (errors()['hypothesis']; as e) {
          <span class="error" id="fr-hypothesis-hint">{{ e }}</span>
        } @else {
          <span class="hint" id="fr-hypothesis-hint">{{ hypothesisHint() }}</span>
        }
      </div>
      <div class="actions">
        <button
          class="btn btn-primary"
          type="submit"
          [disabled]="starting() || !canRun() || !factor()"
        >
          {{ starting() ? ('Starting' | t) : ('Start lab run' | t) }}
        </button>
        @if (!canRun()) {
          <app-permission-note permission="lab.run" />
        }
      </div>
    </form>

    @if (run.handle(); as h) {
      @if (!h.done() || h.status() !== 'succeeded') {
        <app-job-progress [label]="'Lab run' | t" [handle]="h" />
      }
      @if (run.error(); as err) {
        <app-error-state
          [title]="'Could not load the lab run result' | t"
          [error]="err"
          (retry)="run.retry()"
        />
      } @else if (run.loading()) {
        <app-loading-state [label]="'Loading the lab run result' | t" [rows]="6" />
      } @else if (run.result(); as r) {
        <app-lab-run-result [result]="r" />
      }
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: grid;
      gap: var(--space-4);
      min-width: 0;
    }
    .form {
      display: grid;
      gap: var(--space-4);
    }
    /* Dates and settings in one row from desktop, so the form stays short. */
    .grid {
      display: grid;
      gap: var(--space-3) var(--space-4);
      align-items: start;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      @include bp.from-desktop {
        grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) minmax(0, 2fr) minmax(0, 1fr);
      }
      > .field {
        min-width: 0;
        align-content: start;
      }
      /* Phones: the two dates share a row, the longer settings take their own. */
      > .field:nth-child(n + 3) {
        grid-column: 1 / -1;
        @include bp.from-tablet {
          grid-column: auto;
        }
      }
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-3);
    }
  `,
})
export class FactorLabRun {
  private readonly lab = inject(LabService);
  private readonly system = inject(SystemService);
  private readonly session = inject(SessionService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  protected readonly lockbox = inject(LabLockboxState);

  /** A library id or a checked formula. */
  readonly factor = input.required<string>();
  /** The library factor, when it is one: its hypothesis starts the form. */
  readonly info = input<FactorView | null>(null);
  readonly universes = input<readonly UniverseView[]>([]);
  readonly watchlists = input<readonly WatchlistView[]>([]);
  /** The page's one basket picker; when set, this section shows none of its own. */
  readonly sharedBasket = input<Basket | null>(null);

  protected readonly suites = SUITES;
  protected readonly canRun = computed(() => this.session.can('lab.run'));
  /** Five years that end the day before the server's lockbox (REQ-LAB-DATA-12). */
  protected readonly form = linkedSignal<
    { info: FactorView | null; lockboxStart: string | null },
    FactorRunForm
  >({
    source: () => ({ info: this.info(), lockboxStart: this.lockbox.defaultStart() }),
    computation: ({ info, lockboxStart }, prev) => {
      const fresh = defaultFactorRunForm(info, undefined, lockboxStart);
      // Only the lockbox moved (the server answered): move the window, keep what was typed.
      return prev && prev.source.info === info
        ? { ...prev.value, start: fresh.start, end: fresh.end }
        : fresh;
    },
  });
  /** An admin's reason to open the lockbox. */
  protected readonly lockboxReason = signal('');
  protected readonly tried = signal(false);
  protected readonly starting = signal(false);
  /** The form with the shared basket laid over it. */
  private readonly current = computed(() => {
    const b = this.sharedBasket();
    return b ? { ...this.form(), basket: b } : this.form();
  });
  private readonly allErrors = computed(() => {
    const e = factorRunErrors(this.current(), this.watchlists());
    if (this.lockbox.blocks(this.current().end, this.lockboxReason()))
      e['lockbox'] = t('End the window before the lockbox.');
    return e;
  });
  protected readonly errors = computed(() => (this.tried() ? this.allErrors() : {}));
  protected readonly hypothesisHint = computed(() =>
    this.info()
      ? t('The factor’s own reason, recorded with the run. Edit it to say what you expect.')
      : t('A formula has no reason of its own. Write one before you test it.'),
  );

  /** The `factor` strategy's class, from the catalog when it loads. */
  private readonly classes = resource({ loader: () => this.system.strategyClasses() });
  private readonly classPath = computed(() => {
    const list = this.classes.hasValue() ? this.classes.value() : [];
    return list.find((c) => c.name === 'factor')?.class_path ?? FACTOR_STRATEGY_CLASS;
  });

  protected readonly run = new JobFollower<LabRunView>(
    inject(JobsService),
    inject(DestroyRef),
    (id) => this.lab.labRunResult(id),
  );

  protected patch(p: Partial<FactorRunForm>): void {
    this.form.update((f) => ({ ...f, ...p }));
  }

  protected setBudget(raw: string): void {
    const n = raw.trim() === '' ? null : Number(raw);
    this.patch({ budget: n === null || Number.isNaN(n) ? null : n });
  }

  async start(): Promise<void> {
    if (!this.canRun()) return;
    this.tried.set(true);
    const errors = Object.keys(this.allErrors());
    if (errors.includes('lockbox')) document.getElementById('fr-lockbox-fix')?.focus();
    if (errors.length) return;
    const f = this.current();
    const where = basketText(f.basket, this.watchlists());
    const ok = await this.confirm.confirm({
      title: t('Test {name} as a strategy?', { name: this.shortName() }),
      message: t(
        'It holds the top slice of {basket} by this factor, rebalanced each month end, {start} to {end}. Every setting tried is kept in the Lab history. It runs in the background.',
        { basket: where, start: f.start, end: f.end },
      ),
      confirmLabel: t('Start lab run'),
    });
    if (!ok) return;
    const request = buildFactorRunRequest(this.factor(), this.classPath(), f, this.watchlists());
    const reason = this.lockbox.reason(f.end, this.lockboxReason());
    const body = reason ? { ...request, open_lockbox_reason: reason } : request;
    this.starting.set(true);
    let jobId: string;
    try {
      jobId = (await this.lockbox.send(f.end, () => this.lab.startLabRun(body, true))).id;
    } catch {
      return; // shown already: a lockbox refusal by the window, anything else as a toast
    } finally {
      this.starting.set(false);
    }
    this.toasts.success(t('Started the lab run of {name}.', { name: this.shortName() }));
    await this.run.follow(jobId);
  }

  private shortName(): string {
    const f = this.factor();
    return f.length > 40 ? t('this formula') : f;
  }
}
