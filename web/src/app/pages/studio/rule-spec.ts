// The version 1 rules behind a rule draft (src/stonks/strategies/rules/spec.py):
// their shape and a few words for them. What a strategy is built of comes from
// the server's block catalogue, never from a list here (REQ-FLOW-API-2).

import { msg, t } from '../../core/i18n/translate';

export type PriceField = 'open' | 'high' | 'low' | 'close' | 'volume';
export type ComparisonOp = '<' | '<=' | '>' | '>=' | 'crosses_above' | 'crosses_below';
export type GroupType = 'all' | 'any';

export interface IndicatorDef {
  id: string;
  kind: string;
  period?: number;
  source?: PriceField;
}

export type Operand = { type: 'indicator'; id: string } | { type: 'constant'; value: number };

export interface CompareNode {
  type: 'compare';
  left: Operand;
  op: ComparisonOp;
  right: Operand;
}

export interface GroupNode {
  type: GroupType;
  conditions: ConditionNode[];
}

export interface NotNode {
  type: 'not';
  condition: ConditionNode;
}

export type ConditionNode = CompareNode | GroupNode | NotNode;

export interface RuleSpecDoc {
  version: 1;
  name: string;
  description: string;
  /** Why the rules should work (P1); left out until someone writes it. */
  hypothesis?: string;
  interval: string;
  universe: {
    asset_classes: string[];
    tickers?: string[] | null;
    /** The stored universe it chooses from, instead of tickers. */
    universe_id?: string | null;
  };
  indicators: IndicatorDef[];
  entry: ConditionNode;
  exit: ConditionNode | null;
  exit_when_entry_false: boolean;
  rank: { by: string; order: 'desc' | 'asc' };
  sizing: { max_positions: number; top_k?: number | null; allocation: number; own?: unknown };
  risk: { stop_loss_pct: number | null; take_profit_pct: number | null };
  // Unknown keys typed in the JSON view survive so the API can reject them.
  [extra: string]: unknown;
}

export const COMPARISON_OPS: readonly { value: ComparisonOp; label: string }[] = [
  { value: '<', label: '<' },
  { value: '<=', label: '≤' },
  { value: '>', label: '>' },
  { value: '>=', label: '≥' },
  { value: 'crosses_above', label: msg('crosses above') },
  { value: 'crosses_below', label: msg('crosses below') },
];

export const INTERVALS = ['1m', '5m', '15m', '30m', '1h', '4h', '12h', '1d', '1w'] as const;
/** Price fields in words. */
const PRICE_WORDS: Readonly<Record<PriceField, string>> = {
  open: msg('open'),
  high: msg('high'),
  low: msg('low'),
  close: msg('close'),
  volume: msg('volume'),
};
/** Candle sizes in words: `1d` reads "1 day" (NB-08). */
const INTERVAL_WORDS: Record<string, { one: string; unit: string }> = {
  '1m': { one: msg('1 minute'), unit: msg('minutes') },
  '5m': { one: msg('5 minutes'), unit: msg('5-minute candles') },
  '15m': { one: msg('15 minutes'), unit: msg('15-minute candles') },
  '30m': { one: msg('30 minutes'), unit: msg('30-minute candles') },
  '1h': { one: msg('1 hour'), unit: msg('hours') },
  '4h': { one: msg('4 hours'), unit: msg('4-hour candles') },
  '12h': { one: msg('12 hours'), unit: msg('12-hour candles') },
  '1d': { one: msg('1 day'), unit: msg('days') },
  '1w': { one: msg('1 week'), unit: msg('weeks') },
};

/** `1d` -> "1 day", `4h` -> "4 hours". */
export function intervalWord(code: string): string {
  const words = INTERVAL_WORDS[code];
  return words ? t(words.one) : code;
}

/**
 * A measure in words: `rsi` over 14 on daily candles reads "RSI over 14 days"
 * (NB-08). `name` is its name from the server's block catalogue: the console
 * keeps no list of its own (REQ-FLOW-API-2).
 */
export function indicatorWords(ind: IndicatorDef, interval: string, name: string): string {
  if (ind.period == null)
    return ind.source && ind.source !== 'close'
      ? t('{name} of {source}', { name, source: t(PRICE_WORDS[ind.source] ?? ind.source) })
      : name;
  const unit = t(INTERVAL_WORDS[interval]?.unit ?? msg('candles'));
  return t('{name} over {n} {unit}', { name, n: ind.period, unit });
}

type JsonObject = Record<string, unknown>;

function obj(value: unknown): JsonObject | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as JsonObject)
    : null;
}

// ---- documents ------------------------------------------------------------

/** A fresh spec: close above its 50-bar average, ranked by 20-bar momentum. */
export function blankSpec(name = ''): RuleSpecDoc {
  const above: CompareNode = {
    type: 'compare',
    left: { type: 'indicator', id: 'close' },
    op: '>',
    right: { type: 'indicator', id: 'sma50' },
  };
  return {
    version: 1,
    name,
    description: '',
    interval: '1d',
    universe: { asset_classes: ['equity'] },
    indicators: [
      { id: 'close', kind: 'close' },
      { id: 'sma50', kind: 'sma', period: 50 },
      { id: 'roc20', kind: 'roc', period: 20 },
    ],
    entry: {
      type: 'all',
      conditions: [above],
    },
    exit: { ...above, op: '<' },
    exit_when_entry_false: false,
    rank: { by: 'roc20', order: 'desc' },
    sizing: { max_positions: 5, allocation: 1 },
    risk: { stop_loss_pct: null, take_profit_pct: null },
  };
}

/**
 * Fill in anything a stored or hand-edited spec leaves out so the builder
 * can render it. Values that are present are kept as they are (even when
 * invalid) so the API can point at them; unknown keys are kept too.
 */
export function toDoc(raw: unknown): RuleSpecDoc {
  const src = obj(raw) ?? {};
  const base = blankSpec();
  const universe = obj(src['universe']);
  const rank = obj(src['rank']);
  const sizing = obj(src['sizing']);
  const risk = obj(src['risk']);
  return {
    ...base,
    ...src,
    version: 1,
    name: typeof src['name'] === 'string' ? src['name'] : '',
    description: typeof src['description'] === 'string' ? src['description'] : '',
    interval: typeof src['interval'] === 'string' ? src['interval'] : '1d',
    universe: {
      ...universe,
      asset_classes: Array.isArray(universe?.['asset_classes'])
        ? (universe['asset_classes'] as string[])
        : ['equity'],
    },
    indicators: Array.isArray(src['indicators'])
      ? (src['indicators'] as IndicatorDef[])
      : base.indicators,
    entry: (obj(src['entry']) as ConditionNode | null) ?? base.entry,
    exit: 'exit' in src ? ((obj(src['exit']) as ConditionNode | null) ?? null) : null,
    exit_when_entry_false: src['exit_when_entry_false'] === true,
    rank: { order: 'desc', ...rank, by: typeof rank?.['by'] === 'string' ? rank['by'] : '' },
    sizing: { ...base.sizing, ...sizing } as RuleSpecDoc['sizing'],
    risk: { ...base.risk, ...risk } as RuleSpecDoc['risk'],
  };
}
