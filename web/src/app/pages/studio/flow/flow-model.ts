// What the step list and the map draw from a strategy made of blocks, as pure
// functions over the server's document and catalogue (visual-studio.md
// sections 6, 7 and 15). Nothing here keeps a block list of its own: kinds,
// inputs, settings and words all come from GET /api/studio/blocks.

import type {
  BlockCatalogue,
  CatalogueBlock,
  CatalogueSetting,
  FlowBlock,
  FlowCheck,
  FlowDocument,
  FlowEditRequest,
  FlowNote,
  FlowProblem,
  Text,
} from '../../../api/models';
import { activeLanguage } from '../../../core/i18n/language';
import { msg, t } from '../../../core/i18n/translate';
import { triesOf } from './ranges';

export type FlowEdit = FlowEditRequest['edits'][number];
export type Lane = CatalogueBlock['lane'];
export type FlowType = CatalogueBlock['outputs'][number];
export type BlockState =
  'off' | 'not_used' | 'needs_setup' | 'failed' | 'check_this' | 'updating' | 'ready';
/** What a rule feeds: Buy when, Sell when, or nothing yet. */
export type RuleRole = 'buy' | 'sell' | null;

/** The order the strategy works in, top to bottom (REQ-FLOW-STEP-2). */
export const LANES: readonly Lane[] = ['choose_from', 'measure', 'decide', 'how_much', 'holdings'];

/** The same pattern as the server's block id. */
const ID = /^[A-Za-z_][A-Za-z0-9_]{0,31}$/;

/** A text from the server in the console language. */
export function say(text: Text | null | undefined): string {
  if (!text) return '';
  return activeLanguage() === 'el' ? text.el || text.en : text.en;
}

/** The catalogue by kind. */
export function kinds(catalogue: BlockCatalogue | null): ReadonlyMap<string, CatalogueBlock> {
  return new Map((catalogue?.blocks ?? []).map((b) => [b.kind, b]));
}

export function blocksOf(doc: FlowDocument | null): FlowBlock[] {
  return doc?.blocks ?? [];
}

/** The id of the block feeding `input` of `block`, or null. */
export function source(block: FlowBlock, input: string): string | null {
  const v = block.in?.[input];
  return typeof v === 'string' ? v : null;
}

/** The connections into a block, as `[input, from]`. */
export function inputsOf(block: FlowBlock): [string, string][] {
  return Object.entries(block.in ?? {}).filter((e): e is [string, string] => {
    return typeof e[1] === 'string';
  });
}

/** Whether a rule feeds Buy when or Sell when of a Hold block. */
export function roleOf(doc: FlowDocument | null, id: string): RuleRole {
  for (const b of blocksOf(doc)) {
    if (source(b, 'buy') === id) return 'buy';
    if (source(b, 'sell') === id) return 'sell';
  }
  return null;
}

export interface StepRow {
  block: FlowBlock;
  /** Null for a kind this server does not know. */
  kind: CatalogueBlock | null;
  role: RuleRole;
}

export interface StepLane {
  lane: Lane;
  rows: StepRow[];
}

/**
 * The blocks lane by lane in the order the strategy works. In Decide the buy
 * rules come first, then the sell rules, then the rest, so the list reads
 * like the strategy is said.
 */
export function stepLanes(doc: FlowDocument | null, catalogue: BlockCatalogue | null): StepLane[] {
  const byKind = kinds(catalogue);
  const rank: Record<string, number> = { buy: 0, sell: 1 };
  return LANES.map((lane) => {
    const rows = blocksOf(doc)
      .map((block) => ({
        block,
        kind: byKind.get(block.kind) ?? null,
        role: roleOf(doc, block.id),
      }))
      .filter((r) => (r.kind?.lane ?? 'measure') === lane);
    if (lane === 'decide') {
      rows.sort((a, b) => (rank[a.role ?? ''] ?? 2) - (rank[b.role ?? ''] ?? 2));
    }
    return { lane, rows };
  });
}

/** Problems that name this block, the worst first. */
export function problemsOf(check: FlowCheck | null, id: string): FlowProblem[] {
  const order = { refused: 0, unfinished: 1, warning: 2 } as const;
  return (check?.problems ?? [])
    .filter((p) => p.blocks.includes(id))
    .sort((a, b) => order[a.weight] - order[b.weight]);
}

