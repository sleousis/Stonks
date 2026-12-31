// The blocks beyond the first version: what each says in a sentence, and
// where a new one lands (REQ-FLOW-BLOCK-2 to -6, -19, REQ-FLOW-WIRE-3).

import type { FlowDocument } from '../../../api/models';
import { CATALOGUE, dipFlow } from '../../../../testing/block-fixtures';
import { addChoices, addingEdits } from './flow-add';
import { applyLocally, kinds, sentenceOf, shortName, stateOf } from './flow-model';
import { flowSentences } from './flow-words';
import { countText } from './value-words';

const kind = (id: string) => kinds(CATALOGUE).get(id)!;

function added(doc: FlowDocument, id: string): FlowDocument {
  return applyLocally(doc, addingEdits(kind(id), doc, CATALOGUE).edits);
}

const said = (doc: FlowDocument, id: string) =>
  sentenceOf(
    doc.blocks!.find((b) => b.id === id)!,
    doc,
    CATALOGUE,
  );

describe('the blocks of the engine', () => {
  const dip = () => dipFlow().document;

  it('says a formula, a factor and a longer candle in words', () => {
    let doc = added(dip(), 'measure.formula');
    expect(said(doc, 'formula')).toBe('$close / Mean($close, 20) - 1');
    doc = applyLocally(doc, [
      {
        op: 'set_fields',
        id: 'formula',
        set: { factor: 'mom_12_1', expression: null, every: '1w' },
      },
      { op: 'set_fields', id: 'sma50', set: { period: 10, every: '1w' } },
    ]);
    expect(said(doc, 'formula')).toBe('The factor mom_12_1, on weekly candles.');
    expect(said(doc, 'sma50')).toBe('Over the last 10 weeks.');
  });

  it('says a score, a stored list and a schedule in words', () => {
    let doc = added(dip(), 'measure.score');
    expect(said(doc, 'score')).toMatch(
      /^The place of “.+” among all stocks that day, from 0 to 1\.$/,
    );
    doc = added(doc, 'decide.schedule');
    expect(said(doc, 'schedule')).toContain('last trading day of the month');
    const names = doc.blocks!.find((b) => b.kind.startsWith('names.'))!;
    names.kind = 'names.stored';
    names.set = { universe: 'SP500' };
    expect(said(doc, names.id)).toBe('The members of SP500, as they were on each day.');
    names.set = {};
    expect(said(doc, names.id)).toBe('No list picked yet.');
  });

  it('adds a market check to Hold, and a second one joins the first', () => {
    let doc = added(dip(), 'decide.market');
    const hold = () => doc.blocks!.find((b) => b.kind === 'decide.hold')!;
    expect(hold().in!['market']).toBe('market');
    expect(said(doc, 'market')).toBe('It buys only while SPY.US is above its 200-day average.');
    doc = added(doc, 'decide.share');
    expect(doc.blocks!.find((b) => b.id === 'market')!.in!['also']).toBe('share');
    expect(said(doc, 'market')).toContain('And only while “Enough stocks say yes”.');
    expect(said(doc, 'share')).toBe(
      'It buys only while at least 50% of all stocks say yes to “Buy when”.',
    );
  });

  it('puts a market check between Hold and the share that was there first', () => {
    let doc = added(dip(), 'decide.share');
    doc = added(doc, 'decide.market');
    const hold = doc.blocks!.find((b) => b.kind === 'decide.hold')!;
    expect(hold.in!['market']).toBe('market');
    expect(doc.blocks!.find((b) => b.id === 'market')!.in!['also']).toBe('share');
  });

  it('offers each of these once, after the rules', () => {
    const labels = (doc: FlowDocument) =>
      addChoices('decide', doc, CATALOGUE).map((c) => c.kind?.kind);
    expect(labels(dip())).toEqual(
      expect.arrayContaining(['decide.market', 'decide.share', 'decide.schedule']),
    );
    expect(labels(added(dip(), 'decide.schedule'))).not.toContain('decide.schedule');
    expect(labels({ ...dip(), blocks: [] })).not.toContain('decide.market');
  });

  it('marks a block that is off in words and in its state (REQ-FLOW-WIRE-6)', () => {
    const doc = applyLocally(dip(), [{ op: 'set_off', id: 'sell', off: true }]);
    expect(doc.blocks!.find((b) => b.id === 'sell')!.off).toBe(true);
    const check = { ...dipFlow().check, off: ['sell'], unused: ['sell'] };
    expect(stateOf(check, 'sell')).toBe('off');
    const lanes = flowSentences(doc, CATALOGUE, [], ['sell']);
    expect(lanes.flatMap((l) => l.said).filter((s) => s.off)).toHaveLength(1);
    const back = applyLocally(doc, [{ op: 'set_off', id: 'sell', off: false }]);
    expect(back).toEqual(dip());
  });

  it('tells two averages apart by weeks and by days', () => {
    let doc = added(dip(), 'measure.sma');
    doc = applyLocally(doc, [{ op: 'set_fields', id: 'sma', set: { period: 10, every: '1mo' } }]);
    expect(shortName(doc, CATALOGUE, 'sma')).toMatch(/, 10 months$/);
    expect(shortName(doc, CATALOGUE, 'sma50')).toMatch(/, 50 days$/);
  });

  it('says how many names a score skipped (REQ-FLOW-BLOCK-3)', () => {
    const value = { id: 's', kind: 'number', current: 0.5, chart: [] } as const;
    expect(countText({ ...value, count: { yes: 6, unknown: 1, of: 7 } } as never)).toBe(
      'Stocks compared: 6. Skipped: 1.',
    );
    expect(countText({ ...value, count: { yes: 6, unknown: 0, of: 6 } } as never)).toBe(
      'Stocks compared: 6.',
    );
  });
});
