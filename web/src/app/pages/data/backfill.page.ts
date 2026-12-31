import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';

import { IngestService } from '../../api/ingest.service';
import type { BackfillPhaseView, BackfillStatusView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatAgo, formatNumber } from '../../core/format/format';
import { UpdatedAgo, autoRefresh } from '../../shared/auto-refresh';
import { DataTable, type TableColumn } from '../../shared/ui/data-table/data-table';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PageHeader } from '../../shared/ui/page-header';
import { PermissionNote } from '../../shared/ui/permission-note';
import { loadedAt } from '../../shared/ui/data-table/keep-latest';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { BackfillFailed } from './backfill-failed';
import {
  BACKFILL_STATE_PILL,
  BACKFILL_STATE_WORDS,
  backfillSentence,
  budgetLine,
  canResume,
  etaLine,
  pausedByDisk,
  phaseEta,
  phaseEtaDays,
  phaseIsFree,
  phaseLeft,
  phaseProgress,
  phaseZeroNote,
  shortPhaseTitle,
  vendorLine,
} from './backfill-state';
import { DataTabs } from './data-tabs';
import type { JobStatus } from '../../api/models';
import type { JobProgressDoc } from '../../core/jobs/progress';
import { LiveProgress } from '../../shared/ui/live-progress';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/** Read again this often: a running backfill moves every few seconds. */
const REFRESH_MS = 15_000;
/** While the server sends live progress for a running backfill, read this often. */
const LIVE_MS = 3_000;

/**
 * System > Data > Backfill: the full vendor backfill that runs inside the
 * app (docs/backfill.md). Its state with Pause or Resume for admins, the
 * calls today against the daily budget, and each phase's parts done,
 * failed, to retry and left. Phones first: the state and its one button
 * lead, the phases fold into cards.
 */
