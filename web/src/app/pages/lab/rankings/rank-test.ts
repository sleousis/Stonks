import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  inject,
  input,
  linkedSignal,
  signal,
} from '@angular/core';

import type { RankTestView, WatchlistView } from '../../../api/models';
import { RankingsService } from '../../../api/rankings.service';
import { SessionService } from '../../../core/auth/session.service';
import { t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { JobsService } from '../../../core/jobs/jobs.service';
import { ToastService } from '../../../core/notify/toast.service';
import { BusyButton } from '../../../shared/ui/busy-button';
import { JobProgress } from '../../../shared/ui/job-progress';
import { PermissionNote } from '../../../shared/ui/permission-note';
import { ErrorState, LoadingState } from '../../../shared/ui/states';
import { type Basket, basketText, defaultFactorRunForm } from '../factors/factor-requests';
import { JobFollower } from '../job-follower';
import { LabLockboxState } from '../lockbox-state.service';
import { type RankTestForm, buildRankTest, rankTestErrors } from './rank-test-requests';
import { RankTestResultView } from './rank-test-result';

/**
 * Splits the names into groups by score, trades each group as its own book
 * after costs and compares them (REQ-LEAD-RANK-7). Every run is counted.
 */
@Component({
  selector: 'app-rank-test',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    ErrorState,
    JobProgress,
    LoadingState,
    PermissionNote,
    RankTestResultView,
    TranslatePipe,
  ],
  template: `
    @let f = form();
    <form class="form" novalidate (submit)="$event.preventDefault(); start()">
      <div class="grid">
        <div class="field">
          <label for="rt-start">{{ 'From' | t }}</label>
          <input
            id="rt-start"
            class="input"
            type="date"
            [value]="f.start"
            [attr.aria-invalid]="!!errors()['start']"
            [attr.aria-describedby]="errors()['start'] ? 'rt-start-error' : null"
            (input)="patch({ start: $any($event.target).value })"
          />
          @if (errors()['start']; as e) {
            <span class="error" id="rt-start-error">{{ e }}</span>
          }
        </div>
        <div class="field">
          <label for="rt-end">{{ 'To' | t }}</label>
          <input
            id="rt-end"
            class="input"
            type="date"
            [value]="f.end"
            [attr.aria-invalid]="!!errors()['end']"
            [attr.aria-describedby]="errors()['end'] ? 'rt-end-error' : null"
            (input)="patch({ end: $any($event.target).value })"
          />
          @if (errors()['end']; as e) {
            <span class="error" id="rt-end-error">{{ e }}</span>
          }
        </div>
        <div class="field">
          <label for="rt-buckets">{{ 'Groups' | t }}</label>
          <select
            id="rt-buckets"
            class="input"
            (change)="patch({ buckets: $any(+$any($event.target).value) })"
          >
            @for (n of sizes; track n) {
              <option [value]="n" [selected]="f.buckets === n">
                {{ n }}
              </option>
            }
          </select>
        </div>
        <div class="field">
          <label for="rt-every">{{ 'Trade again' | t }}</label>
          <select
            id="rt-every"
            class="input"
            (change)="patch({ every: +$any($event.target).value })"
          >
            <option value="5" [selected]="f.every === 5">{{ 'Every week' | t }}</option>
            <option value="21" [selected]="f.every === 21">{{ 'Every month' | t }}</option>
            <option value="63" [selected]="f.every === 63">{{ 'Every 3 months' | t }}</option>
          </select>
        </div>
      </div>
      @if (errors()['basket']; as e) {
        <p class="error" role="alert">{{ e }}</p>
      }
      <div class="actions">
        @if (canRun()) {
          <button class="btn" type="submit" [appBusy]="starting()">
            {{ starting() ? ('Starting' | t) : ('Test the ranking' | t) }}
          </button>
        } @else {
          <app-permission-note permission="lab.run" instead />
        }
      </div>
    </form>

    @if (run.handle(); as h) {
      @if (!h.done() || h.status() !== 'succeeded') {
        <app-job-progress [label]="'Rank test' | t" [handle]="h" />
      }
      @if (run.error(); as err) {
        <app-error-state
          [title]="'Could not load the rank test' | t"
          [error]="err"
          (retry)="run.retry()"
        />
      } @else if (run.loading()) {
        <app-loading-state [label]="'Loading the rank test' | t" [rows]="6" />
      } @else if (run.result(); as r) {
        <app-rank-test-result [result]="r" />
      }
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host,
    .form {
      display: grid;
      gap: var(--space-4);
      min-width: 0;
    }
    .grid {
      display: grid;
      gap: var(--space-3) var(--space-4);
      align-items: start;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      @include bp.from-desktop {
        grid-template-columns: repeat(4, minmax(0, 1fr));
      }
      > .field {
        min-width: 0;
        align-content: start;
      }
    }
    .error {
      margin: 0;
    }
  `,
})
export class RankTest {
  private readonly rankings = inject(RankingsService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);
  private readonly lockbox = inject(LabLockboxState);

  /** The version to test: `rks_...@3`. */
  readonly ref = input.required<string>();
  readonly basket = input.required<Basket>();
  readonly watchlists = input<readonly WatchlistView[]>([]);

  protected readonly sizes = [5, 10, 20] as const;
  protected readonly canRun = computed(() => this.session.can('lab.run'));
  /** Five years that end the day before the days kept for the last test. */
  protected readonly form = linkedSignal<string | null, RankTestForm>({
    source: () => this.lockbox.defaultStart(),
    computation: (lockboxStart, prev) => {
      const { start, end } = defaultFactorRunForm(null, undefined, lockboxStart);
      return { buckets: 5, every: 21, ...prev?.value, start, end };
    },
  });
  protected readonly tried = signal(false);
  protected readonly starting = signal(false);
  private readonly allErrors = computed(() =>
    rankTestErrors(this.form(), this.basket(), this.watchlists()),
  );
  protected readonly errors = computed(() => (this.tried() ? this.allErrors() : {}));

  protected readonly run = new JobFollower<RankTestView>(
    inject(JobsService),
    inject(DestroyRef),
    (id) => this.rankings.rankTestResult(id),
  );

  protected patch(p: Partial<RankTestForm>): void {
    this.form.update((f) => ({ ...f, ...p }));
  }

  async start(): Promise<void> {
    if (!this.canRun()) return;
    this.tried.set(true);
    if (Object.keys(this.allErrors()).length) return;
    this.starting.set(true);
    let jobId: string;
    try {
      const body = buildRankTest(this.ref(), this.form(), this.basket(), this.watchlists());
      jobId = (await this.rankings.startRankTest(body)).id;
    } catch {
      return; // toasted by the error interceptor
    } finally {
      this.starting.set(false);
    }
    this.toasts.success(
      t('Started the rank test on {basket}.', {
        basket: basketText(this.basket(), this.watchlists()),
      }),
    );
    await this.run.follow(jobId);
  }
}