/**
 * The one state a block shows, the first that applies (design section 15).
 * Failed and Updating join with the stages that can cause them.
 */
export function stateOf(check: FlowCheck | null, id: string): BlockState {
  if (check?.off?.includes(id)) return 'off';
  if (check?.unused.includes(id)) return 'not_used';
  const problems = problemsOf(check, id);
  if (problems.some((p) => p.weight !== 'warning')) return 'needs_setup';
  if (problems.length) return 'check_this';
  return 'ready';
}

/** The words of a state, from the catalogue. */
export function stateName(catalogue: BlockCatalogue | null, state: BlockState): string {
  return say(catalogue?.states.find((s) => s.id === state)?.name) || state;
}

/** What to say beside each block and beside every result, by block (REQ-FLOW-BLOCK-16). */
export function notesOf(notes: readonly FlowNote[] | undefined): Map<string, string[]> {
  const out = new Map<string, string[]>();
  for (const n of notes ?? []) out.set(n.block, [...(out.get(n.block) ?? []), say(n.text)]);
  return out;
}

// ---- names -------------------------------------------------------------------

/** The name a person reads for a block: a rule says what it feeds. */
export function nameOf(row: Pick<StepRow, 'block' | 'kind' | 'role'>): string {
  if (row.block.kind === 'decide.when') {
    if (row.role === 'buy') return t('Buy when');
    if (row.role === 'sell') return t('Sell when');
  }
  return say(row.kind?.name) || row.block.kind;
}

/** A short name of a block, to pick it as one side of a condition. */
export function shortName(
  doc: FlowDocument | null,
  catalogue: BlockCatalogue | null,
  id: string,
): string {
  const block = blocksOf(doc).find((b) => b.id === id);
  if (!block) return id;
  const kind = kinds(catalogue).get(block.kind) ?? null;
  const name = say(kind?.name) || block.kind;
  const period = block.set?.['period'];
  // Two averages read apart by their length: "Average price, 50 days".
  const same = blocksOf(doc).filter((b) => b.kind === block.kind).length > 1;
  if (same && typeof period === 'number') {
    return t('{name}, {length}', { name, length: lengthWords(period, doc, block.set?.['every']) });
  }
  if (same) return `${name} (${id})`;
  return name;
}

function interval(doc: FlowDocument | null): string {
  return doc?.decides?.interval ?? '1d';
}

/** "14 days" on a daily strategy, "14 candles" on any other, and "14 weeks"
 * for a measure that reads weekly candles (REQ-FLOW-BLOCK-5). */
export function lengthWords(n: number, doc: FlowDocument | null, every?: unknown): string {
  if (every === '1w') return n === 1 ? t('1 week') : t('{n} weeks', { n });
  if (every === '1mo') return n === 1 ? t('1 month') : t('{n} months', { n });
  if (interval(doc) === '1d') return n === 1 ? t('1 day') : t('{n} days', { n });
  return n === 1 ? t('1 candle') : t('{n} candles', { n });
}

/** "Over the last 14 days.", whole, so each language can say it its own way. */
function overTheLast(n: number, doc: FlowDocument | null, every: unknown): string {
  if (every === '1w')
    return n === 1 ? t('Over the last week.') : t('Over the last {n} weeks.', { n });
  if (every === '1mo') {
    return n === 1 ? t('Over the last month.') : t('Over the last {n} months.', { n });
  }
  if (interval(doc) === '1d') {
    return n === 1 ? t('Over the last day.') : t('Over the last {n} days.', { n });
  }
  return n === 1 ? t('Over the last candle.') : t('Over the last {n} candles.', { n });
}

/** A share such as 0.08 as "8%". */
export function percent(value: number): string {
  const n = Math.round(value * 10000) / 100;
  return `${n}%`;
}

