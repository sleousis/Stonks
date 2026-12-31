import type { LedgerRunDetail, LedgerRunView } from '../../api/models';
import { formatNumber } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import {
  type CompareGroup,
  type CompareRow,
  type CompareSide,
  OTHER_DATES,
  sharpeWithTries,
} from '../../shared/lab-results/compare-results';
import { benchmarkName, pctOrNa } from '../../shared/lab-results/result-figures';
import { robustnessWords } from '../../shared/lab-results/robustness';
import { PILL_WORDS } from '../../shared/ui/status-pill';
import { testLabel, testStatus } from '../../shared/lab-results/survival-tests';
import { settingLabel, settingText } from '../../shared/lab-results/trial-settings';
import { zipLines } from '../studio/backtest-compare';
import type { MeasureName } from '../studio/block-names';
import { intervalWord } from '../studio/rule-spec';
import { type SpecLine, specLines } from '../studio/spec-words';

/** One recorded lab run with the plain name of its strategy. */
export interface NamedRun {
  name: string;
  strategy: string;
  run: LedgerRunDetail;
}

/**
 * One name per run. Runs of one strategy that started in the same minute
 * share strategy and time, so they are numbered, the oldest first (U-24).
 */
export function runNames(
  runs: readonly LedgerRunView[],
  plain: (r: LedgerRunView) => string,
): Map<string, string> {
  const same = new Map<string, LedgerRunView[]>();
  for (const r of runs) same.set(plain(r), [...(same.get(plain(r)) ?? []), r]);
  const out = new Map<string, string>();
  for (const [name, group] of same) {
    const oldest = [...group].sort(
      (x, y) => Date.parse(x.started_at) - Date.parse(y.started_at) || x.id.localeCompare(y.id),
    );
    oldest.forEach((r, i) =>
      out.set(
        r.id,
        group.length === 1
          ? name
          : t('{name}, run {n} of {total}', { name, n: i + 1, total: group.length }),
      ),
    );
  }
  return out;
}

export function runSide({ name, run }: NamedRun): CompareSide {
  const o = run.outcome;
  return {
    name,
    interval: run.interval ?? '1d',
    equity: o?.equity ?? [],
    benchmark:
      o?.benchmark && o.benchmark_equity?.length
        ? { name: benchmarkName(o.benchmark), equity: o.benchmark_equity }
        : null,
  };
}

/** The settings the run picked; a rule strategy's one setting is its rules, in words. */
function settingLines(run: LedgerRunDetail, nameOf: MeasureName): SpecLine[] {
  const params = run.best_params ?? {};
  return Object.entries(params).flatMap(([key, value]) => {
    if (key === 'spec' && value && typeof value === 'object') return specLines(value, nameOf);
    const param = run.parameters?.find((p) => p.name === key);
    return [{ label: settingLabel(key), text: settingText(value, param) }];
  });
}

function setupLines({ strategy, run }: NamedRun, scoredBy: (name: string) => string): SpecLine[] {
  const count = run.tickers === 1 ? t('1 ticker') : t('{n} tickers', { n: run.tickers ?? 0 });
  return [
    { label: msg('Strategy'), text: strategy },
    { label: msg('Tickers'), text: run.universe_id ? `${run.universe_id}, ${count}` : count },
    {
      label: msg('Dates'),
      text: run.start && run.end ? t('{start} to {end}', { start: run.start, end: run.end }) : '',
    },
    { label: msg('Each candle is'), text: run.interval ? intervalWord(run.interval) : '' },
    { label: msg('Scored by'), text: run.objective ? scoredBy(run.objective) : '' },
    { label: msg('Most settings to try'), text: run.budget ? formatNumber(run.budget) : '' },
  ];
}

function testRows(a: LedgerRunDetail, b: LedgerRunDetail): CompareRow[] {
  const reports = (run: LedgerRunDetail) => run.outcome?.survival_reports ?? [];
  const ids = [...new Set([...reports(a), ...reports(b)].map((r) => r.test_id))];
  const result = (run: LedgerRunDetail, id: string) => {
    if (!run.outcome) return '';
    const report = reports(run).find((r) => r.test_id === id);
    if (!report) return t('Not run');
    return t(PILL_WORDS[testStatus(report)]);
  };
  return ids.map((id) => ({
    label: testLabel(id),
    a: result(a, id),
    b: result(b, id),
    help: id,
  }));
}

/**
 * Two lab runs side by side: the outcome with every trial count (P2), the
 * figures on data the search never saw, each robustness test, the settings
 * picked and what was tested on.
 */
export function runGroups(
  a: NamedRun,
  b: NamedRun,
  scoredBy: (name: string) => string,
  nameOf: MeasureName,
): CompareGroup[] {
  const row = (
    label: string,
    value: (r: LedgerRunDetail) => string,
    help?: string,
  ): CompareRow => ({ label, a: value(a.run), b: value(b.run), help });
  const whole = (n: number) => formatNumber(n, { digits: 0 });
  return [
    {
      title: msg('Outcome'),
      rows: [
        row(msg('Status'), (r) => robustnessWords(r.robustness).label, 'lab_verdict'),
        row(msg('Settings tried'), (r) => whole(r.n_trials)),
        row(msg('Settings tried in all runs of the strategy'), (r) => whole(r.n_trials_class)),
        row(msg('Best score on past data'), (r) => sharpeWithTries(r.best_score, r.n_trials_class)),
      ],
    },
    {
      title: msg('Best settings on unseen data'),
      rows: [
        row(
          msg('Total return'),
          (r) => pctOrNa(r.outcome?.validation_return, true),
          'total_return',
        ),
        row(
          'Sharpe',
          (r) => sharpeWithTries(r.outcome?.validation_sharpe, r.n_trials_class),
          'sharpe',
        ),
        row(
          msg('Sharpe after the luck cut'),
          (r) => sharpeWithTries(r.outcome?.haircut_sharpe, r.outcome?.haircut_trials),
          'haircut_sharpe',
        ),
        row(msg('Worst drop'), (r) => pctOrNa(r.outcome?.validation_max_drawdown), 'max_drawdown'),
        row(
          msg('Yearly return over the benchmark'),
          (r) => pctOrNa(r.outcome?.benchmark?.excess_cagr, true),
          'excess_cagr',
        ),
      ],
    },
    { title: msg('Robustness tests'), rows: testRows(a.run, b.run), marks: true },
    {
      title: msg('Settings picked'),
      rows: zipLines(settingLines(a.run, nameOf), settingLines(b.run, nameOf)),
      marks: true,
    },
    {
      title: msg('What was tested'),
      rows: zipLines(setupLines(a, scoredBy), setupLines(b, scoredBy)),
      marks: true,
    },
  ].filter((g) => g.rows.length);
}

/** What keeps the two from being compared figure by figure, in words. */
export function runNote(a: LedgerRunDetail, b: LedgerRunDetail): string | null {
  const notes = [
    a.start === b.start && a.end === b.end ? '' : t(OTHER_DATES),
    a.outcome && b.outcome
      ? ''
      : t('A run that did not finish, or is older than this page, has no test results or curve.'),
  ].filter(Boolean);
  return notes.length ? notes.join(' ') : null;
}
