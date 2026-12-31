import { NgTemplateOutlet } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { FlowNext, LabRunView } from '../../api/models';
import { MISSING, formatDate, formatNumber } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { humanize } from '../ui/param-form/param-spec';
import { rankingParam } from '../ranking-param';
import { strategyDisplayName, strategyKindName } from '../strategy-names';
import { splitMetrics } from '../metrics';
import { HelpTip } from '../ui/help-tip';
import { StatTile } from '../ui/stat-tile';
import { StatusPill } from '../ui/status-pill';
import { ParamHeatmap } from './param-heatmap';
import { FlowResult } from './flow-result';
import { EvidenceSection } from './evidence-section';
import { PreflightIssues } from './preflight-issues';
import { TestCheckNote } from './test-check-note';
import { TimeSplitLine } from './time-split-line';
import { neededReports, testHint, testLabel, testReason, testStatus } from './survival-tests';
import {
  type Figure,
  FigureGrid,
  TOO_FEW,
  benchmarkFigures,
  benchmarkName,
  pctOrNa,
} from './result-figures';
import { robustnessWords } from './robustness';
import { scoreWithTries } from './tries';
import { ValueText } from '../ui/value-text';
import { ResearchOnly } from '../ui/research-only';

export { formatMetric, metricLabel } from '../metrics';

export { testLabel } from './survival-tests';

/**
 * "It passed all 7 robustness tests..." or "It failed 2 of 7 robustness
 * tests (Higher costs, Nearby settings)...". Tests that could not run are no
 * failure: the sentence names them when nothing else failed. The bold lead before it says
 * Held up or Did not hold up, so the sentence does not say it again.
 */
export function verdictSentence(
  r: Pick<LabRunView, 'verdict' | 'survival_reports' | 'robustness'>,
): string {
  const needed = neededReports(r.survival_reports);
  const total = needed.length;
  if (heldUp(r)) {
    return total === 1
      ? t(
          'It passed the robustness test on data the search never tuned on. That makes luck less likely, not impossible.',
        )
      : t(
          'It passed all {total} robustness tests on data the search never tuned on. That makes luck less likely, not impossible.',
          { total },
        );
  }
  const named = (status: 'fail' | 'no_answer') =>
    needed.filter((s) => testStatus(s) === status).map((s) => testLabel(s.test_id));
  const failed = named('fail');
  const open = named('no_answer');
  if (!failed.length && open.length) {
    return t(
      'The computer ran short of memory, so some robustness tests have no answer ({names}). Run the lab again when less is running.',
      { names: open.join(', ') },
    );
  }
  if (!failed.length) {
    return t('The run stopped before its robustness tests could pass.');
  }
  const values = { n: failed.length, total, names: failed.join(', ') };
  return total === 1
    ? t(
        'It failed {n} of {total} robustness test ({names}). The good backtest may be luck or fitted to the past.',
        values,
      )
    : t(
        'It failed {n} of {total} robustness tests ({names}). The good backtest may be luck or fitted to the past.',
        values,
      );
}

/**
 * "Yearly return vs benchmark" and "Worst drop vs benchmark", from the
 * held-out test's figures and the benchmark over the same days.
 */
export function benchmarkHeadline(r: Pick<LabRunView, 'benchmark' | 'survival_reports'>): Figure[] {
  const b = r.benchmark;
  if (!b) return [];
  const oos = r.survival_reports.find((t) => t.test_id === 'oos')?.metrics ?? {};
  const cagr = oos['cagr_oos'];
  const drop = oos['max_drawdown_oos'];
  const versus = (own: number | null | undefined, bench: number | null | undefined) =>
    own === undefined
      ? pctOrNa(bench)
      : t('{own} vs {bench}', { own: pctOrNa(own), bench: pctOrNa(bench) });
  return [
    {
      label:
        cagr === undefined ? msg('Benchmark yearly return') : msg('Yearly return vs benchmark'),
      value: versus(cagr, b.benchmark_cagr),
      help: 'cagr',
    },
    {
      label: drop === undefined ? msg('Benchmark worst drop') : msg('Worst drop vs benchmark'),
      value: versus(drop, b.benchmark_max_dd),
      help: 'max_drawdown',
    },
  ];
}

