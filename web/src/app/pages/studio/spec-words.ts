import { MISSING, formatNumber, formatPercent } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import type { MeasureName } from './block-names';
import {
  COMPARISON_OPS,
  type ConditionNode,
  type Operand,
  type RuleSpecDoc,
  indicatorWords,
  toDoc,
} from './rule-spec';

/** A rule spec as short lines a trader reads, for a list or a comparison. */
export interface SpecLine {
  label: string;
  text: string;
}

/** "RSI over 14 days < 30 and Close > Moving average over 50 days". */
export function conditionWords(
  node: ConditionNode | null,
  names: Readonly<Record<string, string>>,
  nested = false,
): string {
  if (!node) return MISSING;
  const operand = (o: Operand) =>
    o.type === 'constant' ? formatNumber(o.value) : (names[o.id] ?? o.id);
  switch (node.type) {
    case 'compare': {
      const op = COMPARISON_OPS.find((x) => x.value === node.op)?.label ?? node.op;
      return `${operand(node.left)} ${t(op)} ${operand(node.right)}`;
    }
    case 'not':
      return t('not ({rule})', { rule: conditionWords(node.condition, names) });
    case 'all':
    case 'any': {
      const parts = node.conditions.map((c) => conditionWords(c, names, true));
      const text = parts.join(` ${node.type === 'all' ? t('and') : t('or')} `);
      return nested && parts.length > 1 ? `(${text})` : text;
    }
    default:
      return MISSING;
  }
}

function exitWords(doc: RuleSpecDoc, names: Readonly<Record<string, string>>): string {
  const parts = [
    doc.exit ? conditionWords(doc.exit, names) : '',
    doc.exit_when_entry_false ? t('the buy rule stops being true') : '',
  ].filter(Boolean);
  return parts.length ? parts.join(` ${t('or')} `) : MISSING;
}

function stopWords(doc: RuleSpecDoc): string {
  const risk = doc.risk as Record<string, number | null | undefined>;
  const pct = (v: number) => formatPercent(v, { digits: 1 });
  const parts = [
    risk['stop_loss_pct'] ? t('stop loss {pct}', { pct: pct(risk['stop_loss_pct']) }) : '',
    risk['take_profit_pct'] ? t('take profit {pct}', { pct: pct(risk['take_profit_pct']) }) : '',
    risk['trailing_stop_vol_multiple']
      ? t('trailing stop {n}x volatility', { n: formatNumber(risk['trailing_stop_vol_multiple']) })
      : '',
    risk['trailing_stop_atr_multiple']
      ? t('trailing stop {n}x ATR', { n: formatNumber(risk['trailing_stop_atr_multiple']) })
      : '',
  ].filter(Boolean);
  return parts.length ? parts.join(', ') : MISSING;
}

/** What a pair buys and sells on, in its own words, or null for other rules. */
function pairWords(doc: RuleSpecDoc): { buy: string; sell: string } | null {
  const limit = (node: ConditionNode | null) =>
    node?.type === 'compare' && node.right.type === 'constant'
      ? formatPercent(Math.abs(node.right.value), { digits: 1 })
      : null;
  const open = limit(doc.entry);
  const first = doc.exit?.type === 'any' ? doc.exit.conditions[0] : doc.exit;
  const close = limit(first);
  if (!doc['pair'] || !open || !close) return null;
  return {
    buy: t('one of the two fell behind by {open}', { open }),
    sell: t('the gap is under {close}', { close }),
  };
}

/** The rules of a spec, one line each: buy, sell, ranking, positions, stops. */
export function specLines(raw: unknown, nameOf: MeasureName): SpecLine[] {
  const doc = toDoc(raw);
  const names = Object.fromEntries(
    doc.indicators.map((i) => [i.id, indicatorWords(i, doc.interval, nameOf(i.kind))]),
  );
  const { max_positions, top_k, allocation } = doc.sizing;
  const sizing = [
    t('at most {n}', { n: formatNumber(max_positions, { digits: 0 }) }),
    top_k ? t('{n} new at a time', { n: formatNumber(top_k, { digits: 0 }) }) : '',
    doc.sizing.own ? t('a size worked out for each stock') : '',
    t('{pct} of the money', { pct: formatPercent(allocation, { digits: 0 }) }),
  ].filter(Boolean);
  const pair = pairWords(doc);
  return [
    { label: msg('Buy when'), text: pair?.buy ?? conditionWords(doc.entry, names) },
    { label: msg('Sell when'), text: pair?.sell ?? exitWords(doc, names) },
    {
      label: msg('Ranked by'),
      text: t(
        doc.rank.order === 'asc' ? msg('{name}, lowest first') : msg('{name}, highest first'),
        {
          name: names[doc.rank.by] ?? doc.rank.by,
        },
      ),
    },
    { label: msg('Positions'), text: sizing.join(', ') },
    { label: msg('Stops'), text: stopWords(doc) },
  ];
}
