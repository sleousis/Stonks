import type { BacktestResult, Job } from '../../api/models';
import { formatNumber } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { presetWord } from '../../shared/cost-words';
import {
  type CompareGroup,
  type CompareRow,
  type CompareSide,
  OTHER_DATES,
  sharpeWithTries,
} from '../../shared/lab-results/compare-results';
import {
  TOO_FEW,
  benchmarkName,
  coveredDays,
  numOrNa,
  pctOrNa,
} from '../../shared/lab-results/result-figures';
import { settingLabel, settingText } from '../../shared/lab-results/trial-settings';
import type { MeasureName } from './block-names';
import { intervalWord } from './rule-spec';
import { type SpecLine, specLines } from './spec-words';

/** A finished backtest job of a draft with its place in the draft's history. */
export interface DraftBacktest {
  number: number;
  job: Job;
  result: BacktestResult;
}

interface Request {
  universe?: string[];
  cost_model?: unknown;
  slippage_bps?: number;
  fee_per_trade?: number;
}

/** The test settings of the job: a code draft's job nests its request. */
function requestOf(job: Job): Request {
  return ((job.params['request'] as Request | undefined) ?? job.params) as Request;
}

function costWords(r: Request): string {
  if (typeof r.cost_model === 'string') return presetWord(r.cost_model);
  if (r.cost_model) return t('Custom');
  if (r.slippage_bps || r.fee_per_trade)
    return t("{bps} bps slippage, {fee} per trade in each price's currency", {
      bps: formatNumber(r.slippage_bps ?? 0),
      fee: formatNumber(r.fee_per_trade ?? 0),
    });
  return t('As set by the admin');
}

/** The rules a backtest ran: a rule draft's spec, or a code draft's settings. */
function ruleLines(job: Job, nameOf: MeasureName): SpecLine[] {
  const strategy = job.params['strategy'] as { params?: { spec?: unknown } } | undefined;
  if (strategy?.params?.spec) return specLines(strategy.params.spec, nameOf);
  const params = (job.params['params'] ?? {}) as Record<string, unknown>;
  return Object.entries(params).map(([k, v]) => ({ label: settingLabel(k), text: settingText(v) }));
}

/** Two lists of lines as rows, a line only one side has shown as missing on the other. */
export function zipLines(a: readonly SpecLine[], b: readonly SpecLine[]): CompareRow[] {
  const labels = [...new Set([...a, ...b].map((l) => l.label))];
  const text = (lines: readonly SpecLine[], label: string) =>
    lines.find((l) => l.label === label)?.text ?? '';
  return labels.map((label) => ({ label, a: text(a, label), b: text(b, label) }));
}

export function backtestSide(x: DraftBacktest): CompareSide {
  const r = x.result;
  return {
    name: t('Backtest {n}', { n: x.number }),
    interval: r.interval,
    equity: r.equity,
    benchmark:
      r.benchmark && r.benchmark_equity?.length
        ? { name: benchmarkName(r.benchmark), equity: r.benchmark_equity }
        : null,
  };
}

/** A yearly figure or a Sharpe, unless the trades are too few to judge (REQ-FLOW-HONEST-10). */
function judged(r: BacktestResult, text: () => string): string {
  return r.summary?.judged === false ? t(TOO_FEW) : text();
}

/** The figures, the rules and the test setup of two backtests of one draft. */
export function backtestGroups(
  a: DraftBacktest,
  b: DraftBacktest,
  tries: number,
  nameOf: MeasureName,
): CompareGroup[] {
  const row = (label: string, value: (r: BacktestResult) => string, help?: string): CompareRow => ({
    label,
    a: value(a.result),
    b: value(b.result),
    help,
  });
  const setup = (x: DraftBacktest): SpecLine[] => {
    const request = requestOf(x.job);
    return [
      { label: msg('Tickers'), text: (request.universe ?? []).join(', ') },
      {
        label: msg('Dates'),
        text: t('{start} to {end}', coveredDays(x.result)),
      },
      { label: msg('Each candle is'), text: intervalWord(x.result.interval) },
      { label: msg('Costs'), text: costWords(request) },
    ];
  };
  return [
    {
      title: msg('Results'),
      rows: [
        row(msg('Total return'), (r) => pctOrNa(r.final_return, true), 'total_return'),
        row(msg('Yearly return'), (r) => judged(r, () => pctOrNa(r.cagr, true)), 'cagr'),
        row('Sharpe', (r) => judged(r, () => sharpeWithTries(r.sharpe, tries)), 'sharpe'),
        row(msg('Worst drop'), (r) => pctOrNa(r.max_drawdown), 'max_drawdown'),
        row(msg('Trades'), (r) => numOrNa(r.trade_count, 0)),
        row(
          msg('Yearly return over the benchmark'),
          (r) => judged(r, () => pctOrNa(r.benchmark?.excess_cagr, true)),
          'excess_cagr',
        ),
      ],
    },
    {
      title: msg('Rules'),
      rows: zipLines(ruleLines(a.job, nameOf), ruleLines(b.job, nameOf)),
      marks: true,
    },
    { title: msg('Test setup'), rows: zipLines(setup(a), setup(b)), marks: true },
  ].filter((g) => g.rows.length);
}

export function backtestNote(a: DraftBacktest, b: DraftBacktest): string | null {
  return a.result.start === b.result.start && a.result.end === b.result.end ? null : t(OTHER_DATES);
}