/** The run's status from the API's `robustness`, else from its verdict. */
export function heldUp(r: Pick<LabRunView, 'verdict' | 'robustness'>): boolean {
  return r.robustness ? r.robustness === 'survived' : r.verdict === 'pass';
}

function paramText(v: unknown): string {
  if (typeof v === 'number') return formatNumber(v);
  if (typeof v === 'string') return rankingParam(v) ?? v;
  return JSON.stringify(v);
}

/**
 * One plain verdict, the settings tried, best settings, the benchmark
 * comparison and one pass/fail card per robustness test (why it passed or
 * failed in one sentence, its deciding figures first, the rest folded
 * away).
 */
@Component({
  selector: 'app-lab-run-result',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    ResearchOnly,
    NgTemplateOutlet,
    ValueText,
    FigureGrid,
    EvidenceSection,
    FlowResult,
    HelpTip,
    ParamHeatmap,
    PreflightIssues,
    RouterLink,
    StatTile,
    StatusPill,
    TestCheckNote,
    TimeSplitLine,
    TranslatePipe,
  ],
  template: `
    @let r = result();
    @if (r.summary; as s) {
      <app-flow-result
        [summary]="s"
        [checks]="r.checks"
        [actions]="actions()"
        [ownNext]="ownNext()"
        (act)="act.emit($event)"
      >
        <ng-container lead [ngTemplateOutlet]="verdictBlock" />
        <ng-container next-step [ngTemplateOutlet]="nextBlock" />
        <div more class="stack">
          <ng-container [ngTemplateOutlet]="testsBlock" />
          <ng-container [ngTemplateOutlet]="detailsBlock" />
        </div>
      </app-flow-result>
    } @else {
      <!-- LAB-UI-4: simulated research, never PAPER or LIVE and never brass. -->
      <app-research-only kind="hypothetical" />
      <ng-container [ngTemplateOutlet]="verdictBlock" />
      @if (held()) {
        <ng-container [ngTemplateOutlet]="nextBlock" />
      } @else {
        <ng-container [ngTemplateOutlet]="testsBlock" />
        <ng-container [ngTemplateOutlet]="nextBlock" />
      }
      <ng-container [ngTemplateOutlet]="detailsBlock" />
      @if (held()) {
        <ng-container [ngTemplateOutlet]="testsBlock" />
      }
    }

    <ng-template #verdictBlock>
      <div
        class="plain plain-verdict callout"
        [class.failed]="!held()"
        [attr.data-tone]="held() ? 'gain' : 'loss'"
      >
        <h3 id="lab-verdict" class="verdict-title" tabindex="-1">{{ status().label }}.</h3>
        <p class="verdict-text">{{ verdictText() }} <app-help-tip term="lab_verdict" /></p>
      </div>
    </ng-template>

    <!-- The page's next step: under the verdict, or under the failed tests. -->
    <ng-template #nextBlock><ng-content select="[next-step]" /></ng-template>

    <ng-template #detailsBlock>
      <div class="summary tile-grid">
        <app-stat-tile
          bare
          [label]="'Settings tried' | t"
          [value]="count(r.n_trials_run)"
          [detail]="'This run' | t"
        />
        <app-stat-tile
          bare
          [label]="'Settings tried in all runs' | t"
          [value]="count(r.n_trials_class)"
          [detail]="'Of this strategy' | t"
        />
        @if (judged() && sharpe(r.validation_sharpe); as raw) {
          <app-stat-tile
            bare
            class="sharpe-raw"
            [label]="'Sharpe on unseen days' | t"
            [value]="raw"
            [detail]="'Best settings, as measured' | t"
            help="sharpe"
          />
          @if (sharpe(r.haircut_sharpe); as cut) {
            <app-stat-tile
              bare
              class="sharpe-haircut"
              [label]="'Sharpe after the luck cut' | t"
              [value]="cut"
              [detail]="triedDetail()"
              help="haircut_sharpe"
            />
          }
        }
      </div>
      <!-- The tuned score is fitted to the past: muted detail, never the outcome. -->
      @if (!r.summary && r.checks; as c) {
        <app-test-check-note [check]="c" />
      }
      @if (judged()) {
        <p class="best-score muted">
          {{ 'Best score on past data (tuned): {score}' | t: { score: score() } }}
        </p>
      }
      @if (r.data_as_of; as day) {
        <p class="data-day muted">{{ 'Prices up to {day}.' | t: { day: date(day) } }}</p>
      }
      @if (window(); as w) {
        <p class="window muted">{{ w }}</p>
      }

      @if (r.registered_strategy_id; as id) {
        <p class="registered">
          {{ 'Put on trial as' | t }}
          <a [routerLink]="['/strategies', id]">{{ displayName(id) }}</a>.
        </p>
      }

      @if (r.ensure_job_id && fetched()) {
        <p class="data-job">
          {{
            'Missing prices were fetched first, in a separate data job, before the tuning started.'
              | t
          }}
        </p>
      }
      <p class="ledger-link">
        {{ 'Every setting tried is kept in the' | t }}
        <a routerLink="/lab/ledger">{{ 'Lab history' | t }}</a>.
      </p>

      @if (r.preflight) {
        <app-preflight-issues [preflight]="r.preflight" />
        <app-evidence-section [evidence]="r.preflight.evidence" [coverage]="null" />
      }
      @if (r.search_note) {
        <p class="search-note">
          <strong>{{ 'How the search ran:' | t }}</strong> {{ r.search_note }}
        </p>
      }
      <app-time-split-line [timing]="r.timing" />

      <section aria-labelledby="best-params-title">
        <h3 id="best-params-title">{{ 'Best settings' | t }}</h3>
        @if (params().length) {
          <dl class="params">
            @for (p of params(); track p.name) {
              <div>
                <dt>{{ p.label }}</dt>
                <dd class="num">{{ p.value }}</dd>
              </div>
            }
          </dl>
        } @else {
          <p class="muted">{{ 'It has no settings to tune.' | t }}</p>
        }
      </section>

      @if (r.benchmark && judged()) {
        <section aria-labelledby="lr-bench-title">
          <!-- Its own name: a backtest result beside it (Studio's Test tab) has
               "Against the benchmark" too, and landmarks must be unique. -->
          <h3 id="lr-bench-title">{{ 'Best settings against the benchmark' | t }}</h3>
          <p class="muted bench-name">{{ benchName() }}</p>
          <app-figure-grid
            [label]="'Best settings against the benchmark' | t"
            [figures]="benchHeadline()"
          />
          <details class="bench-all">
            <summary>{{ 'All figures' | t }}</summary>
            <app-figure-grid [label]="'All benchmark figures' | t" [figures]="bench()" />
          </details>
        </section>
      }

      @if (r.heatmap; as h) {
        <section class="heatmap" aria-labelledby="lr-heatmap-result-title">
          <h3 id="lr-heatmap-result-title">{{ 'Parameter heatmap' | t }}</h3>
          <app-param-heatmap [heatmap]="h" />
        </section>
      }
    </ng-template>

    <ng-template #testsBlock>
      <section class="survival" aria-labelledby="survival-title">
        <h3 id="survival-title">
          {{ 'Robustness tests' | t }} <app-help-tip term="robustness_tests" />
        </h3>
        <p class="muted units">
          {{
            'Sharpe, returns and costs are per year, and drops are over the whole period, unless a figure says otherwise.'
              | t
          }}
        </p>
        <ul class="tests">
          @for (t of tests(); track t.id) {
            <li class="test" [class.failed]="t.status === 'fail'">
              <div class="test-head">
                <span class="test-name">{{ t.label }} <app-help-tip [term]="t.id" /></span>
                <app-status-pill [status]="t.status" />
              </div>
              <p class="reason">{{ t.reason }}</p>
              @if (t.hint) {
                <p class="hint">{{ t.hint }}</p>
              }
              @if (t.key.length) {
                <dl class="metrics">
                  @for (m of t.key; track m.key) {
                    <div>
                      <dt>{{ m.label | t }} <app-help-tip [term]="m.key" /></dt>
                      <dd class="num" [class.na]="m.value === missing">
                        <app-value [text]="m.value" />
                      </dd>
                      @if (m.value === missing) {
                        <dd class="why">{{ noFigure | t }}</dd>
                      }
                    </div>
                  }
                </dl>
              }
              @if (t.rest.length) {
                <details>
                  <summary>{{ 'All figures ({n} more)' | t: { n: t.rest.length } }}</summary>
                  <dl class="metrics rest">
                    @for (m of t.rest; track m.key) {
                      <div>
                        <dt>{{ m.label | t }} <app-help-tip [term]="m.key" /></dt>
                        <dd class="num" [class.na]="m.value === missing">
                          <app-value [text]="m.value" />
                        </dd>
                        @if (m.value === missing) {
                          <dd class="why">{{ noFigure | t }}</dd>
                        }
                      </div>
                    }
                  </dl>
                </details>
              }
            </li>
          } @empty {
            <li class="muted">{{ 'No robustness tests ran.' | t }}</li>
          }
        </ul>
      </section>
    </ng-template>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host,
    .stack {
      display: grid;
      gap: var(--space-4);
      min-width: 0;
    }
    /* The verdict: one callout (gain or loss), never a box in a box. */
    .plain {
      display: grid;
      gap: var(--space-1);
      overflow-wrap: anywhere;
    }
    .plain > * {
      margin: 0;
    }
    .verdict-title {
      font-size: var(--text-lead);
      font-weight: var(--weight-bold);
      color: var(--ink);
    }
    .verdict-title:focus {
      outline: none;
    }
    .verdict-title:focus-visible {
      outline: 2px solid var(--focus, var(--accent));
      outline-offset: 2px;
    }
    .data-day,
    .best-score {
      margin: 0;
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    .heatmap {
      min-width: 0;
    }
    .window,
    .units {
      margin: 0;
      font-size: var(--text-sm);
    }
    .units {
      margin-bottom: var(--space-2);
    }
    dd.why {
      color: var(--muted);
      font-size: var(--text-xs);
      font-weight: var(--weight-regular);
    }
    .hint {
      font-size: var(--text-sm);
      color: var(--muted);
    }
    .registered,
    .bench-name {
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    .bench-name {
      margin-bottom: var(--space-2);
    }
    /* Section titles: 15px, ink. */
    h3 {
      display: flex;
      align-items: center;
      gap: var(--space-1);
      margin-bottom: var(--space-2);
      color: var(--ink);
      font-size: var(--text-lead);
      font-weight: var(--weight-bold);
    }
    dl {
      margin: 0;
      display: grid;
      gap: var(--space-3) var(--space-4);
      grid-template-columns: repeat(auto-fill, minmax(min(100%, 7.5rem), 1fr));
    }
    dt {
      margin-bottom: var(--space-1);
      font-size: var(--text-xs);
      color: var(--muted);
    }
    dd {
      margin: 0;
      font-weight: var(--weight-medium);
      overflow-wrap: anywhere;
      white-space: normal;
    }
    dd.na {
      color: var(--muted);
      font-weight: var(--weight-regular);
    }
    .tests {
      list-style: none;
      margin: 0;
      padding: 0;
      display: grid;
      border-top: 2px solid var(--rule-strong);
    }
    /* One row per test with a hairline between; the chip carries pass or fail. */
    .test {
      display: grid;
      gap: var(--space-2);
      padding: var(--space-3) 0;
      border-bottom: 1px solid var(--rule);
      min-width: 0;
    }
    .test:last-child {
      border-bottom: 0;
    }
    .test-head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-2);
    }
    .test-name {
      font-size: var(--text-body);
      font-weight: var(--weight-semibold);
    }
    .reason {
      max-width: 70ch;
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    .bench-all {
      margin-top: var(--space-2);
    }
    details summary {
      cursor: pointer;
      font-size: var(--text-sm);
      color: var(--ink-2);
      min-height: var(--control-h);
      display: flex;
      align-items: center;
      @include bp.coarse {
        min-height: var(--touch-min);
      }
    }
    .rest {
      margin-top: var(--space-2);
    }
  `,
})
export class LabRunResultView {
  protected readonly date = formatDate;
  protected readonly missing = MISSING;
  protected readonly noFigure = msg('Not enough data to work it out');
  readonly result = input.required<LabRunView>();
  /** The strategy's plain name when the page knows it (else read from its class). */
  readonly strategyName = input<string | null>(null);
  /**
   * Whether the run's data job wrote prices: "Missing prices were fetched
   * first" shows only when it did (null: not known).
   */
  readonly fetched = input<boolean | null>(null);
  /** Next steps of a rule strategy's result the page can do, and the tapped one. */
  readonly actions = input<readonly FlowNext['code'][]>([]);
  /** The page projects its own next step in place of the result's. */
  readonly ownNext = input(false);
  readonly act = output<FlowNext['code']>();
  /** False when a rule strategy has too few trades for a yearly figure or a Sharpe. */
  protected readonly judged = computed(() => this.result().summary?.judged ?? true);