/** A setting's value as a person reads it. */
export function valueWords(
  setting: CatalogueSetting,
  value: unknown,
  doc: FlowDocument | null,
): string {
  if (value === null || value === undefined || value === '') return t('not set');
  if (setting.choices) {
    const ids = Array.isArray(value) ? value : [value];
    return ids
      .map((v) => say(setting.choices?.find((c) => c.id === v)?.name) || String(v))
      .join(', ');
  }
  if (typeof value === 'boolean') return value ? t('yes') : t('no');
  if (typeof value === 'number') {
    if (setting.unit === 'candles') return lengthWords(value, doc);
    if (setting.unit === 'share') return percent(value);
    if (setting.unit === 'times') return value === 1 ? t('1 time') : t('{n} times', { n: value });
    if (setting.unit === 'names') return value === 1 ? t('1 stock') : t('{n} stocks', { n: value });
    return String(value);
  }
  if (Array.isArray(value)) return listWords(value.map(String));
  return String(value);
}

/** "AAPL.US, MSFT.US and 3 more". */
export function listWords(items: string[], shown = 3): string {
  if (items.length <= shown) return items.join(', ');
  return t('{names} and {n} more', {
    names: items.slice(0, shown).join(', '),
    n: items.length - shown,
  });
}

// ---- conditions ----------------------------------------------------------------

/** A comparison row: an input or a number on each side. */
export type Row = [string | number, string, string | number];
/** A row, or a nested group. */
export type Part = Row | { all: Part[] } | { any: Part[] } | { not: Part };
export type Form = 'all' | 'any' | 'not' | 'is';

export const OPS: readonly { id: string; words: string }[] = [
  { id: '<', words: msg('is under') },
  { id: '<=', words: msg('is at most') },
  { id: '>', words: msg('is over') },
  { id: '>=', words: msg('is at least') },
  { id: 'crosses_above', words: msg('rises above') },
  { id: 'crosses_below', words: msg('falls under') },
];

export function isRow(part: unknown): part is Row {
  return Array.isArray(part) && part.length === 3;
}

/**
 * The conditions of a rule as one group the editor can show: a bare `is`
 * row becomes a group of one, so a person always adds to a list.
 */
export function rulePart(set: Record<string, unknown> | undefined): {
  form: 'all' | 'any' | 'not';
  rows: Part[];
} {
  const s = set ?? {};
  if (Array.isArray(s['any'])) return { form: 'any', rows: s['any'] as Part[] };
  if (s['not'] !== undefined && s['not'] !== null) return { form: 'not', rows: [s['not'] as Part] };
  if (Array.isArray(s['is'])) return { form: 'all', rows: [s['is'] as Row] };
  return { form: 'all', rows: Array.isArray(s['all']) ? (s['all'] as Part[]) : [] };
}

/** Settings that hold `rows` under `form`, with every other form cleared. */
export function ruleSettings(form: 'all' | 'any' | 'not', rows: Part[]): Record<string, unknown> {
  const out: Record<string, unknown> = { all: null, any: null, not: null, is: null };
  if (form === 'not') out['not'] = rows[0] ?? null;
  else out[form] = rows;
  return out;
}

/** Every input name a group of rows reads. */
export function namesRead(rows: readonly Part[]): Set<string> {
  const found = new Set<string>();
  const stack: unknown[] = [...rows];
  while (stack.length) {
    const part = stack.pop();
    if (isRow(part)) {
      for (const side of [part[0], part[2]]) if (typeof side === 'string') found.add(side);
    } else if (part && typeof part === 'object') {
      for (const v of Object.values(part as Record<string, unknown>)) {
        if (Array.isArray(v)) stack.push(...(v as unknown[]));
        else stack.push(v);
      }
    }
  }
  return found;
}

/** A row in words: "“RSI (0 to 100)” is under 30". */
export function rowWords(
  row: Row,
  rule: FlowBlock,
  doc: FlowDocument | null,
  catalogue: BlockCatalogue | null,
): string {
  const side = (v: string | number): string => {
    if (typeof v === 'number') return String(v);
    const from = source(rule, v);
    // In quotes: a block's name keeps its own form inside a sentence.
    return from ? t('“{name}”', { name: shortName(doc, catalogue, from) }) : t('(not connected)');
  };
  const both = { a: side(row[0]), b: side(row[2]) };
  // One whole clause per comparison, so each language orders it its own way.
  switch (row[1]) {
    case '<':
      return t('{a} is under {b}', both);
    case '<=':
      return t('{a} is at most {b}', both);
    case '>':
      return t('{a} is over {b}', both);
    case '>=':
      return t('{a} is at least {b}', both);
    case 'crosses_above':
      return t('{a} rises above {b}', both);
    case 'crosses_below':
      return t('{a} falls under {b}', both);
    default:
      return `${both.a} ${row[1]} ${both.b}`;
  }
}