@Component({
  selector: 'app-backfill-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    GuardedSection,
    TranslatePipe,
    PageHeader,
    UpdatedAgo,
    DataTabs,
    DataTable,
    StatusPill,
    PermissionNote,
    ErrorState,
    RefreshNote,
    LoadingState,
    LiveProgress,
    BackfillFailed,
  ],
  template: `
    <app-page-header [title]="'Backfill' | t" [description]="standfirst()">
      <app-updated-ago [at]="auto.updatedAt()" />
    </app-page-header>
    <app-data-tabs />

    @if (shown(); as v) {
      @if (status.error()) {
        <app-refresh-note [at]="readAt()" (retry)="status.reload()" />
      }
      <section *appSection class="state" aria-labelledby="state-title">
        <h2 id="state-title" class="visually-hidden">{{ 'State' | t }}</h2>
        <div class="state-line">
          <app-status-pill [status]="pill[v.state]" [label]="words[v.state]" />
          @if (startedLine(); as when) {
            <span class="muted when">{{ when }}</span>
          }
        </div>
        @if (v.state === 'failed' || v.state === 'stopped' || lowDisk(v)) {
          <p class="callout" [attr.data-tone]="v.state === 'failed' ? 'loss' : 'warn'">
            {{ sentence() }}
          </p>
        }
        @if (canRun()) {
          @if (v.state === 'running' || v.state === 'pausing') {
            <button
              type="button"
              class="btn"
              [disabled]="busy() || v.state === 'pausing'"
              [attr.aria-busy]="busy()"
              (click)="pause()"
            >
              {{ v.state === 'pausing' ? ('Pausing…' | t) : ('Pause' | t) }}
            </button>
          } @else if (resumable(v)) {
            <button
              type="button"
              class="btn btn-primary"
              [disabled]="busy()"
              [attr.aria-busy]="busy()"
              (click)="resume()"
            >
              {{ 'Resume' | t }}
            </button>
          }
        }
        <app-permission-note permission="operations.run" />
      </section>

      @if (liveProgress(); as p) {
        <section *appSection class="page-section live-section" aria-labelledby="live-title">
          <div class="section-head">
            <h2 id="live-title">{{ 'Progress' | t }}</h2>
          </div>
          <app-live-progress
            [label]="'Backfill' | t"
            [progress]="p"
            [status]="liveStatus()"
            headless
          />
        </section>
      }

      @if (v.state === 'off') {
        <section *appSection class="page-section off" aria-labelledby="off-title">
          <div class="section-head">
            <h2 id="off-title">{{ 'Turn it on' | t }}</h2>
          </div>
          <p>
            {{
              'This server runs the backfill outside the app. To run it here, the person who runs the server turns on the in-app backfill in its settings file and restarts the app. Until then it runs on the server by hand, while the app is stopped.'
                | t
            }}
          </p>
        </section>
      } @else {
        <section *appSection class="page-section budget" aria-labelledby="budget-title">
          <div class="section-head">
            <h2 id="budget-title">{{ 'Calls today' | t }}</h2>
          </div>
          <p class="budget-line num-text">{{ budget() }}</p>
          <div
            class="meter"
            role="meter"
            [attr.aria-label]="'Calls today against the daily budget' | t"
            aria-valuemin="0"
            [attr.aria-valuenow]="v.today.calls"
            [attr.aria-valuemax]="v.daily_budget"
            [attr.aria-valuetext]="budget()"
          >
            <span class="fill" [style.inline-size.%]="usedPct()"></span>
          </div>
          <dl class="facts">
            @if (vendor(); as vend) {
              <div>
                <dt>{{ "The vendor's own count" | t }}</dt>
                <dd class="num">{{ vend }}</dd>
              </div>
            }
            <div>
              <dt>{{ 'Calls in this run' | t }}</dt>
              <dd class="num">{{ num(v.calls ?? 0) }}</dd>
            </div>
            @if (eta(); as e) {
              <div>
                <dt>{{ 'Time left' | t }}</dt>
                <dd>{{ e }}</dd>
              </div>
            }
          </dl>
          <p class="muted note">{{ 'The daily count starts again at midnight UTC.' | t }}</p>
        </section>
      }

      @if (v.note; as n) {
        <p class="muted note refreshing" role="status">
          {{ n }}
          @if (v.summary_age_seconds !== null && v.summary_age_seconds !== undefined) {
            {{ '({n} s old)' | t: { n: num(v.summary_age_seconds) } }}
          }
        </p>
      }

      <section *appSection class="page-section section-flush phases" aria-labelledby="phases-title">
        <div class="section-head">
          <h2 id="phases-title">
            {{ 'Phases' | t }}
            <span class="count num">{{ v.phases.length }}</span>
          </h2>
        </div>
        <app-data-table
          urlKey="phases"
          [caption]="'Each phase of the backfill: parts done, failed, to retry and left' | t"
          [rows]="v.phases"
          [columns]="columns()"
          [rowKey]="phaseKey"
          [pageSize]="0"
          [initialSort]="null"
          [zeroNote]="zeroNote()"
          [hoist]="counted()"
          density="compact"
          [empty]="{
            title: ('No phases to run' | t),
            message: ('This server lists no backfill phases for its data plan.' | t),
          }"
        />
      </section>
      @if (canRun() && anyFailed()) {
        <app-backfill-failed [phases]="v.phases" (retried)="status.reload()" />
      }
    } @else if (status.error(); as err) {
      <app-error-state
        [title]="'Could not load the backfill' | t"
        [error]="err"
        (retry)="status.reload()"
      />
    } @else {
      <app-loading-state [label]="'Loading the backfill' | t" [rows]="4" />
    }
  `,
  styles: `
    @use 'breakpoints' as bp;

    :host {
      display: block;
      min-width: 0;
    }
    /* The state leads: the pill, when it started, then the one button. On
       phones the button takes the full width, under the thumb. */
    .state {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-3) var(--space-4);
      padding: 0 0 var(--space-4);
      border-bottom: 1px solid var(--rule);
    }
    .state-line {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-3);
      margin-right: auto;
    }
    .when {
      font-size: var(--text-sm);
    }
    .state .callout {
      flex: 1 1 100%;
      margin: 0;
    }
    .state .btn {
      min-width: 8rem;
    }
    @include bp.phone {
      .state .btn {
        flex: 1 1 100%;
        min-height: var(--touch-min);
      }
    }
    .page-section {
      margin-top: var(--section-gap);
    }
    .budget-line {
      margin: var(--space-4) 0 var(--space-2);
      font-size: var(--text-lead);
      font-weight: var(--weight-semibold);
    }
    /* Calls against the budget: a flat track, the used share in ink. */
    .meter {
      position: relative;
      block-size: 8px;
      max-inline-size: 40rem;
      border-radius: var(--radius-xs);
      background: var(--sunk);
      overflow: hidden;
    }
    .fill {
      position: absolute;
      inset-block: 0;
      inset-inline-start: 0;
      background: var(--ink);
      transition: inline-size var(--dur-slow, 400ms) var(--ease-out);
    }
    .facts {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(10rem, 1fr));
      gap: var(--space-3) var(--space-5);
      max-inline-size: 40rem;
      margin: var(--space-4) 0 0;
    }
    .facts div {
      display: grid;
      gap: 2px;
    }
    dt {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    dd {
      margin: 0;
    }
    .note {
      margin: var(--space-3) 0 0;
      font-size: var(--text-xs);
    }
    .off p {
      max-width: 65ch;
      padding-top: var(--space-3);
    }
  `,
})
export class BackfillPage {
  private readonly api = inject(IngestService);
  private readonly session = inject(SessionService);
  private readonly confirm = inject(ConfirmService);

