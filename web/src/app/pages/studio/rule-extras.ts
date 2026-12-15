// Two optional parts of a RuleSpec the builder edits: values the lab run may
// tune (REQ-STRAT-STUDIO-20) and the market filter on new buys
// (REQ-STRAT-STUDIO-21). Pure helpers over the document, shared by the
// builder and its tests. The API is the validator of record.

import type { IndicatorKind, RuleSpecDoc } from './rule-spec';

/** At most this many values per draft (owner decision STRAT6). */
export const MAX_TUNABLES = 3;

export interface TunableDef {
  path: string;
  low: number;
  high: number;
}

/** The market filter's two signs, in the spec's regime condition shape. */
export interface TrendSign {
  kind: 'price_trend';
  ticker: string;
  sma: number;
}

export interface VixSign {
  kind: 'macro';
  indicator: 'vix_spot';
  transform: 'level';
  threshold: number;
  risk_off_when: 'above';
  publication_lag_days: number;
  max_staleness_days: number;
}

type Sign = Record<string, unknown>;

export interface RegimeDef {
  conditions: Sign[];
  k?: number;
}

export const DEFAULT_TREND: TrendSign = { kind: 'price_trend', ticker: 'SPY.US', sma: 200 };
export const DEFAULT_VIX_LEVEL = 30;

function vixSign(level: number): VixSign {
  return {
    kind: 'macro',
    indicator: 'vix_spot',
    transform: 'level',
    threshold: level,
    risk_off_when: 'above',
    publication_lag_days: 0,
    max_staleness_days: 5,
  };
}

// ---- tunables ---------------------------------------------------------------

export function periodPath(index: number): string {
  return `indicators[${index}].period`;
}

export function tunablesOf(doc: RuleSpecDoc): TunableDef[] {
  return Array.isArray(doc['tunables']) ? (doc['tunables'] as TunableDef[]) : [];
}

/** The document without `key`. */
function omit(doc: RuleSpecDoc, key: string): RuleSpecDoc {
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(doc)) if (k !== key) out[k] = v;
  return out as RuleSpecDoc;
}

function withTunables(doc: RuleSpecDoc, list: TunableDef[]): RuleSpecDoc {
  const rest = omit(doc, 'tunables');
  return list.length ? { ...rest, tunables: list } : rest;
}

export function tunableFor(doc: RuleSpecDoc, index: number): TunableDef | undefined {
  return tunablesOf(doc).find((t) => t.path === periodPath(index));
}

/** A range around the period, inside the kind's bounds: half to one and a half times. */
export function defaultRange(period: number, bounds: { min: number; max: number }) {
  let low = Math.max(bounds.min, Math.floor(period / 2));
  let high = Math.min(bounds.max, Math.ceil(period * 1.5));
  if (high <= low) high = Math.min(bounds.max, low + 1);
  if (high <= low) low = Math.max(bounds.min, high - 1);
  return { low, high };
}

/** Mark (or unmark) an indicator's period as tunable. */
export function tuneIndicator(
  doc: RuleSpecDoc,
  index: number,
  on: boolean,
  kinds: readonly IndicatorKind[],
): RuleSpecDoc {
  const path = periodPath(index);
  const rest = tunablesOf(doc).filter((t) => t.path !== path);
  if (!on) return withTunables(doc, rest);
  const ind = doc.indicators[index];
  const bounds = kinds.find((k) => k.kind === ind?.kind)?.period;
  if (!ind || !bounds || typeof ind.period !== 'number' || rest.length >= MAX_TUNABLES) {
    return withTunables(doc, rest);
  }
  return withTunables(doc, [...rest, { path, ...defaultRange(ind.period, bounds) }]);
}

export function setTuneRange(
  doc: RuleSpecDoc,
  index: number,
  key: 'low' | 'high',
  value: number,
): RuleSpecDoc {
  const path = periodPath(index);
  return withTunables(
    doc,
    tunablesOf(doc).map((t) => (t.path === path ? { ...t, [key]: value } : t)),
  );
}

/**
 * After an indicator is removed: its tunable goes, and the paths of the
 * indicators after it move up one, so each still names the same indicator.
 */
export function dropIndicatorTunables(doc: RuleSpecDoc, removed: number): RuleSpecDoc {
  const out: TunableDef[] = [];
  for (const t of tunablesOf(doc)) {
    const m = /^indicators\[(\d+)\](.*)$/.exec(t.path);
    if (!m) {
      out.push(t);
      continue;
    }
    const i = Number(m[1]);
    if (i === removed) continue;
    out.push(i > removed ? { ...t, path: `indicators[${i - 1}]${m[2]}` } : t);
  }
  return withTunables(doc, out);
}

/** Tunables of indicator periods that no longer have a period (the kind changed). */
export function pruneTunables(doc: RuleSpecDoc): RuleSpecDoc {
  const list = tunablesOf(doc).filter((t) => {
    const m = /^indicators\[(\d+)\]\.period$/.exec(t.path);
    return !m || typeof doc.indicators[Number(m[1])]?.period === 'number';
  });
  return list.length === tunablesOf(doc).length ? doc : withTunables(doc, list);
}

// ---- market filter ------------------------------------------------------------

export function regimeOf(doc: RuleSpecDoc): RegimeDef | null {
  const r = doc['regime'];
  return r && typeof r === 'object' && Array.isArray((r as RegimeDef).conditions)
    ? (r as RegimeDef)
    : null;
}

export function trendOf(doc: RuleSpecDoc): TrendSign | null {
  const c = regimeOf(doc)?.conditions.find((x) => x['kind'] === 'price_trend');
  return c ? (c as unknown as TrendSign) : null;
}

export function vixOf(doc: RuleSpecDoc): number | null {
  const c = regimeOf(doc)?.conditions.find(
    (x) => x['kind'] === 'macro' && x['indicator'] === 'vix_spot',
  );
  return c ? Number(c['threshold']) : null;
}

function withSigns(doc: RuleSpecDoc, conditions: Sign[]): RuleSpecDoc {
  const rest = omit(doc, 'regime');
  // Either sign shuts the gate: k = 1.
  return conditions.length ? { ...rest, regime: { conditions, k: 1 } } : rest;
}

function others(doc: RuleSpecDoc, isMine: (c: Sign) => boolean): Sign[] {
  return (regimeOf(doc)?.conditions ?? []).filter((c) => !isMine(c));
}

const isTrend = (c: Sign) => c['kind'] === 'price_trend';
const isVix = (c: Sign) => c['kind'] === 'macro' && c['indicator'] === 'vix_spot';

/** Turn the "market above its average" sign on or off, or change it. */
export function setTrend(doc: RuleSpecDoc, sign: TrendSign | null): RuleSpecDoc {
  const rest = others(doc, isTrend);
  return withSigns(doc, sign ? [{ ...sign }, ...rest] : rest);
}

/** Turn the "VIX at or below a level" sign on or off, or change its level. */
export function setVix(doc: RuleSpecDoc, level: number | null): RuleSpecDoc {
  const rest = others(doc, isVix);
  return withSigns(doc, level === null ? rest : [...rest, { ...vixSign(level) }]);
}
