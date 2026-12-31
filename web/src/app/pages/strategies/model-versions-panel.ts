import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  output,
  resource,
  signal,
  viewChild,
} from '@angular/core';

import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import {
  type ModelVersionView,
  ModelVersionsService,
  type SwapReportView,
} from '../../api/model-versions.service';
import { SessionService } from '../../core/auth/session.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { MISSING, formatDateTime, formatPercent } from '../../core/format/format';
import { ToastService } from '../../core/notify/toast.service';
import {
  SWAP_OVERRIDE_MIN_REASON,
  calibrationRow,
  compareBooks,
  entryWords,
  madeFrom,
  newestFirst,
  swapCheckRow,
  trainWindow,
  versionLook,
} from '../../shared/model-versions';
import { Disclaimer } from '../../shared/ui/disclaimer';
import { strategyDisplayName } from '../../shared/strategy-names';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { RetrainJob } from '../../shared/ui/retrain-job';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusChangeDialog } from '../../shared/ui/status-change-dialog';
import { StatusPill } from '../../shared/ui/status-pill';

/** Why a reader may not step back, review or swap (the API says the same). */
export const MANAGERS_ONLY = msg('Only the person who made this strategy or an admin can do this.');

/**
 * The Versions tab of a strategy (roadmap 22.6, docs/model-lifecycle.md):
 * every fit of its model, the candidate's test book against the model in use
 * over the same days, the swap check, and Swap in or Reject. A swap
 * asks for a fresh code, then a reason. A failing check needs an override
 * with a reason of at least 20 characters. Its author and admins only.
 * An admin can roll back to the model the last swap took out of use, through
 * the same logged swap (REQ-STRAT-MODEL-19). Each fit shows the data and code
 * it was made from (REQ-STRAT-MODEL-16).
 */