function partWords(
  part: Part,
  rule: FlowBlock,
  doc: FlowDocument | null,
  catalogue: BlockCatalogue | null,
): string {
  if (isRow(part)) return rowWords(part, rule, doc, catalogue);
  if ('not' in part)
    return t('not ({inner})', { inner: partWords(part.not, rule, doc, catalogue) });
  const [form, rows] = 'all' in part ? ['all', part.all] : ['any', part.any];
  return groupWords(form as 'all' | 'any', rows, rule, doc, catalogue, true);
}

/** Whole clauses as one list, by the list rules of the console language. */
function clauses(parts: string[], type: 'conjunction' | 'disjunction'): string {
  const locale = activeLanguage() === 'el' ? 'el' : 'en-GB';
  return new Intl.ListFormat(locale, { style: 'long', type }).format(parts);
}

function groupWords(
  form: 'all' | 'any',
  rows: readonly Part[],
  rule: FlowBlock,
  doc: FlowDocument | null,
  catalogue: BlockCatalogue | null,
  nested: boolean,
): string {
  const parts = rows.map((r) => partWords(r, rule, doc, catalogue));
  const joined = clauses(parts, form === 'all' ? 'conjunction' : 'disjunction');
  return nested && parts.length > 1 ? `(${joined})` : joined;
}

// ---- one sentence per block -----------------------------------------------------

/**
 * What a block does with its settings, in one plain sentence
 * (REQ-FLOW-STEP-2), then what the lab may try of it (REQ-STRAT-STUDIO-20).
 */
export function sentenceOf(
  block: FlowBlock,
  doc: FlowDocument | null,
  catalogue: BlockCatalogue | null,
): string {
  return [settingsSentence(block, doc, catalogue), ...triesOf(block, doc, catalogue)].join(' ');
}

