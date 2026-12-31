import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { queryPage } from '../../../core/router/url-state';
import type { ResearchSessionView, ResearchStart } from '../../../api/models';
import { ResearchService } from '../../../api/research.service';
import { UniversesService } from '../../../api/universes.service';
import { SessionService } from '../../../core/auth/session.service';
import { ConfirmService } from '../../../core/confirm/confirm.service';
import { formatDateTime } from '../../../core/format/format';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { ApiError } from '../../../core/http/api-error';
import { type JobHandle, JobsService } from '../../../core/jobs/jobs.service';
import { ToastService } from '../../../core/notify/toast.service';
import { DataTable, TableCell, type TableColumn } from '../../../shared/ui/data-table/data-table';
import { keepLatest } from '../../../shared/ui/data-table/keep-latest';
import { GuardedSection } from '../../../shared/ui/guarded-section';
import { JobProgress } from '../../../shared/ui/job-progress';
import { PageHeader } from '../../../shared/ui/page-header';
import { PermissionNote } from '../../../shared/ui/permission-note';
import { EmptyState, ErrorState, LoadingState } from '../../../shared/ui/states';
import { StatusPill } from '../../../shared/ui/status-pill';
import { TickerInput } from '../../../shared/ui/ticker-input/ticker-input';
import { parseTickers, withUnresolved } from '../lab-requests';
import { LabNav } from '../lab-nav';
import { minutesText, usedOf } from './research-format';

const PAGE_SIZE = 25;
const MIN_GOAL = 10;

export interface ResearchForm {
  goal: string;
  universeId: string;
  tickers: string;
  maxTrials: number | null;
  maxProposals: number | null;
  maxMinutes: number | null;
}

export function defaultResearchForm(): ResearchForm {
  return {
    goal: '',
    universeId: '',
    tickers: '',
    maxTrials: null,
    maxProposals: null,
    maxMinutes: null,
  };
}

export function researchErrors(f: ResearchForm): Partial<Record<string, string>> {
  const e: Partial<Record<string, string>> = {};
  if (f.goal.trim().length < MIN_GOAL)
    e['goal'] = t('Say what to look for in {n} characters or more.', { n: MIN_GOAL });
  if (f.goal.length > 4000) e['goal'] = t('At most 4000 characters.');
  if (!f.universeId && parseTickers(f.tickers).length === 0)
    e['tickers'] = t('Enter at least one ticker, or pick a universe.');
  const positive = (v: number | null) => v === null || (Number.isInteger(v) && v >= 1);
  if (!positive(f.maxTrials))
    e['maxTrials'] = t('Leave blank or enter a whole number of 1 or more.');
  if (!positive(f.maxProposals))
    e['maxProposals'] = t('Leave blank or enter a whole number of 1 or more.');
  if (f.maxMinutes !== null && !(Number.isFinite(f.maxMinutes) && f.maxMinutes > 0))
    e['maxMinutes'] = t('Leave blank or enter minutes above 0.');
  return e;
}

/** The request body: blank budgets send nothing, so the configured ones apply. */
export function buildResearchStart(f: ResearchForm): ResearchStart {
  const body: ResearchStart = { goal: f.goal.trim() };
  if (f.universeId) body.universe_id = f.universeId;
  else body.universe = parseTickers(f.tickers);
  if (f.maxTrials !== null) body.max_trials = f.maxTrials;
  if (f.maxProposals !== null) body.max_proposals = f.maxProposals;
  if (f.maxMinutes !== null) body.max_cpu_seconds = Math.round(f.maxMinutes * 60);
  return body;
}

/**
 * Research sessions: the assistant proposes lab runs for a goal and the lab
 * runs them under a budget. Lists your sessions and starts a new one.
 */
