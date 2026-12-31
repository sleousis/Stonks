import {
  addChild,
  editNode,
  emptyTree,
  fromSpec,
  group,
  leaf,
  leafDirection,
  leaves,
  rows,
  toSpec,
  treeErrors,
} from './ranking-tree';
import { LOW_VOL, MOM } from '../factors/factor-test-fixtures';
import type { RankingSpecOutput } from '../../../api/models';

const SPEC: RankingSpecOutput = {
  root: {
    kind: 'group',
    name: '',
    weight: 1,
    children: [
      { kind: 'factor', factor: 'mom_12_1', weight: 3, direction: 'higher' },
      {
        kind: 'group',
        name: 'Calm',
        weight: 1,
        children: [
          { kind: 'factor', factor: 'low_vol_60', weight: 1, direction: 'lower' },
          { kind: 'factor', factor: '$close', weight: 1, direction: null },
        ],
      },
    ],
  },
  missing: 'lowest',
};

describe('ranking tree', () => {
  it('goes to the editor and back unchanged, groups included', () => {
    expect(toSpec(fromSpec(SPEC), 'lowest')).toEqual(SPEC);
  });

  it('shows each part of the score, and none while a weight is empty', () => {
    const tree = fromSpec(SPEC);
    expect(rows(tree).map((r) => [r.depth, r.share])).toEqual([
      [0, 0.75],
      [0, 0.25],
      [1, 0.125],
      [1, 0.125],
    ]);
    const first = tree.children[0].key;
    const blank = editNode(tree, first, (n) => ({ ...n, weight: null }));
    expect(rows(blank).every((r) => r.share === null)).toBe(true);
  });

  it('adds inside a group and removes a line without touching the rest', () => {
    const tree = fromSpec(SPEC);
    const calm = tree.children[1];
    const more = addChild(tree, calm.key, leaf('piotroski_f'));
    expect(leaves(more).map((l) => l.factor)).toEqual([
      'mom_12_1',
      'low_vol_60',
      '$close',
      'piotroski_f',
    ]);
    expect(more.children[0]).toBe(tree.children[0]);
    expect(leaves(editNode(more, calm.key, () => null)).map((l) => l.factor)).toEqual(['mom_12_1']);
  });

  it('says what stops a save', () => {
    expect(Object.keys(treeErrors('', emptyTree()))).toEqual(['name', 'tree']);
    const hollow = group('Value');
    const tree = addChild(addChild(emptyTree(), -1, hollow), -1, hollow);
    expect(tree.children).toHaveLength(0); // an unknown parent changes nothing
    const root = emptyTree();
    const withBoth = addChild(addChild(root, root.key, hollow), root.key, leaf('mom_12_1', 0));
    const errors = treeErrors('Mine', withBoth);
    expect(errors[hollow.key]).toContain('Add a factor');
    expect(errors[withBoth.children[1].key]).toContain('above 0');
    expect(errors['tree']).toBeUndefined();
  });

  it("uses the factor's own direction until one is picked", () => {
    const catalog = new Map([MOM, LOW_VOL].map((f) => [f.id, f]));
    expect(leafDirection(leaf('low_vol_60'), catalog)).toBe('lower');
    expect(leafDirection(leaf('low_vol_60', 1, 'higher'), catalog)).toBe('higher');
    expect(leafDirection(leaf('$close'), catalog)).toBe('higher');
  });
});
