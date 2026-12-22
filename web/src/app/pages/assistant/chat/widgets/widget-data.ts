/**
 * The data each widget kind carries (spec D15). The server shapes these from
 * tool results only, never from figures the model wrote (CHAT-GENUI-2); the
 * console only draws them. A payload that does not match falls back to the
 * event's markdown, so a widget is never blank (CHAT-GENUI-3).
 */
import type { JobStatus, LabRunView } from '../../../../api/models';

export type Cell = string | number | null;

export interface TableData {
  columns: string[];
  rows: Cell[][];
  /** Columns holding figures (right aligned, mono). Defaults to numeric cells. */
  numeric?: number[];
}

export interface PricePoint {
  /** Epoch ms or ISO date. */
  t: number | string;
  close: number;
}

export interface PriceChartData {
  ticker: string;
  interval: string;
  currency?: string;
  adjusted?: boolean;
  points: PricePoint[];
}

export interface PnlData {
  currency: string;
  items: { label: string; value: number | null }[];
}

export interface RunCardData {
  jobId?: string | null;
  /** The job kind (`lab_run`, `backtest`): a finished lab run loads its verdict. */
  kind?: string | null;
  runId?: string | null;
  strategy: string;
  status: JobStatus;
  trialsDone?: number | null;
  trialsBudget?: number | null;
  bestObjective?: number | null;
  objectiveName?: string | null;
  elapsedS?: number | null;
  etaS?: number | null;
  verdict?: 'passed' | 'failed' | 'not_run' | null;
  deflatedSharpe?: number | null;
  pbo?: number | null;
  trials?: number | null;
}

export interface EmptyData {
  /** "bars", "positions" */
  thing: string;
  /** "AAPL.US", "Core" */
  subject: string;
  /** The next step in words: "Fetch prices for it in Data". */
  nextStep: string;
  link?: string | null;
}

function isObj(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

const isCell = (c: unknown) => c === null || typeof c === 'string' || typeof c === 'number';

export function asTable(v: unknown): TableData | null {
  if (!isObj(v) || !Array.isArray(v['columns']) || !Array.isArray(v['rows'])) return null;
  const columns = v['columns'].filter((c): c is string => typeof c === 'string');
  if (!columns.length) return null;
  const rows = (v['rows'] as unknown[]).filter(
    (r): r is Cell[] => Array.isArray(r) && r.every(isCell),
  );
  const numeric = Array.isArray(v['numeric'])
    ? (v['numeric'] as unknown[]).filter((n): n is number => typeof n === 'number')
    : undefined;
  return { columns, rows, numeric };
}

export function asPriceChart(v: unknown): PriceChartData | null {
  if (!isObj(v) || typeof v['ticker'] !== 'string' || !Array.isArray(v['points'])) return null;
  const points = (v['points'] as unknown[]).filter(
    (p): p is PricePoint =>
      isObj(p) &&
      (typeof p['t'] === 'number' || typeof p['t'] === 'string') &&
      typeof p['close'] === 'number' &&
      Number.isFinite(p['close']),
  );
  return {
    ticker: v['ticker'],
    interval: typeof v['interval'] === 'string' ? v['interval'] : '1d',
    currency: typeof v['currency'] === 'string' ? v['currency'] : undefined,
    adjusted: v['adjusted'] !== false,
    points,
  };
}

export function asPnl(v: unknown): PnlData | null {
  if (!isObj(v) || !Array.isArray(v['items'])) return null;
  const items = (v['items'] as unknown[]).filter(
    (i): i is { label: string; value: number | null } =>
      isObj(i) &&
      typeof i['label'] === 'string' &&
      (i['value'] === null || typeof i['value'] === 'number'),
  );
  return { currency: typeof v['currency'] === 'string' ? v['currency'] : '', items };
}

export function asRunCard(v: unknown): RunCardData | null {
  if (!isObj(v) || typeof v['strategy'] !== 'string' || typeof v['status'] !== 'string')
    return null;
  return v as unknown as RunCardData;
}

/**
 * The verdict facts of a finished lab run, read from its stored result
 * (CHAT-GENUI-13): survival verdict, deflated Sharpe, PBO, trial count.
 */
export function labFacts(r: LabRunView): Partial<RunCardData> {
  const metric = (test: string, key: string): number | null => {
    const v = r.survival_reports.find((s) => s.test_id === test)?.metrics[key];
    return typeof v === 'number' && Number.isFinite(v) ? v : null;
  };
  return {
    verdict: r.verdict === 'pass' ? 'passed' : 'failed',
    deflatedSharpe: metric('deflated_sharpe', 'dsr'),
    pbo: metric('pbo', 'pbo'),
    trials: r.n_trials_run ?? null,
    bestObjective: r.best_score,
    runId: r.run_id || null,
  };
}

export function asEmpty(v: unknown): EmptyData | null {
  if (!isObj(v) || typeof v['thing'] !== 'string' || typeof v['subject'] !== 'string') return null;
  return {
    thing: v['thing'],
    subject: v['subject'],
    nextStep: typeof v['nextStep'] === 'string' ? v['nextStep'] : '',
    link: typeof v['link'] === 'string' ? v['link'] : null,
  };
}

/** Epoch ms or an ISO date as the chart's YYYY-MM-DD. */
export function isoDay(t: number | string): string {
  if (typeof t === 'string') return t.slice(0, 10);
  return new Date(t).toISOString().slice(0, 10);
}
