import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';

import { JobsApiService } from '../../api/jobs-api.service';
import { LabService } from '../../api/lab.service';
import type { SweepRequest, SweepResultView } from '../../api/models';
import { SystemService } from '../../api/system.service';
import { UniversesService } from '../../api/universes.service';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { JobsService } from '../../core/jobs/jobs.service';
import { ToastService } from '../../core/notify/toast.service';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { FirstView } from '../../shared/first-view';
import { SweepResult } from '../../shared/lab-results/sweep-result';
import { BusyButton } from '../../shared/ui/busy-button';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { JobProgress } from '../../shared/ui/job-progress';
import { PageHeader } from '../../shared/ui/page-header';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { JobFollower } from './job-follower';
import { strategyTitle } from './lab-requests';
import { LabNav } from './lab-nav';
import { LabLockboxState } from './lockbox-state.service';
import { SweepFormView } from './sweep-form';
import { PermissionNote } from '../../shared/ui/permission-note';

/**
 * Sweep: every catalogued strategy (or a few) through the lab on one
 * basket, then the verdicts side by side, best first.
 */
@Component({
  selector: 'app-sweeps-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    FirstView,
    PermissionNote,
    GuardedSection,
    TranslatePipe,
    PageHeader,
    LabNav,
    SweepFormView,
    SweepResult,
    JobProgress,
    ErrorState,
    LoadingState,
    EmptyState,
  ],
  template: `
    <app-page-header
      [title]="'Lab' | t"
      [description]="
        'Run every strategy through the lab on one basket and compare the verdicts.' | t
      "
    />
    <app-lab-nav />

    <app-first-view
      #first
      [label]="'Loading strategies' | t"
      [reads]="[classes, intervals, universes]"
    >
      <div class="lab-layout">
        <section *appSection class="panel" aria-labelledby="sweep-form-title">
          <div class="panel-head">
            <h2 id="sweep-form-title">{{ 'New sweep' | t }}</h2>
          </div>
          <div class="panel-body">
            <p class="lead">
              {{
                'Tests many strategies on the same data with the robustness tests you pick, and ranks them. Nothing goes on trial, and every setting tried is counted.'
                  | t
              }}
            </p>
            @if (classes.error(); as err) {
              <app-error-state
                [title]="'Could not load the strategies' | t"
                [error]="err"
                (retry)="classes.reload()"
              />
            } @else if (!classes.hasValue()) {
              <app-loading-state [label]="'Loading strategies' | t" [rows]="4" />
            } @else {
              <app-sweep-form
                [classes]="classes.value()"
                [intervals]="intervalList()"
                [universes]="universeList()"
                [busy]="starting()"
                (submitted)="start($event)"
              />
            }
          </div>
        </section>

        <section *appSection class="panel result-panel" aria-labelledby="sweep-result-title">
          <div class="panel-head">
            <h2 id="sweep-result-title">{{ 'Result' | t }}</h2>
          </div>
          <div class="panel-body result-body">
            @if (run.handle(); as h) {
              @if (!h.done() || h.status() !== 'succeeded') {
                <app-job-progress [label]="'Sweep' | t" [handle]="h" />
              }
              @if (!h.done() && canRun()) {
                <button
                  type="button"
                  class="btn btn-danger"
                  [appBusy]="cancelling()"
                  (click)="cancel()"
                >
                  {{ cancelling() ? ('Cancelling…' | t) : ('Cancel sweep' | t) }}
                </button>
              }
              <app-permission-note permission="lab.run" [action]="cancelAction" />
              @if (run.error(); as err) {
                <app-error-state
                  [title]="'Could not load the sweep result' | t"
                  [error]="err"
                  (retry)="run.retry()"
                />
              } @else if (run.loading()) {
                <app-loading-state [label]="'Loading the sweep result' | t" [rows]="6" />
              } @else if (run.result(); as r) {
                <app-sweep-result [result]="r" [titles]="titles()" />
              }
            } @else {
              <app-empty-state
                [title]="'No sweep running' | t"
                [message]="
                  'Start a sweep and its progress shows here. Finished sweeps can be opened from the list of recent jobs on the Test a strategy screen.'
                    | t
                "
              />
            }
          </div>
        </section>
      </div>
    </app-first-view>
  `,
  styleUrls: ['./lab.page.scss'],
  styles: `
    .result-body {
      display: grid;
      gap: var(--space-4);
      justify-items: stretch;
    }
    .result-body > .btn {
      justify-self: start;
    }
  `,
})
export class SweepsPage {
  private readonly lab = inject(LabService);
  private readonly system = inject(SystemService);
  private readonly universesApi = inject(UniversesService);
  private readonly jobsApi = inject(JobsApiService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly session = inject(SessionService);
  private readonly lockbox = inject(LabLockboxState);

  protected readonly cancelAction = msg('Cancel sweep');
  protected readonly canRun = computed(() => this.session.can('lab.run'));
  protected readonly classes = resource({ loader: () => this.system.strategyClasses() });
  /** Strategy id to its plain name, for the result rows. */
  protected readonly titles = computed(
    () =>
      new Map(
        (this.classes.hasValue() ? this.classes.value() : []).map((c) => [
          c.name,
          strategyTitle(c),
        ]),
      ),
  );
  protected readonly intervals = resource({ loader: () => this.system.intervals() });
  protected readonly universes = resource({ loader: () => this.universesApi.list() });
  protected readonly intervalList = computed(() =>
    this.intervals.hasValue() ? this.intervals.value() : [],
  );
  protected readonly universeList = computed(() =>
    this.universes.hasValue() ? this.universes.value() : [],
  );

  protected readonly starting = signal(false);
  protected readonly cancelling = signal(false);
  protected readonly run = new JobFollower<SweepResultView>(
    inject(JobsService),
    inject(DestroyRef),
    (id) => this.lab.sweepResult(id),
    true,
  );

  async start(request: SweepRequest): Promise<void> {
    const count = request.strategies?.length;
    const universe = this.universeList().find((u) => u.id === request.universe_id);
    const n = request.universe?.length ?? 0;
    const basket = request.universe_id
      ? t('the {id} universe', { id: universe?.name || request.universe_id })
      : n === 1
        ? t('1 ticker')
        : t('{n} tickers', { n });
    const what = count
      ? count === 1
        ? t('1 strategy')
        : t('{n} strategies', { n: count })
      : t('Every strategy');
    const ok = await this.confirm.confirm({
      title: t('Start a sweep?'),
      message:
        t('{what} on {basket}, {start} to {end}, with the {suite} suite.', {
          what,
          basket,
          start: request.start,
          end: request.end,
          suite: request.preset ?? '',
        }) +
        ' ' +
        t('It can take a while and runs in the background.'),
      confirmLabel: t('Start sweep'),
    });
    if (!ok) return;
    this.starting.set(true);
    let jobId: string;
    try {
      jobId = (await this.lockbox.send(request.end, () => this.lab.startSweep(request, true))).id;
    } catch {
      return; // shown already: a lockbox refusal by the window, anything else as a toast
    } finally {
      this.starting.set(false);
    }
    this.toasts.success(t('Started a sweep.'));
    await this.run.follow(jobId);
  }

  protected async cancel(): Promise<void> {
    const id = this.run.jobId();
    if (!id) return;
    const ok = await this.confirm.confirm({
      title: t('Cancel this sweep?'),
      message:
        this.run.handle()?.status() === 'running'
          ? t('Runs that finished keep their results. The rest are marked as cancelled.')
          : t('It has not started yet and will not run.'),
      confirmLabel: t('Cancel sweep'),
      cancelLabel: t('Keep it'),
      tone: 'danger',
    });
    if (!ok) return;
    this.cancelling.set(true);
    try {
      await this.jobsApi.cancel(id);
      this.toasts.success(t('Cancelled the sweep.'));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.cancelling.set(false);
    }
  }
}