function settingsSentence(
  block: FlowBlock,
  doc: FlowDocument | null,
  catalogue: BlockCatalogue | null,
): string {
  const kind = kinds(catalogue).get(block.kind);
  if (!kind) return t('A block this version of Stonks does not know.');
  const set = block.set ?? {};
  const value = (name: string): unknown => {
    const s = kind.settings.find((x) => x.name === name);
    return name in set ? set[name] : s?.default;
  };
  switch (kind.lane) {
    case 'choose_from': {
      const classes = kind.settings.find((s) => s.name === 'asset_classes');
      if (block.kind === 'names.stored') {
        const list = value('universe');
        return typeof list === 'string' && list
          ? t('The members of {list}, as they were on each day.', { list })
          : t('No list picked yet.');
      }
      const tickers = value('tickers');
      const what = classes ? valueWords(classes, value('asset_classes'), doc) : '';
      if (Array.isArray(tickers)) {
        return tickers.length
          ? t('{what}: {names}.', { names: listWords(tickers.map(String)), what })
          : t('No stocks typed yet.');
      }
      return t('Everything the daily trading run trades: {what}.', { what });
    }
    case 'measure': {
      const every = value('every');
      if (block.kind === 'measure.formula')
        return formulaWords(value('factor'), value('expression'), every);
      if (block.kind === 'measure.score') {
        const from = source(block, 'number');
        if (!from) return say(kind.sentence);
        const what = shortName(doc, catalogue, from);
        return value('how') === 'distance'
          ? t('How far “{what}” stands from the average of all stocks that day.', { what })
          : t('The place of “{what}” among all stocks that day, from 0 to 1.', { what });
      }
      if (block.kind === 'measure.forecast') {
        const model = kind.settings.find((s) => s.name === 'model');
        const ahead = Number(value('horizon'));
        return t('What “{model}” expects, {time} ahead.', {
          model: model ? valueWords(model, value('model'), doc) : '',
          time: lengthWords(ahead, doc),
        });
      }
      // "Over the last 14 days.", then one sentence per setting changed from its default.
      const parts: string[] = [];
      for (const st of kind.settings.filter((x) => !x.stamped)) {
        const v = value(st.name);
        if (st.name === 'every') {
          // The length already says it: "over the last 14 weeks".
          if (v && !kind.settings.some((x) => x.name === 'period')) {
            parts.push(v === '1mo' ? t('Reads monthly candles.') : t('Reads weekly candles.'));
          }
        } else if (st.unit === 'candles' && typeof v === 'number' && st.name === 'period') {
          parts.push(overTheLast(v, doc, every));
        } else if (v !== st.default) {
          parts.push(
            t('{setting}: {value}.', { setting: say(st.label), value: valueWords(st, v, doc) }),
          );
        }
      }
      return parts.length ? parts.join(' ') : say(kind.sentence);
    }
    case 'decide': {
      if (block.kind === 'decide.when') {
        const { form, rows } = rulePart(set);
        if (!rows.length) return t('No condition yet.');
        if (form === 'not') {
          return t('When this is not true: {words}.', {
            words: partWords(rows[0], block, doc, catalogue),
          });
        }
        return `${capital(groupWords(form, rows, block, doc, catalogue, false))}.`;
      }
      if (block.kind === 'decide.hold') return holdWords(block, kind, doc, catalogue);
      if (block.kind === 'decide.pairs') {
        const words = t(
          'Buys the one that fell behind by {open}, and sells once the gap is under {close}.',
          { open: percent(Number(value('open_at'))), close: percent(Number(value('close_at'))) },
        );
        return value('also_short') === true
          ? `${words} ${t('It also sells the other one short.')}`
          : words;
      }
      if (block.kind === 'decide.market') {
        const words = marketWords({
          market_above_average: value('above_average'),
          market_ticker: value('ticker'),
          market_average: value('average'),
          calm_vix_at_most: value('vix_at_most'),
        });
        const also = source(block, 'also');
        const more = also ? shortName(doc, catalogue, also) : '';
        if (!words)
          return more ? t('It buys only while “{more}”.', { more }) : t('No condition yet.');
        return more ? `${words} ${t('And only while “{more}”.', { more })}` : words;
      }
      if (block.kind === 'decide.share') {
        const least = value('at_least');
        const from = source(block, 'says');
        const share = percent(typeof least === 'number' ? least : 0.5);
        if (!from) return say(kind.sentence);
        return t('It buys only while at least {share} of all stocks say yes to “{rule}”.', {
          share,
          rule: ruleName(doc, catalogue, from),
        });
      }
      if (block.kind === 'decide.schedule') {
        switch (value('every')) {
          case 'day':
            return t('Decides once a day. Stops act on every candle.');
          case 'week':
            return t('Decides on the last trading day of the week. Stops act every day.');
          default:
            return t('Decides on the last trading day of the month. Stops act every day.');
        }
      }
      return say(kind.sentence);
    }
    case 'how_much': {
      const share = value('share');
      const most = percent(Number(value('most_in_one')));
      if (block.kind === 'size.volatility') {
        return t('Less money in stocks that move more, at most {most} in one.', { most });
      }
      if (block.kind === 'size.stop') {
        return t(
          'A stock that hits its stop costs {risk} of the money, with at most {most} in one.',
          {
            risk: percent(Number(value('risk'))),
            most,
          },
        );
      }
      if (block.kind === 'size.score') {
        const by = source(block, 'score');
        return by
          ? t('More money where “{by}” is better, at most {most} in one.', {
              by: shortName(doc, catalogue, by),
              most,
            })
          : say(kind.sentence);
      }
      if (block.kind === 'size.equal' && typeof share === 'number') {
        return t('{share} of the money, split equally between the stocks it holds.', {
          share: percent(share),
        });
      }
      return say(kind.sentence);
    }
    default:
      return say(kind.sentence);
  }
}

/** A rule by what it feeds: "Buy when", else its own name. */
function ruleName(doc: FlowDocument | null, catalogue: BlockCatalogue | null, id: string): string {
  const role = roleOf(doc, id);
  if (role === 'buy') return t('Buy when');
  if (role === 'sell') return t('Sell when');
  return shortName(doc, catalogue, id);
}