  protected readonly status = resource({ loader: () => this.api.backfillStatus() });
  protected readonly auto = autoRefresh(() => [this.status], { everyMs: REFRESH_MS });
  /** Faster reads while a running backfill reports its live progress. */
  protected readonly live = autoRefresh(
    () => (this.liveProgress() && this.liveStatus() === 'running' ? [this.status] : []),
    { everyMs: LIVE_MS },
  );

  protected readonly busy = signal(false);

  /** The newest view: the last read, or what Pause or Resume answered since. */
  protected readonly shown = linkedSignal<
    BackfillStatusView | undefined,
    BackfillStatusView | null
  >({
    source: () => (this.status.hasValue() ? this.status.value() : undefined),
    // a failed read keeps what is on screen (REQ-DATA-SURF-12)
    computation: (now, prev) => now ?? prev?.value ?? null,
  });
  protected readonly readAt = loadedAt(this.status);

  /** The backfill's own progress tree (`BackfillStatusView.progress`), when the server sends it. */
  protected readonly liveProgress = computed(
    () => (this.shown() as { progress?: JobProgressDoc | null } | null)?.progress ?? null,
  );
  /** The backfill state as a job status, for the live progress. */
  protected readonly liveStatus = computed<JobStatus | null>(() => {
    switch (this.shown()?.state) {
      case 'running':
      case 'pausing':
        return 'running';
      case 'finished':
        return 'succeeded';
      case 'failed':
        return 'failed';
      case 'paused':
      case 'stopped':
        return 'cancelled';
      default:
        return null;
    }
  });

  protected readonly canRun = computed(() => this.session.can('operations.run'));
  protected readonly words = BACKFILL_STATE_WORDS;
  protected readonly pill = BACKFILL_STATE_PILL;
  protected readonly lowDisk = pausedByDisk;
  protected readonly resumable = canResume;
  protected readonly anyFailed = computed(() =>
    (this.shown()?.phases ?? []).some((p) => p.failed > 0),
  );

  protected readonly sentence = computed(() => {
    const v = this.shown();
    return v ? backfillSentence(v) : '';
  });
  // Off: the "Turn it on" section says why, once; the standfirst stays general.
  protected readonly standfirst = computed(() =>
    this.shown()?.state === 'off'
      ? t('The full vendor backfill that runs inside the app.')
      : this.sentence() || t('The full vendor backfill that runs inside the app.'),
  );
  protected readonly startedLine = computed(() => {
    const v = this.shown();
    if (!v?.started_at) return null;
    if (v.state === 'running' || v.state === 'pausing')
      return t('Started {ago}', { ago: formatAgo(v.started_at) });
    return v.stopped_at ? t('Stopped {ago}', { ago: formatAgo(v.stopped_at) }) : null;
  });
  protected readonly budget = computed(() => {
    const v = this.shown();
    return v ? budgetLine(v) : '';
  });
  protected readonly usedPct = computed(() => {
    const v = this.shown();
    if (!v || v.daily_budget <= 0) return 0;
    return Math.min(100, (v.today.calls / v.daily_budget) * 100);
  });
  protected readonly vendor = computed(() => {
    const v = this.shown();
    return v ? vendorLine(v) : null;
  });
  protected readonly eta = computed(() => {
    const v = this.shown();
    return v ? etaLine(v) : null;
  });

