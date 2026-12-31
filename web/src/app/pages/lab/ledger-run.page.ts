import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  resource,
} from '@angular/core';

import { Title } from '@angular/platform-browser';
import { RouterLink } from '@angular/router';

import { LabChoices } from '../../api/lab-choices.service';
import { LabService } from '../../api/lab.service';
import { formatDate, formatDateTime, formatNumber } from '../../core/format/format';
import { STOPPED_TITLE } from '../../shared/lab-results/lab-partial-result';
import { TrialsTable } from '../../shared/lab-results/trials-table';
import { TRIED_WORDS } from '../../shared/lab-results/trial-settings';
import { timeSplitText } from '../../shared/lab-results/time-split-line';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { HelpTip } from '../../shared/ui/help-tip';
import { ExportButton } from '../../shared/ui/export-button';
import { AskAssistant } from '../../shared/ui/ask-assistant';
import { PageHeader } from '../../shared/ui/page-header';
import { ResearchOnly } from '../../shared/ui/research-only';
import { StatTile } from '../../shared/ui/stat-tile';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { robustnessWords } from '../../shared/lab-results/robustness';
import { StatusPill } from '../../shared/ui/status-pill';
import { SystemService } from '../../api/system.service';
import { LabNav } from './lab-nav';
import { className, scoreText } from './ledger.page';
import { strategyTitle } from './lab-requests';
import { FAILED_RUN_TEXT } from '../../shared/lab-results/job-error';
import { ApiError } from '../../core/http/api-error';
import { JobFailure } from '../../shared/ui/job-failure';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

const SEARCH_NAMES: Readonly<Record<string, string>> = {
  random: msg('Random'),
  grid: msg('Grid'),
  optuna: msg('Bayesian'),
};

const STARTERS: Readonly<Record<string, string>> = {
  user: msg('A person whose account is gone'),
  cli: msg('A command run on the server'),
  scheduler: msg('The scheduler'),
  assistant: msg('The assistant'),
  worker: msg('A lab worker'),
};

/**
 * Who or what started a run, in words, from its `started_by` ("cli",
 * "user:<id>", ...). A person shows by name when the API names them.
 */
export function starterText(startedBy: string): string {
  const words = STARTERS[startedBy.split(':', 1)[0]];
  return words ? t(words) : startedBy;
}

/** The tuner a run used, in words: "random" -> "Random". */
export function searchName(tuner: string): string {
  const name = SEARCH_NAMES[tuner.toLowerCase().replace(/tuner$/, '')];
  return name ? t(name) : tuner;
}