/** "The factor mom_12_1.", or the formula as it was typed. */
function formulaWords(factor: unknown, expression: unknown, every: unknown): string {
  if (typeof factor === 'string' && factor) {
    if (every === '1mo') return t('The factor {factor}, on monthly candles.', { factor });
    if (every) return t('The factor {factor}, on weekly candles.', { factor });
    return t('The factor {factor}.', { factor });
  }
  const text = typeof expression === 'string' ? expression.trim() : '';
  if (!text) return t('No formula yet.');
  if (every === '1mo') return t('{formula}, on monthly candles', { formula: text });
  return every ? t('{formula}, on weekly candles', { formula: text }) : text;
}

function capital(s: string): string {
  return s.replace(/^./, (c) => c.toUpperCase());
}

function holdWords(
  block: FlowBlock,
  kind: CatalogueBlock,
  doc: FlowDocument | null,
  catalogue: BlockCatalogue | null,
): string {
  const set = block.set ?? {};
  const fallback = kind.settings.find((s) => s.name === 'most')?.default;
  const most = typeof set['most'] === 'number' ? set['most'] : Number(fallback ?? 5);
  const rank = source(block, 'rank');
  const head =
    most === 1 ? t('Holds 1 stock at most.') : t('Holds {n} stocks at most.', { n: most });
  const market = marketWords(set);
  const tail = market ? ` ${market}` : '';
  if (!rank) return `${head}${tail}`;
  const by = shortName(doc, catalogue, rank);
  const order =
    set['prefer'] === 'low'
      ? t('When more say buy, it takes the lowest “{by}” first.', { by })
      : t('When more say buy, it takes the highest “{by}” first.', { by });
  return `${head} ${order}${tail}`;
}

/** The market filter of a Hold block in words, or '' with none (REQ-STRAT-STUDIO-21). */
export function marketWords(set: Record<string, unknown>): string {
  const above = set['market_above_average'] === true;
  const ticker = typeof set['market_ticker'] === 'string' ? set['market_ticker'] : 'SPY.US';
  const n = typeof set['market_average'] === 'number' ? set['market_average'] : 200;
  const level = set['calm_vix_at_most'];
  if (typeof level === 'number') {
    return above
      ? t(
          'It buys only while {ticker} is above its {n}-day average and the VIX is at most {level}.',
          { ticker, n, level },
        )
      : t('It buys only while the VIX is at most {level}.', { level });
  }
  return above ? t('It buys only while {ticker} is above its {n}-day average.', { ticker, n }) : '';
}

/**
 * How the strategy sells, said in every view (REQ-FLOW-STEP-5). With no sell
 * rule and no stop it says so, so nobody thinks a stop is there.
 */
export function sellsWords(doc: FlowDocument | null): string {
  const pair = blocksOf(doc).find((b) => b.kind === 'decide.pairs');
  if (pair) {
    const limit = pair.set?.['give_up_at'];
    return typeof limit === 'number'
      ? t('Sells when the two are close again, or when the gap reaches {p}.', { p: percent(limit) })
      : t('Sells when the two are close again.');
  }
  const hold = blocksOf(doc).find((b) => b.kind === 'decide.hold');
  if (!hold) return t('Never sells by its own rule.');
  const set = hold.set ?? {};
  const ways: string[] = [];
  if (source(hold, 'sell')) ways.push(t('when the sell rule says yes'));
  if (set['sell_when_buy_stops'] === true) ways.push(t('when the buy rule stops being true'));
  if (typeof set['stop_loss'] === 'number') {
    ways.push(t('after a fall of {p}', { p: percent(set['stop_loss']) }));
  }
  if (typeof set['take_profit'] === 'number') {
    ways.push(t('after a gain of {p}', { p: percent(set['take_profit']) }));
  }
  if (typeof set['trail_by_volatility'] === 'number' || typeof set['trail_by_moves'] === 'number') {
    ways.push(t('with a stop that follows the price'));
  }
  if (!ways.length) return t('Never sells by its own rule.');
  return t('Sells {ways}.', { ways: clauses(ways, 'disjunction') });
}

/** True when nothing in the strategy ever sells. */
export function neverSells(doc: FlowDocument | null): boolean {
  return sellsWords(doc) === t('Never sells by its own rule.');
}

// ---- edits a person makes --------------------------------------------------------

