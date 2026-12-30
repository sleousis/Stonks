import type { FlowDocument } from '../../../api/models';
import { CATALOGUE, dipFlow } from '../../../../testing/block-fixtures';
import {
  addEdits,
  kinds,
  neverSells,
  ruleEdits,
  rulePart,
  sellsWords,
  sentenceOf,
  stateOf,
  stepLanes,
} from './flow-model';

function doc(): FlowDocument {
  return dipFlow().document;
}

describe('the step list model', () => {
  it('reads top to bottom in the order the strategy works (REQ-FLOW-STEP-2)', () => {
    const lanes = stepLanes(doc(), CATALOGUE);
    expect(lanes.map((l) => l.lane)).toEqual([
      'choose_from',
      'measure',
      'decide',
      'how_much',
      'holdings',
    ]);
    const decide = lanes.find((l) => l.lane === 'decide')!;
    // Buy, then sell, then Hold, whatever order the document keeps.
    expect(decide.rows.map((r) => [r.block.id, r.role])).toEqual([
      ['buy', 'buy'],
      ['sell', 'sell'],
      ['hold', null],
    ]);
  });

  it('says each block in one plain sentence', () => {
    const d = doc();
    const block = (id: string) => d.blocks!.find((b) => b.id === id)!;
    expect(sentenceOf(block('rsi14'), d, CATALOGUE)).toBe('Over the last 14 days.');
    expect(sentenceOf(block('buy'), d, CATALOGUE)).toBe(
      '“How hard it fell or rose” is under 30 and “Price” is over “Average price”.',
    );
    expect(sentenceOf(block('hold'), d, CATALOGUE)).toContain('at most');
    expect(sentenceOf(block('size'), d, CATALOGUE)).toContain('100%');
  });

  it('says how each way to size splits the money (REQ-FLOW-BLOCK-8)', () => {
    const d = doc();
    const size = d.blocks!.find((b) => b.id === 'size')!;
    size.kind = 'size.volatility';
    size.set = { most_in_one: 0.3 };
    expect(sentenceOf(size, d, CATALOGUE)).toBe(
      'Less money in names that move more, at most 30% in one.',
    );
    size.kind = 'size.stop';
    size.set = { risk: 0.02 };
    expect(sentenceOf(size, d, CATALOGUE)).toBe(
      'A name that hits its stop costs 2% of the money, with at most 25% in one.',
    );
  });

  it('says which model a forecast asks, and how far ahead (REQ-FLOW-BLOCK-10)', () => {
    const d = doc();
    const measure = d.blocks!.find((b) => b.kind.startsWith('measure.'))!;
    measure.kind = 'measure.forecast';
    measure.set = { horizon: 5 };
    expect(sentenceOf(measure, d, CATALOGUE)).toBe(
      'What “Half the trend goes on (Theta)” expects, 5 days ahead.',
    );
  });

  it('says when a pair buys and sells (REQ-FLOW-BLOCK-11)', () => {
    const d = doc();
    const pair = { id: 'pair', kind: 'decide.pairs', v: 1, set: { also_short: true } };
    d.blocks = [...d.blocks!.filter((b) => b.kind !== 'decide.hold'), pair];
    expect(sentenceOf(pair, d, CATALOGUE)).toBe(
      'Buys the one that fell behind by 8%, and sells once the gap is under 1%. It also sells the other one short.',
    );
    expect(sellsWords(d)).toBe('Sells when the two are close again.');
    expect(neverSells(d)).toBe(false);
  });

  it('says the market filter of a Hold in words (REQ-STRAT-STUDIO-21)', () => {
    const d = doc();
    const hold = d.blocks!.find((b) => b.id === 'hold')!;
    expect(sentenceOf(hold, d, CATALOGUE)).not.toContain('buys only while');
    hold.set = {
      ...hold.set,
      market_above_average: true,
      market_ticker: 'QQQ.US',
      market_average: 100,
      calm_vix_at_most: 25,
    };
    expect(sentenceOf(hold, d, CATALOGUE)).toContain(
      'It buys only while QQQ.US is above its 100-day average and the VIX is at most 25.',
    );
  });

  it('shows the first state that applies, and Check this never as Needs setup', () => {
    const check = {
      ready: false,
      rules: null,
      meaning: null,
      unused: ['avg'],
      problems: [
        {
          code: 'x',
          blocks: ['rsi', 'avg'],
          field: 'period',
          weight: 'unfinished' as const,
          message: { en: 'm', el: 'm' },
          fix: { text: { en: 'f', el: 'f' }, edits: [] },
        },
        {
          code: 'y',
          blocks: ['buy'],
          field: '',
          weight: 'warning' as const,
          message: { en: 'w', el: 'w' },
          fix: { text: { en: 'f', el: 'f' }, edits: [] },
        },
      ],
    };
    expect(stateOf(check, 'avg')).toBe('not_used');
    expect(stateOf(check, 'rsi')).toBe('needs_setup');
    expect(stateOf(check, 'buy')).toBe('check_this');
    expect(stateOf(check, 'out')).toBe('ready');
  });

  it('says how it sells, and "Never sells by its own rule" with no rule and no stop (REQ-FLOW-STEP-5)', () => {
    const d = doc();
    expect(sellsWords(d)).toBe('Sells when the sell rule says yes or after a fall of 8%.');
    const hold = d.blocks!.find((b) => b.id === 'hold')!;
    delete hold.in!['sell'];
    delete hold.set!['stop_loss'];
    expect(sellsWords(d)).toBe('Never sells by its own rule.');
    expect(neverSells(d)).toBe(true);
    expect(neverSells({ blocks: [] })).toBe(true);
  });

  it('adds a block connected where it belongs, in one step', () => {
    const rsi = kinds(CATALOGUE).get('measure.rsi')!;
    const { id, edits } = addEdits(rsi, doc(), CATALOGUE);
    expect(id).toBe('rsi');
    expect(edits).toEqual([
      { op: 'add_block', block: { id: 'rsi', kind: 'measure.rsi', in: { prices: 'names' } } },
    ]);
    // A sell rule on a strategy without one goes to Sell when.
    const d = doc();
    d.blocks = d.blocks!.filter((b) => b.id !== 'sell');
    delete d.blocks.find((b) => b.id === 'hold')!.in!['sell'];
    const when = kinds(CATALOGUE).get('decide.when')!;
    const rule = addEdits(when, d, CATALOGUE, { role: 'sell' });
    expect(rule.edits.at(-1)).toEqual({ op: 'connect', to: 'hold', input: 'sell', from: 'when' });
  });

  it('never connects one rule to both Buy when and Sell when of a new Hold', () => {
    const d = doc();
    d.blocks = d.blocks!.filter((b) => !['hold', 'sell', 'size', 'out'].includes(b.id));
    const hold = kinds(CATALOGUE).get('decide.hold')!;
    const add = addEdits(hold, d, CATALOGUE).edits[0];
    expect(add.op === 'add_block' && add.block.in).toEqual({
      names: 'names',
      buy: 'buy',
      rank: 'rsi14',
    });
  });

  it('keeps a rule’s connections in step with its conditions', () => {
    const d = doc();
    const buy = d.blocks!.find((b) => b.id === 'buy')!;
    const edits = ruleEdits(buy, 'any', [
      ['rsi14', '<', 25],
      ['atr', '>', 2],
    ]);
    expect(edits).toEqual([
      {
        op: 'set_fields',
        id: 'buy',
        set: {
          all: null,
          any: [
            ['rsi14', '<', 25],
            ['atr', '>', 2],
          ],
          not: null,
          is: null,
        },
      },
      { op: 'connect', to: 'buy', input: 'atr', from: 'atr' },
      { op: 'disconnect', to: 'buy', input: 'close' },
      { op: 'disconnect', to: 'buy', input: 'sma50' },
    ]);
  });

  it('opens a single bare condition as a list of one', () => {
    const sell = doc().blocks!.find((b) => b.id === 'sell')!;
    expect(rulePart(sell.set)).toEqual({ form: 'all', rows: [['rsi14', '>', 55]] });
  });
});