/** One recorded lab run: what it set out to show, its data, and every trial. */
@Component({
  selector: 'app-ledger-run-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    AskAssistant,
    GuardedSection,
    TranslatePipe,
    RouterLink,
    PageHeader,
    ExportButton,
    LabNav,
    TrialsTable,
    HelpTip,
    ResearchOnly,
    StatTile,
    StatusPill,
    JobFailure,
    EmptyState,
    ErrorState,
    LoadingState,
  ],
  template: `
    <app-page-header
      [title]="heading()"
      backPath="/lab/ledger"
      [backLabel]="'Lab history' | t"
      [description]="'One recorded lab run and every setting it tried.' | t"
    >
      @if (run.hasValue()) {
        <a actions class="btn" routerLink="/lab/ledger/compare" [queryParams]="{ a: runId() }">{{
          'Compare with another run' | t
        }}</a>
      }
      @if (run.hasValue()) {
        <a
          actions
          class="btn btn-ghost"
          routerLink="/lab/verify"
          [queryParams]="{ target: runId() }"
          >{{ 'Check it again' | t }}</a
        >
      }
      @if (run.hasValue()) {
        <app-export-button
          actions
          kind="lab-trials"
          [label]="'Settings CSV' | t"
          [ghost]="true"
          [runId]="runId()"
        />
      }
      @if (run.hasValue()) {
        <app-ask-assistant actions kind="run" [itemId]="runId()" />
      }
    </app-page-header>
    <app-lab-nav />

    @if (missing()) {
      <app-empty-state
        [title]="'No such lab run' | t"
        [message]="'It may have been removed. Open Lab history to pick another.' | t"
      >
        <a class="btn" routerLink="/lab/ledger">{{ 'Open Lab history' | t }}</a>
      </app-empty-state>
    } @else if (run.error(); as err) {
      <app-error-state
        [title]="'Could not load this run' | t"
        [error]="err"
        (retry)="run.reload()"
      />
    } @else if (!run.hasValue()) {
      <app-loading-state [label]="'Loading the run' | t" [rows]="6" />
    } @else {
      @let r = run.value();
      <section *appSection class="panel" aria-labelledby="run-title">
        <div class="panel-head">
          <h2 id="run-title">{{ 'Summary' | t }}</h2>
          @let w = robustness(r.robustness);
          <span class="verdict">
            <span class="muted">{{ 'Status' | t }}</span>
            <app-status-pill [status]="w.status" [label]="w.label" />
          </span>
        </div>
        <div class="panel-body">
          @if (r.robustness === 'error') {
            <app-job-failure
              class="failed-reason callout"
              data-tone="loss"
              role="note"
              [live]="false"
              [text]="r.error || (failedText | t)"
              [detail]="r.error_detail"
            />
          }
          @if (r.robustness === 'stopped') {
            <p class="callout stopped" role="note">
              <strong>{{ stoppedTitle | t }}.</strong>
              {{ 'The settings it tried before that stay counted.' | t }}
            </p>
          }
          @if (r.stale && r.last_verified_at) {
            <p class="callout stale-note" data-tone="warn" role="note">
              <strong>{{
                'Stale since the check on {date}.' | t: { date: day(r.last_verified_at) }
              }}</strong>
              {{
                'The data under this result changed after the run, so the figures below may no longer hold.'
                  | t
              }}
              <a routerLink="/lab/verify" [queryParams]="{ target: runId() }">{{
                'Check it again' | t
              }}</a>
            </p>
          } @else if (r.last_verified_at) {
            <p class="verified muted">
              {{
                'Checked again on {date}: the data today gives the same score.'
                  | t: { date: day(r.last_verified_at) }
              }}
            </p>
          }
          <app-research-only kind="hypothetical" />
          <div class="tiles summary-strip">
            <app-stat-tile
              [label]="'Settings tried' | t"
              [value]="count(r.n_trials)"
              [detail]="'This run' | t"
            />
            <app-stat-tile
              [label]="'Settings with errors' | t"
              [value]="count(r.n_failed)"
              [detail]="'Settings that could not run' | t"
            />
            <app-stat-tile [label]="'Best score' | t" [value]="best()" [detail]="objectiveName()" />
            <app-stat-tile
              [label]="'Settings tried in all runs' | t"
              [value]="count(r.n_trials_class)"
              [detail]="'Of this strategy' | t"
            />
          </div>
          <p class="lead">
            {{
              'The more settings a strategy has tried, the more likely a good result is luck, so the robustness tests'
                | t
            }}
            <app-help-tip term="robustness_tests" /> {{ 'count them all.' | t }}
          </p>
          <dl class="facts">
            @if (idea(); as idea) {
              <div>
                <dt>{{ 'Idea' | t }}</dt>
                <dd>{{ idea }}</dd>
              </div>
            }
            @if (r.premortem) {
              <div>
                <dt>{{ 'Premortem' | t }}</dt>
                <dd>{{ r.premortem }}</dd>
              </div>
            }
            <div>
              <dt>{{ 'Data' | t }}</dt>
              <dd>{{ dataText() }}</dd>
            </div>
            <div>
              <dt>{{ 'Search' | t }}</dt>
              <dd>{{ searchText() }}</dd>
            </div>
            @if (timeText(); as time) {
              <div>
                <dt>{{ 'Where the time went' | t }}</dt>
                <dd>{{ time }}</dd>
              </div>
            }
            <!-- REQ-LAB-ROLE-8: the API sends who started it to admins only. -->
            @if (r.started_by; as by) {
              <div class="started-by">
                <dt>{{ 'Started by' | t }}</dt>
                <dd>{{ r.started_by_name || starter(by) }}</dd>
              </div>
            }
          </dl>
        </div>
      </section>

      <section *appSection class="panel" aria-labelledby="trials-title">
        <div class="panel-head">
          <h2 id="trials-title">{{ 'Settings tried' | t }}</h2>
        </div>
        @if (r.trials.length === 0) {
          <app-empty-state
            [title]="'No settings recorded' | t"
            [message]="'The run stopped before its first setting finished.' | t"
          />
        } @else {
          <app-trials-table
            [caption]="'Every setting this run tried, best first' | t"
            [data]="r"
            [words]="triedWords"
          />
        }
      </section>
    }
  `,
  styleUrl: './ledger.page.scss',
})
export class LedgerRunPage {
  private readonly lab = inject(LabService);
  private readonly system = inject(SystemService);
  private readonly choices = inject(LabChoices);