/** A free block id, like the server picks: `rsi`, `rsi_2`, ... */
export function freeId(wanted: string, taken: ReadonlySet<string>): string {
  let base = wanted.replace(/[^A-Za-z0-9_]/g, '_').slice(0, 32);
  if (!ID.test(base)) base = `b_${base}`.slice(0, 32);
  let candidate = base;
  for (let n = 2; taken.has(candidate); n++) {
    const suffix = `_${n}`;
    candidate = base.slice(0, 32 - suffix.length) + suffix;
  }
  return candidate;
}

/** The blocks that give `type`, in the order the strategy works. */
export function givers(
  doc: FlowDocument | null,
  catalogue: BlockCatalogue | null,
  type: FlowType,
  except?: string,
): FlowBlock[] {
  const byKind = kinds(catalogue);
  return stepLanes(doc, catalogue)
    .flatMap((l) => l.rows.map((r) => r.block))
    .filter((b) => b.id !== except && (byKind.get(b.kind)?.outputs ?? []).includes(type));
}

export interface AddOptions {
  /** A rule added for Buy when or Sell when connects there. */
  role?: RuleRole;
  /** Settings to start with, such as a first condition. */
  set?: Record<string, unknown>;
}

/**
 * The edits that add a block and connect it where it obviously belongs, in
 * one step: each input it needs from the first block that gives that type
 * and feeds no other input of it, and its output to the first free input
 * that takes it.
 */
export function addEdits(
  kind: CatalogueBlock,
  doc: FlowDocument | null,
  catalogue: BlockCatalogue | null,
  options: AddOptions = {},
): { id: string; edits: FlowEdit[] } {
  const taken = new Set(blocksOf(doc).map((b) => b.id));
  const id = freeId(kind.kind.split('.').pop() ?? 'block', taken);
  const set = { ...(kind.start ?? {}), ...(options.set ?? {}) };
  const inputs: Record<string, string> = {};
  // Two inputs of one type take two blocks: Hold's buy and sell never read the same rule.
  for (const input of kind.inputs) {
    const used = new Set(Object.values(inputs));
    const from = givers(doc, catalogue, input.takes).find((b) => !used.has(b.id));
    if (from) inputs[input.name] = from.id;
  }
  const edits: FlowEdit[] = [
    {
      op: 'add_block',
      block: {
        id,
        kind: kind.kind,
        ...(Object.keys(set).length ? { set } : {}),
        ...(Object.keys(inputs).length ? { in: inputs } : {}),
      },
    },
  ];
  const byKind = kinds(catalogue);
  const wanted = options.role ?? null;
  for (const out of kind.outputs) {
    const target = blocksOf(doc)
      .flatMap((b) =>
        (byKind.get(b.kind)?.inputs ?? [])
          .filter((i) => i.takes === out && !source(b, i.name))
          .filter((i) => !wanted || i.name === wanted)
          .map((i) => ({ to: b.id, input: i.name })),
      )
      .at(0);
    if (target) {
      edits.push({ op: 'connect', to: target.to, input: target.input, from: id });
      break;
    }
    // Nothing is free: a block that passes the same kind on goes in between,
    // so a second market check joins the first instead of replacing it.
    const own = kind.inputs.find((i) => i.takes === out && inputs[i.name]);
    const reader = own && readerOf(doc, inputs[own.name]);
    if (reader) {
      edits.push({ op: 'connect', to: reader.to, input: reader.input, from: id });
      break;
    }
  }
  return { id, edits };
}

/** The first connection that reads `id`. */
function readerOf(doc: FlowDocument | null, id: string): { to: string; input: string } | null {
  for (const b of blocksOf(doc)) {
    const at = inputsOf(b).find(([, from]) => from === id);
    if (at) return { to: b.id, input: at[0] };
  }
  return null;
}

/**
 * The edits that add `kind` for one open connection, `input` of `to`
 * (REQ-FLOW-WIRE-4). It lands connected there and nowhere else.
 */
export function suggestedEdits(
  kind: CatalogueBlock,
  doc: FlowDocument | null,
  catalogue: BlockCatalogue | null,
  to: string,
  input: string,
): { id: string; edits: FlowEdit[] } {
  const { id, edits } = addEdits(kind, doc, catalogue);
  return { id, edits: [edits[0], { op: 'connect', to, input, from: id }] };
}

