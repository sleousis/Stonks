import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  inject,
  input,
  linkedSignal,
  output,
  resource,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { LabService } from '../../../api/lab.service';
import type { FactorView, LabRunView, UniverseView, WatchlistView } from '../../../api/models';
import { SystemService } from '../../../api/system.service';
import { SessionService } from '../../../core/auth/session.service';
import { ConfirmService } from '../../../core/confirm/confirm.service';
import { JobsService } from '../../../core/jobs/jobs.service';
import { ToastService } from '../../../core/notify/toast.service';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { LabRunResultView, heldUp } from '../../../shared/lab-results/lab-run-result';
import { strategyDisplayName } from '../../../shared/strategy-names';
import { BusyButton } from '../../../shared/ui/busy-button';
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
 * fixed while the lab tunes the slice and runs a survival suite. A run that
 * holds up can go on trial from its result, and only when a person asks.
 */
@Component({
  selector: 'app-factor-lab-run',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    BasketPicker,
    JobProgress,
    LabRunResultView,
    PermissionNote,
    ErrorState,
    LoadingState,
    LockboxNote,
    RouterLink,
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
            [attr.aria-describedby]="errors()['start'] ? 'fr-start-error' : null"
            (input)="patch({ start: $any($event.target).value })"
          />
          @if (errors()['start']; as e) {
            <span class="error" id="fr-start-error">{{ e }}</span>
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
            [attr.aria-describedby]="errors()['end'] ? 'fr-end-error' : null"
            (input)="patch({ end: $any($event.target).value })"
          />
          @if (errors()['end']; as e) {
            <span class="error" id="fr-end-error">{{ e }}</span>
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
      <div class="field">
        <label for="fr-premortem">{{ 'What could go wrong' | t }}</label>
        <textarea
          id="fr-premortem"
          class="input"
          rows="2"
          maxlength="4000"
          [placeholder]="'How will it fail? e.g. stops working when volatility is low.' | t"
          aria-describedby="fr-premortem-hint"
          [value]="f.premortem"
          [attr.aria-invalid]="!!errors()['premortem']"
          (input)="patch({ premortem: $any($event.target).value })"
        ></textarea>
        @if (errors()['premortem']; as e) {
          <span class="error" id="fr-premortem-hint">{{ e }}</span>
        } @else {
          <span class="hint" id="fr-premortem-hint">{{
            'Write it before the run. A strategy without it cannot go on trial afterwards.' | t
          }}</span>
        }
      </div>
      <div class="actions">
        @if (canRun()) {
          <button
            class="btn btn-primary"
            type="submit"
            [disabled]="!factor()"
            [appBusy]="starting()"
          >
            {{ starting() ? ('Starting' | t) : ('Start lab run' | t) }}
          </button>
        } @else {
          <app-permission-note permission="lab.run" instead />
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
        <app-lab-run-result [result]="r">
          @if (next(); as n) {
            <div
              next-step
              class="next-step callout"
              role="region"
              [attr.aria-label]="'Next step' | t"
            >
              @switch (n.kind) {
                @case ('paper') {
                  <p>
                    <strong>{{ 'It passed and is on trial' | t }}</strong>
                    {{ 'as {name}.' | t: { name: displayName(n.strategyId) } }}
                    {{
                      'Stonks tests it on paper at every trading run. Follow it to trade it in your own paper portfolio or to get its signals.'
                        | t
                    }}
                  </p>
                  <div class="actions">
                    <a
                      class="btn btn-primary"
                      [routerLink]="['/strategies', n.strategyId]"
                      fragment="follow-title"
                      >{{ 'Follow on paper' | t }}</a
                    >
                    <a class="btn" [routerLink]="['/strategies', n.strategyId]">{{
                      'Open strategy' | t
                    }}</a>
                  </div>
                }
                @case ('register') {
                  <p>
                    {{
                      'Put it on trial as it is, with no new run. Stonks tests it on paper at every trading run and places no real orders.'
                        | t
                    }}
                    @if (name()) {
                      {{
                        'Other people on this Stonks can open the strategy and see its factors and weights.'
                          | t
                      }}
                    }
                  </p>
                  @if (canRun()) {
                    <div class="actions">
                      <button
                        type="button"
                        class="btn btn-primary"
                        [appBusy]="registering()"
                        (click)="putOnTrial()"
                      >
                        {{ 'Put it on trial' | t }}
                      </button>
                    </div>
                  } @else {
                    <app-permission-note permission="lab.run" instead />
                  }
                }
                @case ('passed') {
                  <p>
                    {{
                      'It held up. To put it on trial, fill in What could go wrong above and run it once more: the reasons must be written before the result.'
                        | t
                    }}
                  </p>
                }
                @case ('failed') {
                  <p>
                    {{
                      'Change the factors, names or window and test again. Loosening a test until it passes is how overfitting sneaks in.'
                        | t
                    }}
                  </p>
                }
              }
            </div>
          }
        </app-lab-run-result>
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
      /* A date needs its room: on the narrowest phones each takes its own row. */
      grid-template-columns: repeat(auto-fit, minmax(min(100%, 9.5rem), 1fr));
      @include bp.from-desktop {
        grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) minmax(0, 2fr) minmax(0, 1fr);
      }
      > .field {
        min-width: 0;
        align-content: start;
        .input {
          min-width: 0;
        }
      }
      /* Phones: the two dates share a row, the longer settings take their own. */
      > .field:nth-child(n + 3) {
        grid-column: 1 / -1;
        @include bp.from-tablet {
          grid-column: auto;
        }
      }
    }
    .next-step {
      display: grid;
      gap: var(--space-3);
      p {
        max-width: var(--measure);
        margin: 0;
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

  /** A library id, a checked formula or a ranking's version (`rks_...@3`). */
  readonly factor = input.required<string>();
  /** The ranking's name, when the factor is one. */
  readonly name = input('');
  /** The strategy went on trial. */
  readonly registered = output<string>();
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
      : this.name()
        ? t('Say why the names it puts first should earn more. It is kept with the run.')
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

  protected readonly displayName = strategyDisplayName;
  protected readonly registering = signal(false);
  /** What to do with a finished run: follow it, put it on trial, or change it. */
  protected readonly next = computed(() => {
    const r = this.run.result();
    if (!r) return null;
    if (r.registered_strategy_id)
      return { kind: 'paper', strategyId: r.registered_strategy_id } as const;
    if (!heldUp(r)) return { kind: 'failed' } as const;
    return { kind: r.fitted_sha256 ? 'register' : 'passed' } as const;
  });

  /** Puts the finished run's strategy on trial as it is (REQ-LAB-XAREA-7). */
  protected async putOnTrial(): Promise<void> {
    const jobId = this.run.jobId();
    if (!jobId || this.registering()) return;
    this.registering.set(true);
    try {
      const result = await this.lab.registerLabRun(jobId);
      if (this.run.jobId() !== jobId) return;
      this.run.result.set(result);
      if (result.registered_strategy_id) this.registered.emit(result.registered_strategy_id);
      this.toasts.success(t('It passed and is on trial'));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.registering.set(false);
    }
  }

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
    if (this.name()) return this.name();
    const f = this.factor();
    return f.length > 40 ? t('this formula') : f;
  }
}
