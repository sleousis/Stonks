// Where every block of the map stands, worked out from the document alone
// (REQ-FLOW-MAP-1, decision FLOW13). Five lanes run left to right in the
// order the strategy works. Inside a lane a block that reads another block of
// the same lane stands one column to the right of it, and a column holds at
// most MAX_ROWS blocks before the lane wraps into one more. Every block has
// the same size, so nothing can overlap whatever its words. A pure function:
// no layout library, nothing measured in the page.

import type { BlockCatalogue, FlowDocument } from '../../../../api/models';
import { type Lane, inputsOf, stepLanes } from '../flow-model';

export const NODE_W = 184;
export const NODE_H = 116;
/** Between two blocks of a column. */
export const ROW_GAP = 14;
/** Between two columns of one lane. */
export const COL_GAP = 36;
/** Inside a lane, on each side. */
export const LANE_PAD = 16;
/** Lane names and hints above the blocks, with the wires that pass over a column under them. */
export const HEAD_H = 92;
export const ADD_H = 44;
/** Room for "Sells when..." at the foot of Decide. */
export const SELLS_H = 72;
const FOOT = 24;
/** A column holds at most this many blocks, then its lane wraps. */
export const MAX_ROWS = 8;
/** How far a wire bends before it turns. */
const BEND = 14;

export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface MapNode extends Rect {
  id: string;
  lane: Lane;
  /** The column across the whole map, from 0 at the left. */
  column: number;
  row: number;
}

export interface MapLane {
  lane: Lane;
  x: number;
  w: number;
  /** From the top of the map: 0 on the wide map, where lanes stand side by side. */
  y: number;
  h: number;
  /** Where its Add button stands, under its longest column. */
  add: Rect;
  /** Where "Sells when..." stands, under Decide's Add. Null in other lanes. */
  foot: Rect | null;
}

export interface MapWire {
  from: string;
  to: string;
  input: string;
  /** The SVG path. */
  d: string;
  /** Where it meets the block that reads it. */
  end: { x: number; y: number };
  /** It passes over a column, so it runs above the blocks. */
  over: boolean;
}

export interface MapLayout {
  width: number;
  height: number;
  lanes: MapLane[];
  nodes: MapNode[];
  wires: MapWire[];
}

/** 1 decimal place is enough for a path, and keeps it short. */
function r1(n: number): number {
  return Math.round(n * 10) / 10;
}

/** The path of a connection from a right edge to a left edge. */
export function curve(sx: number, sy: number, tx: number, ty: number): string {
  const dx = Math.max(BEND * 2, Math.abs(tx - sx) / 2);
  return `M${r1(sx)} ${r1(sy)} C${r1(sx + dx)} ${r1(sy)} ${r1(tx - dx)} ${r1(ty)} ${r1(tx)} ${r1(ty)}`;
}

/**
 * How many steps inside its own lane lead to a block: 0 when it reads no
 * block of its lane. A loop (the server refuses them) counts as 0.
 */
function levels(
  ids: readonly string[],
  feeds: ReadonlyMap<string, string[]>,
  laneOf: ReadonlyMap<string, Lane>,
): Map<string, number> {
  const out = new Map<string, number>();
  const busy = new Set<string>();
  const level = (id: string): number => {
    const known = out.get(id);
    if (known !== undefined) return known;
    if (busy.has(id)) return 0;
    busy.add(id);
    let n = 0;
    for (const from of feeds.get(id) ?? []) {
      if (laneOf.get(from) === laneOf.get(id)) n = Math.max(n, level(from) + 1);
    }
    busy.delete(id);
    out.set(id, n);
    return n;
  };
  for (const id of ids) level(id);
  return out;
}