  readonly runId = input.required<string>();

  /** The catalog, for the strategy's plain name. */
  private readonly classes = resource({ loader: () => this.system.strategyClasses() });

  protected readonly robustness = robustnessWords;
  protected readonly starter = starterText;
  protected readonly run = resource({
    params: () => ({ id: this.runId() }),
    loader: ({ params }) => this.lab.ledgerRun(params.id),
  });

  /** The run id names no stored run. */
  protected readonly missing = computed(() => {
    const err = this.run.error();
    return err instanceof ApiError && err.status === 404;
  });

  /** The H1 and the tab title: "Momentum, 2026-10-01 14:02", "Lab" while it loads. */
  protected readonly heading = computed(() =>
    this.run.hasValue()
      ? `${this.strategyName()}, ${this.when(this.run.value().started_at)}`
      : t('Lab'),
  );

  constructor() {
    const title = inject(Title);
    effect(() => {
      if (this.run.hasValue()) title.setTitle(`${this.heading()} – Stonks`);
    });
  }

  protected readonly strategyName = computed(() => {
    if (!this.run.hasValue()) return '';
    const path = this.run.value().strategy_class;
    const known = this.classes.hasValue()
      ? this.classes.value().find((c) => c.class_path === path)
      : undefined;
    return known ? strategyTitle(known) : className(path);
  });
  protected readonly failedText = FAILED_RUN_TEXT;
  protected readonly stoppedTitle = STOPPED_TITLE;
  /** The idea the run tests: as written, else the catalog's description. */
  protected readonly idea = computed(() => {
    if (!this.run.hasValue()) return '';
    const r = this.run.value();
    if (r.hypothesis) return r.hypothesis;
    const known = this.classes.hasValue()
      ? this.classes.value().find((c) => c.class_path === r.strategy_class)
      : undefined;
    return known?.description ?? '';
  });
  protected readonly objectiveName = computed(() => {
    if (!this.run.hasValue()) return null;
    const o = this.run.value().objective;
    return o ? (this.choices.objectiveLabel(o) ?? o) : null;
  });
  protected readonly best = computed(() =>
    this.run.hasValue() ? scoreText(this.run.value().best_score) : '',
  );
  protected readonly dataText = computed(() => {
    if (!this.run.hasValue()) return '';
    const r = this.run.value();
    const n = r.tickers ?? 0;
    const basket = r.universe_id
      ? n === 1
        ? t('the {id} universe (1 ticker)', { id: r.universe_id })
        : t('the {id} universe ({n} tickers)', { id: r.universe_id, n })
      : n === 1
        ? t('1 ticker')
        : t('{n} tickers', { n });
    const window =
      r.start && r.end ? `, ${t('{start} to {end}', { start: r.start, end: r.end })}` : '';
    const bars = r.interval ? `, ${t('{interval} bars', { interval: r.interval })}` : '';
    // REQ-UX-RESIL-7: when the data was read, so a rerun on revised data reads as another result
    const read = r.data_read_at
      ? `, ${t('read on {date}', { date: formatDateTime(r.data_read_at) })}`
      : '';
    return `${basket}${window}${bars}${read}`;
  });
  protected readonly searchText = computed(() => {
    if (!this.run.hasValue()) return '';
    const r = this.run.value();
    const parts = [
      r.tuner ? t('{name} search', { name: searchName(r.tuner) }) : null,
      r.budget ? t('up to {n} settings', { n: r.budget }) : null,
    ];
    return parts.filter(Boolean).join(', ') || t('Not recorded');
  });

  /** The slowest part of the run first (REQ-LEAD-SPEED-6). */
  protected readonly timeText = computed(() =>
    this.run.hasValue() ? timeSplitText(this.run.value().timing) : null,
  );

  /** "Trial" is kept for On trial: here each row is a setting tried. */
  protected readonly triedWords = TRIED_WORDS;
  protected readonly when = (iso: string) => formatDateTime(iso);
  protected readonly day = (iso: string) => formatDate(iso);
  protected readonly count = (n: number | null | undefined) => formatNumber(n ?? 0);
}
