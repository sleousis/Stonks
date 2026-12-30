import type { FlowDocument } from '../../../api/models';
import { CATALOGUE, dipFlow } from '../../../../testing/block-fixtures';
import { meantInput, newBlockEdits, placeEdits, placesFor, placesForKind } from './connect';
import { applyLocally, kinds } from './flow-model';

const doc = (): FlowDocument => dipFlow().document;
const kind = (k: string) => kinds(CATALOGUE).get(k)!;
const spots = (d: FlowDocument, from: string) =>
  placesFor(d, CATALOGUE, from).map((p) => `${p.to}/${p.input || '+'}/${p.what}`);

describe('where a connection fits', () => {
  it('offers only the inputs that take what the block gives', () => {
    // The buy rule gives a yes or no: Hold's Buy when (its own) and Sell when.
    expect(spots(doc(), 'buy')).toEqual(['hold/buy/off', 'hold/sell/replace']);
    // How much gives targets: Holdings alone.
    expect(spots(doc(), 'size')).toEqual(['out/weights/off']);
    // Holdings gives nothing on.
    expect(spots(doc(), 'out')).toEqual([]);
  });

  it('offers a number to every rule as a new condition, and to the ranking', () => {
    const found = spots(doc(), 'rsi14');
    expect(found).toContain('buy/+/new');
    expect(found).toContain('sell/+/new');
    expect(found.some((x) => x.startsWith('hold/rank/'))).toBe(true);
  });

  it('never offers a place that would close a circle', () => {
    const d = doc();
    d.blocks!.push(
      { id: 's1', kind: 'measure.score', v: 1, in: { number: 'rsi14' } },
      { id: 's2', kind: 'measure.score', v: 1, in: { number: 's1' } },
    );
    expect(spots(d, 's2').some((x) => x.startsWith('s1/') || x.startsWith('s2/'))).toBe(false);
    expect(spots(d, 's1')).toContain('s2/number/off');
  });

  it('says what a place reads today', () => {
    const place = placesFor(doc(), CATALOGUE, 'buy').find((p) => p.input === 'sell')!;
    expect(place.label).toBe('Sell when');
    expect(place.now).toBe('Sell when');
  });

  it('makes a new condition and its connection in one change', () => {
    const d = doc();
    d.blocks!.push({ id: 'vol', kind: 'measure.volume', v: 1, in: { prices: 'names' } });
    const place = placesFor(d, CATALOGUE, 'vol').find((p) => p.to === 'buy' && p.what === 'new')!;
    const after = applyLocally(d, placeEdits(place, 'vol', d));
    const buy = after.blocks!.find((b) => b.id === 'buy')!;
    expect(buy.in!['vol']).toBe('vol');
    expect((buy.set!['all'] as unknown[]).at(-1)).toEqual(['vol', '>', 0]);
    expect((buy.set!['all'] as unknown[]).length).toBe(
      (d.blocks!.find((b) => b.id === 'buy')!.set!['all'] as unknown[]).length + 1,
    );
  });

  it('fills the open side of a condition whose measure was taken off', () => {
    const d = doc();
    const off = placesFor(d, CATALOGUE, 'rsi14').find((p) => p.to === 'buy' && p.what === 'off')!;
    const without = applyLocally(d, placeEdits(off, 'rsi14', d));
    const buy = without.blocks!.find((b) => b.id === 'buy')!;
    // The condition and its limit stay, waiting for another number.
    expect(buy.set).toEqual(d.blocks!.find((b) => b.id === 'buy')!.set);
    expect(Object.values(buy.in!)).not.toContain('rsi14');
    const side = placesFor(without, CATALOGUE, 'sma50').find(
      (p) => p.to === 'buy' && p.what === 'side',
    )!;
    expect(placeEdits(side, 'sma50', without)).toEqual([
      { op: 'connect', to: 'buy', input: side.input, from: 'sma50' },
    ]);
  });

  it('never takes the name of another condition', () => {
    const d = doc();
    const buy = d.blocks!.find((b) => b.id === 'buy')!;
    d.blocks!.push({ id: 'other', kind: 'measure.volume', v: 1, in: { prices: 'names' } });
    buy.in = { ...buy.in, other: 'rsi14' };
    const place = placesFor(d, CATALOGUE, 'other').find((p) => p.to === 'buy' && p.what === 'new')!;
    expect(placeEdits(place, 'other', d).at(-1)).toEqual({
      op: 'connect',
      to: 'buy',
      input: 'other_2',
      from: 'other',
    });
  });

  it('adds a block from the list connected where it was dropped, and nowhere else', () => {
    const d = doc();
    const vol = kind('measure.volume');
    const rank = placesForKind(d, CATALOGUE, vol).find((p) => p.input === 'rank')!;
    const { id, edits } = newBlockEdits(vol, rank, d, CATALOGUE);
    expect(edits.map((e) => e.op)).toEqual(['add_block', 'connect']);
    expect(edits[1]).toEqual({ op: 'connect', to: 'hold', input: 'rank', from: id });
    // A rule dropped on Sell when starts with a condition.
    const when = kind('decide.when');
    const sell = placesForKind(d, CATALOGUE, when).find((p) => p.input === 'sell')!;
    const rule = newBlockEdits(when, sell, d, CATALOGUE);
    const add = rule.edits[0];
    expect(add.op === 'add_block' && add.block.set?.['all']).toBeTruthy();
  });

  it('names the input a misfit was meant for, so the server can say why', () => {
    const d = doc();
    const at = (id: string) => d.blocks!.find((b) => b.id === id)!;
    expect(meantInput(at('size'), kind('size.equal'), 'rsi14')).toBe('picks');
    expect(meantInput(at('names'), kind('names.daily_run'), 'rsi14')).toBeNull();
  });
});
