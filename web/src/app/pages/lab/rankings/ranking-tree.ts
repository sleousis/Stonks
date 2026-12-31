import type { FactorView, RankGroupOutput, RankLeaf, RankingSpecOutput } from '../../../api/models';
import { t } from '../../../core/i18n/translate';
import { factorName } from '../factors/factor-requests';

/**
 * The tree a person edits on a ranking's page, and its way to and from the
 * API's shape. Pure, so every edit is easy to test. Each node has a `key`
 * of its own, so a row keeps its focus while the tree around it changes.
 */

/** The most factors one ranking holds, and the most levels of groups under it. */
export const MAX_FACTORS = 50;
export const MAX_DEPTH = 5;
export const MAX_WEIGHT = 1000;

export type Direction = 'higher' | 'lower';
export type Missing = 'middle' | 'lowest';

export interface LeafNode {
  key: number;
  kind: 'factor';
  /** A library id, a formula or a trained model (`rkm_...`). */
  factor: string;
  weight: number | null;
  /** Null: the factor's own direction. */
  direction: Direction | null;
}

export interface GroupNode {
  key: number;
  kind: 'group';
  name: string;
  weight: number | null;
  children: RankNode[];
}

export type RankNode = LeafNode | GroupNode;

let lastKey = 0;
const nextKey = () => ++lastKey;

export function emptyTree(): GroupNode {
  return { key: nextKey(), kind: 'group', name: '', weight: 1, children: [] };
}

export function leaf(factor: string, weight = 1, direction: Direction | null = null): LeafNode {
  return { key: nextKey(), kind: 'factor', factor, weight, direction };
}

export function group(name = '', children: RankNode[] = []): GroupNode {
  return { key: nextKey(), kind: 'group', name, weight: 1, children };
}

// ---- the API's shape -----------------------------------------------------------

export function fromSpec(spec: RankingSpecOutput): GroupNode {
  const read = (node: RankLeaf | RankGroupOutput): RankNode =>
    'children' in node
      ? {
          key: nextKey(),
          kind: 'group',
          name: node.name ?? '',
          weight: node.weight ?? 1,
          children: node.children.map(read),
        }
      : leaf(node.factor, node.weight ?? 1, node.direction ?? null);
  return read(spec.root) as GroupNode;
}

export function toSpec(root: GroupNode, missing: Missing): RankingSpecOutput {
  const write = (node: RankNode): RankLeaf | RankGroupOutput =>
    node.kind === 'group'
      ? {
          kind: 'group',
          name: node.name.trim(),
          weight: node.weight ?? 1,
          children: node.children.map(write),
        }
      : {
          kind: 'factor',
          factor: node.factor,
          weight: node.weight ?? 1,
          direction: node.direction,
        };
  return { root: write(root) as RankGroupOutput, missing };
}

// ---- edits ---------------------------------------------------------------------

/** The tree with the node `key` changed, or taken out when `change` gives null. */
export function editNode(
  root: GroupNode,
  key: number,
  change: (node: RankNode) => RankNode | null,
): GroupNode {
  const walk = (node: RankNode): RankNode | null => {
    if (node.key === key) return change(node);
    if (node.kind === 'factor') return node;
    const children = node.children.map(walk).filter((c): c is RankNode => c !== null);
    const same =
      children.length === node.children.length && children.every((c, i) => c === node.children[i]);
    return same ? node : { ...node, children };
  };
  return (walk(root) as GroupNode | null) ?? root;
}

export function addChild(root: GroupNode, parent: number, child: RankNode): GroupNode {
  return editNode(root, parent, (n) =>
    n.kind === 'group' ? { ...n, children: [...n.children, child] } : n,
  );
}

// ---- reading -------------------------------------------------------------------

/** One line of the editor: a factor or a group, with its place in the tree. */
export interface TreeRow {
  node: RankNode;
  /** 0 for the ranking's own children. */
  depth: number;
  /** Its part of the whole score, 0 to 1; null while a weight beside it is not a number. */
  share: number | null;
  /** The name of the group it sits in; empty at the top. */
  parentName: string;
}

export function rows(root: GroupNode): TreeRow[] {
  const out: TreeRow[] = [];
  const walk = (parent: GroupNode, depth: number, share: number | null, name: string) => {
    const weights = parent.children.map((c) => c.weight);
    const total = weights.every((w) => w !== null && w > 0)
      ? weights.reduce<number>((sum, w) => sum + (w ?? 0), 0)
      : null;
    for (const node of parent.children) {
      const mine = total && share !== null ? (share * (node.weight ?? 0)) / total : null;
      out.push({ node, depth, share: mine, parentName: name });
      if (node.kind === 'group') walk(node, depth + 1, mine, groupName(node));
    }
  };
  walk(root, 0, 1, '');
  return out;
}

export function leaves(root: GroupNode): LeafNode[] {
  return rows(root)
    .map((r) => r.node)
    .filter((n): n is LeafNode => n.kind === 'factor');
}

export function groupName(node: GroupNode): string {
  return node.name.trim() || t('Unnamed group');
}

/** A factor in words: the library's name, else the formula or id itself. */
export function leafName(factor: string, catalog: ReadonlyMap<string, FactorView>): string {
  const known = catalog.get(factor);
  return known ? factorName(known) : factor;
}

/** Which end is best for this line: as picked, else the factor's own. */
export function leafDirection(
  node: Pick<LeafNode, 'factor' | 'direction'>,
  catalog: ReadonlyMap<string, FactorView>,
): Direction {
  if (node.direction) return node.direction;
  return (catalog.get(node.factor)?.direction ?? 1) < 0 ? 'lower' : 'higher';
}

/** What stops the ranking from being saved: per node key, plus `name` and `tree`. */
export function treeErrors(name: string, root: GroupNode): Record<string, string> {
  const e: Record<string, string> = {};
  if (!name.trim()) e['name'] = t('Give the ranking a name.');
  else if (name.trim().length > 80) e['name'] = t('At most 80 characters.');
  const all = rows(root);
  const factors = all.filter((r) => r.node.kind === 'factor').length;
  if (!factors) e['tree'] = t('Add at least one factor.');
  else if (factors > MAX_FACTORS)
    e['tree'] = t('A ranking holds at most {max} factors.', { max: MAX_FACTORS });
  for (const { node } of all) {
    const w = node.weight;
    if (w === null || !(w > 0) || w > MAX_WEIGHT)
      e[node.key] = t('A weight above 0, up to {max}.', { max: MAX_WEIGHT });
    else if (node.kind === 'group' && !node.children.length)
      e[node.key] = t('Add a factor to this group, or remove it.');
  }
  return e;
}

// ---- starting points -------------------------------------------------------------

export interface Starter {
  name: string;
  factors: readonly { factor: string; weight: number }[];
}
