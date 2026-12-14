import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  input,
  output,
  resource,
  signal,
} from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { NonNullableFormBuilder, ReactiveFormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';

import { IngestService } from '../../api/ingest.service';
import type { IngestResultView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { type JobHandle, JobsService } from '../../core/jobs/jobs.service';
import { ToastService } from '../../core/notify/toast.service';
import { JobProgress, JobResult } from '../../shared/ui/job-progress';
import { PermissionNote } from '../../shared/ui/permission-note';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import { sourceLabel, updateOutcome } from './data-labels';
import {
  EMPTY_INGEST_FORM,
  INGEST_KINDS,
  type IngestFormValue,
  type IngestSource,
  buildIngestRequest,
  describeIngest,
  failingField,
  ingestProblems,
  parseTickers,
} from './ingest-request';
import { FormFocusService } from '../../core/forms/form-focus.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

const FALLBACK_SOURCES: readonly IngestSource[] = ['eodhd'];

/**
 * "Update data": a form, a confirm step, then the job's live progress in
 * <app-job-progress> (Cancel while queued, or while running: it then stops
 * after the ticker in flight is stored). The form keeps what was typed, so
 * a failed update can be tried again as it was. Needs `operations.run` (admins);
 * others see the button off with the reason. A failed result read after the
 * job succeeds shows an inline error with Try again.
 */
@Component({
  selector: 'app-ingest-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TranslatePipe,
    ReactiveFormsModule,
    RouterLink,
    JobProgress,
    PermissionNote,
    TickerInput,
  ],
  styleUrl: './ingest-panel.scss',
  template: `
    <section class="page-section" aria-labelledby="ingest-title">
      <div class="section-head">
        <h2 id="ingest-title">{{ 'Update data' | t }}</h2>
      </div>
      <form class="section-body form-grid form-grid-2" [formGroup]="form" (ngSubmit)="run()">
        @if (allowed()) {
          <div class="field">
            <label for="ingest-source">{{ 'Source' | t }}</label>
            <select id="ingest-source" class="input" formControlName="source">
              @for (s of sourceOptions(); track s.id) {
                <option [value]="s.id">
                  {{ sourceName(s.id) }}{{ s.default ? ' ' + ('(default)' | t) : ''
                  }}{{ s.configured ? '' : ' ' + ('(not configured)' | t) }}
                </option>
              }
            </select>
            @if (sourceNote(); as note) {
              <span class="hint">{{ note }}</span>
            }
          </div>
        }
        <div class="field">
          <label for="ingest-kind">{{ 'What' | t }}</label>
          <select id="ingest-kind" class="input" formControlName="kind">
            @for (k of kinds; track k.value) {
              <option [value]="k.value">{{ k.label | t }}</option>
            }
          </select>
        </div>
        <app-ticker-input
          class="wide"
          [label]="'Tickers' | t"
          idPrefix="ingest-tickers"
          [hint]="'Type to search, paste a list, or add a whole list or index.' | t"
          [tickers]="tickers()"
          (tickersChange)="setTickers($event)"
          (unresolvedChange)="unresolved.set($event)"
        />
        <!-- The universes behind "Add a list or index" live under Strategies (F63). -->
        <p class="wide basket-note">
          {{ 'Save a set of tickers to reuse it in' | t }}
          <a class="text-link" routerLink="/universes">{{ 'Universes' | t }}</a>.
        </p>
        @if (kind() === 'prices') {
          <div class="field">
            <label for="ingest-exchange">{{ 'Or a whole exchange' | t }}</label>
            <input
              id="ingest-exchange"
              class="input"
              formControlName="exchange"
              [placeholder]="'e.g. US' | t"
              autocapitalize="characters"
              spellcheck="false"
            />
          </div>
        }
        @if (kind() === 'intraday') {
          <div class="field">
            <label for="ingest-interval">{{ 'Interval' | t }}</label>
            <select id="ingest-interval" class="input" formControlName="interval">
              <option value="">{{ 'Choose…' | t }}</option>
              @for (code of intradayIntervals(); track code) {
                <option [value]="code">{{ code }}</option>
              }
            </select>
          </div>
        }
        <div class="field">
          <label for="ingest-since">{{ 'Since' | t }}</label>
          <input id="ingest-since" class="input num" type="date" formControlName="since" />
        </div>
        <div class="field">
          <label for="ingest-until">{{ 'Until' | t }}</label>
          <input id="ingest-until" class="input num" type="date" formControlName="until" />
        </div>

        @if (problems().length) {
          <ul class="callout problems wide" data-tone="loss" role="alert">
            @for (p of problems(); track p) {
              <li>{{ p }}</li>
            }
          </ul>
        }

        <div class="actions wide">
          <button
            type="submit"
            class="btn btn-primary"
            [disabled]="busy() || !allowed()"
            [attr.aria-busy]="busy()"
          >
            {{ busy() ? ('Updating…' | t) : ('Update data' | t) }}
          </button>
          <app-permission-note permission="operations.run" />
        </div>
      </form>

      @if (job(); as j) {
        <app-job-progress [label]="'Data update' | t" [handle]="j" [result]="resultRead">
          @if (canCancel(j)) {
            <button
              jobActions
              type="button"
              class="btn btn-ghost"
              [disabled]="cancelling()"
              (click)="cancel(j)"
            >
              {{ cancelling() ? ('Cancelling…' | t) : ('Cancel' | t) }}
            </button>
          }
          @if (resultRead.value(); as r) {
            <p class="job-result">{{ outcome(r) }}</p>
          }
        </app-job-progress>
      }
    </section>
  `,
})
export class IngestPanel {
  private readonly ingestApi = inject(IngestService);
  private readonly jobs = inject(JobsService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly formFocus = inject(FormFocusService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly session = inject(SessionService);
  /** POST /api/ingest/runs needs operations.run. */
  protected readonly allowed = computed(() => this.session.can('operations.run'));

  readonly intervals = input<readonly { code: string; is_intraday: boolean }[]>([]);
  /** Emits after a data update ends, so the page can refresh coverage and history. */
  readonly finished = output<void>();

  protected readonly kinds = INGEST_KINDS;
  protected readonly form = inject(NonNullableFormBuilder).group({ ...EMPTY_INGEST_FORM });
  protected readonly kind = toSignal(this.form.controls.kind.valueChanges, {
    initialValue: this.form.controls.kind.value,
  });
  /** The ticker field's value; the form keeps it as the comma list the request reads. */
  private readonly tickersText = toSignal(this.form.controls.tickers.valueChanges, {
    initialValue: this.form.controls.tickers.value,
  });
  protected readonly tickers = computed(() => parseTickers(this.tickersText()));
  /** Typed codes that matched no instrument: the update waits until they are fixed. */
  protected readonly unresolved = signal<string[]>([]);
  private readonly source = toSignal(this.form.controls.source.valueChanges, {
    initialValue: this.form.controls.source.value,
  });

  protected readonly sources = resource({ loader: () => this.ingestApi.sources() });
  protected readonly sourceOptions = computed(() =>
    this.sources.hasValue() && this.sources.value().length
      ? this.sources.value()
      : FALLBACK_SOURCES.map((id) => ({ id, configured: true, default: true, detail: null })),
  );
  protected readonly sourceNote = computed(() => {
    const s = this.sourceOptions().find((o) => o.id === this.source());
    if (!s) return null;
    if (!s.configured) {
      return s.detail
        ? t('Not configured on the server: {detail}.', { detail: s.detail })
        : t('Not configured on the server.');
    }
    return s.detail ?? null;
  });
  protected readonly intradayIntervals = computed(() => {
    const codes = this.intervals()
      .filter((i) => i.is_intraday)
      .map((i) => i.code);
    return codes.length ? codes : ['1m', '5m', '15m', '30m', '1h'];
  });

  protected readonly problems = signal<string[]>([]);
  protected readonly starting = signal(false);
  protected readonly job = signal<JobHandle | null>(null);
  /** The update's result; a failed read offers Try again. */
  protected readonly resultRead = new JobResult<IngestResultView>();
  protected readonly cancelling = signal(false);
  protected readonly busy = computed(() => {
    const j = this.job();
    return this.starting() || (!!j && !j.done());
  });
  protected readonly outcome = updateOutcome;
  protected readonly sourceName = sourceLabel;

  constructor() {
    // Start on the source the server is set to use, until someone picks another.
    effect(() => {
      const preferred = this.sourceOptions().find((s) => s.default);
      const control = this.form.controls.source;
      if (preferred && !control.dirty) control.setValue(preferred.id);
    });
  }

  protected setTickers(tickers: string[]): void {
    this.form.controls.tickers.setValue(tickers.join(', '));
    this.form.controls.tickers.markAsDirty();
  }

  /** Validate, confirm, start the job and follow it to the end. */
  async run(): Promise<void> {
    const value: IngestFormValue = this.form.getRawValue();
    const unknown = this.unresolved();
    const problems = [
      ...(unknown.length
        ? [
            unknown.length === 1
              ? t('No instrument matches {tickers}. Fix the spelling or remove it.', {
                  tickers: unknown.join(', '),
                })
              : t('No instrument matches {tickers}. Fix the spelling or remove them.', {
                  tickers: unknown.join(', '),
                }),
          ]
        : []),
      ...ingestProblems(value),
    ];
    this.problems.set(problems);
    if (problems.length)
      this.formFocus.fail(unknown.length ? 'ingest-tickers-input' : failingField(value));
    if (problems.length || this.busy() || !this.allowed()) return;

    const request = buildIngestRequest(value);
    const found = INGEST_KINDS.find((k) => k.value === request.kind)?.label;
    const kindLabel = found ? t(found) : request.kind;
    const reason = await this.confirm.confirmWithReason({
      title: t('Update {what}?', { what: kindLabel.toLowerCase() }),
      message: describeIngest(request),
      confirmLabel: t('Update data'),
      reason: { hint: t('Kept in the audit log.') },
    });
    if (reason === null) return;

    this.starting.set(true);
    this.resultRead.reset();
    try {
      const started = await this.ingestApi.start({ ...request, reason });
      const handle = this.jobs.track(started.id, this.destroyRef);
      this.job.set(handle);
      this.starting.set(false);
      const last = await handle.finished;
      if (last?.status === 'succeeded') {
        const result = await this.resultRead.load(() => this.ingestApi.result(started.id));
        if (result) this.toasts.success(updateOutcome(result), t('Data update finished'));
      } else if (last?.status === 'cancelled') {
        this.toasts.info(t('Cancelled the data update.'));
      }
      // A failure shows once, in the job line.
      this.finished.emit();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.starting.set(false);
    }
  }

  /** Queued, or running and not yet asked to stop (REQ-DATA-ING-8). */
  protected canCancel(j: JobHandle): boolean {
    const status = j.status();
    if (status === 'queued') return true;
    return status === 'running' && j.cancellable?.() === true && !j.cancelRequested?.();
  }

  /** Cancel an update, after asking. */
  protected async cancel(j: JobHandle): Promise<void> {
    const ok = await this.confirm.confirm({
      title: t('Cancel this data update?'),
      message:
        j.status() === 'running'
          ? t('It stops once the ticker it is fetching is stored. Tickers already stored stay.')
          : t('It has not started yet and will not run.'),
      confirmLabel: t('Cancel update'),
      cancelLabel: t('Keep running'),
      tone: 'danger',
    });
    if (!ok) return;
    this.cancelling.set(true);
    try {
      // The job then ends as cancelled, and run() says so.
      await this.ingestApi.cancel(j.jobId);
    } catch {
      // Toasted by the error interceptor.
    } finally {
      this.cancelling.set(false);
    }
  }
}