@Component({
  selector: 'app-model-versions-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TranslatePipe,
    DataTable,
    TableCell,
    RetrainJob,
    StatusChangeDialog,
    StatusPill,
    EmptyState,
    ErrorState,
    LoadingState,
    Disclaimer,
  ],
  template: `
    <section class="panel" aria-labelledby="versions-title">
      <div class="panel-head">
        <h2 id="versions-title">{{ 'Model versions' | t }}</h2>
        @if (versions.hasValue()) {
          <span class="muted num">{{ versions.value().length }}</span>
        }
      </div>
      <p class="lead panel-body">
        {{
          'A strategy that learns from data refits its model every week. Each new fit runs on its own test book next to the model in use. It trades only after someone swaps it in.'
            | t
        }}
      </p>

      @if (versions.error(); as err) {
        <app-error-state
          [title]="'Could not load the model versions' | t"
          [error]="err"
          (retry)="versions.reload()"
        />
      } @else if (!versions.hasValue()) {
        <app-loading-state [label]="'Loading model versions' | t" [rows]="3" />
      } @else {
        @if (candidate(); as c) {
          <article class="candidate" aria-labelledby="candidate-title">
            <div class="candidate-head">
              <h3 id="candidate-title">{{ 'Candidate v{version}' | t: { version: c.version } }}</h3>
              <app-status-pill
                [status]="c.status"
                [label]="look(c.status).label"
                [tone]="look(c.status).tone"
                [form]="look(c.status).form"
              />
            </div>
            <p class="muted">
              {{
                'Trained on {window}. Fitted {when}.'
                  | t: { window: window(c), when: dateTime(c.created_at) }
              }}
            </p>

            @if (check.error(); as err) {
              <app-error-state
                [title]="'Could not load the swap check' | t"
                [error]="err"
                (retry)="check.reload()"
              />
            } @else if (!check.hasValue()) {
              <app-loading-state [label]="'Loading the swap check' | t" [rows]="2" />
            } @else {
              @let r = check.value();
              @let b = comparison()!;
              <div class="books" role="group" aria-labelledby="books-title">
                <h4 id="books-title">{{ 'Test book against the model in use' | t }}</h4>
                <app-disclaimer kind="paper" />
                @if (b.days === 0) {
                  <p class="muted">
                    {{ 'No test book days yet. Both get a value after the next trading run.' | t }}
                  </p>
                } @else {
                  <p class="muted">
                    {{
                      b.days === 1
                        ? ('Over the same day, from the same cash.' | t)
                        : ('Over the same {n} days, from the same cash.' | t: { n: b.days })
                    }}
                  </p>
                }
                <dl class="bars">
                  <div class="bar-row">
                    <dt>{{ 'Candidate v{version}' | t: { version: r.version } }}</dt>
                    <dd>
                      <span
                        class="bar cand"
                        [class.neg]="(b.candidate ?? 0) < 0"
                        [style.width.%]="b.candidateWidth"
                        aria-hidden="true"
                      ></span>
                      <span class="num">{{ pct(b.candidate, true) }}</span>
                    </dd>
                  </div>
                  <div class="bar-row">
                    <dt>{{ 'In use v{version}' | t: { version: r.live_version } }}</dt>
                    <dd>
                      <span
                        class="bar live"
                        [class.neg]="(b.live ?? 0) < 0"
                        [style.width.%]="b.liveWidth"
                        aria-hidden="true"
                      ></span>
                      <span class="num">{{ pct(b.live, true) }}</span>
                    </dd>
                  </div>
                </dl>
                <dl class="facts">
                  <div>
                    <dt>{{ 'Difference' | t }}</dt>
                    <dd class="num" [class.gain]="(b.gap ?? 0) > 0" [class.loss]="(b.gap ?? 0) < 0">
                      {{ pct(b.gap, true) }}
                    </dd>
                  </div>
                  <div>
                    <dt>{{ 'Candidate drawdown' | t }}</dt>
                    <dd class="num">{{ pct(b.drawdown) }}</dd>
                  </div>
                  <div>
                    <dt>{{ 'Days' | t }}</dt>
                    <dd class="num">{{ b.days }}</dd>
                  </div>
                </dl>
              </div>

              <div class="swap-check" [class.failed]="!r.passed">
                <p class="check-head">
                  <app-status-pill
                    [status]="r.passed ? 'pass' : 'fail'"
                    [label]="r.passed ? ('Swap check passed' | t) : ('Swap check failed' | t)"
                  />
                  <span class="muted">
                    {{
                      '{passed} of {total} checks passed.'
                        | t: { passed: passedCount(), total: r.checks.length }
                    }}
                  </span>
                </p>
                <ul class="checks" [attr.aria-label]="'Swap checks' | t">
                  @for (row of checkRows(); track row.name) {
                    <li [class.failed]="!row.passed">
                      <app-status-pill [status]="row.passed ? 'pass' : 'fail'" />
                      <span class="check-label">{{ row.label }}</span>
                      <span class="num check-value">{{ row.value }}</span>
                      <span class="num muted">{{ row.limit }}</span>
                      <span class="check-detail">{{ row.detail }}</span>
                    </li>
                  }
                </ul>
              </div>

              @if (calibrationRows().length) {
                <div class="calibration" aria-labelledby="calibration-title">
                  <h4 id="calibration-title">{{ 'Forecast calibration' | t }}</h4>
                  <p class="muted">
                    {{
                      "How well each model's win probabilities matched what happened. A lower Brier score is better. Skill above 0 beats always guessing the base rate."
                        | t
                    }}
                  </p>
                  <ul class="checks" [attr.aria-label]="'Forecast calibration' | t">
                    @for (row of calibrationRows(); track row.version) {
                      <li>
                        <app-status-pill
                          [status]="
                            row.beatsBaseRate === null
                              ? 'pending'
                              : row.beatsBaseRate
                                ? 'pass'
                                : 'fail'
                          "
                          [label]="'v' + row.version"
                        />
                        <span class="check-label">{{
                          '{n} resolved' | t: { n: row.resolved }
                        }}</span>
                        <span class="num-text check-value">{{
                          'Brier {value}' | t: { value: row.brier }
                        }}</span>
                        <span class="num-text muted">{{
                          'base rate {value}' | t: { value: row.baseRate }
                        }}</span>
                        <span class="check-detail">
                          {{
                            'Skill {skill}, calibration error {ece}'
                              | t: { skill: row.skill, ece: row.ece }
                          }}
                        </span>
                      </li>
                    }
                  </ul>
                </div>
              }

              <div class="actions">
                <button
                  type="button"
                  class="btn"
                  [disabled]="!canManage() || busy() !== null"
                  [attr.aria-busy]="busy() === 'reject'"
                  (click)="reject(c)"
                >
                  {{ busy() === 'reject' ? ('Working…' | t) : ('Reject' | t) }}
                </button>
                <button
                  type="button"
                  class="btn btn-primary"
                  [disabled]="!canManage() || busy() !== null"
                  [attr.aria-busy]="busy() === 'swap'"
                  (click)="swap(c, r)"
                >
                  {{
                    busy() === 'swap'
                      ? ('Working…' | t)
                      : r.passed
                        ? ('Swap in' | t)
                        : ('Override and swap in…' | t)
                  }}
                </button>
              </div>
              @if (!canManage()) {
                <p class="quiet">{{ managersOnly | t }}</p>
              }
            }
          </article>
        }

        @if (rollbackTo(); as back) {
          <div class="rollback" role="group" aria-labelledby="rollback-title">
            <div class="rollback-text">
              <h3 id="rollback-title">
                {{ 'Roll back to v{version}' | t: { version: back.version } }}
              </h3>
              <p class="muted">
                {{
                  'Model v{version} was in use before the last swap. Put it back if the new model is not working. Your reason goes into the version log.'
                    | t: { version: back.version }
                }}
              </p>
            </div>
            <button
              type="button"
              class="btn"
              [disabled]="busy() !== null"
              [attr.aria-busy]="busy() === 'rollback'"
              (click)="rollback(back)"
            >
              {{ busy() === 'rollback' ? ('Working…' | t) : ('Roll back…' | t) }}
            </button>
          </div>
        }

        @if (versions.value().length === 0) {
          <app-empty-state
            [title]="'No model versions' | t"
            [message]="'This strategy keeps no model of its own, so it never refits.' | t"
          />
        } @else {
          <app-data-table
            urlKey="versions"
            [caption]="versionsCaption | t"
            [rows]="versions.value()"
            [columns]="columns"
            [rowKey]="versionKey"
          >
            <ng-template appCell="version" [appCellOf]="versions.value()" let-v>
              <span class="num">v{{ v.version }}</span>
            </ng-template>
            <ng-template appCell="status" [appCellOf]="versions.value()" let-v>
              <app-status-pill
                [status]="v.status"
                [label]="look(v.status).label"
                [tone]="look(v.status).tone"
                [form]="look(v.status).form"
              />
            </ng-template>
          </app-data-table>
        }
      }

      <details class="retrain-box">
        <summary>{{ 'Retrain this strategy now' | t }}</summary>
        <p class="muted">
          {{
            'Fits the model on the latest data. The new fit waits here as a candidate. Nothing trades until a swap.'
              | t
          }}
        </p>
        <app-retrain-job [strategyId]="strategyId()" (finished)="reloadAll()" />
      </details>
    </section>

    <section class="panel" aria-labelledby="version-log-title">
      <div class="panel-head">
        <h2 id="version-log-title">{{ 'Version log' | t }}</h2>
      </div>
      @if (history.error(); as err) {
        <app-error-state
          [title]="'Could not load the version log' | t"
          [error]="err"
          (retry)="history.reload()"
        />
      } @else if (!history.hasValue()) {
        <app-loading-state [label]="'Loading the version log' | t" [rows]="3" />
      } @else if (log().length === 0) {
        <app-empty-state
          [title]="'Nothing logged yet' | t"
          [message]="'Every fit, swap and rejection is kept here with who did it and why.' | t"
        />
      } @else {
        <ol class="timeline" [attr.aria-label]="'Version log, newest first' | t">
          @for (e of log(); track e.id) {
            <li [class.override]="e.override">
              <p class="entry-head">
                <strong>v{{ e.version }}</strong>
                <span>{{ words(e) }}</span>
                <time class="num muted" [attr.datetime]="e.created_at">{{
                  dateTime(e.created_at)
                }}</time>
              </p>
              @if (e.reason) {
                <p class="reason">{{ e.reason }}</p>
              }
              <p class="entry-meta">
                <span>{{ 'By {actor}' | t: { actor: e.actor } }}</span>
                @if (e.check_passed !== null) {
                  <app-status-pill
                    [status]="e.check_passed ? 'pass' : 'fail'"
                    [label]="e.check_passed ? ('Check passed' | t) : ('Check failed' | t)"
                  />
                }
                @if (e.override) {
                  <app-status-pill status="warn" [label]="'Check overridden' | t" />
                }
              </p>
            </li>
          }
        </ol>
      }
    </section>

    <app-status-change-dialog />
  `,
  styles: `
    @use 'breakpoints' as bp;

    :host {
      display: grid;
      gap: var(--space-4);
      min-width: 0;
    }
    .lead,
    .muted {
      color: var(--ink-2);
    }
    .muted {
      font-size: var(--text-sm);
    }
    /* A candidate is an inset well in the panel, not a bordered card. */
    .candidate {
      display: grid;
      gap: var(--space-4);
      margin: 0 var(--space-4) var(--space-4);
      padding: var(--space-4);
      border-radius: var(--r-ctl);
      background: var(--sunk);
      min-width: 0;

      @include bp.phone {
        gap: var(--space-3);
        margin: 0 var(--space-3) var(--space-3);
        padding: var(--space-3);
      }
    }
    .candidate-head,
    .check-head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-3);
    }
    .candidate-head h3 {
      font-size: var(--text-section);
      font-weight: var(--weight-semibold);
    }
    .books h4,
    .calibration h4 {
      color: var(--ink-2);
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
    }
    .books {
      display: grid;
      gap: var(--space-2);
    }
    .bars {
      display: grid;
      gap: var(--space-2);
      margin: 0;
    }
    .bar-row {
      display: grid;
      grid-template-columns: 8rem minmax(0, 1fr);
      align-items: center;
      gap: var(--space-2);

      @include bp.phone {
        grid-template-columns: minmax(0, 1fr);
        gap: var(--space-1);
      }
    }
    .bar-row dd {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      margin: 0;
      min-width: 0;
    }
    .bar {
      display: block;
      height: 0.75rem;
      min-width: 2px;
      max-width: calc(100% - 5rem);
      border-radius: var(--r-tag);
      background: var(--accent);
    }
    .bar.live {
      background: var(--ink-2);
    }
    .bar.neg {
      background: var(--down);
    }
    .facts {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2) var(--space-5);
      margin: 0;
    }
    .facts dt {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .facts dd {
      margin: 0;
    }
    .gain {
      color: var(--up);
    }
    .loss {
      color: var(--down);
    }
    .swap-check,
    .calibration {
      display: grid;
      gap: var(--space-2);
    }
    .calibration h4,
    .calibration p {
      margin: 0;
    }
    .checks {
      display: grid;
      gap: var(--space-2);
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .checks li {
      display: grid;
      grid-template-columns: auto minmax(8rem, 1fr) auto auto;
      align-items: baseline;
      gap: var(--space-1) var(--space-3);
      min-width: 0;

      @include bp.phone {
        grid-template-columns: auto minmax(0, 1fr);
      }
    }
    .check-detail {
      grid-column: 2 / -1;
      color: var(--ink-2);
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      justify-content: flex-end;
      gap: var(--space-2);
      padding-top: var(--space-3);
      border-top: 1px solid var(--rule);
    }
    .actions .btn {
      @include bp.phone {
        flex: 1 1 100%;
        justify-content: center;
      }
    }
    .rollback {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-3);
      padding: var(--space-3) var(--space-4);
      border-top: 1px solid var(--rule);

      @include bp.phone {
        padding: var(--space-3);
      }
    }
    .rollback-text {
      display: grid;
      gap: var(--space-1);
      flex: 1 1 20rem;
      min-width: 0;
    }
    .rollback h3 {
      font-size: var(--text-body);
      font-weight: var(--weight-semibold);
    }
    .rollback p {
      margin: 0;
      max-width: 65ch;
    }
    .rollback .btn {
      @include bp.phone {
        flex: 1 1 100%;
        justify-content: center;
      }
    }
    .retrain-box {
      display: grid;
      gap: var(--space-2);
      padding: var(--space-3) var(--space-4) var(--space-4);
      border-top: 1px solid var(--rule);

      @include bp.phone {
        padding: var(--space-3);
      }
    }
    .retrain-box summary {
      display: flex;
      align-items: center;
      min-height: var(--touch-min);
      cursor: pointer;
      font-weight: var(--weight-medium);
    }
    .timeline {
      display: grid;
      gap: var(--space-3);
      margin: 0;
      padding: var(--space-3) var(--space-4) var(--space-4);
      list-style: none;
    }
    .timeline li {
      display: grid;
      gap: var(--space-1);
      padding-left: var(--space-3);
      border-left: 2px solid var(--rule);
      overflow-wrap: anywhere;
    }
    .timeline li.override {
      border-left-color: var(--warn);
    }
    .entry-head,
    .entry-meta {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-1) var(--space-3);
    }
    .entry-meta {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
  `,
})
export class ModelVersionsPanel {
  private readonly api = inject(ModelVersionsService);
  private readonly stepUp = inject(StepUpService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);
  private readonly dialog = viewChild.required(StatusChangeDialog);