/**
 * The edits that write a rule's conditions and keep its connections in step
 * with them: an input each side reads is connected, and one nothing reads
 * any more is taken off. An input takes the name of the block it reads,
 * unless `blocks` names another. A connection that was pulled off stays off
 * until a person picks a measure for it.
 */
export function ruleEdits(
  rule: FlowBlock,
  form: 'all' | 'any' | 'not',
  rows: Part[],
  blocks: ReadonlyMap<string, string> = new Map(),
): FlowEdit[] {
  const read = namesRead(rows);
  const open = namesRead(rulePart(rule.set).rows);
  const edits: FlowEdit[] = [{ op: 'set_fields', id: rule.id, set: ruleSettings(form, rows) }];
  for (const name of read) {
    if (source(rule, name) || open.has(name)) continue;
    edits.push({ op: 'connect', to: rule.id, input: name, from: blocks.get(name) ?? name });
  }
  for (const [name] of inputsOf(rule)) {
    if (!read.has(name)) edits.push({ op: 'disconnect', to: rule.id, input: name });
  }
  return edits;
}

/**
 * Edits laid over a document in the browser, the way the server applies
 * them: a setting or connection set to null goes, a removed block takes its
 * connections with it. Only for showing a change before its answer comes;
 * the server's answer always replaces it.
 */
export function applyLocally(doc: FlowDocument, edits: readonly FlowEdit[]): FlowDocument {
  const out = structuredClone(doc);
  const blocks = (out.blocks ??= []);
  const merge = (part: Record<string, unknown> | undefined, values: Record<string, unknown>) => {
    const merged = { ...(part ?? {}), ...values };
    for (const k of Object.keys(merged)) if (merged[k] === null) delete merged[k];
    return Object.keys(merged).length ? merged : undefined;
  };
  const find = (id: string) => blocks.find((b) => b.id === id);
  for (const edit of edits) {
    switch (edit.op) {
      case 'add_block': {
        const nb = edit.block;
        if (!nb.id || find(nb.id)) break;
        const block: FlowBlock = { id: nb.id, kind: nb.kind, v: nb.v ?? 1 };
        const set = merge(undefined, (nb.set ?? {}) as Record<string, unknown>);
        const inputs = merge(undefined, (nb.in ?? {}) as Record<string, unknown>);
        if (set) block.set = set;
        if (inputs) block.in = inputs;
        if (nb.try && Object.keys(nb.try).length) block.try = nb.try;
        blocks.splice(edit.at ?? blocks.length, 0, block);
        break;
      }
      case 'remove_block': {
        const at = blocks.findIndex((b) => b.id === edit.id);
        if (at >= 0) blocks.splice(at, 1);
        for (const b of blocks) {
          const gone = Object.fromEntries(
            inputsOf(b)
              .filter(([, f]) => f === edit.id)
              .map(([n]) => [n, null]),
          );
          b.in = merge(b.in, gone);
        }
        break;
      }
      case 'set_fields': {
        const b = find(edit.id);
        if (b) b.set = merge(b.set, edit.set);
        break;
      }
      case 'set_try': {
        const b = find(edit.id);
        const { low, high } = edit;
        const range = low == null || high == null ? null : [low, high];
        if (b) b.try = merge(b.try, { [edit.field]: range }) as FlowBlock['try'];
        break;
      }
      case 'connect': {
        const b = find(edit.to);
        if (b) b.in = merge(b.in, { [edit.input]: edit.from });
        break;
      }
      case 'disconnect': {
        const b = find(edit.to);
        if (b) b.in = merge(b.in, { [edit.input]: null });
        break;
      }
      case 'set_off': {
        const b = find(edit.id);
        if (b && edit.off) b.off = true;
        else if (b) delete b.off;
        break;
      }
      case 'set_text':
        for (const k of ['name', 'description', 'hypothesis'] as const) {
          const v = edit[k];
          if (typeof v === 'string') out[k] = v;
        }
        break;
      case 'set_interval':
        out.decides = { interval: edit.interval };
        break;
      default:
        break;
    }
  }
  for (const b of blocks) {
    if (b.set === undefined) delete b.set;
    if (b.in === undefined) delete b.in;
    if (b.try === undefined) delete b.try;
  }
  return out;
}
