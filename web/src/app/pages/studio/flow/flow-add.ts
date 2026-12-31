// The ways to add a block in a lane, shared by the step list and the map so
// both offer the same choices and send the same edits (REQ-FLOW-MAP-2,
// REQ-FLOW-STEP-1). Pure functions over the server's document and catalogue.

import type { BlockCatalogue, CatalogueBlock, FlowDocument } from '../../../api/models';
import { msg, t } from '../../../core/i18n/translate';
import {
  type FlowEdit,
  type Lane,
  type RuleRole,
  addEdits,
  blocksOf,
  givers,
  kinds,
  say,
  source,
} from './flow-model';

/** What each lane is for, under its name (design section 15, "From scratch"). */
export const LANE_HINTS: Record<Lane, string> = {
  choose_from: msg('The stocks it may buy.'),
  measure: msg('The numbers it works out for each stock.'),
  decide: msg('When it buys, when it sells and how many it holds.'),
  how_much: msg('How much money goes into each stock.'),
  holdings: msg('What it would hold in the end. Your portfolio’s limits still apply.'),
};

/** The words on each lane's Add button, before a choice is made. */
export const ADD_WORDS: Record<Lane, string> = {
  choose_from: msg('Add a list of stocks'),
  measure: msg('Add a measure'),
  decide: msg('Add a rule'),
  how_much: msg('Add how much'),
  holdings: msg('Add what it would hold'),
};

/**
 * One way to add in a lane: a block straight away (`kind`), or the lane's
 * Add list to pick from (`kind` null). A rule says what it feeds.
 */
export interface AddChoice {
  label: string;
  kind: CatalogueBlock | null;
  role?: RuleRole;
}

/** The blocks a lane offers in its Add list. */
export function offeredIn(catalogue: BlockCatalogue | null, lane: Lane): CatalogueBlock[] {
  return (catalogue?.blocks ?? []).filter((b) => b.offered && b.lane === lane);
}

/** The ways to add in a lane right now. Holdings and How much take one block each. */
export function addChoices(
  lane: Lane,
  doc: FlowDocument | null,
  catalogue: BlockCatalogue | null,
): AddChoice[] {
  const offered = offeredIn(catalogue, lane);
  if (lane === 'decide') {
    const out: AddChoice[] = [];
    const hold = blocksOf(doc).find((b) => b.kind === 'decide.hold') ?? null;
    const when = offered.find((b) => b.kind === 'decide.when');
    const holdKind = offered.find((b) => b.kind === 'decide.hold');
    if (when && (!hold || !source(hold, 'buy'))) {
      out.push({ label: t('Add a buy rule'), kind: when, role: 'buy' });
    }
    if (when && hold && !source(hold, 'sell')) {
      out.push({ label: t('Add a sell rule'), kind: when, role: 'sell' });
    }
    if (holdKind && !hold) out.push({ label: t('Add how many it holds'), kind: holdKind });
    // The steps that hold back buys come after the rules they hold back.
    const rule = givers(doc, catalogue, 'yes_no').length > 0;
    const has = (kind: string) => blocksOf(doc).some((b) => b.kind === kind);
    for (const kind of offered.filter((b) => b !== when && b !== holdKind)) {
      if (!hold || has(kind.kind)) continue; // one of each is enough
      if (!rule && kind.inputs.some((i) => i.required && i.takes === 'yes_no')) continue;
      out.push({ label: t('Add “{name}”', { name: say(kind.name) }), kind });
    }
    return out;
  }
  const present = blocksOf(doc).some((b) => kinds(catalogue).get(b.kind)?.lane === lane);
  if ((lane === 'holdings' || lane === 'how_much') && present) return [];
  if (!offered.length) return [];
  return [{ label: t(ADD_WORDS[lane]), kind: offered.length === 1 ? offered[0] : null }];
}

/**
 * The edits that add `kind`, with the label said on Undo. A new rule starts
 * with one condition on the first number, so it is never empty.
 */
export function addingEdits(
  kind: CatalogueBlock,
  doc: FlowDocument | null,
  catalogue: BlockCatalogue | null,
  role: RuleRole = null,
): { id: string; edits: FlowEdit[]; label: string } {
  if (!role) {
    const { id, edits } = addEdits(kind, doc, catalogue);
    return { id, edits, label: t('add {name}', { name: say(kind.name) }) };
  }
  const first = givers(doc, catalogue, 'number')[0];
  const set = first ? { all: [[first.id, role === 'sell' ? '>' : '<', 0]] } : undefined;
  const { id, edits } = addEdits(kind, doc, catalogue, { role, set });
  const add = edits[0];
  if (first && add.op === 'add_block') add.block.in = { ...add.block.in, [first.id]: first.id };
  return { id, edits, label: role === 'sell' ? t('add a sell rule') : t('add a buy rule') };
}