  readonly strategyId = input.required<string>();
  /** A fit was added, swapped in or rejected. */
  readonly changed = output<void>();

  protected readonly versions = resource({
    params: () => ({ id: this.strategyId() }),
    loader: ({ params }) => this.api.list(params.id),
  });
  protected readonly history = resource({
    params: () => ({ id: this.strategyId() }),
    loader: ({ params }) => this.api.history(params.id),
  });
  protected readonly log = computed(() =>
    this.history.hasValue() ? newestFirst(this.history.value()) : [],
  );

  /** The newest candidate: a retrain replaces an older one, so there is at most one. */
  protected readonly candidate = computed<ModelVersionView | null>(() => {
    if (!this.versions.hasValue()) return null;
    const found = this.versions.value().filter((v) => v.status === 'candidate');
    return found.length ? found[found.length - 1] : null;
  });
  protected readonly check = resource({
    params: () => {
      const c = this.candidate();
      return c ? { id: c.strategy_id, version: c.version } : undefined;
    },
    loader: ({ params }) => this.api.check(params.id, params.version),
  });
  protected readonly comparison = computed(() =>
    this.check.hasValue() ? compareBooks(this.check.value()) : null,
  );
  protected readonly checkRows = computed(() =>
    this.check.hasValue() ? this.check.value().checks.map(swapCheckRow) : [],
  );
  protected readonly passedCount = computed(() => this.checkRows().filter((c) => c.passed).length);