  protected readonly displayName = strategyDisplayName;
  protected readonly className = computed(
    () => this.strategyName() ?? strategyKindName(this.result().class_path),
  );
  protected readonly score = computed(() => {
    const s = this.result().best_score;
    if (s === null) return t('not available, no setting ran to a score');
    const r = this.result();
    return scoreWithTries(formatNumber(s, { digits: 3 }), r.n_trials_class || r.n_trials_run);
  });
  /** The days the run read and the ones its search never saw. */
  protected readonly window = computed(() => {
    const r = this.result();
    if (!r.start || !r.end) return null;
    const all = t('Data from {start} to {end}.', { start: r.start, end: r.end });
    if (!r.validation_start || !r.validation_end) return all;
    const unseen = { start: r.validation_start, end: r.validation_end };
    return `${all} ${t('The search never saw {start} to {end}.', unseen)}`;
  });

  /** The verdict in one plain sentence, naming what failed. */
  protected readonly verdictText = computed(() => verdictSentence(this.result()));
  /** The run's status in the Lab's words: Held up or Did not hold up. */
  protected readonly held = computed(() => heldUp(this.result()));
  protected readonly status = computed(() =>
    robustnessWords(this.held() ? 'survived' : 'did_not_survive'),
  );

  protected readonly params = computed(() =>
    Object.entries(this.result().best_params)
      // A rule strategy's spec is the strategy itself, never a tuned value.
      .filter(([name, value]) => !(name === 'spec' && value !== null && typeof value === 'object'))
      .map(([name, value]) => ({
        name,
        label: humanize(name),
        value: paramText(value),
      })),
  );