@Component({
  selector: 'app-research-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    GuardedSection,
    TranslatePipe,
    RouterLink,
    PageHeader,
    LabNav,
    DataTable,
    TableCell,
    StatusPill,
    JobProgress,
    PermissionNote,
    TickerInput,
    EmptyState,
    ErrorState,
    LoadingState,
  ],
  template: `
    <app-page-header
      [title]="'Lab' | t"
      [description]="'Let the assistant propose and run lab tests for a goal, under a budget.' | t"
    />
    <app-lab-nav />

    <div class="layout">
      <section *appSection class="panel" aria-labelledby="start-title">
        <div class="panel-head">
          <h2 id="start-title">{{ 'Start a session' | t }}</h2>
        </div>
        <div class="panel-body">
          <form class="stack" novalidate (submit)="$event.preventDefault(); submit()">
            <div class="field">
              <label for="rs-goal">{{ 'What to look for' | t }}</label>
              <textarea
                id="rs-goal"
                class="input"
                rows="3"
                aria-describedby="rs-goal-hint"
                [value]="form().goal"
                [attr.aria-invalid]="!!errors()['goal']"
                (input)="patch({ goal: $any($event.target).value })"
              ></textarea>
              @if (errors()['goal']; as e) {
                <span class="error" id="rs-goal-hint">{{ e }}</span>
              } @else {
                <span class="hint" id="rs-goal-hint">
                  {{
                    'For example: a trend rule that holds up on large tech stocks after costs.' | t
                  }}
                </span>
              }
            </div>

            <fieldset class="basket">
              <legend>{{ 'Tickers to test' | t }}</legend>
              @if (universeList().length) {
                <div class="kinds" role="radiogroup" [attr.aria-label]="'Test it on' | t">
                  <label class="kind">
                    <input
                      type="radio"
                      name="rs-basket"
                      [checked]="!form().universeId"
                      (change)="patch({ universeId: '' })"
                    />
                    {{ 'Tickers' | t }}
                  </label>
                  <label class="kind">
                    <input
                      type="radio"
                      name="rs-basket"
                      [checked]="!!form().universeId"
                      (change)="patch({ universeId: universeList()[0].id })"
                    />
                    {{ 'A universe' | t }}
                  </label>
                </div>
              }
              @if (form().universeId) {
                <div class="field">
                  <label for="rs-universe">{{ 'Universe' | t }}</label>
                  <select
                    id="rs-universe"
                    class="input"
                    (change)="patch({ universeId: $any($event.target).value })"
                  >
                    @for (u of universeList(); track u.id) {
                      <option [value]="u.id" [selected]="u.id === form().universeId">
                        {{ u.name || u.id }}
                      </option>
                    }
                  </select>
                </div>
              } @else {
                <app-ticker-input
                  idPrefix="rs-tickers"
                  [label]="'Tickers' | t"
                  [hint]="'Type a ticker or name, or paste a list. Or use Add a list or index.' | t"
                  [tickers]="tickerList()"
                  [error]="errors()['tickers'] ?? null"
                  (tickersChange)="patch({ tickers: $event.join(', ') })"
                  (unresolvedChange)="unresolved.set($event)"
                />
              }
            </fieldset>

            <fieldset class="budgets">
              <legend>
                {{ 'Budget' | t }} <span class="muted">{{ '(optional)' | t }}</span>
              </legend>
              <p class="hint budget-hint" id="rs-budget-hint">
                {{
                  "Blank uses the server's limit, by default 200 settings tried, 10 proposals and 60 minutes. You can only set a lower number."
                    | t
                }}
              </p>
              <div class="budget-grid">
                <div class="field">
                  <label for="rs-trials">{{ 'Most settings tried' | t }}</label>
                  <input
                    id="rs-trials"
                    class="input num"
                    type="number"
                    inputmode="numeric"
                    min="1"
                    step="1"
                    [placeholder]="'Server limit' | t"
                    [attr.aria-invalid]="!!errors()['maxTrials']"
                    [attr.aria-describedby]="errors()['maxTrials'] ? 'rs-trials-err' : null"
                    [value]="form().maxTrials ?? ''"
                    (input)="setNumber('maxTrials', $any($event.target).value)"
                  />
                  @if (errors()['maxTrials']; as e) {
                    <span class="error" id="rs-trials-err">{{ e }}</span>
                  }
                </div>
                <div class="field">
                  <label for="rs-proposals">{{ 'Most proposals' | t }}</label>
                  <input
                    id="rs-proposals"
                    class="input num"
                    type="number"
                    inputmode="numeric"
                    min="1"
                    step="1"
                    [placeholder]="'Server limit' | t"
                    [attr.aria-invalid]="!!errors()['maxProposals']"
                    [attr.aria-describedby]="errors()['maxProposals'] ? 'rs-proposals-err' : null"
                    [value]="form().maxProposals ?? ''"
                    (input)="setNumber('maxProposals', $any($event.target).value)"
                  />
                  @if (errors()['maxProposals']; as e) {
                    <span class="error" id="rs-proposals-err">{{ e }}</span>
                  }
                </div>
                <div class="field">
                  <label for="rs-minutes">{{ 'Most compute (minutes)' | t }}</label>
                  <input
                    id="rs-minutes"
                    class="input num"
                    type="number"
                    inputmode="decimal"
                    min="1"
                    step="1"
                    [placeholder]="'Server limit' | t"
                    [attr.aria-invalid]="!!errors()['maxMinutes']"
                    [attr.aria-describedby]="errors()['maxMinutes'] ? 'rs-minutes-err' : null"
                    [value]="form().maxMinutes ?? ''"
                    (input)="setNumber('maxMinutes', $any($event.target).value)"
                  />
                  @if (errors()['maxMinutes']; as e) {
                    <span class="error" id="rs-minutes-err">{{ e }}</span>
                  }
                </div>
              </div>
            </fieldset>

            <div class="actions">
              @if (canRun()) {
                <button
                  type="submit"
                  class="btn btn-primary"
                  [disabled]="starting()"
                  [attr.aria-busy]="starting()"
                >
                  {{ starting() ? ('Starting…' | t) : ('Start research' | t) }}
                </button>
              } @else {
                <app-permission-note permission="lab.run" instead />
              }
            </div>
          </form>

          @if (offNote()) {
            <p class="off-note callout" data-tone="loss" role="status">
              {{
                'Research needs the assistant switched on, with a model and its training cutoff date set. Ask your admin to set both.'
                  | t
              }}
            </p>
          }

          @if (job(); as h) {
            <div class="job">
              <app-job-progress [label]="'Research session' | t" [handle]="h" />
              @if (startedId(); as id) {
                <a class="cell-link" [routerLink]="['/lab/research', id]">{{
                  'Open the session' | t
                }}</a>
              }
            </div>
          }
        </div>
      </section>
      <section *appSection class="panel" aria-labelledby="sessions-title">
        <div class="panel-head">
          <h2 id="sessions-title">
            {{ 'Research sessions' | t }}
            @if (page(); as p) {
              <span class="count num"
                >{{ p.total }}
                <span class="visually-hidden">{{
                  p.total === 1 ? ('session' | t) : ('sessions' | t)
                }}</span></span
              >
            }
          </h2>
        </div>
        <div class="panel-body">
          <p class="lead">
            {{
              "The assistant writes down every proposal with its hypothesis before it runs. Tests only count data after the model's training cutoff, because a model may remember older prices. A session never puts a strategy on trial and never trades. You decide that yourself."
                | t
            }}
          </p>
          @if (sessions.error(); as err) {
            <app-error-state
              [title]="'Could not load the research sessions' | t"
              [error]="err"
              (retry)="sessions.reload()"
            />
          } @else if (page(); as p) {
            @if (p.items.length === 0) {
              <app-empty-state
                [title]="'No research sessions yet' | t"
                [message]="
                  'Start one with the form here, or ask the assistant in the chat to research a goal.'
                    | t
                "
              />
            } @else {
              <app-data-table
                [caption]="'Your research sessions' | t"
                [rows]="p.items"
                [columns]="columns"
                [rowKey]="key"
                [total]="p.total"
                [offset]="p.offset"
                [busy]="sessions.isLoading()"
                [pageSize]="pageSize"
                (pageChange)="offset.set($event.offset)"
              >
                <ng-template appCell="created_at" [appCellOf]="p.items" let-s>
                  <a class="cell-link" [routerLink]="['/lab/research', s.id]">{{
                    when(s.created_at)
                  }}</a>
                </ng-template>
                <ng-template appCell="status" [appCellOf]="p.items" let-s>
                  <app-status-pill [status]="s.status" />
                </ng-template>
              </app-data-table>
            }
          } @else {
            <app-loading-state [label]="'Loading the research sessions' | t" [rows]="5" />
          }
        </div>
      </section>
    </div>
  `,
  styleUrl: '../ledger.page.scss',
  styles: `
    @use 'breakpoints' as bp;
    .layout {
      display: grid;
      gap: var(--section-gap) var(--column-gap);
      grid-template-columns: minmax(0, 1fr);
      align-items: start;
      @include bp.from-desktop {
        grid-template-columns: minmax(0, 5fr) minmax(0, 7fr);
      }
    }
    .stack {
      display: grid;
      gap: var(--space-4);
    }
    .budgets {
      margin: 0;
      padding: 0;
      border: 0;
      min-width: 0;
      legend {
        padding: 0;
        margin-bottom: var(--space-2);
        font-weight: var(--weight-semibold);
      }
    }
    .basket {
      display: grid;
      gap: var(--space-2);
      margin: 0;
      padding: 0;
      border: 0;
      min-width: 0;
      legend {
        padding: 0;
        margin-bottom: var(--space-1);
        font-size: var(--text-sm);
        font-weight: var(--weight-medium);
      }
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
      cursor: pointer;
    }
    .budget-hint {
      margin: 0 0 var(--space-2);
    }
    .budget-grid {
      display: grid;
      gap: var(--space-3);
      grid-template-columns: repeat(auto-fit, minmax(min(100%, 9rem), 1fr));
    }
    .actions {
      display: grid;
      justify-items: start;
      gap: var(--space-1);
      @include bp.phone {
        .btn {
          width: 100%;
          min-height: var(--touch-min);
        }
      }
    }
    .off-note {
      margin: var(--space-4) 0 0;
    }
    .job {
      display: grid;
      gap: var(--space-2);
      margin-top: var(--space-4);
    }
  `,
})
export class ResearchPage {
  private readonly research = inject(ResearchService);
  private readonly universes = inject(UniversesService);
  private readonly session = inject(SessionService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly jobs = inject(JobsService);
  private readonly destroyRef = inject(DestroyRef);

  protected readonly pageSize = PAGE_SIZE;
  protected readonly key = (s: ResearchSessionView) => s.id;
  protected readonly when = (iso: string) => formatDateTime(iso);
  protected readonly canRun = computed(() => this.session.can('lab.run'));

  protected readonly offset = queryPage('page', PAGE_SIZE);
  protected readonly sessions = resource({
    params: () => ({ limit: PAGE_SIZE, offset: this.offset() }),
    loader: ({ params }) => this.research.list(params),
  });
  protected readonly page = keepLatest(this.sessions);

  private readonly universeRes = resource({ loader: () => this.universes.list() });
  protected readonly universeList = computed(() =>
    this.universeRes.hasValue() ? this.universeRes.value() : [],
  );

  protected readonly columns: TableColumn<ResearchSessionView>[] = [
    { key: 'created_at', label: msg('Started'), sortable: false, mobile: 'title' },
    { key: 'goal', label: msg('Goal'), sortable: false, wrap: true },
    { key: 'status', label: msg('Status'), format: 'status', sortable: false, mobile: 'inline' },
    {
      key: 'trials',
      label: msg('Settings tried'),
      sortable: false,
      help: 'trials',
      value: (s) => usedOf(s.trials_used, s.max_trials),
    },
    {
      key: 'compute',
      label: msg('Compute used'),
      sortable: false,
      mobile: 'hide',
      value: (s) =>
        t('{n} of {total}', {
          n: minutesText(s.cpu_seconds_used),
          total: minutesText(s.max_cpu_seconds),
        }),
    },
    { key: 'model', label: msg('Model'), sortable: false, priority: 3, group: msg('Run') },
  ];

  protected readonly form = signal<ResearchForm>(defaultResearchForm());
  protected readonly tried = signal(false);
  /** Typed codes the ticker field could not match; they hold the submit. */
  protected readonly unresolved = signal<string[]>([]);
  protected readonly tickerList = computed(() => parseTickers(this.form().tickers));
  private readonly allErrors = computed(() => {
    const e = researchErrors(this.form());
    return this.form().universeId ? e : withUnresolved(e, this.unresolved());
  });
  protected readonly errors = computed(() => (this.tried() ? this.allErrors() : {}));

  protected readonly starting = signal(false);
  protected readonly offNote = signal(false);
  protected readonly job = signal<JobHandle | null>(null);
  protected readonly startedId = signal<string | null>(null);

  protected patch(p: Partial<ResearchForm>): void {
    this.form.update((f) => ({ ...f, ...p }));
  }

  protected setNumber(key: 'maxTrials' | 'maxProposals' | 'maxMinutes', raw: string): void {
    const n = raw.trim() === '' ? null : Number(raw);
    this.patch({ [key]: n === null || Number.isNaN(n) ? null : n });
  }

  async submit(): Promise<void> {
    if (!this.canRun()) return;
    this.tried.set(true);
    if (Object.keys(this.allErrors()).length) return;
    const body = buildResearchStart(this.form());
    const on = body.universe_id
      ? t('the {id} universe', { id: body.universe_id })
      : t('{n} tickers', { n: body.universe?.length ?? 0 });
    const ok = await this.confirm.confirm({
      title: t('Start a research session?'),
      message: t(
        'The assistant proposes lab runs on {basket} and the lab runs them in the background, within the budget. Nothing trades.',
        { basket: on },
      ),
      confirmLabel: t('Start research'),
    });
    if (!ok) return;
    this.starting.set(true);
    this.offNote.set(false);
    let jobId: string;
    try {
      const job = await this.research.start(body);
      jobId = job.id;
      const sid = (job.params as Record<string, unknown> | undefined)?.['session_id'];
      this.startedId.set(typeof sid === 'string' ? sid : null);
    } catch (err) {
      // The error interceptor toasts the API's message; say what to do too.
      if (err instanceof ApiError && err.status === 503) this.offNote.set(true);
      return;
    } finally {
      this.starting.set(false);
    }
    this.toasts.success(t('Started the research session.'));
    this.form.set(defaultResearchForm());
    this.tried.set(false);
    this.offset.set(0);
    this.sessions.reload();
    const handle = this.jobs.track(jobId, this.destroyRef);
    this.job.set(handle);
    await handle.finished;
    this.sessions.reload();
  }
}