  /** Live calibration of the live and candidate models (roadmap 23.9). */
  protected readonly calibration = resource({
    params: () => {
      const c = this.candidate();
      if (!c || !this.versions.hasValue()) return undefined;
      const live = this.versions.value().find((v) => v.status === 'live');
      const ids = live ? [live.version, c.version] : [c.version];
      return { id: c.strategy_id, versions: ids };
    },
    loader: ({ params }) =>
      Promise.all(params.versions.map((v) => this.api.calibration(params.id, v))),
  });
  protected readonly calibrationRows = computed(() => {
    if (!this.calibration.hasValue()) return [];
    const views = this.calibration.value();
    return views.some((c) => c.n_forecasts > 0) ? views.map(calibrationRow) : [];
  });

  /** The model an admin may put back: the one the last swap took out of use. */
  protected readonly rollbackTo = computed<ModelVersionView | null>(() => {
    if (!this.session.isAdmin() || !this.versions.hasValue()) return null;
    return this.versions.value().find((v) => v.can_roll_back) ?? null;
  });

  /** The reader is the strategy's author or an admin (`can_manage`). */
  readonly canManage = input(false);
  protected readonly managersOnly = MANAGERS_ONLY;
  protected readonly versionsCaption = msg("Every fit of this strategy's model, oldest first");
  protected readonly busy = signal<'swap' | 'reject' | 'rollback' | null>(null);

