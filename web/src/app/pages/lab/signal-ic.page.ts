import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';

import type { SignalIcRequest, SignalIcView } from '../../api/models';
import { SignalsService } from '../../api/signals.service';
import { SystemService } from '../../api/system.service';
import { JobsService } from '../../core/jobs/jobs.service';
import { ToastService } from '../../core/notify/toast.service';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { FirstView } from '../../shared/first-view';
import { SignalIcResult } from '../../shared/lab-results/signal-ic-result';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { JobProgress } from '../../shared/ui/job-progress';
import { PageHeader } from '../../shared/ui/page-header';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { JobFollower } from './job-follower';
import { LabNav } from './lab-nav';
import { SignalIcFormView } from './signal-ic-form';

/** The signal check: how well a strategy's scores ranked the moves that came next. */
@Component({
  selector: 'app-signal-ic-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    FirstView,
    GuardedSection,
    TranslatePipe,
    PageHeader,
    LabNav,
    SignalIcFormView,
    SignalIcResult,
    JobProgress,
    ErrorState,
    LoadingState,
    EmptyState,
  ],
  template: `
    <app-page-header [title]="'Lab' | t" [description]="description | t" />
    <app-lab-nav />

    <app-first-view #first [label]="'Loading strategies' | t" [reads]="[classes, intervals]">
      <div class="lab-layout">
        <section *appSection class="panel" aria-labelledby="ic-form-title">
          <div class="panel-head">
            <h2 id="ic-form-title">{{ 'Measure a signal' | t }}</h2>
          </div>
          <div class="panel-body">
            <p class="lead">
              {{
                "Checks whether a strategy's scores pick the tickers that go on to do best. It scores every ticker on each date, then compares that ranking with the moves that followed. Nothing trades and nothing goes on trial."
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
              <app-signal-ic-form
                [classes]="classes.value()"
                [intervals]="intervalList()"
                [busy]="starting()"
                (submitted)="start($event)"
              />
            }
          </div>
        </section>

        <section *appSection class="panel result-panel" aria-labelledby="ic-result-title">
          <div class="panel-head">
            <h2 id="ic-result-title">{{ 'Result' | t }}</h2>
          </div>
          <div class="panel-body result-body">
            @if (run.handle(); as h) {
              @if (!h.done() || h.status() !== 'succeeded') {
                <app-job-progress [label]="'Signal check' | t" [handle]="h" />
              }
              @if (run.error(); as err) {
                <app-error-state
                  [title]="'Could not load the signal result' | t"
                  [error]="err"
                  (retry)="run.retry()"
                />
              } @else if (run.loading()) {
                <app-loading-state [label]="'Loading the signal result' | t" [rows]="5" />
              } @else if (run.result(); as r) {
                <app-signal-ic-result [result]="r" />
              }
            } @else {
              <app-empty-state
                [title]="'Nothing measured yet' | t"
                [message]="
                  'Pick a strategy and at least 10 tickers, then measure. How well it ranked them shows here.'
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
    }
  `,
})
export class SignalIcPage {
  protected readonly description = msg(
    "Check whether a strategy's scores pick the tickers that go on to do best.",
  );
  private readonly signals = inject(SignalsService);
  private readonly system = inject(SystemService);
  private readonly toasts = inject(ToastService);

  protected readonly classes = resource({ loader: () => this.system.strategyClasses() });
  protected readonly intervals = resource({ loader: () => this.system.intervals() });
  protected readonly intervalList = computed(() =>
    this.intervals.hasValue() ? this.intervals.value() : [],
  );

  protected readonly starting = signal(false);
  protected readonly run = new JobFollower<SignalIcView>(
    inject(JobsService),
    inject(DestroyRef),
    (id) => this.signals.signalIcResult(id),
  );

  /** A read-only check: it starts at once, no confirmation. */
  async start(request: SignalIcRequest): Promise<void> {
    const name = request.strategy.class_path?.split(':').at(-1) ?? t('the strategy');
    this.starting.set(true);
    let jobId: string;
    try {
      jobId = (await this.signals.startSignalIc(request)).id;
    } catch {
      return; // toasted by the error interceptor
    } finally {
      this.starting.set(false);
    }
    this.toasts.success(t('Started measuring the signal of {name}.', { name }));
    await this.run.follow(jobId);
  }
}