/** The map of a document: lanes, blocks, Add buttons and wires. */
export function layoutFlow(doc: FlowDocument | null, catalogue: BlockCatalogue | null): MapLayout {
  const lanes = stepLanes(doc, catalogue);
  const laneOf = new Map<string, Lane>();
  const feeds = new Map<string, string[]>();
  for (const l of lanes) {
    for (const row of l.rows) {
      laneOf.set(row.block.id, l.lane);
      feeds.set(
        row.block.id,
        inputsOf(row.block).map(([, from]) => from),
      );
    }
  }
  const depth = levels([...laneOf.keys()], feeds, laneOf);

  const nodes: MapNode[] = [];
  const out: MapLane[] = [];
  let x = 0;
  let column = 0;
  let deepest = 0;
  for (const l of lanes) {
    // One group per level, in the step list's order inside it; a group wraps every MAX_ROWS.
    const tiers = [...new Set(l.rows.map((r) => depth.get(r.block.id) ?? 0))].sort((a, b) => a - b);
    const columns: string[][] = [];
    for (const tier of tiers) {
      const ids = l.rows.map((r) => r.block.id).filter((id) => depth.get(id) === tier);
      for (let i = 0; i < ids.length; i += MAX_ROWS) columns.push(ids.slice(i, i + MAX_ROWS));
    }
    const count = Math.max(1, columns.length);
    const w = LANE_PAD * 2 + count * NODE_W + (count - 1) * COL_GAP;
    let rows = 0;
    columns.forEach((ids, c) => {
      ids.forEach((id, row) => {
        nodes.push({
          id,
          lane: l.lane,
          column: column + c,
          row,
          x: x + LANE_PAD + c * (NODE_W + COL_GAP),
          y: HEAD_H + row * (NODE_H + ROW_GAP),
          w: NODE_W,
          h: NODE_H,
        });
      });
      rows = Math.max(rows, ids.length);
    });
    const addY = HEAD_H + rows * (NODE_H + ROW_GAP);
    const add = { x: x + LANE_PAD, y: addY, w: NODE_W, h: ADD_H };
    const foot =
      l.lane === 'decide'
        ? { x: x + LANE_PAD, y: addY + ADD_H + ROW_GAP, w: w - LANE_PAD * 2, h: SELLS_H }
        : null;
    deepest = Math.max(deepest, (foot ?? add).y + (foot ?? add).h);
    out.push({ lane: l.lane, x, w, y: 0, h: 0, add, foot });
    x += w;
    column += count;
  }
  const height = deepest + FOOT;
  for (const lane of out) lane.h = height;

  return {
    width: x,
    height,
    lanes: out,
    nodes,
    wires: wiresOf(
      lanes.flatMap((l) => l.rows.map((r) => r.block)),
      nodes,
    ),
  };
}

/**
 * One wire per connection. The wires into a block meet its left edge at
 * evenly spread points, in the order their givers stand, so they do not
 * cross at the door. A wire that passes over a column runs along a track
 * above the blocks and drops into its block, so it never runs under one.
 */
function wiresOf(blocks: FlowDocument['blocks'] & object, nodes: readonly MapNode[]): MapWire[] {
  const at = new Map(nodes.map((n) => [n.id, n]));
  const wires: MapWire[] = [];
  // One track per giver, so the wires of one block run as one line and branch.
  const tracks = new Map<string, number>();
  for (const block of blocks) {
    const to = at.get(block.id);
    if (!to) continue;
    const ins = inputsOf(block)
      .map(([input, from]) => ({ input, from: at.get(from) }))
      .filter((i): i is { input: string; from: MapNode } => !!i.from)
      .sort((a, b) => a.from.y - b.from.y || a.from.x - b.from.x);
    ins.forEach(({ input, from }, i) => {
      const sx = from.x + from.w;
      const sy = from.y + from.h / 2;
      const tx = to.x;
      const ty = to.y + (to.h * (i + 1)) / (ins.length + 1);
      const over = to.column - from.column > 1;
      let d: string;
      if (over) {
        // The giver's track above the blocks, up to four apart.
        if (!tracks.has(from.id)) tracks.set(from.id, tracks.size);
        const busY = HEAD_H - 10 - ((tracks.get(from.id) ?? 0) % 4) * 5;
        d =
          `M${r1(sx)} ${r1(sy)} C${r1(sx + BEND)} ${r1(sy)} ${r1(sx + BEND)} ${r1(busY)} ${r1(sx + BEND * 2)} ${r1(busY)}` +
          ` L${r1(tx - BEND * 2)} ${r1(busY)} C${r1(tx - BEND)} ${r1(busY)} ${r1(tx - BEND)} ${r1(ty)} ${r1(tx)} ${r1(ty)}`;
      } else {
        d = curve(sx, sy, tx, ty);
      }
      wires.push({ from: from.id, to: to.id, input, d, end: { x: tx, y: r1(ty) }, over });
    });
  }
  return wires;
}

// ---- the phone map -------------------------------------------------------------