  protected readonly columns: readonly TableColumn<ModelVersionView>[] = [
    { key: 'version', label: msg('Version'), mobile: 'title', value: (v) => v.version },
    { key: 'status', label: msg('Status'), value: (v) => versionLook(v.status).label },
    { key: 'train', label: msg('Trained on'), value: (v) => trainWindow(v), sortable: false },
    { key: 'created_at', label: msg('Fitted'), format: 'date' },
    { key: 'created_by', label: msg('By') },
    {
      key: 'made_from',
      label: msg('Made from'),
      value: (v) => {
        const m = madeFrom(v);
        return t('Data {data}, code {code}', { data: m.data, code: m.code });
      },
      sortable: false,
      priority: 3,
      hoist: 'never',
    },
  ];
  protected readonly versionKey = (v: ModelVersionView) => `v${v.version}`;
  protected readonly look = versionLook;
  protected readonly window = trainWindow;
  protected readonly words = entryWords;
  protected readonly dateTime = formatDateTime;
  protected pct(v: number | null, signed = false): string {
    return formatPercent(v, { signed });
  }

  protected reloadAll(): void {
    this.versions.reload();
    this.history.reload();
    this.changed.emit();
  }

  protected async swap(c: ModelVersionView, report: SwapReportView): Promise<void> {
    if (this.busy() || !this.canManage()) return;
    const name = strategyDisplayName(c.strategy_id);
    const passed = report.passed;
    const body = await this.dialog().open({
      title: passed
        ? t('Swap in model v{version} of {name}?', { version: c.version, name })
        : t('Override the swap check for v{version}?', { version: c.version }),
      message: passed
        ? t('The next trading run trades the new model. The model in use is archived.')
        : t(
            'The swap check did not pass. The override and your reason go into the version log. The next trading run trades the new model.',
          ),
      confirmLabel: passed ? t('Swap in') : t('Override and swap in'),
      minReason: passed ? 1 : SWAP_OVERRIDE_MIN_REASON,
      override: !passed,
      reasonHint: t('Kept in the version log so others can see why.'),
      ticket: {
        kind: t('Model swap'),
        live: null,
        lines: [
          { label: t('Strategy'), value: name },
          { label: t('From'), value: t('In use v{version}', { version: report.live_version }) },
          { label: t('To'), value: t('Candidate v{version}', { version: c.version }) },
          { label: t('Trained on'), value: trainWindow(c) },
          { label: t('Test book days'), value: String(report.days) },
        ],
      },
    });
    if (!body) return;
    if (
      !(await this.stepUp.ensure(
        t('Swap in model v{version} of {name}.', { version: c.version, name }),
      ))
    ) {
      return;
    }
    this.busy.set('swap');
    try {
      await this.api.swap(c.strategy_id, c.version, {
        reason: body.reason,
        override: !!body.override,
      });
      this.toasts.success(
        t('Model v{version} of {name} is in use from the next trading run.', {
          version: c.version,
          name,
        }),
      );
      this.reloadAll();
    } catch {
      // The error interceptor showed the API's message (a failing check, a retired strategy).
      this.check.reload();
    } finally {
      this.busy.set(null);
    }
  }

