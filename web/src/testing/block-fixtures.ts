// The server's block catalogue and the "Buy the dip" template opened as
// blocks, written by tests/unit/flow/test_console_fixtures.py, which fails
// when they drift from the server (REQ-FLOW-API-2).

import type { BlockCatalogue, DraftFlow, FlowDocument, SavedFlow } from '../app/api/models';
import data from './block-fixtures.json';

export const CATALOGUE = data.catalogue as unknown as BlockCatalogue;

/** Ten strategies the console says in English and Greek (REQ-FLOW-LANG-2). */
export const SAMPLES = data.samples as unknown as Record<string, FlowDocument>;

/** A fresh copy each call, so a test can change it. */
export function dipFlow(overrides: Partial<DraftFlow> = {}): DraftFlow {
  return { ...(structuredClone(data.dip) as unknown as DraftFlow), ...overrides };
}

/** The answer to an edit: the flow, a new revision and the edits that undo it. */
export function saved(
  flow: DraftFlow,
  undo: SavedFlow['undo'],
  revision = `${flow.revision}+`,
): SavedFlow {
  return { ...flow, revision, undo };
}
