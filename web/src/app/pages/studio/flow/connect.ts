// Where a connection fits, and the edits that make it, move it or take it off
// (REQ-FLOW-MAP-3, REQ-FLOW-A11Y-2). Pure functions over the server's document
// and catalogue: the types a block gives and takes come from GET
// /api/studio/blocks. The server still checks every edit and has the last word.

import type { BlockCatalogue, CatalogueBlock, FlowBlock, FlowDocument } from '../../../api/models';
import { t } from '../../../core/i18n/translate';
import {
  type FlowEdit,
  type FlowType,
  type Part,
  type RuleRole,
  addEdits,
  blocksOf,
  inputsOf,
  kinds,
  namesRead,
  nameOf,
  roleOf,
  rulePart,
  ruleSettings,
  say,
  source,
} from './flow-model';
import { addingEdits } from './flow-add';

/**
 * One place on a block that takes a connection. `fill` is open, `replace`
 * reads another block today, `side` is a condition whose measure is gone,
 * `new` starts a condition, `off` takes away the connection that is there, and
 * `back` is where a connection on its way was pulled from.
 */
export interface Place {
  /** Unique over the map. */
  key: string;
  /** The block that would read it. */
  to: string;
  /** Its input. Empty for a new condition, which gets a name of its own. */
  input: string;
  what: 'fill' | 'replace' | 'side' | 'new' | 'off' | 'back';
  /** "Buy when", "A new condition". */
  label: string;
  /** The block this place reads today, in words, when the connection takes its place. */
  now: string;
}

/** The name of a block with what it feeds: "Buy when", "Average price". */
export function blockName(
  doc: FlowDocument | null,
  catalogue: BlockCatalogue | null,
  id: string,
): string {
  const block = blocksOf(doc).find((b) => b.id === id);
  if (!block) return id;
  return nameOf({ block, kind: kinds(catalogue).get(block.kind) ?? null, role: roleOf(doc, id) });
}

/** Every block that `id` reads, near or far, with itself: none of them may read it back. */
function upstream(doc: FlowDocument | null, id: string): Set<string> {
  const byId = new Map(blocksOf(doc).map((b) => [b.id, b]));
  const seen = new Set<string>();
  const left = [id];
  while (left.length) {
    const at = left.pop() as string;
    if (seen.has(at)) continue;
    seen.add(at);
    const block = byId.get(at);
    if (block) for (const [, from] of inputsOf(block)) left.push(from);
  }
  return seen;
}

/** The places of one block that take one of `gives`. */
function placesOn(
  block: FlowBlock,
  kind: CatalogueBlock,
  gives: readonly FlowType[],
  from: string | null,
  doc: FlowDocument | null,
  catalogue: BlockCatalogue | null,
): Place[] {
  const out: Place[] = [];
  const add = (input: string, what: Place['what'], label: string, now = ''): void => {
    out.push({ key: `${block.id}:${what}:${input}`, to: block.id, input, what, label, now });
  };
  for (const input of kind.inputs) {
    if (!gives.includes(input.takes)) continue;
    const reads = source(block, input.name);
    const label = say(input.label);
    if (!reads) add(input.name, 'fill', label);
    else if (reads === from) add(input.name, 'off', label);
    else add(input.name, 'replace', label, blockName(doc, catalogue, reads));
  }
  if (kind.named_inputs && gives.includes(kind.named_inputs)) {
    const { form, rows } = rulePart(block.set);
    for (const name of namesRead(rows)) {
      if (!source(block, name)) add(name, 'side', t('The open condition'));
    }
    // "This is not true" holds one condition, so a second has no room there.
    if (form !== 'not' || !rows.length) add('', 'new', t('A new condition'));
    if (from && inputsOf(block).some(([, f]) => f === from)) {
      add(from, 'off', t('Its conditions'));
    }
  }
  return out;
}

/** Every place the block `from` can connect to. A connection that would close a circle has none. */
export function placesFor(
  doc: FlowDocument | null,
  catalogue: BlockCatalogue | null,
  from: string,
): Place[] {
  const byKind = kinds(catalogue);
  const giver = blocksOf(doc).find((b) => b.id === from);
  const gives = giver ? (byKind.get(giver.kind)?.outputs ?? []) : [];
  const above = upstream(doc, from);
  return blocksOf(doc).flatMap((b) => {
    const kind = byKind.get(b.kind);
    return kind && !above.has(b.id) ? placesOn(b, kind, gives, from, doc, catalogue) : [];
  });
}

/** Every place a new block of `kind` could connect to. */
export function placesForKind(
  doc: FlowDocument | null,
  catalogue: BlockCatalogue | null,
  kind: CatalogueBlock,
): Place[] {
  const byKind = kinds(catalogue);
  return blocksOf(doc).flatMap((b) => {
    const k = byKind.get(b.kind);
    return k ? placesOn(b, k, kind.outputs, null, doc, catalogue) : [];
  });
}

/** The edits that connect `from` at a place, or take it off there. */
export function placeEdits(place: Place, from: string, doc: FlowDocument | null): FlowEdit[] {
  const block = blocksOf(doc).find((b) => b.id === place.to);
  if (!block) return [];
  if (place.what === 'back') return [];
  if (place.what === 'off') {
    // A rule may read one measure under two names: all of them go.
    return inputsOf(block)
      .filter(([name, f]) => f === from && (name === place.input || place.input === from))
      .map(([input]) => ({ op: 'disconnect', to: place.to, input }));
  }
  if (place.what !== 'new') {
    return [{ op: 'connect', to: place.to, input: place.input, from }];
  }
  const { form, rows } = rulePart(block.set);
  const known = inputsOf(block).find(([, f]) => f === from)?.[0];
  let name = known ?? from;
  const read = namesRead(rows);
  for (let n = 2; !known && (source(block, name) || read.has(name)); n++) name = `${from}_${n}`;
  const row: Part = [name, '>', 0];
  const edits: FlowEdit[] = [
    { op: 'set_fields', id: block.id, set: ruleSettings(form, [...rows, row]) },
  ];
  if (!known) edits.push({ op: 'connect', to: block.id, input: name, from });
  return edits;
}

/** The edits that add a block of `kind` connected at `place`, and nowhere else. */
export function newBlockEdits(
  kind: CatalogueBlock,
  place: Place,
  doc: FlowDocument | null,
  catalogue: BlockCatalogue | null,
): { id: string; edits: FlowEdit[] } {
  // A rule starts with one condition, so it is never empty.
  const role: RuleRole =
    kind.kind === 'decide.when' ? (place.input === 'sell' ? 'sell' : 'buy') : null;
  const { id, edits } = role
    ? addingEdits(kind, doc, catalogue, role)
    : addEdits(kind, doc, catalogue);
  return { id, edits: [edits[0], ...placeEdits(place, id, doc)] };
}

/**
 * The input a connection was most likely meant for on a block where nothing
 * fits, so the server can say why and offer the block that goes between
 * (REQ-FLOW-WIRE-2). Null when the block takes no connection at all.
 */
export function meantInput(block: FlowBlock, kind: CatalogueBlock, from: string): string | null {
  const open = kind.inputs.filter((i) => !source(block, i.name));
  const best =
    open.find((i) => i.required) ?? kind.inputs.find((i) => i.required) ?? kind.inputs[0];
  return best?.name ?? (kind.named_inputs ? from : null);
}