/** Room on the left of the phone map where the wires run. */
export const GUTTER = 30;
/** On the right of the phone map. */
const DOWN_PAD = 12;
/** A block on the phone map is never wider than this, however wide the screen. */
const DOWN_MAX_W = 560;
export const DOWN_NODE_H = 84;
const DOWN_GAP = 10;
/** The lane's number, name and hint above its blocks. */
export const DOWN_HEAD_H = 76;
const DOWN_SELLS_H = 52;
const DOWN_FOOT = 18;
/** The wires of one giver share one of these tracks in the gutter. */
const TRACKS = 4;
const TRACK_STEP = 5;
/** How far a wire turns at a corner. */
const TURN = 6;

/**
 * The map of a document on a narrow screen (REQ-FLOW-PHONE-1): the same five
 * lanes, one under the other, read top to bottom in the order of the step
 * list. Each block takes the width there is, up to a limit, so nothing ever
 * scrolls sideways. Every wire runs in a gutter on the left and enters its
 * block from that side, so no wire crosses a block. A lane that takes no
 * more blocks keeps no room for its Add button. A pure function of the
 * document, the width and which lanes can add.
 */
export function layoutFlowDown(
  doc: FlowDocument | null,
  catalogue: BlockCatalogue | null,
  width: number,
  hasAdd: (lane: Lane) => boolean = () => true,
): MapLayout {
  const lanes = stepLanes(doc, catalogue);
  const full = Math.max(0, Math.floor(width));
  const w = Math.max(0, Math.min(DOWN_MAX_W, full - GUTTER - DOWN_PAD));
  // The lanes and their rules take the whole width, the blocks up to their limit.
  const across = Math.max(full, GUTTER + w + DOWN_PAD);
  const nodes: MapNode[] = [];
  const out: MapLane[] = [];
  let y = 0;
  let row = 0;
  for (const l of lanes) {
    const top = y;
    let at = top + DOWN_HEAD_H;
    for (const r of l.rows) {
      nodes.push({
        id: r.block.id,
        lane: l.lane,
        column: 0,
        row,
        x: GUTTER,
        y: at,
        w,
        h: DOWN_NODE_H,
      });
      row += 1;
      at += DOWN_NODE_H + DOWN_GAP;
    }
    // A lane that takes no more blocks keeps no room for an Add button.
    const add = { x: GUTTER, y: at, w, h: hasAdd(l.lane) ? ADD_H : 0 };
    if (add.h) at += ADD_H + DOWN_GAP;
    let foot: Rect | null = null;
    if (l.lane === 'decide') {
      foot = { x: GUTTER, y: at, w, h: DOWN_SELLS_H };
      at += DOWN_SELLS_H;
    }
    y = at + DOWN_FOOT;
    out.push({ lane: l.lane, x: 0, w: across, y: top, h: y - top, add, foot });
  }
  return {
    width: across,
    height: y,
    lanes: out,
    nodes,
    wires: downWires(
      lanes.flatMap((l) => l.rows.map((r) => r.block)),
      nodes,
    ),
  };
}

/** Wires of the phone map, each on its giver's track in the gutter. */
function downWires(blocks: FlowDocument['blocks'] & object, nodes: readonly MapNode[]): MapWire[] {
  const at = new Map(nodes.map((n) => [n.id, n]));
  const tracks = new Map<string, number>();
  const wires: MapWire[] = [];
  for (const block of blocks) {
    const to = at.get(block.id);
    if (!to) continue;
    const ins = inputsOf(block)
      .map(([input, from]) => ({ input, from: at.get(from) }))
      .filter((i): i is { input: string; from: MapNode } => !!i.from)
      .sort((a, b) => a.from.y - b.from.y);
    ins.forEach(({ input, from }, i) => {
      if (!tracks.has(from.id)) tracks.set(from.id, tracks.size);
      const tx = GUTTER - 8 - ((tracks.get(from.id) ?? 0) % TRACKS) * TRACK_STEP;
      const sy = from.y + from.h / 2;
      const ty = to.y + (to.h * (i + 1)) / (ins.length + 1);
      const dir = ty >= sy ? 1 : -1;
      const d =
        `M${r1(from.x)} ${r1(sy)} L${r1(tx + TURN)} ${r1(sy)}` +
        ` Q${r1(tx)} ${r1(sy)} ${r1(tx)} ${r1(sy + dir * TURN)}` +
        ` L${r1(tx)} ${r1(ty - dir * TURN)}` +
        ` Q${r1(tx)} ${r1(ty)} ${r1(tx + TURN)} ${r1(ty)} L${r1(to.x)} ${r1(ty)}`;
      wires.push({ from: from.id, to: to.id, input, d, end: { x: to.x, y: r1(ty) }, over: false });
    });
  }
  return wires;
}
