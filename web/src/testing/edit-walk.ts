// Every kind of change to the meaning of a strategy that the map allows
// (REQ-FLOW-STEP-1). The step list's spec walks each through its controls,
// and the map's spec walks the same list when the map is built. Layout
// (set_view) changes no meaning, so only the map has it.

export const MEANING_OPS = [
  'add_block',
  'remove_block',
  'set_fields',
  'set_try',
  'connect',
  'disconnect',
  'set_off',
  'set_text',
  'set_interval',
] as const;

export type MeaningOp = (typeof MEANING_OPS)[number];