  protected readonly bench = computed(() => {
    const b = this.result().benchmark;
    return b ? benchmarkFigures(b) : [];
  });
  /** The two benchmark figures a trader reads first; the rest fold away. */
  protected readonly benchHeadline = computed(() => benchmarkHeadline(this.result()));
  protected readonly benchName = computed(() => {
    const b = this.result().benchmark;
    return b ? benchmarkName(b) : '';
  });

  /** Failed tests first, so a failed run leads with what failed. */
  protected readonly tests = computed(() =>
    [...this.result().survival_reports]
      .sort((a, b) => Number(a.passed) - Number(b.passed))
      .map((r) => ({
        id: r.test_id,
        label: testLabel(r.test_id),
        hint: testHint(r.test_id),
        passed: r.passed,
        status: testStatus(r),
        // A test on a handful of trades says nothing (REQ-FLOW-HONEST-10).
        reason: this.judged() ? testReason(r) : t(TOO_FEW),
        ...(this.judged() ? splitMetrics(r.test_id, r.metrics) : { key: [], rest: [] }),
      })),
  );

  /** How many tries the haircut allowed for, in words. */
  protected readonly triedDetail = computed(() => {
    const r = this.result();
    const n = r.n_trials_class || r.n_trials_run;
    return n === 1
      ? t('Allows for the one setting tried')
      : t('Allows for all {n} settings tried', { n: this.count(n) });
  });

  /** A Sharpe ratio to show, or null when there is none. */
  protected sharpe(v: number | null | undefined): string | null {
    return typeof v === 'number' && Number.isFinite(v) ? formatNumber(v, { digits: 2 }) : null;
  }

  protected count(v: number | undefined): string {
    return typeof v === 'number' ? formatNumber(v, { digits: 0 }) : MISSING;
  }
}