  protected async rollback(back: ModelVersionView): Promise<void> {
    if (this.busy() || !this.session.isAdmin()) return;
    const name = strategyDisplayName(back.strategy_id);
    const live = this.versions.hasValue()
      ? this.versions.value().find((v) => v.status === 'live')
      : undefined;
    const body = await this.dialog().open({
      title: t('Roll back {name} to model v{version}?', { version: back.version, name }),
      message: t(
        'The next trading run trades model v{version} again. The model in use is taken out of use.',
        { version: back.version },
      ),
      confirmLabel: t('Roll back'),
      minReason: SWAP_OVERRIDE_MIN_REASON,
      reasonHint: t('Kept in the version log so others can see why.'),
      ticket: {
        kind: t('Model rollback'),
        live: null,
        lines: [
          { label: t('Strategy'), value: name },
          {
            label: t('From'),
            value: live ? t('In use v{version}', { version: live.version }) : MISSING,
          },
          { label: t('To'), value: t('Earlier v{version}', { version: back.version }) },
          { label: t('Trained on'), value: trainWindow(back) },
        ],
      },
    });
    if (!body) return;
    if (
      !(await this.stepUp.ensure(
        t('Roll back {name} to model v{version}.', { version: back.version, name }),
      ))
    ) {
      return;
    }
    this.busy.set('rollback');
    try {
      await this.api.rollback(back.strategy_id, back.version, body.reason ?? '');
      this.toasts.success(
        t('Model v{version} of {name} is in use again from the next trading run.', {
          version: back.version,
          name,
        }),
      );
      this.reloadAll();
    } catch {
      // The error interceptor showed the API's message.
    } finally {
      this.busy.set(null);
    }
  }

  protected async reject(c: ModelVersionView): Promise<void> {
    if (this.busy() || !this.canManage()) return;
    const name = strategyDisplayName(c.strategy_id);
    const body = await this.dialog().open({
      title: t('Reject model v{version} of {name}?', { version: c.version, name }),
      message: t('Its test book stops. The model in use keeps trading.'),
      confirmLabel: t('Reject'),
      tone: 'danger',
      minReason: 1,
      reasonHint: t('Kept in the version log so others can see why.'),
    });
    if (!body) return;
    this.busy.set('reject');
    try {
      await this.api.reject(c.strategy_id, c.version, body.reason ?? '');
      this.toasts.success(
        t('Model v{version} of {name} is rejected.', { version: c.version, name }),
      );
      this.reloadAll();
    } catch {
      // The error interceptor showed the API's message.
    } finally {
      this.busy.set(null);
    }
  }
}