  /**
   * How far each phase is and how long it has left lead; the raw counts
   * sit in the row's detail. When nothing is counted yet, the counts hide
   * and one line says why (`zeroNote`).
   */
  protected readonly columns = computed<TableColumn<BackfillPhaseView>[]>(() => {
    const budget = this.shown()?.daily_budget ?? 0;
    // Before any phase lists its parts there is nothing to count: the
    // phases and the note that says why (one zero count keeps it on).
    const cols: TableColumn<BackfillPhaseView>[] = [
      {
        key: 'title',
        label: msg('Phase'),
        value: (p) => shortPhaseTitle(p.title),
        mobile: 'title',
        priority: 1,
      },
      {
        key: 'progress',
        label: msg('Progress'),
        format: 'percent',
        digits: 0,
        value: (p) => phaseProgress(p),
        mobile: 'figure',
        priority: 1,
      },
      {
        key: 'remaining',
        label: msg('Left'),
        format: 'integer',
        display: phaseLeft,
        measure: true,
      },
      { key: 'failed', label: msg('Failed'), format: 'integer', measure: true },
      {
        key: 'eta',
        label: msg('Time left'),
        sub: msg('at the budget'),
        value: (p) => phaseEtaDays(p, budget),
        display: (p) => phaseEta(p, budget),
        align: 'end',
      },
      {
        key: 'source',
        label: msg('Cost'),
        value: (p) => (phaseIsFree(p.title) ? t('Free') : t('Vendor calls')),
        priority: 3,
        group: msg('Phase'),
      },
      {
        key: 'name',
        label: msg('Full name'),
        value: (p) => p.title,
        priority: 3,
        group: msg('Phase'),
      },
      {
        key: 'done',
        label: msg('Done'),
        format: 'integer',
        measure: true,
        priority: 3,
        group: msg('Parts'),
      },
      {
        key: 'retry',
        label: msg('To retry'),
        format: 'integer',
        measure: true,
        priority: 3,
        group: msg('Parts'),
      },
      {
        key: 'refresh_left',
        label: msg('To fetch again'),
        format: 'integer',
        measure: true,
        priority: 3,
        group: msg('Parts'),
      },
      {
        key: 'fetched_at',
        label: msg('Last fetched'),
        format: 'date',
        priority: 3,
        group: msg('Parts'),
      },
      {
        key: 'calls',
        label: msg('Calls'),
        format: 'integer',
        measure: true,
        priority: 3,
        group: msg('Calls and rows'),
      },
      {
        key: 'calls_left',
        label: msg('Calls left'),
        format: 'integer',
        priority: 3,
        group: msg('Calls and rows'),
      },
      {
        key: 'rows',
        label: msg('Rows stored'),
        format: 'integer',
        priority: 3,
        group: msg('Calls and rows'),
      },
    ];
    return this.counted()
      ? cols
      : cols.filter((c) => ['title', 'source', 'name', 'done'].includes(c.key));
  });
  /** Some phase has listed its parts, so the counts mean something. */
  protected readonly counted = computed(() => (this.shown()?.phases ?? []).some((p) => p.listed));
  protected readonly zeroNote = computed(() => {
    const v = this.shown();
    return v ? phaseZeroNote(v) : '';
  });
  protected readonly phaseKey = (p: BackfillPhaseView) => p.phase;

  protected num(n: number): string {
    return formatNumber(n, { digits: 0 });
  }

  protected async pause(): Promise<void> {
    const reason = await this.confirm.confirmWithReason({
      title: t('Pause the backfill?'),
      message: t('It stops once the batch in flight is stored, and stays paused over a restart.'),
      confirmLabel: t('Pause'),
    });
    if (reason !== null) await this.act(() => this.api.pauseBackfill(reason));
  }

  protected async resume(): Promise<void> {
    const reason = await this.confirm.confirmWithReason({
      title: t('Resume the backfill?'),
      message: t('It picks up where it stopped and spends vendor calls up to the daily budget.'),
      confirmLabel: t('Resume'),
    });
    if (reason !== null) await this.act(() => this.api.resumeBackfill(reason));
  }

  private async act(call: () => Promise<BackfillStatusView>): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    try {
      // The answer is the new status; the next timed read follows it.
      this.shown.set(await call());
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }
}
