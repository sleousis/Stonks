import { CATALOGUE, dipFlow } from '../../../../testing/block-fixtures';
import { applyLocally, blocksOf, sentenceOf } from './flow-model';
import { allTries, firstRange, rangeWords, triables, triesOf } from './ranges';

const flow = (set: Record<string, unknown> = {}, tries?: Record<string, [number, number]>) => {
  const doc = dipFlow().document;
  const block = blocksOf(doc).find((b) => b.id === 'buy')!;
  if (Object.keys(set).length) block.set = set;
  if (tries) block.try = tries;
  return { doc, block };
};

describe('values the lab may try (REQ-STRAT-STUDIO-20)', () => {
  it('offers the settings the catalogue marks, with their bounds and unit', () => {
    const { doc } = flow();
    const rsi = blocksOf(doc).find((b) => b.id === 'rsi14')!;
    const [length, ...rest] = triables(rsi, doc, CATALOGUE);
    expect(rest).toEqual([]);
    expect(length).toMatchObject({ field: 'period', value: 14, whole: true, candles: true });
    // A block whose settings are no numbers to try offers none.
    const names = blocksOf(doc).find((b) => b.kind === 'names.daily_run')!;
    expect(triables(names, doc, CATALOGUE)).toEqual([]);
  });

  it('names each condition by the server’s place, nested groups too', () => {
    const { doc, block } = flow({
      all: [
        ['rsi14', '<', 30],
        ['close', '>', 'sma50'],
        { any: [[5, '<', 'close'], { not: ['rsi14', '>', 80] }] },
      ],
    });
    expect(triables(block, doc, CATALOGUE).map((x) => [x.field, x.value])).toEqual([
      ['all[0]', 30],
      ['all[2][0]', 5],
      ['all[2][1]', 80],
    ]);
    block.set = { not: ['rsi14', '>', 80] };
    expect(triables(block, doc, CATALOGUE).map((x) => x.field)).toEqual(['not']);
    block.set = { is: ['rsi14', '<', 30] };
    expect(triables(block, doc, CATALOGUE).map((x) => x.field)).toEqual(['is']);
  });

  it('starts half the value to each side, whole and inside the bounds', () => {
    const free = { whole: false, low: null, high: null };
    expect(firstRange({ ...free, value: 30 })).toEqual([15, 45]);
    expect(firstRange({ ...free, value: 0 })).toEqual([-1, 1]);
    expect(firstRange({ ...free, value: -2 })).toEqual([-3, -1]);
    expect(firstRange({ ...free, value: 0.08 })).toEqual([0.04, 0.12]);
    expect(firstRange({ whole: true, low: 2, high: 20, value: 3 })).toEqual([2, 5]);
    expect(firstRange({ whole: true, low: 1, high: 1000, value: 1 })).toEqual([1, 2]);
    expect(firstRange({ whole: false, low: 0, high: 0.1, value: 0.08 })).toEqual([0.04, 0.1]);
  });

  it('says a range in the unit of the setting', () => {
    const { doc } = flow();
    expect(rangeWords({ share: false, candles: true }, [7, 21], doc)).toBe('7 to 21 days');
    expect(rangeWords({ share: true, candles: false }, [0.04, 0.12], doc)).toBe('4% to 12%');
    expect(rangeWords({ share: false, candles: false }, [20, 35], doc)).toBe('20 to 35');
  });

  it('every view says what the lab tries, after what the block does', () => {
    const { doc, block } = flow({}, { 'all[0]': [20, 35] });
    expect(triesOf(block, doc, CATALOGUE)).toEqual([
      'The lab tries 20 to 35 for: “How hard it fell or rose” is under 30.',
    ]);
    expect(sentenceOf(block, doc, CATALOGUE)).toMatch(/^“How hard .*\. The lab tries 20 to 35/);
    expect(allTries(doc, CATALOGUE)).toEqual([
      {
        id: 'buy',
        name: 'Buy when',
        what: '“How hard it fell or rose” is under 30',
        range: '20 to 35',
      },
    ]);
    // A block that reaches nothing is not tried.
    expect(allTries(doc, CATALOGUE, ['buy'])).toEqual([]);
  });

  it('a range shows at once and goes when it is stopped', () => {
    const { doc } = flow();
    const edit = { op: 'set_try' as const, id: 'rsi14', field: 'period' };
    const on = applyLocally(doc, [{ ...edit, low: 7, high: 21 }]);
    expect(blocksOf(on).find((b) => b.id === 'rsi14')!.try).toEqual({ period: [7, 21] });
    const off = applyLocally(on, [{ ...edit, low: null, high: null }]);
    expect(blocksOf(off).find((b) => b.id === 'rsi14')).not.toHaveProperty('try');
  });
});
